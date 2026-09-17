"""
Ingest diagnostics: explaining drops and shortfalls.

These exist because of two bugs that were expensive precisely because nothing
announced them:

- 120240.KQ ingested as "11 cash flow statements" and nothing else. The income
  statements and balance sheets were being dropped on required fields nobody
  named, and CASH_FLOW_REQUIRED_FIELDS is loose enough that cash flows passed.
  The shape of that result WAS the diagnosis, and reading it meant fetching the
  raw filing by hand.
- JVM's current assets stored correctly at 226,067,032,346 while 136bn of term
  deposits went unmapped. The subtotal was right; only adding up the components
  showed the gap. It survived four commits.
"""

from datetime import date

import pytest

from app.services.ingest_diagnostics import (
    RESIDUAL_THRESHOLD,
    Diagnostics,
    Shortfall,
    SkippedStatement,
    explain_skips,
    find_shortfalls,
    missing_required,
    summarise,
)
from tests.fixtures.sample_data import make_balance_sheet

FISCAL = date(2024, 12, 31)


class TestMissingRequired:
    def test_names_the_field_that_will_cause_the_drop(self):
        raw = {"date": "2024-12-31", "revenue": 100}
        missing = missing_required(raw, "income statement")
        assert "weightedAverageShsOutDil" in missing
        assert "revenue" not in missing

    def test_a_complete_payload_reports_nothing(self):
        raw = {
            "date": "2024-12-31", "revenue": 1, "costOfRevenue": 1, "grossProfit": 1, "operatingExpenses": 1,
            "operatingIncome": 1, "netIncome": 1, "epsdiluted": 1, "weightedAverageShsOutDil": 1,
        }
        assert missing_required(raw, "income statement") == []

    def test_cash_flow_is_the_loosest_gate(self):
        """
        Which is why 120240 stored cash flows and nothing else - the same payload
        quality passes here and fails on the income statement.
        """
        raw = {"date": "2024-12-31", "netIncome": 1}
        assert missing_required(raw, "cash flow statement") == []
        assert missing_required(raw, "income statement") != []


class TestExplainSkips:
    def test_reports_the_dropped_date_and_reason(self):
        raw_rows = [{"date": "2024-12-31", "revenue": 100}]
        skips = explain_skips(raw_rows, [], "income statement")
        assert len(skips) == 1
        assert skips[0].fiscal_date == "2024-12-31"
        assert "weightedAverageShsOutDil" in skips[0].missing

    def test_says_nothing_about_statements_that_survived(self):
        raw_rows = [{"date": "2024-12-31"}]
        parsed = [make_balance_sheet(1, FISCAL)]
        assert explain_skips(raw_rows, parsed, "balance sheet") == []

    def test_matches_on_date_not_position(self):
        """The parser preserves neither ordering nor length."""
        raw_rows = [{"date": "2023-12-31"}, {"date": "2024-12-31", "revenue": 1}]
        parsed = [make_balance_sheet(1, FISCAL)]
        skips = explain_skips(raw_rows, parsed, "balance sheet")
        assert [s.fiscal_date for s in skips] == ["2023-12-31"]


class TestFindShortfalls:
    def sheet(self, **overrides):
        base = dict(
            total_current_assets=100_000, cash_and_short_term_investments=40_000,
            net_receivables=30_000, inventory=20_000, other_current_assets=10_000,
        )
        base.update(overrides)
        return make_balance_sheet(1, FISCAL, **base)

    def test_a_sheet_that_adds_up_reports_nothing(self):
        assert [s for s in find_shortfalls([self.sheet()]) if s.subtotal_name == "current assets"] == []

    def test_an_unmapped_account_shows_as_a_residual(self):
        """JVM's case: subtotal correct, components short by the term deposits."""
        sheet = self.sheet(cash_and_short_term_investments=4_000)
        found = [s for s in find_shortfalls([sheet]) if s.subtotal_name == "current assets"]
        assert len(found) == 1
        assert found[0].residual == 36_000
        assert found[0].share == pytest.approx(0.36)

    def test_small_residuals_are_below_the_threshold(self):
        """Rounding and the handful of deliberately unmapped small accounts."""
        sheet = self.sheet(other_current_assets=10_000 - int(100_000 * RESIDUAL_THRESHOLD / 2))
        assert [s for s in find_shortfalls([sheet]) if s.subtotal_name == "current assets"] == []

    def test_a_subtotal_with_no_mapped_components_is_not_reported(self):
        """Absent components are a different problem, and would be all-noise here."""
        sheet = make_balance_sheet(
            1, FISCAL, total_current_assets=100_000, cash_and_short_term_investments=None,
            net_receivables=None, inventory=None, other_current_assets=None,
        )
        assert [s for s in find_shortfalls([sheet]) if s.subtotal_name == "current assets"] == []


class TestSummarise:
    def test_a_clean_ingest_produces_no_output(self):
        assert summarise(Diagnostics()) == []

    def test_drops_are_reported_as_warnings_with_the_worst_field_first(self):
        diagnostics = Diagnostics(skipped=[
            SkippedStatement("income statement", "2024-12-31", ["weightedAverageShsOutDil"]),
            SkippedStatement("income statement", "2023-12-31", ["weightedAverageShsOutDil"]),
            SkippedStatement("income statement", "2022-12-31", ["revenue"]),
        ])
        lines = summarise(diagnostics)
        assert lines[0][0] == "warning"
        assert "weightedAverageShsOutDil (2)" in lines[0][1]

    def test_long_lists_are_capped_with_a_tally(self):
        diagnostics = Diagnostics(skipped=[
            SkippedStatement("income statement", f"20{y:02d}-12-31", ["revenue"]) for y in range(10, 22)
        ])
        lines = summarise(diagnostics, limit=3)
        assert any("and 9 more" in message for _, message in lines)

    def test_shortfalls_explain_that_the_statement_stored_incomplete(self):
        diagnostics = Diagnostics(shortfalls=[Shortfall("2024-12-31", "current assets", 100_000, 64_000)])
        text = " ".join(message for _, message in summarise(diagnostics))
        assert "36,000 unaccounted" in text
        assert "incomplete" in text

    def test_unmapped_accounts_are_listed_when_supplied(self):
        diagnostics = Diagnostics(
            shortfalls=[Shortfall("2016-12-31", "current assets", 100_000, 50_000)],
            unmapped={"2016-12-31": ["-표준계정코드 미사용- / 유동성금융상품 = 21,037,896,016"]},
        )
        text = " ".join(message for _, message in summarise(diagnostics))
        assert "유동성금융상품" in text


def test_diagnostics_reports_whether_it_found_anything():
    assert not Diagnostics().any
    assert Diagnostics(skipped=[SkippedStatement("x", "2024-12-31", ["y"])]).any
    assert Diagnostics(shortfalls=[Shortfall("2024-12-31", "current assets", 10, 5)]).any
