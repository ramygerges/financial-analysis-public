"""
Transcribed filings: the provider, and the files themselves.

A typed-in figure has no parser to blame when it is wrong, so every file in
data/filings is reconciled here - each statement against its own totals, and
each period's cash against the next. A slipped digit fails one of these before
it can reach the database.
"""

import inspect
import json
from datetime import date as Date

import pytest

from app.services.filings_client import (
    FILINGS_DIR,
    FilingsClient,
    balance_sheet,
    cash_flow_statement,
    filing_path,
    has_filings,
    income_statement,
    tickers_with_filings,
)
from app.services.fmp_parsing import (
    parse_balance_sheet,
    parse_cash_flow_statement,
    parse_financial_metrics,
    parse_income_statement,
)
from app.services.provider import StatementProvider

FILES = sorted(FILINGS_DIR.glob("*.json"))


def _periods():
    for path in FILES:
        document = json.loads(path.read_text())
        for section in ("annual", "quarter"):
            for entry in document.get(section, []):
                yield pytest.param(entry, id=f"{path.stem}-{section}-{entry['date']}")


PERIODS = list(_periods())


class FakePrices:
    """Stands in for Yahoo: a fixed market cap, or none, without the network."""

    def __init__(self, market_cap=None):
        self.market_cap = market_cap
        self.asked = []

    async def _market_cap(self, ticker, fiscal_date, shares, trading_currency, reporting_currency):
        self.asked.append((ticker, fiscal_date, shares, trading_currency, reporting_currency))
        return self.market_cap

    async def aclose(self):
        pass


def test_shein_is_transcribed():
    assert "0625.HK" in tickers_with_filings()


class TestEveryFileReconciles:
    @pytest.mark.parametrize("entry", PERIODS)
    def test_income_statement_adds_up(self, entry):
        income = entry.get("income")
        if not income:
            pytest.skip("no income statement for this period")
        derived = income_statement(income)
        assert derived["grossProfit"] - derived["operatingExpenses"] == income["operatingIncome"]
        assert income["incomeBeforeTax"] - income["incomeTaxExpense"] == income["netIncome"]
        assert income["weightedAverageShsOutDil"] > 0 and income["epsdiluted"] is not None

    @pytest.mark.parametrize("entry", PERIODS)
    def test_balance_sheet_adds_up(self, entry):
        balance = entry.get("balance")
        if not balance:
            pytest.skip("no balance sheet for this period")

        def total(*keys):
            return sum(balance.get(key, 0) for key in keys)

        assert total(
            "cashAndCashEquivalents", "shortTermInvestments", "netReceivables", "inventory", "otherCurrentAssets"
        ) == balance["totalCurrentAssets"]
        assert total(
            "propertyPlantEquipmentNet", "goodwill", "intangibleAssets", "longTermInvestments", "taxAssets",
            "otherNonCurrentAssets",
        ) == balance["totalNonCurrentAssets"]
        assert balance["totalCurrentAssets"] + balance["totalNonCurrentAssets"] == balance["totalAssets"]

        assert total(
            "accountPayables", "shortTermDebt", "taxPayables", "deferredRevenue", "otherCurrentLiabilities"
        ) == balance["totalCurrentLiabilities"]
        assert total(
            "longTermDebt", "deferredRevenueNonCurrent", "deferredTaxLiabilitiesNonCurrent", "otherNonCurrentLiabilities"
        ) == balance["totalNonCurrentLiabilities"]
        assert balance["totalCurrentLiabilities"] + balance["totalNonCurrentLiabilities"] == balance["totalLiabilities"]

        assert total(
            "preferredStock", "commonStock", "retainedEarnings", "accumulatedOtherComprehensiveIncomeLoss",
            "othertotalStockholdersEquity",
        ) == balance["totalStockholdersEquity"]
        assert (
            balance["totalLiabilities"] + balance["totalStockholdersEquity"] + balance.get("minorityInterest", 0)
            == balance["totalAssets"]
        )

    @pytest.mark.parametrize("entry", PERIODS)
    def test_cash_flow_adds_up_and_meets_the_other_statements(self, entry):
        cash = entry.get("cashFlow")
        if not cash:
            pytest.skip("no cash flow statement for this period")
        assert (
            cash["operatingCashFlow"]
            + cash["netCashUsedForInvestingActivites"]
            + cash["netCashUsedProvidedByFinancingActivities"]
            + cash["effectOfForexChangesOnCash"]
            == cash["netChangeInCash"]
        )
        assert cash["cashAtBeginningOfPeriod"] + cash["netChangeInCash"] == cash["cashAtEndOfPeriod"]
        if entry.get("income"):
            assert cash["netIncome"] == entry["income"]["netIncome"]
        if entry.get("balance"):
            assert cash["cashAtEndOfPeriod"] == entry["balance"]["cashAndCashEquivalents"]

    @pytest.mark.parametrize("path", FILES, ids=lambda path: path.stem)
    def test_each_period_opens_with_the_cash_the_last_one_closed_on(self, path):
        """Only between neighbours - a quarter that was never published leaves a gap, not a mismatch."""
        document = json.loads(path.read_text())
        for section, months in (("annual", 12), ("quarter", 3)):
            entries = sorted(
                (entry for entry in document.get(section, []) if entry.get("cashFlow")), key=lambda e: e["date"]
            )
            for previous, current in zip(entries, entries[1:]):
                before, after = Date.fromisoformat(previous["date"]), Date.fromisoformat(current["date"])
                if (after.year - before.year) * 12 + after.month - before.month != months:
                    continue
                assert current["cashFlow"]["cashAtBeginningOfPeriod"] == previous["cashFlow"]["cashAtEndOfPeriod"]


class TestDerivedFields:
    def test_income_statement_subtotals_and_ratios(self):
        out = income_statement(
            {
                "revenue": 1000, "costOfRevenue": 400, "otherExpenses": 300, "sellingAndMarketingExpenses": 100,
                "researchAndDevelopmentExpenses": 50, "generalAndAdministrativeExpenses": 50,
                "operatingIncome": 100, "depreciationAndAmortization": 20, "incomeBeforeTax": 130,
                "incomeTaxExpense": 30, "netIncome": 100,
            }
        )
        assert out["grossProfit"] == 600
        assert out["sellingGeneralAndAdministrativeExpenses"] == 150
        assert out["operatingExpenses"] == 500
        assert out["costAndExpenses"] == 900
        assert out["totalOtherIncomeExpensesNet"] == 30
        assert out["ebitda"] == 120
        assert out["grossProfitRatio"] == pytest.approx(0.6)
        assert out["netIncomeRatio"] == pytest.approx(0.1)

    def test_balance_sheet_debt_is_what_was_itemised_as_debt(self):
        out = balance_sheet(
            {
                "cashAndCashEquivalents": 50, "shortTermInvestments": 30, "longTermInvestments": 5,
                "shortTermDebt": 10, "longTermDebt": 40, "otherCurrentLiabilities": 999,
                "totalLiabilities": 1100, "totalStockholdersEquity": -100,
            }
        )
        assert out["totalDebt"] == 50
        assert out["netDebt"] == 0
        assert out["cashAndShortTermInvestments"] == 80
        assert out["totalInvestments"] == 35
        assert out["totalLiabilitiesAndTotalEquity"] == 1000

    def test_cash_flow_residuals_keep_each_section_at_its_filed_total(self):
        out = cash_flow_statement(
            {
                "netIncome": 100, "depreciationAndAmortization": 20, "stockBasedCompensation": 5,
                "accountsReceivables": -10, "inventory": -5, "accountsPayables": 15, "changeInWorkingCapital": 30,
                "operatingCashFlow": 140, "capitalExpenditure": -25, "purchasesOfInvestments": -60,
                "salesMaturitiesOfInvestments": 40, "netCashUsedForInvestingActivites": -30,
                "debtRepayment": -8, "dividendsPaid": -2, "netCashUsedProvidedByFinancingActivities": 5,
            }
        )
        assert out["freeCashFlow"] == 115
        assert out["otherWorkingCapital"] == 30
        assert out["otherNonCashItems"] == -15
        assert out["otherInvestingActivites"] == 15
        assert out["otherFinancingActivites"] == 15


class TestFilingsClient:
    def test_is_a_statement_provider(self):
        assert isinstance(FilingsClient(), StatementProvider)

    @pytest.mark.parametrize("method", ["get_company_profile", "get_income_statements", "get_key_metrics"])
    def test_methods_are_async(self, method):
        assert inspect.iscoroutinefunction(getattr(FilingsClient, method))

    async def test_profile_names_the_company(self):
        profile = await FilingsClient().get_company_profile("0625.hk")
        assert profile["symbol"] == "0625.HK"
        assert profile["exchangeShortName"] == "HKSE"
        assert profile["currency"] == "USD"

    async def test_unknown_ticker_has_nothing(self):
        client = FilingsClient()
        assert not has_filings("AAPL")
        assert await client.get_company_profile("AAPL") is None
        assert await client.get_income_statements("AAPL", "annual") == []
        assert await client.get_key_metrics("AAPL", "annual") == []

    async def test_annual_and_quarterly_are_kept_apart(self):
        client = FilingsClient(price_client=FakePrices())
        annual = [row["date"] for row in await client.get_income_statements("0625.HK", "annual")]
        quarter = [row["date"] for row in await client.get_income_statements("0625.HK", "quarter")]
        assert annual == ["2025-12-31", "2024-12-31", "2023-12-31"]
        assert quarter == ["2026-06-30", "2026-03-31", "2025-06-30", "2025-03-31"]

    async def test_amounts_are_scaled_and_per_share_figures_are_not(self):
        rows = await FilingsClient().get_income_statements("0625.HK", "annual")
        fy2025 = next(row for row in rows if row["date"] == "2025-12-31")
        assert fy2025["revenue"] == 41_847_000_000
        assert fy2025["epsdiluted"] == 0.43
        assert fy2025["weightedAverageShsOutDil"] == 4_078_498_704
        assert fy2025["reportedCurrency"] == "USD"

    @pytest.mark.parametrize("period", ["annual", "quarter"])
    async def test_every_statement_survives_parsing(self, period):
        """Nothing the file holds may be dropped by a required-field gate on the way in."""
        client = FilingsClient(price_client=FakePrices())
        for fetch, parse in (
            (client.get_income_statements, lambda r: parse_income_statement(r, 1, period)),
            (client.get_balance_sheets, lambda r: parse_balance_sheet(r, 1, period, None)),
            (client.get_cash_flow_statements, lambda r: parse_cash_flow_statement(r, 1, period)),
            (client.get_key_metrics, lambda r: parse_financial_metrics(r, 1, period)),
        ):
            rows = await fetch("0625.HK", period)
            assert rows and all(parse(row) is not None for row in rows)

    async def test_quarters_without_a_published_balance_sheet_have_none(self):
        dates = [row["date"] for row in await FilingsClient().get_balance_sheets("0625.HK", "quarter")]
        assert dates == ["2026-06-30", "2026-03-31"]

    async def test_metrics_have_no_market_cap_before_the_listing(self):
        prices = FakePrices(market_cap=None)
        metrics = await FilingsClient(price_client=prices).get_key_metrics("0625.HK", "annual")
        assert all("marketCap" not in row for row in metrics)
        fy2025 = next(row for row in metrics if row["date"] == "2025-12-31")
        assert fy2025["currentRatio"] == pytest.approx(17_593 / 26_057)

    async def test_market_cap_is_asked_for_in_the_reporting_currency(self):
        prices = FakePrices(market_cap=26_500_000_000)
        metrics = await FilingsClient(price_client=prices).get_key_metrics("0625.HK", "annual")
        assert all(row["marketCap"] == 26_500_000_000 for row in metrics)
        ticker, fiscal_date, shares, trading, reporting = prices.asked[0]
        assert (ticker, trading, reporting) == ("0625.HK", "HKD", "USD")
        assert fiscal_date == Date(2025, 12, 31) and shares == 4_078_498_704

    def test_reads_from_the_directory_it_is_given(self, tmp_path):
        (tmp_path / "TEST.HK.json").write_text("{}")
        assert has_filings("test.hk", tmp_path)
        assert filing_path("test.hk", tmp_path).name == "TEST.HK.json"
        assert tickers_with_filings(tmp_path) == ["TEST.HK"]


class TestRouting:
    def test_offered_for_a_ticker_with_a_file_and_no_other(self):
        from app.services.providers import FILINGS, FMP, HKEX, YAHOO, available_sources, is_source_available

        assert available_sources("0625.HK") == [FMP, HKEX, YAHOO, FILINGS]
        assert is_source_available("0625.HK", FILINGS)
        assert not is_source_available("1346.HK", FILINGS)
        assert not is_source_available("AAPL", FILINGS)

    async def test_open_provider_yields_the_filings_client(self):
        from app.services.providers import FILINGS, open_provider

        async with open_provider(FILINGS) as client:
            assert isinstance(client, FilingsClient)
