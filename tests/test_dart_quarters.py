"""
Quarterly assembly for DART filings.

Korean interim reports do not behave uniformly, and the obvious reading of them
is wrong in a way that produces plausible-looking output. Established by reading
JVM's Q3 2024 filing rather than assumed:

- INCOME STATEMENT: `thstrm_amount` is 37,370,710,773 while `thstrm_add_amount`
  is 115,276,590,071. The plain field is already the discrete three months; the
  cumulative figure sits in the second field, which the mapping ignores.
- CASH FLOW: 26,181,859,545 with no cumulative field at all - and larger than
  the whole of FY2024, so it can only be year-to-date.
- BALANCE SHEET: a snapshot, meaningful as-is.

An earlier draft treated all three as cumulative and differenced them. Revenue
summed to the annual total, so the aggregate looked right, but Q3 2025 came out
NEGATIVE. These tests exist so that can't come back quietly.
"""

import pytest

from app.services.dart_client import (
    CUMULATIVE,
    DISCRETE,
    POINT_IN_TIME,
    _assemble_quarters,
    _quarter_end,
)


def payload(quarter: int, revenue: int) -> dict:
    return {"date": f"2024-{quarter * 3:02d}-30", "reportedCurrency": "KRW", "revenue": revenue}


class TestQuarterEnd:
    @pytest.mark.parametrize(
        "months,expected", [(3, "2024-03-31"), (6, "2024-06-30"), (9, "2024-09-30"), (12, "2024-12-31")]
    )
    def test_lands_on_the_last_day_of_the_period(self, months, expected):
        assert _quarter_end(2024, months).isoformat() == expected

    def test_handles_a_leap_year(self):
        assert _quarter_end(2024, 2).isoformat() == "2024-02-29"


class TestPointInTime:
    def test_balance_sheets_are_never_differenced(self):
        """A balance sheet is a snapshot; differencing one would be meaningless."""
        quarters = {1: payload(1, 100), 2: payload(2, 120), 3: payload(3, 140)}
        assert [row["revenue"] for row in _assemble_quarters(quarters, POINT_IN_TIME)] == [100, 120, 140]


class TestCumulative:
    def test_each_quarter_is_the_step_up_from_the_previous(self):
        """Cash flow filings are year-to-date, so Q3 = 9-month less 6-month."""
        quarters = {1: payload(1, 100), 2: payload(2, 250), 3: payload(3, 400), 4: payload(4, 500)}
        assert [row["revenue"] for row in _assemble_quarters(quarters, CUMULATIVE)] == [100, 150, 150, 100]

    def test_the_first_quarter_needs_no_adjustment(self):
        assert _assemble_quarters({1: payload(1, 100)}, CUMULATIVE)[0]["revenue"] == 100

    def test_a_negative_quarter_is_preserved(self):
        """
        JVM's Q4 2024 operating cash flow really is negative, which is why its
        nine-month cumulative exceeded the full year. Clamping would hide it.
        """
        quarters = {3: payload(3, 400), 4: payload(4, 380)}
        assert _assemble_quarters(quarters, CUMULATIVE)[-1]["revenue"] == -20


class TestDiscrete:
    def test_first_three_quarters_pass_through_untouched(self):
        """The bug this guards: differencing already-discrete figures."""
        quarters = {1: payload(1, 40), 2: payload(2, 38), 3: payload(3, 37)}
        assert [row["revenue"] for row in _assemble_quarters(quarters, DISCRETE)] == [40, 38, 37]

    def test_fourth_quarter_is_backed_out_of_the_annual_filing(self):
        """The annual report is twelve months even though Q1-Q3 are three each."""
        quarters = {1: payload(1, 40), 2: payload(2, 38), 3: payload(3, 37), 4: payload(4, 160)}
        assert [row["revenue"] for row in _assemble_quarters(quarters, DISCRETE)] == [40, 38, 37, 45]

    def test_quarters_sum_back_to_the_reported_year(self):
        """The property that caught the original bug, on JVM's real FY2024 figures."""
        actual = [40_159_787_916, 37_746_091_382, 37_370_710_773]
        annual = 159_434_150_636
        quarters = {i + 1: payload(i + 1, value) for i, value in enumerate(actual)}
        quarters[4] = payload(4, annual)
        assert sum(row["revenue"] for row in _assemble_quarters(quarters, DISCRETE)) == annual

    def test_incomplete_years_drop_the_annual_rather_than_mislabel_it(self):
        """
        Without all of Q1-Q3 the annual figure can't be reduced to Q4, and
        emitting it anyway would store twelve months as a single quarter -
        roughly a 4x overstatement wearing a quarterly date.
        """
        quarters = {1: payload(1, 40), 4: payload(4, 160)}
        assembled = _assemble_quarters(quarters, DISCRETE)
        assert [row["revenue"] for row in assembled] == [40]

    def test_no_filings_yields_nothing(self):
        assert _assemble_quarters({}, DISCRETE) == []


class TestDifferencingRules:
    def test_share_counts_and_per_share_figures_are_not_differenced(self):
        """
        Subtracting one quarter's share count from another's is nonsense, and a
        zero there would fail the required-field gate on the income statement.
        """
        current = {"date": "2024-06-30", "revenue": 250, "weightedAverageShsOutDil": 11_517_968, "epsdiluted": 600}
        previous = {"date": "2024-03-31", "revenue": 100, "weightedAverageShsOutDil": 11_517_968, "epsdiluted": 500}
        result = _assemble_quarters({1: previous, 2: current}, CUMULATIVE)[-1]

        assert result["weightedAverageShsOutDil"] == 11_517_968
        assert result["epsdiluted"] == 600
        assert result["revenue"] == 150

    def test_ratios_are_not_differenced(self):
        current = {"date": "2024-06-30", "revenue": 250, "grossProfitRatio": 0.40}
        previous = {"date": "2024-03-31", "revenue": 100, "grossProfitRatio": 0.38}
        assert _assemble_quarters({1: previous, 2: current}, CUMULATIVE)[-1]["grossProfitRatio"] == 0.40

    def test_the_period_end_date_is_the_current_quarter(self):
        current, previous = payload(2, 250), payload(1, 100)
        assert _assemble_quarters({1: previous, 2: current}, CUMULATIVE)[-1]["date"] == current["date"]


class TestKeyMetricsRespectThePeriod:
    """
    Regression: `get_key_metrics` ignored `period` and always built from the
    annual filings. A quarterly ingest therefore stored eleven ANNUAL metric rows
    stamped with Q4 dates - identical PE values to the annual table - and left
    Q1-Q3 with no metrics at all. Because `screener.py` INNER JOINs
    financial_metrics, that is the kind of gap that hides a company rather than
    erroring.
    """

    async def test_metrics_are_built_from_the_requested_period(self, monkeypatch):
        from app.services.dart_client import DARTClient

        client = DARTClient("test-key")
        asked = {}

        async def fake_income(ticker, period):
            asked["income"] = period
            return [{"date": "2024-03-31", "revenue": 100, "weightedAverageShsOutDil": 10}]

        async def fake_balance(ticker, period):
            asked["balance"] = period
            return []

        async def fake_cash_flow(ticker, period):
            asked["cash_flow"] = period
            return []

        async def fake_close(ticker, when):
            return 1_000

        monkeypatch.setattr(client, "get_income_statements", fake_income)
        monkeypatch.setattr(client, "get_balance_sheets", fake_balance)
        monkeypatch.setattr(client, "get_cash_flow_statements", fake_cash_flow)
        monkeypatch.setattr(client._prices, "close_on_or_before", fake_close)

        metrics = await client.get_key_metrics("054950.KQ", "quarter")

        assert asked == {"income": "quarter", "balance": "quarter", "cash_flow": "quarter"}
        assert [row["date"] for row in metrics] == ["2024-03-31"]
        assert metrics[0]["marketCap"] == 10_000
