"""
Fetching statements from a provider and storing the ones we don't already have.

Replaces `financial_statements_controller.py`. Same behaviour - find or create
the company, fetch each statement type, insert only fiscal dates not already
stored - with three concrete improvements:

1. The advanced-DCF payload (source of the `wacc` column) is fetched ONCE per
   company instead of once per new balance-sheet row. The original called
   `get_wacc` inside its per-row loop, and each of those calls re-downloaded
   the company's entire DCF history just to read one year out of it.
2. The four statement-type fetches for a company run concurrently rather than
   serially, and bulk ingestion fans out across companies with a bounded
   semaphore (in the client).
3. Rows are inserted with a single batched statement per statement type
   instead of a commit per row.
"""

import asyncio
import logging
from dataclasses import dataclass, field, replace

from sqlalchemy.engine import Connection

from app.db.repositories import balance_sheets, cash_flow_statements, companies, financial_metrics, income_statements
from app.services import ingest_diagnostics
from app.services.fmp_client import FMPClient
from app.services.fmp_parsing import (
    parse_balance_sheet,
    parse_cash_flow_statement,
    parse_company,
    parse_financial_metrics,
    parse_income_statement,
    wacc_by_year,
)
from app.services.provider import ProviderError, StatementProvider

logger = logging.getLogger(__name__)


@dataclass
class IngestionResult:
    ticker: str
    company_created: bool = False
    income_statements: int = 0
    balance_sheets: int = 0
    cash_flow_statements: int = 0
    financial_metrics: int = 0
    error: str | None = None
    # Rows cleared by `replace_existing` before re-fetching; 0 on a normal run.
    replaced: int = 0
    # Why anything was dropped, and which stored subtotals don't add up. Empty
    # on a clean ingest; the caller decides how loudly to report it.
    diagnostics: ingest_diagnostics.Diagnostics = field(default_factory=ingest_diagnostics.Diagnostics)

    @property
    def total_inserted(self) -> int:
        return self.income_statements + self.balance_sheets + self.cash_flow_statements + self.financial_metrics

    @property
    def ok(self) -> bool:
        return self.error is None


def _only_new(raw_rows: list[dict], existing_dates: set[str]) -> list[dict]:
    return [row for row in raw_rows if row.get("date") not in existing_dates]


async def ingest_ticker(
    conn: Connection,
    client: StatementProvider,
    ticker: str,
    period: str,
    create_missing_company: bool = True,
    data_source: str = "fmp",
    replace_existing: bool = False,
) -> IngestionResult:
    """
    Fetch and store every statement we don't already have for one ticker.

    `replace_existing` re-fetches what IS already stored, by clearing this
    ticker's rows FOR THIS PERIOD ONLY before ingesting. Needed whenever the
    mapping changes: normal ingestion inserts only fiscal dates it doesn't have,
    so a corrected mapping would never reach a row that already exists.

    Scoped to the period on purpose. Deleting a company's rows outright and
    re-running one period silently empties the other - which is exactly how JVM
    lost its quarterly balance sheets and metrics while keeping its annual ones.
    """
    ticker = ticker.strip().upper()
    result = IngestionResult(ticker=ticker)

    try:
        company = companies.fetch_from_ticker(conn, ticker)
        if company is None:
            if not create_missing_company:
                result.error = f"Company '{ticker}' is not in the database"
                return result
            profile = await client.get_company_profile(ticker)
            if profile is None:
                result.error = f"No company profile found for '{ticker}'"
                return result
            parsed = parse_company(profile)
            if parsed is None:
                result.error = f"Company profile for '{ticker}' is missing required fields"
                return result
            # Stamped at creation, so a company's provenance is knowable later:
            # a DART-sourced company's financial_metrics are computed by
            # `derived_metrics` rather than published, and its depreciation is
            # read out of the filing's notes rather than its statements.
            company = companies.insert(conn, replace(parsed, data_source=data_source))
            result.company_created = True

        if replace_existing:
            cleared = sum(
                repository.delete_for_company_period_range(conn, company.id, period)
                for repository in (income_statements, balance_sheets, cash_flow_statements, financial_metrics)
            )
            result.replaced = cleared
            logger.info("Cleared %d existing %s rows for %s before re-ingesting", cleared, period, ticker)

        raw_income, raw_balance, raw_cash_flow, raw_metrics, raw_dcf = await asyncio.gather(
            client.get_income_statements(ticker, period),
            client.get_balance_sheets(ticker, period),
            client.get_cash_flow_statements(ticker, period),
            client.get_key_metrics(ticker, period),
            client.get_advanced_dcf(ticker),
        )

        wacc_lookup = wacc_by_year(raw_dcf)

        new_income = _only_new(raw_income, income_statements.fetch_existing_fiscal_dates(conn, company.id, period))
        new_balance = _only_new(raw_balance, balance_sheets.fetch_existing_fiscal_dates(conn, company.id, period))
        new_cash_flow = _only_new(raw_cash_flow, cash_flow_statements.fetch_existing_fiscal_dates(conn, company.id, period))
        new_metrics = _only_new(raw_metrics, financial_metrics.fetch_existing_fiscal_dates(conn, company.id, period))

        income_rows = [s for s in (parse_income_statement(r, company.id, period, ticker) for r in new_income) if s]
        balance_rows = [
            s
            for s in (
                parse_balance_sheet(r, company.id, period, wacc_lookup.get(int(r["date"][:4])), ticker)
                for r in new_balance
                if r.get("date")
            )
            if s
        ]
        cash_flow_rows = [s for s in (parse_cash_flow_statement(r, company.id, period, ticker) for r in new_cash_flow) if s]
        metrics_rows = [s for s in (parse_financial_metrics(r, company.id, period, ticker) for r in new_metrics) if s]

        # Explain the gap between what was fetched and what survived parsing,
        # before the counts below reduce it to a number.
        for raw_rows, parsed_rows, kind in (
            (new_income, income_rows, "income statement"),
            (new_balance, balance_rows, "balance sheet"),
            (new_cash_flow, cash_flow_rows, "cash flow statement"),
        ):
            result.diagnostics.skipped.extend(ingest_diagnostics.explain_skips(raw_rows, parsed_rows, kind))
        result.diagnostics.shortfalls.extend(ingest_diagnostics.find_shortfalls(balance_rows))

        # Only when something failed to reconcile, and only if the provider can
        # explain itself - this is the difference between "15bn unaccounted" and
        # the account id holding it.
        if result.diagnostics.shortfalls and hasattr(client, "explain_unmapped"):
            try:
                affected = {shortfall.fiscal_date for shortfall in result.diagnostics.shortfalls}
                everything = await client.explain_unmapped(ticker, period)
                # Only the years that actually failed - listing unmapped accounts
                # for a year that reconciled fine is noise pointing nowhere.
                result.diagnostics.unmapped = {k: v for k, v in everything.items() if k in affected}
            except Exception:
                logger.warning("Could not list unmapped accounts for %s", ticker, exc_info=True)

        result.income_statements = income_statements.bulk_insert_new(conn, income_rows)
        result.balance_sheets = balance_sheets.bulk_insert_new(conn, balance_rows)
        result.cash_flow_statements = cash_flow_statements.bulk_insert_new(conn, cash_flow_rows)
        result.financial_metrics = financial_metrics.bulk_insert_new(conn, metrics_rows)

    except ProviderError as exc:
        result.error = str(exc)
    except Exception as exc:
        logger.exception("Ingestion failed for %s", ticker)
        result.error = f"{type(exc).__name__}: {exc}"

    return result


async def discover_new_tickers(
    conn: Connection,
    client: FMPClient,
    country: str | None = None,
    market_cap_lower_limit: int | None = None,
    market_cap_upper_limit: int | None = None,
    limit: int | None = None,
) -> tuple[list[str], dict]:
    """
    Run FMP's screener and return the tickers we don't already track, excluding
    ETFs and funds. The dict is a breakdown for the job summary.

    Still typed to `FMPClient`, not `StatementProvider`, on purpose: bulk
    discovery is a screener feature, and the providers that exist to fill FMP's
    coverage gaps have no screener to offer. DART serves one filer at a time and
    is reached by corp_code, so there is nothing to enumerate. Tickers it covers
    are named explicitly and ingested through `ingest_ticker`.
    """
    stocks = await client.screen_stocks(
        country=country,
        market_cap_lower_limit=market_cap_lower_limit,
        market_cap_upper_limit=market_cap_upper_limit,
        limit=limit,
    )
    existing = companies.fetch_all_tickers(conn)

    new_tickers, skipped_etf_fund, already_tracked = [], 0, 0
    for stock in stocks:
        symbol = stock.get("symbol")
        if not symbol:
            continue
        if symbol in existing:
            already_tracked += 1
            continue
        if stock.get("isEtf") or stock.get("isFund"):
            skipped_etf_fund += 1
            continue
        new_tickers.append(symbol)

    breakdown = {
        "total_screened": len(stocks),
        "already_tracked": already_tracked,
        "skipped_etf_fund": skipped_etf_fund,
        "new_tickers": len(new_tickers),
    }
    return new_tickers, breakdown
