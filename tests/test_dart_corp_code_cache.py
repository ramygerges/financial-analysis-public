"""
Disk caching of DART's corp code archive.

Measured on a real ingest: the archive download is 200.8 seconds of a 222-second
run, against 10.7 seconds for all fourteen years of statements. DART serves the
3.6MB file at roughly 18KB/s, and it changes only when a company lists or
delists - so it is the whole cost of ingesting a ticker, and an entirely
cacheable one. Caching took the same ingest from 241.5s to 15.1s.
"""

import time
import zipfile
from io import BytesIO

import httpx
import pytest
import respx

from app.services.dart_client import CORP_CODE_MAX_AGE_SECONDS, DARTClient, DARTError

CORP_CODE_URL = "https://opendart.fss.or.kr/api/corpCode.xml"


def archive(stock_code: str = "054950", corp_code: str = "00361381") -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?><result><list>'
        f"<corp_code>{corp_code}</corp_code><corp_name>제이브이엠</corp_name>"
        f"<corp_eng_name>JVMCO.,LTD</corp_eng_name><stock_code>{stock_code}</stock_code>"
        "</list></result>"
    ).encode()
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("CORPCODE.xml", xml)
    return buffer.getvalue()


def mock_archive(content: bytes | None = None):
    return respx.get(CORP_CODE_URL).mock(return_value=httpx.Response(200, content=content or archive()))


def client(tmp_path, **kwargs):
    return DARTClient("test-key", cache_path=tmp_path / "corpcode.zip", **kwargs)


@respx.mock
async def test_downloads_and_caches_on_a_cold_start(tmp_path):
    route = mock_archive()
    async with client(tmp_path) as dart:
        assert (await dart._corp_code_map())["054950"]["corp_code"] == "00361381"

    assert route.call_count == 1
    assert (tmp_path / "corpcode.zip").exists()


@respx.mock
async def test_a_second_client_reads_the_cache_instead_of_the_network(tmp_path):
    """The whole point: the 200-second download happens once, not per ingest."""
    route = mock_archive()
    async with client(tmp_path) as first:
        await first._corp_code_map()
    async with client(tmp_path) as second:
        assert (await second._corp_code_map())["054950"]["corp_eng_name"] == "JVMCO.,LTD"

    assert route.call_count == 1


@respx.mock
async def test_a_stale_cache_is_refetched(tmp_path):
    route = mock_archive()
    async with client(tmp_path) as first:
        await first._corp_code_map()

    cached = tmp_path / "corpcode.zip"
    stale = time.time() - CORP_CODE_MAX_AGE_SECONDS - 60
    import os

    os.utime(cached, (stale, stale))

    async with client(tmp_path) as second:
        await second._corp_code_map()
    assert route.call_count == 2


@respx.mock
async def test_a_corrupt_cache_is_cleared_rather_than_pinned(tmp_path):
    """
    A truncated download and a corrupt cache look identical. Leaving the bad file
    in place would make every later run fail the same way with no way out.
    """
    cached = tmp_path / "corpcode.zip"
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(b"not a zip file")
    mock_archive()

    async with client(tmp_path) as dart:
        with pytest.raises(DARTError, match="truncated"):
            await dart._corp_code_map()

    assert not cached.exists()


@respx.mock
async def test_the_map_is_only_built_once_per_instance(tmp_path):
    route = mock_archive()
    async with client(tmp_path) as dart:
        for _ in range(5):
            await dart._corp_code_map()
    assert route.call_count == 1


@respx.mock
async def test_unlisted_filers_are_excluded(tmp_path):
    """DART lists ~119,000 filers; only ~4,000 have a stock code."""
    mock_archive(archive(stock_code=" "))
    async with client(tmp_path) as dart:
        assert await dart._corp_code_map() == {}


@respx.mock
async def test_an_unknown_ticker_names_the_registry(tmp_path):
    mock_archive()
    async with client(tmp_path) as dart:
        with pytest.raises(DARTError, match="corp code registry"):
            await dart._resolve("999999.KQ")


@respx.mock
async def test_resolution_accepts_either_symbol_form(tmp_path):
    """We store '054950.KQ'; DART keys on the bare six-digit code."""
    mock_archive()
    async with client(tmp_path) as dart:
        assert (await dart._resolve("054950.KQ"))["corp_code"] == "00361381"
        assert (await dart._resolve("054950"))["corp_code"] == "00361381"
