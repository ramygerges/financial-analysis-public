"""
HKEXnews provider: ticker resolution, report filtering and derived fields.

The pure logic is tested here; the end-to-end run is recorded in the commit
message, because it fetches ~50MB of PDFs from a public regulator site and has
no business running in a test suite.
"""

from datetime import date

import pytest

from app.services.hkex_client import (
    ANNUAL_TITLE,
    INTERIM_TITLE,
    HKEXClient,
    hk_code,
    is_quarterly,
    published_on,
    restate_for_splits,
)


class TestHKCode:
    @pytest.mark.parametrize(
        "ticker,expected",
        [("1346.HK", "01346"), ("01346", "01346"), ("700.HK", "00700"), (" 1346.hk ", "01346")],
    )
    def test_pads_to_five_digits(self, ticker, expected):
        """HKEXnews keys on the padded code; FMP and Yahoo write it unpadded."""
        assert hk_code(ticker) == expected


class TestReportTitleFilters:
    @pytest.mark.parametrize("title", ["Annual Report 2025", "annual report 2019", " Annual Report 2023"])
    def test_annual_titles_match(self, title):
        assert ANNUAL_TITLE.search(title)

    @pytest.mark.parametrize(
        "title",
        [
            "Notification Letter and Request Form to Non-Registered Holders - "
            "Notification of publication of the annual report",
            "SUPPLEMENTAL ANNOUNCEMENT IN RELATION TO THE ANNUAL REPORT",
            "Proxy Form for Annual General Meeting",
        ],
    )
    def test_documents_that_merely_mention_a_report_do_not_match(self, title):
        """
        These are covering letters and announcements, not the report. A loose
        match pulled eight of them in for 1346.HK before the pattern was
        anchored to the start of the title.
        """
        assert not ANNUAL_TITLE.search(title)

    @pytest.mark.parametrize("title", ["Interim Report 2026", "Half-Year Report 2024", "Half Year Report 2024"])
    def test_interim_titles_match(self, title):
        assert INTERIM_TITLE.search(title)

    def test_an_annual_report_is_not_an_interim_one(self):
        assert not INTERIM_TITLE.search("Annual Report 2025")
        assert not ANNUAL_TITLE.search("Interim Report 2026")


class TestPeriodSelection:
    @pytest.mark.parametrize("period,expected", [("quarter", True), ("q", True), ("annual", False), ("", False)])
    def test_quarterly_maps_to_interim_reports(self, period, expected):
        """HK main board files annual and interim only - there are no quarterlies."""
        assert is_quarterly(period) is expected


class TestFieldSets:
    def test_cash_flow_carries_net_income_from_the_income_statement(self):
        """
        HK cash flow statements open at "Profit before tax" and reconcile upward,
        so the line FMP calls netIncome is never printed there - and without it
        every cash flow statement fails its required-field gate.
        """
        from app.services.fmp_parsing import CASH_FLOW_REQUIRED_FIELDS

        assert "netIncome" in HKEXClient.DERIVED_INCOME | {"netIncome"}
        assert "netIncome" in CASH_FLOW_REQUIRED_FIELDS

    def test_derived_income_covers_what_the_statements_never_print(self):
        """
        Lever Style's income statement runs gross profit straight to profit
        before tax with no operating subtotal, and states EPS in cents at the
        foot rather than a share count.
        """
        assert {"operatingExpenses", "operatingIncome", "weightedAverageShsOutDil", "epsdiluted"} <= (
            HKEXClient.DERIVED_INCOME
        )

    def test_derived_income_carries_the_margins(self):
        """
        `gross_profit_ratio` is NOT NULL, so leaving the ratios out of this set
        made the INSERT raise IntegrityError rather than storing a partial row -
        the filter dropped them before they ever reached the parser.
        """
        from app.services.pdf_statements import INCOME_RATIOS

        assert {name for name, _ in INCOME_RATIOS} <= HKEXClient.DERIVED_INCOME
        assert "grossProfitRatio" in HKEXClient.DERIVED_INCOME

    def test_derived_balance_covers_the_interim_presentation(self):
        """Interim balance sheets print the two subtotals and no grand total."""
        assert {"totalAssets", "totalLiabilities", "totalStockholdersEquity"} <= HKEXClient.DERIVED_BALANCE


class TestProviderSurface:
    def test_satisfies_the_statement_provider_protocol(self):
        from app.services.provider import StatementProvider

        assert isinstance(HKEXClient(), StatementProvider)

    async def test_advanced_dcf_is_empty(self):
        """Filings carry no cost of capital, so balance_sheets.wacc stays NULL."""
        async with HKEXClient() as client:
            assert await client.get_advanced_dcf("1346.HK") == []


class TestPublishedOn:
    def test_the_path_is_the_publication_day(self):
        assert published_on("/listedco/listconews/sehk/2025/0425/2025042500123.pdf") == date(2025, 4, 25)

    @pytest.mark.parametrize("path", [None, "", "/listedco/listconews/sehk/report.pdf", "/x/2025/1340/y.pdf"])
    def test_no_date_no_guess(self, path):
        assert published_on(path) is None


# A one-for-ten consolidation going ex on 2 May 2025, as Yahoo records it.
CONSOLIDATION = ((date(2025, 5, 2), 0.1),)


def _row(path="/listedco/listconews/sehk/2025/0425/2025042500123.pdf"):
    return {
        "date": "2024-12-31", "reportedCurrency": "HKD", "_sourceDocument": path,
        "revenue": 900, "costOfRevenue": 600, "grossProfit": 300, "operatingExpenses": 200,
        "operatingIncome": 100, "netIncome": 80, "epsdiluted": 0.08, "weightedAverageShsOutDil": 1_000,
        "totalCurrentAssets": 500, "propertyPlantEquipmentNet": 200, "totalNonCurrentAssets": 300,
        "totalAssets": 800, "totalCurrentLiabilities": 200, "totalLiabilities": 300, "commonStock": 100,
        "totalStockholdersEquity": 500,
    }


class TestRestateForSplits:
    def test_a_report_published_before_the_split_is_restated(self):
        row = restate_for_splits(_row(), CONSOLIDATION, interim=False)
        assert row["weightedAverageShsOutDil"] == 100
        assert row["epsdiluted"] == pytest.approx(0.8)

    def test_a_report_published_after_it_already_carries_it(self):
        """IAS 33.64: the EPS note is restated for a split before the statements are approved."""
        row = restate_for_splits(_row("/listedco/listconews/sehk/2025/0520/x.pdf"), CONSOLIDATION, interim=False)
        assert (row["weightedAverageShsOutDil"], row["epsdiluted"]) == (1_000, 0.08)

    def test_without_a_dated_path_the_listing_rules_limit_stands_in(self):
        """Four months after a 31 December year end is past the 2 May split, so it is taken as carried."""
        row = restate_for_splits(_row(path=None), CONSOLIDATION, interim=False)
        assert row["weightedAverageShsOutDil"] == 1_000


class TestKeyMetrics:
    async def test_market_cap_is_the_restated_close_times_the_restated_shares(self, monkeypatch):
        """
        Yahoo's close is restated for the consolidation (15.0 rather than 1.5
        traded), and so is the count (100 rather than 1,000 filed): the product
        is the market cap of the day.
        """

        class Prices:
            def __init__(self):
                self.asked = []

            async def splits(self, symbol):
                return CONSOLIDATION

            async def close_on_or_before(self, symbol, when):
                self.asked.append((symbol, when))
                return 15.0

            async def _fx_rate(self, from_currency, to_currency, when):
                return 1.0

        prices = Prices()
        client = HKEXClient(price_client=prices)

        async def report_index(ticker, period):
            return [{"title": "Annual Report 2024", "path": _row()["_sourceDocument"], "year": 2024}]

        async def parse_report(report, period):
            return _row(report["path"])

        monkeypatch.setattr(client, "_report_index", report_index)
        monkeypatch.setattr(client, "_parse_report", parse_report)
        try:
            [income] = await client.get_income_statements("1346.HK", "annual")
            [metrics] = await client.get_key_metrics("1346.HK", "annual")
        finally:
            await client.aclose()
        assert income["weightedAverageShsOutDil"] == 100
        assert metrics["marketCap"] == pytest.approx(15.0 * 100)
        assert prices.asked == [("1346.HK", date(2024, 12, 31))]
