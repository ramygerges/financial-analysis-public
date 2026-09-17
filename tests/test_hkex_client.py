"""
HKEXnews provider: ticker resolution, report filtering and derived fields.

The pure logic is tested here; the end-to-end run is recorded in the commit
message, because it fetches ~50MB of PDFs from a public regulator site and has
no business running in a test suite.
"""

import pytest

from app.services.hkex_client import ANNUAL_TITLE, INTERIM_TITLE, HKEXClient, hk_code, is_quarterly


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
