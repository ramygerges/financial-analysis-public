"""
A `StatementProvider` backed by statements transcribed by hand from a company's filings.

For a company no source here can read. SHEIN (0625.HK) is the case that needed
it: it listed in Hong Kong on 1 September 2026, so its history - three audited
years and the quarters around them - is in a prospectus. FMP carries its profile
and no statements, Yahoo has four of the six quarters with a share count that
never moves, and `HKEXClient` reads annual and interim reports, which a
prospectus is neither of.

So the figures are typed in once, from the filings, into `data/filings/<TICKER>.json`,
and served from there in FMP's shape like every other provider. Keeping them in
a file rather than inserting them by hand means they are reviewable against the
PDFs, re-ingestible with `--replace` after a correction, and checked: the tests
reconcile every statement in every file before it can reach the database.

The file holds the lines a filing prints, in its own units. Subtotals a filing
leaves implicit - gross profit for a company that reports cost of sales as an
operating expense, the "other" residuals FMP itemises - are worked out here,
by the same arithmetic for every file.
"""

import json
import logging
from datetime import date as Date
from pathlib import Path

from app.services.provider import ProviderError

logger = logging.getLogger(__name__)

FILINGS_DIR = Path(__file__).resolve().parents[2] / "data" / "filings"

# Per share and share counts are printed in full; every other amount is in the
# file's `unit` (US$ millions for SHEIN).
UNSCALED = {"epsdiluted", "weightedAverageShsOutDil"}


class FilingsError(ProviderError):
    """A transcribed filing is unreadable or malformed."""


def filing_path(ticker: str, directory: Path = FILINGS_DIR) -> Path:
    return directory / f"{(ticker or '').strip().upper()}.json"


def has_filings(ticker: str, directory: Path = FILINGS_DIR) -> bool:
    return bool((ticker or "").strip()) and filing_path(ticker, directory).is_file()


def tickers_with_filings(directory: Path = FILINGS_DIR) -> list[str]:
    return sorted(path.stem for path in directory.glob("*.json")) if directory.is_dir() else []


def _scaled(values: dict, unit: int) -> dict:
    return {key: value if key in UNSCALED else value * unit for key, value in values.items()}


def _ratio(numerator, revenue):
    return numerator / revenue if numerator is not None and revenue else None


def income_statement(lines: dict) -> dict:
    """The filing's lines plus the subtotals and ratios FMP publishes."""
    out = dict(lines)
    revenue = out["revenue"]
    out["grossProfit"] = revenue - out["costOfRevenue"]
    out["sellingGeneralAndAdministrativeExpenses"] = (
        out.get("sellingAndMarketingExpenses", 0) + out.get("generalAndAdministrativeExpenses", 0)
    )
    out["operatingExpenses"] = (
        out["sellingGeneralAndAdministrativeExpenses"]
        + out.get("researchAndDevelopmentExpenses", 0)
        + out.get("otherExpenses", 0)
    )
    out["costAndExpenses"] = out["costOfRevenue"] + out["operatingExpenses"]
    if out.get("incomeBeforeTax") is not None:
        out["totalOtherIncomeExpensesNet"] = out["incomeBeforeTax"] - out["operatingIncome"]
    # FMP's own definition - see `dart_mapping.with_depreciation`.
    if out.get("depreciationAndAmortization") is not None:
        out["ebitda"] = out["operatingIncome"] + out["depreciationAndAmortization"]

    for ratio, source in (
        ("grossProfitRatio", "grossProfit"),
        ("operatingIncomeRatio", "operatingIncome"),
        ("incomeBeforeTaxRatio", "incomeBeforeTax"),
        ("netIncomeRatio", "netIncome"),
        ("ebitdaratio", "ebitda"),
    ):
        out[ratio] = _ratio(out.get(source), revenue)
    return out


def balance_sheet(lines: dict) -> dict:
    out = dict(lines)
    out["cashAndShortTermInvestments"] = out.get("cashAndCashEquivalents", 0) + out.get("shortTermInvestments", 0)
    out["goodwillAndIntangibleAssets"] = out.get("goodwill", 0) + out.get("intangibleAssets", 0)
    out["totalInvestments"] = out.get("shortTermInvestments", 0) + out.get("longTermInvestments", 0)
    out["totalDebt"] = out.get("shortTermDebt", 0) + out.get("longTermDebt", 0)
    out["netDebt"] = out["totalDebt"] - out.get("cashAndCashEquivalents", 0)
    out["totalEquity"] = out["totalStockholdersEquity"] + out.get("minorityInterest", 0)
    out["totalLiabilitiesAndStockholdersEquity"] = out["totalLiabilities"] + out["totalStockholdersEquity"]
    out["totalLiabilitiesAndTotalEquity"] = out["totalLiabilities"] + out["totalEquity"]
    return out


def cash_flow_statement(lines: dict) -> dict:
    """
    The filing's lines plus FMP's "other" residuals.

    Each residual is a section total less the lines itemised above it, so the
    sections still add up to what was filed whatever the file chose to itemise.
    """
    out = dict(lines)
    operating = out["operatingCashFlow"]
    capex = out.get("capitalExpenditure", 0)
    working_capital = out.get("changeInWorkingCapital", 0)

    out["netCashProvidedByOperatingActivities"] = operating
    out["investmentsInPropertyPlantAndEquipment"] = capex
    out["freeCashFlow"] = operating + capex
    out["otherWorkingCapital"] = working_capital - sum(
        out.get(key, 0) for key in ("accountsReceivables", "inventory", "accountsPayables")
    )
    out["otherNonCashItems"] = operating - sum(
        out.get(key, 0) for key in ("netIncome", "depreciationAndAmortization", "stockBasedCompensation")
    ) - working_capital

    if out.get("netCashUsedForInvestingActivites") is not None:
        out["otherInvestingActivites"] = out["netCashUsedForInvestingActivites"] - capex - sum(
            out.get(key, 0) for key in ("acquisitionsNet", "purchasesOfInvestments", "salesMaturitiesOfInvestments")
        )
    if out.get("netCashUsedProvidedByFinancingActivities") is not None:
        out["otherFinancingActivites"] = out["netCashUsedProvidedByFinancingActivities"] - sum(
            out.get(key, 0)
            for key in ("debtRepayment", "commonStockIssued", "commonStockRepurchased", "dividendsPaid")
        )
    return out


STATEMENTS = {"income": income_statement, "balance": balance_sheet, "cashFlow": cash_flow_statement}


class FilingsClient:
    def __init__(self, directory: Path = FILINGS_DIR, price_client=None):
        self._directory = directory
        self._documents: dict[str, dict | None] = {}
        self._owns_prices = price_client is None
        self._prices = price_client

    async def __aenter__(self) -> "FilingsClient":
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_prices and self._prices is not None:
            await self._prices.aclose()

    def _price_client(self):
        if self._prices is None:
            from app.services.yahoo_client import YahooClient

            self._prices = YahooClient()
        return self._prices

    def document(self, ticker: str) -> dict | None:
        """The parsed file for `ticker`, or None when nothing was transcribed for it."""
        key = (ticker or "").strip().upper()
        if key not in self._documents:
            path = filing_path(key, self._directory)
            if not path.is_file():
                self._documents[key] = None
            else:
                try:
                    self._documents[key] = json.loads(path.read_text())
                except (OSError, ValueError) as exc:
                    raise FilingsError(f"Could not read {path.name}: {exc}") from exc
        return self._documents[key]

    def _statements(self, ticker: str, period: str, kind: str) -> list[dict]:
        """One statement kind for every period of this length, newest first."""
        document = self.document(ticker)
        if document is None:
            return []
        section = "quarter" if (period or "").strip().lower().startswith("q") else "annual"
        unit = document.get("unit", 1)

        rows = []
        for entry in document.get(section, []):
            lines = entry.get(kind)
            if not lines:
                continue
            row = STATEMENTS[kind](_scaled(lines, unit))
            row["date"] = entry["date"]
            row["reportedCurrency"] = document["reportedCurrency"]
            rows.append(row)
        return sorted(rows, key=lambda row: row["date"], reverse=True)

    # ------------------------------------------------------- provider surface

    async def get_company_profile(self, ticker: str) -> dict | None:
        document = self.document(ticker)
        if document is None:
            return None
        return {
            "symbol": document["ticker"],
            "companyName": document["name"],
            "exchange": document["exchange"],
            "exchangeShortName": document["exchangeShortName"],
            "currency": document["reportedCurrency"],
            "industry": None,
            "description": None,
            "mktCap": None,
            "fullTimeEmployees": None,
        }

    async def get_income_statements(self, ticker: str, period: str) -> list[dict]:
        return self._statements(ticker, period, "income")

    async def get_balance_sheets(self, ticker: str, period: str) -> list[dict]:
        return self._statements(ticker, period, "balance")

    async def get_cash_flow_statements(self, ticker: str, period: str) -> list[dict]:
        return self._statements(ticker, period, "cashFlow")

    async def get_advanced_dcf(self, ticker: str) -> list[dict]:
        """Filings carry no cost of capital, so `balance_sheets.wacc` stays NULL."""
        return []

    async def get_key_metrics(self, ticker: str, period: str) -> list[dict]:
        """
        Computed, as for every provider that serves filings rather than ratios.

        Market cap is the close on or before the period end times the period's
        diluted share count, converted into the reporting currency. A period
        before the listing has no close, so its market cap - and every ratio
        built on it - stays None rather than being guessed at.
        """
        from app.services import derived_metrics
        from app.services.dart_client import _metrics_to_fmp_shape
        from app.services.fmp_parsing import parse_balance_sheet, parse_cash_flow_statement, parse_income_statement

        document = self.document(ticker)
        if document is None:
            return []

        balances = {row["date"]: row for row in self._statements(ticker, period, "balance")}
        cash_flows = {row["date"]: row for row in self._statements(ticker, period, "cashFlow")}

        metrics = []
        for raw_income in self._statements(ticker, period, "income"):
            when = raw_income["date"]
            fiscal_date = Date.fromisoformat(when)
            raw_balance, raw_cash_flow = balances.get(when), cash_flows.get(when)

            market_cap = None
            try:
                market_cap = await self._price_client()._market_cap(
                    ticker, fiscal_date, raw_income.get("weightedAverageShsOutDil"),
                    document.get("tradingCurrency"), document["reportedCurrency"],
                )
            except ProviderError as exc:
                logger.warning("No price for %s at %s, so no market cap: %s", ticker, fiscal_date, exc)

            metrics.append(
                _metrics_to_fmp_shape(
                    derived_metrics.derive(
                        company_id=0, period=period, fiscal_date=fiscal_date,
                        income=parse_income_statement(raw_income, 0, period),
                        balance=parse_balance_sheet(raw_balance, 0, period, None) if raw_balance else None,
                        cash_flow=parse_cash_flow_statement(raw_cash_flow, 0, period) if raw_cash_flow else None,
                        market_cap=market_cap,
                    ),
                    fiscal_date,
                )
            )
        return metrics
