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
YAHOO = "yahoo"
DATA_SOURCES = (FMP, DART, YAHOO)

# FMP is the primary source for every ticker. Each exchange suffix may name ONE
# fallback for the cases FMP doesn't carry - DART covers the Korean exchanges,
# and nothing else has a fallback yet. A suffix absent here means FMP is the only
# option, which is why 1346.HK offers no DART and 054950.KQ does.
#
# Keyed on the suffix rather than the country because that is what the user
# types, and it matches how FMP and Yahoo both name Korean listings.
FALLBACK_BY_SUFFIX = {
    "KQ": DART,   # KOSDAQ - FMP carries 448 of ~1,700 listings
    "KS": DART,   # KOSPI
    # Not a coverage gap: FMP covers HKEX thoroughly. Yahoo is here because
    # FMP's v3 endpoints are legacy, and a second path that already works is
    # worth more the day they are retired than a plan to build one.
    "HK": YAHOO,  # Hong Kong
}

# Retained for `suggestion_for`, and derived from the map above so the two can't
# drift apart. Filtered to the suffixes DART serves specifically - deriving from
# every entry made `looks_korean` true for Hong Kong the moment Yahoo was added.
KOREAN_SUFFIXES = tuple(f".{suffix}" for suffix, provider in FALLBACK_BY_SUFFIX.items() if provider == DART)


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


def exchange_suffix(ticker: str) -> str:
    """'054950.KQ' -> 'KQ'. Empty for a bare ticker like 'AAPL'."""
    ticker = (ticker or "").strip().upper()
    return ticker.rsplit(".", 1)[1] if "." in ticker else ""


def fallback_for(ticker: str) -> str | None:
    """The one alternative source for this ticker's exchange, if it has one."""
    return FALLBACK_BY_SUFFIX.get(exchange_suffix(ticker))


def available_sources(ticker: str) -> list[str]:
    """
    Which sources may serve this ticker, primary first.

    FMP is always offered - it is the primary source and covers most markets,
    including part of every exchange that has a fallback. The fallback is added
    only where the exchange has one, so a Hong Kong ticker gets FMP alone.
    """
    fallback = fallback_for(ticker)
    return [FMP] if fallback is None else [FMP, fallback]


def is_source_available(ticker: str, source: str) -> bool:
    """
    Whether `source` may serve `ticker`.

    Enforced server-side as well as in the dropdown: the select is a
    convenience, and a posted form is not obliged to have used it.
    """
    return normalize_source(source) in available_sources(ticker)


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

    if source == YAHOO:
        from app.services.yahoo_client import YahooClient

        async with YahooClient(timeout=settings.yahoo_timeout_seconds, concurrency=settings.fmp_concurrency) as client:
            yield client
        return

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
    return {
        FMP: "Financial Modeling Prep",
        DART: "DART (금융감독원 전자공시시스템)",
        YAHOO: "Yahoo Finance",
    }.get(source, source)


__all__ = [
    "DART",
    "YAHOO",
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
