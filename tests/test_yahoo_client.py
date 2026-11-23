"""
Yahoo fallback, checked against FMP's published figures for the same company.

Why this provider exists at all: FMP covers Hong Kong thoroughly - 3,019
stock-type HKSE symbols against roughly 2,600 listed companies, and 1346.HK has
ten years of everything. This is not a coverage gap like KOSDAQ. It is provider
risk: FMP's v3 endpoints are legacy, and if they are retired every market in the
database goes dark at once.

Which makes 1346.HK the ideal subject - a ticker FMP covers completely, so its
published numbers are an oracle for whether the fallback agrees.

The fixture is real output from both, committed so these run without network.
"""

import json
from datetime import date
from pathlib import Path

import pytest

from app.services.fmp_parsing import parse_balance_sheet, parse_cash_flow_statement, parse_income_statement
from app.services.yahoo_client import (
    _OTHER_CURRENT_PREFIX,
    BALANCE_FIELDS,
    CASH_FLOW_FIELDS,
    CASH_FLOW_SHARED_KEYS,
    INCOME_FIELDS,
    YahooClient,
    _derive_missing,
    _prefix,
)

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "yahoo_lever_style_1346hk.json").read_text())
FMP_INCOME = {row["date"]: row for row in FIXTURE["fmp_income"]}
FMP_METRICS = {row["date"]: row for row in FIXTURE["fmp_key_metrics"]}


def rows(kind):
    return FIXTURE[kind]


class TestPeriodPrefix:
    @pytest.mark.parametrize("period,expected", [("annual", "annual"), ("quarter", "quarterly"), ("q", "quarterly")])
    def test_maps_period_to_yahoos_field_prefix(self, period, expected):
        assert _prefix(period) == expected


class TestAgreementWithFMP:
    """
    The headline check: for a company both cover, the fallback must produce the
    same numbers. A fallback that silently disagrees is worse than none.
    """

    @pytest.mark.parametrize("field", ["revenue", "netIncome", "grossProfit", "costOfRevenue"])
    def test_income_figures_match_fmp_exactly(self, field):
        checked = 0
        for row in rows("income"):
            expected = FMP_INCOME.get(row["date"], {}).get(field)
            if expected is None or row.get(field) is None:
                continue
            assert row[field] == pytest.approx(expected, rel=0.001), f"{field} differs for {row['date']}"
            checked += 1
        assert checked >= 3, "fixture should overlap FMP on several years"

    def test_the_reporting_currency_matches_fmp(self):
        """
        1346.HK trades in HKD and reports in USD. Reading the trading currency as
        the reporting one would misprice every figure by roughly eight.
        """
        for row in rows("income"):
            expected = FMP_INCOME.get(row["date"], {}).get("reportedCurrency")
            if expected:
                assert row["reportedCurrency"] == expected

    def test_the_profile_reports_the_statement_currency_not_the_trading_one(self):
        assert FIXTURE["profile"]["currency"] == "USD"
        assert FIXTURE["profile"]["companyName"] == "Lever Style Corporation"


class TestStatementsSurviveTheParser:
    """A dict failing the required-field gate is dropped silently by ingestion."""

    @pytest.mark.parametrize("index", range(4))
    def test_income_statements_parse(self, index):
        assert parse_income_statement(rows("income")[index], 1, "annual") is not None

    @pytest.mark.parametrize("index", range(4))
    def test_balance_sheets_parse(self, index):
        assert parse_balance_sheet(rows("balance")[index], 1, "annual", None) is not None

    @pytest.mark.parametrize("index", range(4))
    def test_cash_flow_statements_parse(self, index):
        assert parse_cash_flow_statement(rows("cash_flow")[index], 1, "annual") is not None

    def test_the_fields_dart_could_not_supply_are_present(self):
        """
        Diluted share count and depreciation both cost real work on the DART
        side - one needed a separate endpoint, the other was unavailable at all.
        Yahoo serves both as ordinary fields.
        """
        income, cash_flow = rows("income")[0], rows("cash_flow")[0]
        assert income.get("weightedAverageShsOutDil")
        assert cash_flow.get("depreciationAndAmortization") is not None


class TestBalanceSheetIntegrity:
    def test_current_and_non_current_assets_sum_to_total(self):
        for row in rows("balance"):
            if row.get("totalCurrentAssets") and row.get("totalNonCurrentAssets"):
                assert row["totalCurrentAssets"] + row["totalNonCurrentAssets"] == pytest.approx(
                    row["totalAssets"], rel=0.001
                )

    def test_assets_equal_liabilities_plus_equity(self):
        for row in rows("balance"):
            if row.get("totalLiabilities") and row.get("totalEquity"):
                assert row["totalAssets"] == pytest.approx(row["totalLiabilities"] + row["totalEquity"], rel=0.001)


class TestDerivedFields:
    def test_ratios_are_computed_from_revenue(self):
        row = {"revenue": 200.0, "grossProfit": 50.0, "operatingIncome": 20.0, "netIncome": 10.0}
        _derive_missing(row)
        assert row["grossProfitRatio"] == pytest.approx(0.25)
        assert row["netIncomeRatio"] == pytest.approx(0.05)

    def test_zero_revenue_does_not_divide(self):
        row = {"revenue": 0, "grossProfit": 50.0}
        _derive_missing(row)
        assert "grossProfitRatio" not in row

    def test_cash_and_short_term_investments_sums_both(self):
        row = {"cashAndCashEquivalents": 100.0, "shortTermInvestments": 40.0}
        _derive_missing(row)
        assert row["cashAndShortTermInvestments"] == 140.0

    def test_cash_alone_is_enough(self):
        row = {"cashAndCashEquivalents": 100.0}
        _derive_missing(row)
        assert row["cashAndShortTermInvestments"] == 100.0

    def test_itemised_other_current_assets_are_summed(self):
        """GM.MI FY2025: tax and other receivables, the 2,443,893 that left current assets short."""
        row = {
            f"{_OTHER_CURRENT_PREFIX}TaxesReceivable": 1_669_003.0,
            f"{_OTHER_CURRENT_PREFIX}OtherReceivables": 774_890.0,
        }
        _derive_missing(row)
        assert row == {"otherCurrentAssets": 2_443_893.0}

    def test_no_itemised_other_current_assets_leaves_the_field_unset(self):
        row = {"cashAndCashEquivalents": 100.0}
        _derive_missing(row)
        assert "otherCurrentAssets" not in row

    def test_free_cash_flow_falls_back_to_ocf_less_capex(self):
        row = {"operatingCashFlow": 100.0, "capitalExpenditure": -30.0}
        _derive_missing(row)
        assert row["freeCashFlow"] == 70.0

    def test_a_reported_free_cash_flow_is_left_alone(self):
        row = {"operatingCashFlow": 100.0, "capitalExpenditure": -30.0, "freeCashFlow": 68.0}
        _derive_missing(row)
        assert row["freeCashFlow"] == 68.0


class TestFieldMaps:
    def test_every_required_income_field_is_mapped(self):
        from app.services.fmp_parsing import INCOME_STATEMENT_REQUIRED_FIELDS

        mapped = set(INCOME_FIELDS.values()) | {"date"}
        assert set(INCOME_STATEMENT_REQUIRED_FIELDS) <= mapped

    def test_every_required_balance_field_is_mapped(self):
        from app.services.fmp_parsing import BALANCE_SHEET_REQUIRED_FIELDS

        mapped = set(BALANCE_FIELDS.values()) | {"date"}
        assert set(BALANCE_SHEET_REQUIRED_FIELDS) <= mapped

    def test_every_required_cash_flow_field_is_mapped(self):
        from app.services.fmp_parsing import CASH_FLOW_REQUIRED_FIELDS

        mapped = set(CASH_FLOW_FIELDS.values()) | CASH_FLOW_SHARED_KEYS | {"date"}
        assert set(CASH_FLOW_REQUIRED_FIELDS) <= mapped

    def test_the_three_maps_do_not_fight_over_a_field(self):
        """
        They are merged into one request, so two Yahoo fields mapping to the same
        FMP key would have one silently overwrite the other. Depreciation is the
        one deliberate overlap: Yahoo's two D&A fields agree for every ticker
        checked (7805.TWO, 1346.HK, GM.MI, AAPL). Net income is NOT mapped twice -
        the cash flow's own figure is pre-tax profit for IFRS filers in Asia - so
        the cash flow shares the income statement's instead.
        """
        income, cash = set(INCOME_FIELDS.values()), set(CASH_FLOW_FIELDS.values())
        assert income & cash == {"depreciationAndAmortization"}
        assert not set(BALANCE_FIELDS.values()) & (income | cash)


def _series(prefix, field, values):
    return {
        "meta": {"type": [f"{prefix}{field}"]},
        f"{prefix}{field}": [
            {"asOfDate": when, "currencyCode": "TWD", "reportedValue": {"raw": value}} for when, value in values
        ],
    }


class TestNetIncomeIsNeverPreTax:
    """
    7805.TWO through this client stored FY2025 net income as 1,581,293,000 - its
    profit BEFORE tax - when it is 1,352,380,000. Yahoo's cash flow series
    `NetIncomeFromContinuingOperations` carries the pre-tax figure an IFRS cash
    flow starts from, and when Yahoo listed it after `NetIncome` it won the
    shared row. 1346.HK was affected the same way.
    """

    async def test_cash_flow_series_listed_last_cannot_overwrite_net_income(self, monkeypatch):
        payload = {
            "timeseries": {
                "result": [
                    _series("annual", "TotalRevenue", [("2025-12-31", 6_248_964_000)]),
                    _series("annual", "NetIncome", [("2025-12-31", 1_352_380_000)]),
                    _series("annual", "PretaxIncome", [("2025-12-31", 1_581_293_000)]),
                    _series("annual", "OperatingCashFlow", [("2025-12-31", 1_001_841_000)]),
                    _series("annual", "NetIncomeFromContinuingOperations", [("2025-12-31", 1_581_293_000)]),
                ]
            }
        }

        async with YahooClient() as client:
            async def fake_get(url, params):
                return payload

            monkeypatch.setattr(client, "_get", fake_get)
            income = await client.get_income_statements("7805.TWO", "annual")
            cash_flow = await client.get_cash_flow_statements("7805.TWO", "annual")

        assert income[0]["netIncome"] == 1_352_380_000
        assert income[0]["incomeBeforeTax"] == 1_581_293_000
        # The cash flow carries the same after-tax figure, as FMP's does.
        assert cash_flow[0]["netIncome"] == 1_352_380_000
        assert cash_flow[0]["operatingCashFlow"] == 1_001_841_000
