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
HKEX = "hkex"
# MOPS - Taiwan's filing system, its DART. Needs no key.
MOPS = "mops"
# Statements typed in from a company's own filings (see `filings_client`). Not
# an exchange fallback: it serves exactly the tickers it has a file for.
FILINGS = "filings"
DATA_SOURCES = (FMP, DART, YAHOO, HKEX, MOPS, FILINGS)

# FMP is the primary source for every ticker. Each exchange suffix may name
# fallbacks for the cases FMP doesn't carry - DART covers the Korean exchanges,
# MOPS the Taiwanese ones. A suffix absent here means FMP is the only option,
# which is why 1346.HK offers no DART and 054950.KQ does.
#
# Keyed on the suffix rather than the country because that is what the user
# types, and it matches how FMP and Yahoo both name Korean listings.
# An exchange may name MORE THAN ONE fallback, ordered best first. Hong Kong has
# two with genuinely different trade-offs: HKEXnews is the filings themselves and
# reads back further, Yahoo is shallower but complete and needs no PDF parsing.
FALLBACK_BY_SUFFIX = {
    "KQ": (DART,),           # KOSDAQ - FMP carries 448 of ~1,700 listings
    "KS": (DART,),           # KOSPI
    "HK": (HKEX, YAHOO),     # Hong Kong
    # Borsa Italiana. Unlike Hong Kong this one IS a coverage gap: FMP has no
    # profile or statements at all for some Euronext Growth Milan listings -
    # GM.MI (Gentili Mosconi) among them - while Yahoo serves four years.
    "MI": (YAHOO,),
    # Taiwan - TWSE (.TW) and TPEx, main and emerging boards (.TWO). Another real
    # gap: FMP has nothing for 7805.TWO (QNAP). MOPS is the filings themselves,
    # back to 2013; Yahoo is four years and quicker to fetch.
    "TW": (MOPS, YAHOO),
    "TWO": (MOPS, YAHOO),
}

# Retained for `suggestion_for`, and derived from the map above so the two can't
# drift apart. Filtered to the suffixes DART serves specifically - deriving from
# every entry made `looks_korean` true for Hong Kong the moment Yahoo was added.
KOREAN_SUFFIXES = tuple(f".{suffix}" for suffix, providers in FALLBACK_BY_SUFFIX.items() if DART in providers)


class UnknownDataSource(ProviderError):
    """The caller named a source that doesn't exist."""


def normalize_source(source: str | None) -> str:
    if source is None or not str(source).strip():
        return FMP
    normalized = str(source).strip().lower()
    if normalized not in DATA_SOURCES:
        raise UnknownDataSource(f"Unknown data source '{source}'. Choose one of: {', '.join(DATA_SOURCES)}.")
    return normalized


TAIWANESE_SUFFIXES = tuple(f".{suffix}" for suffix, providers in FALLBACK_BY_SUFFIX.items() if MOPS in providers)


def looks_korean(ticker: str) -> bool:
    return ticker.strip().upper().endswith(KOREAN_SUFFIXES)


def looks_taiwanese(ticker: str) -> bool:
    return ticker.strip().upper().endswith(TAIWANESE_SUFFIXES)


def exchange_suffix(ticker: str) -> str:
    """'054950.KQ' -> 'KQ'. Empty for a bare ticker like 'AAPL'."""
    ticker = (ticker or "").strip().upper()
    return ticker.rsplit(".", 1)[1] if "." in ticker else ""


def fallbacks_for(ticker: str) -> tuple[str, ...]:
    """Alternative sources for this ticker's exchange, best first."""
    return FALLBACK_BY_SUFFIX.get(exchange_suffix(ticker), ())


def fallback_for(ticker: str) -> str | None:
    """The preferred alternative source, if the exchange has one."""
    found = fallbacks_for(ticker)
    return found[0] if found else None


def available_sources(ticker: str) -> list[str]:
    """
    Which sources may serve this ticker, primary first.

    FMP is always offered - it is the primary source and covers most markets,
    including part of every exchange that has a fallback. The fallback is added
    only where the exchange has one, so a Hong Kong ticker gets FMP alone.
    Transcribed filings come last, and only for a ticker that has a file.
    """
    from app.services.filings_client import has_filings

    return [FMP, *fallbacks_for(ticker), *([FILINGS] if has_filings(ticker) else [])]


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
    if source == FMP and looks_taiwanese(ticker):
        return (
            f"{ticker} looks like a Taiwanese listing, and FMP doesn't carry all of them - "
            f"try again with the '{MOPS}' source, which reads the filings from MOPS directly."
        )
    return None


def fmp_api_key() -> str:
    """
    The FMP key, or a ProviderError saying how to set one. Optional in the
    settings, so the app starts without it - the Docker demo ships none - and
    a fetch from FMP says so rather than failing on FMP's 401.
    """
    key = get_settings().financial_modeling_prep_api_key
    if not key:
        raise ProviderError(
            "No Financial Modeling Prep API key configured. Set FINANCIAL_MODELING_PREP_API_KEY "
            "in .env (or in demo.env for the Docker demo) to fetch statements from FMP."
        )
    return key


@contextlib.asynccontextmanager
async def open_provider(source: str = FMP):
    """Yield a configured `StatementProvider` for `source`, closing it on exit."""
    source = normalize_source(source)
    settings = get_settings()

    if source == FILINGS:
        from app.services.filings_client import FilingsClient

        async with FilingsClient() as client:
            yield client
        return

    if source == MOPS:
        from app.services.mops_client import MOPSClient

        async with MOPSClient(timeout=settings.mops_timeout_seconds, concurrency=settings.mops_concurrency) as client:
            yield client
        return

    if source == HKEX:
        from app.services.hkex_client import HKEXClient

        async with HKEXClient(timeout=settings.hkex_timeout_seconds) as client:
            yield client
        return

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
        fmp_api_key(),
        timeout=settings.fmp_timeout_seconds,
        concurrency=settings.fmp_concurrency,
    ) as client:
        yield client


def describe(source: str) -> str:
    return {
        FMP: "Financial Modeling Prep",
        DART: "DART (금융감독원 전자공시시스템)",
        YAHOO: "Yahoo Finance",
        HKEX: "HKEXnews filings",
        MOPS: "MOPS (公開資訊觀測站)",
        FILINGS: "Transcribed filings (data/filings)",
    }.get(source, source)


__all__ = [
    "DART",
    "FILINGS",
    "HKEX",
    "MOPS",
    "YAHOO",
    "DATA_SOURCES",
    "FMP",
    "StatementProvider",
    "UnknownDataSource",
    "describe",
    "fmp_api_key",
    "looks_korean",
    "looks_taiwanese",
    "normalize_source",
    "open_provider",
    "suggestion_for",
]
