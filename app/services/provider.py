"""
The interface ingestion speaks, independent of who supplies the data.

`ingest_ticker` was written against `FMPClient` directly, which was fine while
FMP was the only source. It isn't the only source any more: FMP's Korean
coverage is a subset (448 of KOSDAQ's ~1,700 listings), so tickers like
054950.KQ have to come from elsewhere - DART for the statements, KRX for the
market data.

Rather than branch inside ingestion, each source implements this Protocol and
ingestion stays provider-agnostic. `FMPClient` already satisfies it structurally,
so it needs no changes and no base class.

Two contracts every implementation must honour, because ingestion depends on
both and neither is expressible in the type signature:

1. Payloads are FMP-SHAPED dicts - the same key names `fmp_parsing` reads,
   including FMP's own misspellings (`otherInvestingActivites`,
   `netCashUsedForInvestingActivites`, `otherFinancingActivites`) and its
   inconsistent casing (`epsdiluted`, `ebitdaratio`, `othertotalStockholdersEquity`).
   Adapting at the edge means all four `parse_*` functions, the dedup and the
   batch inserts are reused untouched rather than reimplemented per provider.

2. `date` is a `YYYY-MM-DD` string. `ingestion._only_new` compares it by string
   equality against stored fiscal dates to decide what's already ingested; any
   other format silently re-ingests everything on every run.
"""

from typing import Any, Protocol, runtime_checkable


class ProviderError(RuntimeError):
    """
    A data source failed in a way that isn't worth retrying.

    `ingest_ticker` catches this to turn a provider failure into a failed
    `IngestionResult` rather than an unhandled exception. `FMPError` inherits
    from it, so existing behaviour is unchanged.
    """


@runtime_checkable
class StatementProvider(Protocol):
    """
    A source of company financial statements.

    Deliberately the exact method surface `FMPClient` already exposes - this was
    extracted from it, not designed ahead of it, so adopting the Protocol is a
    retype rather than a rewrite.
    """

    async def get_company_profile(self, ticker: str) -> dict | None: ...

    async def get_income_statements(self, ticker: str, period: str) -> list[dict]: ...

    async def get_balance_sheets(self, ticker: str, period: str) -> list[dict]: ...

    async def get_cash_flow_statements(self, ticker: str, period: str) -> list[dict]: ...

    async def get_key_metrics(self, ticker: str, period: str) -> list[dict]: ...

    async def get_advanced_dcf(self, ticker: str) -> list[Any]:
        """
        WACC history, used only to populate `balance_sheets.wacc`.

        Providers with no cost-of-capital data return `[]`. The column is
        display-only - consolidated analysis renders "N/A" - so an empty list
        costs one table cell, not a failed ingestion.
        """
        ...
