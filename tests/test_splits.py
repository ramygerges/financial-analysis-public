"""
Restating a filing's share counts and EPS for later splits (services/splits.py),
with QNAP's 2026 stock dividend as the worked case: two shares per ten, going
ex on 24 August 2026, which Yahoo records as a 1.2:1 split.
"""

from datetime import date

import pytest

from app.services.splits import factor_after, restate_count, restate_per_share

STOCK_DIVIDEND = ((date(2026, 8, 24), 1.2),)


class TestFactorAfter:
    def test_a_figure_from_before_the_split_is_scaled_by_it(self):
        assert factor_after(STOCK_DIVIDEND, date(2025, 12, 31)) == pytest.approx(1.2)

    def test_the_ex_date_already_trades_on_the_new_basis(self):
        assert factor_after(STOCK_DIVIDEND, date(2026, 8, 24)) == 1

    def test_the_day_before_does_not(self):
        assert factor_after(STOCK_DIVIDEND, date(2026, 8, 23)) == pytest.approx(1.2)

    def test_no_splits_is_no_change(self):
        assert factor_after((), date(2020, 1, 1)) == 1

    def test_splits_compound_and_a_consolidation_divides(self):
        """A 2-for-1, then a 1-for-10 consolidation: one old share is a fifth of one today."""
        history = ((date(2021, 3, 1), 2.0), (date(2023, 5, 2), 0.1))
        assert factor_after(history, date(2020, 6, 30)) == pytest.approx(0.2)
        assert factor_after(history, date(2022, 6, 30)) == pytest.approx(0.1)


class TestRestate:
    def test_qnap_fy2025_shares(self):
        """33,125,100 at the end of 2025 are 39,750,120 of today's shares."""
        assert restate_count(33_125_100, STOCK_DIVIDEND, date(2025, 12, 31)) == 39_750_120

    def test_qnap_fy2025_eps(self):
        """44.25 as filed; Yahoo shows 36.87."""
        assert restate_per_share(44.25, STOCK_DIVIDEND, date(2026, 3, 9)) == pytest.approx(36.875)

    def test_counts_are_whole_shares(self):
        assert isinstance(restate_count(7, STOCK_DIVIDEND, date(2025, 1, 1)), int)

    def test_missing_stays_missing(self):
        assert restate_count(None, STOCK_DIVIDEND, date(2025, 1, 1)) is None
        assert restate_per_share(None, STOCK_DIVIDEND, date(2025, 1, 1)) is None
