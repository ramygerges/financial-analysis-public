"""
Choosing which data source serves a ticker.

Routing is EXPLICIT, not automatic. The tempting design is to try FMP and fall
back to DART whenever it returns an empty profile, but across a database of
~14,000 companies that makes "where did this number come from?" unanswerable
after the fact - and it would silently reroute a ticker the day FMP has an
outage, writing derived metrics where published ones used to live. Naming the
source is one extra word at ingest time and it is recorded on the company row.

`open_provider` is an async context manager because both clients hold an httpx
session that has to be closed; DART additionally owns a KRX price client.
"""

import contextlib
import logging

from app.config import get_settings
from app.services.provider import ProviderError, StatementProvider

logger = logging.getLogger(__name__)

FMP = "fmp"
DART = "dart"
DATA_SOURCES = (FMP, DART)

# Suffixes DART can serve. Informational only - used to suggest the right source
# when FMP has no profile, never to switch automatically.
KOREAN_SUFFIXES = (".KQ", ".KS")


class UnknownDataSource(ProviderError):
    """The caller named a source that doesn't exist."""


def normalize_source(source: str | None) -> str:
    if source is None or not str(source).strip():
        return FMP
    normalized = str(source).strip().lower()
    if normalized not in DATA_SOURCES:
        raise UnknownDataSource(f"Unknown data source '{source}'. Choose one of: {', '.join(DATA_SOURCES)}.")
    return normalized


def looks_korean(ticker: str) -> bool:
    return ticker.strip().upper().endswith(KOREAN_SUFFIXES)


def suggestion_for(ticker: str, source: str) -> str | None:
    """
    A hint to show when ingestion finds no profile, rather than a silent reroute.

    FMP carries 448 of KOSDAQ's ~1,700 listings, so a Korean ticker missing from
    FMP is the single most likely reason to reach for DART.
    """
    if source == FMP and looks_korean(ticker):
        return (
            f"{ticker} looks like a Korean listing. FMP covers only part of KOSDAQ - "
            f"try again with the '{DART}' source, which reads the filings from DART directly."
        )
    return None


@contextlib.asynccontextmanager
async def open_provider(source: str = FMP):
    """Yield a configured `StatementProvider` for `source`, closing it on exit."""
    source = normalize_source(source)
    settings = get_settings()

    if source == DART:
        # Imported lazily so an FMP-only deployment never constructs a KRX client.
        from app.services.dart_client import DARTClient

        if not settings.dart_api_key:
            raise ProviderError(
                "No DART API key configured. Set DART_API_KEY in .env - "
                "register for a free key at https://opendart.fss.or.kr."
            )
        async with DARTClient(
            settings.dart_api_key,
            timeout=settings.dart_timeout_seconds,
            corp_code_timeout=settings.dart_corp_code_timeout_seconds,
            concurrency=settings.fmp_concurrency,
        ) as client:
            yield client
        return

    from app.services.fmp_client import FMPClient

    async with FMPClient(
        settings.financial_modeling_prep_api_key,
        timeout=settings.fmp_timeout_seconds,
        concurrency=settings.fmp_concurrency,
    ) as client:
        yield client


def describe(source: str) -> str:
    return {FMP: "Financial Modeling Prep", DART: "DART (금융감독원 전자공시시스템)"}.get(source, source)


__all__ = [
    "DART",
    "DATA_SOURCES",
    "FMP",
    "StatementProvider",
    "UnknownDataSource",
    "describe",
    "looks_korean",
    "normalize_source",
    "open_provider",
    "suggestion_for",
]
