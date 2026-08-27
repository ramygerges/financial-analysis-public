"""
DCF tests, including a differential check against the original (unused but
fully written) `PerpetuityDiscountedCashFlow` class, so surfacing it in the UI
doesn't quietly change any number it would have produced.

The parity check still holds after the total-liabilities -> total-debt fix: the
bridge arithmetic is identical, so feeding the legacy class the same figure in
its `liabilities` slot must still agree. What changed is which balance sheet
line the router passes in - see the `_total_debt` tests below.
"""

import pytest

from app.routers.metrics import _total_debt
from app.services.dcf_valuation import (
    PERPETUAL_GROWTH_RATE,
    DCFInputs,
    DCFResult,
    project_free_cash_flows,
    terminal_value,
    value,
)
from tests.reference.legacy_perpetuity_dcf import PerpetuityDiscountedCashFlow


def legacy_result(inputs: DCFInputs):
    return PerpetuityDiscountedCashFlow(
        ticker="TEST",
        growth_rate=inputs.growth_rate,
        latest_annual_free_cash_flow=inputs.latest_annual_free_cash_flow,
        years_projected=inputs.years_projected,
        shares_outstanding=inputs.shares_outstanding,
        discount_rate=inputs.discount_rate,
        cash_and_cash_equivalents=inputs.cash_and_cash_equivalents,
        liabilities=inputs.total_debt,
    )


BASE = DCFInputs(
    latest_annual_free_cash_flow=50_000_000,
    growth_rate=8,
    discount_rate=0.10,
    years_projected=10,
    shares_outstanding=10_000_000,
    cash_and_cash_equivalents=25_000_000,
    total_debt=40_000_000,
)


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"growth_rate": 0},
        {"growth_rate": 25},
        {"growth_rate": -5},
        {"discount_rate": 0.05},
        {"discount_rate": 0.30},
        {"years_projected": 1},
        {"years_projected": 20},
        {"cash_and_cash_equivalents": 0, "total_debt": 0},
        {"total_debt": 500_000_000},
        {"latest_annual_free_cash_flow": 1},
        {"shares_outstanding": 1},
    ],
)
def test_matches_the_original_implementation(overrides):
    from dataclasses import replace

    inputs = replace(BASE, **overrides)
    legacy = legacy_result(inputs)
    result = value(inputs)

    assert result.equity_value == pytest.approx(legacy.discounted_cash_flow_value())
    assert result.value_per_share == pytest.approx(legacy.discounted_cash_flow_value_per_share())
    assert result.equity_value_excluding_debt == pytest.approx(legacy.discounted_cash_flow_less_liabilities_value())
    assert result.value_per_share_excluding_debt == pytest.approx(
        legacy.discounted_cash_flow_less_liabilities_value_per_share()
    )


def test_projection_compounds_growth_in_percentage_points():
    assert project_free_cash_flows(100, 10, 3) == pytest.approx([110, 121, 133.1])


def test_zero_growth_keeps_cash_flows_flat():
    assert project_free_cash_flows(100, 0, 3) == [100, 100, 100]


def test_terminal_value_uses_gordon_growth():
    expected = (100 * (1 + PERPETUAL_GROWTH_RATE)) / (0.10 - PERPETUAL_GROWTH_RATE)
    assert terminal_value(100, 0.10) == pytest.approx(expected)


@pytest.mark.parametrize("discount_rate", [PERPETUAL_GROWTH_RATE, 0.01, 0.0])
def test_discount_rate_at_or_below_perpetual_growth_is_rejected(discount_rate):
    """The original divided by (discount_rate - 0.025), silently producing a
    negative or infinite valuation. Now it's an explicit error."""
    from dataclasses import replace

    with pytest.raises(ValueError, match="perpetual growth"):
        value(replace(BASE, discount_rate=discount_rate))


def test_zero_shares_outstanding_is_rejected():
    from dataclasses import replace

    with pytest.raises(ValueError, match="Shares outstanding"):
        value(replace(BASE, shares_outstanding=0))


def test_excluding_debt_variant_is_higher_by_exactly_the_debt():
    result = value(BASE)
    assert result.equity_value_excluding_debt - result.equity_value == pytest.approx(BASE.total_debt)


def make_sheet(**overrides):
    from datetime import date

    from tests.fixtures.sample_data import make_balance_sheet

    return make_balance_sheet(company_id=1, fiscal_date=date(2024, 12, 31), **overrides)


def test_total_debt_prefers_the_providers_own_figure():
    """`totalDebt` already folds in capital leases where they're reported
    separately, so summing the components would double-count them."""
    sheet = make_sheet(total_debt=30, short_term_debt=10, long_term_debt=15, capital_lease_obligations=5)
    assert _total_debt(sheet) == 30


def test_total_debt_falls_back_to_components_when_the_provider_omits_it():
    sheet = make_sheet(total_debt=None, short_term_debt=10, long_term_debt=15)
    assert _total_debt(sheet) == 25


def test_total_debt_treats_missing_components_as_zero():
    assert _total_debt(make_sheet(total_debt=None, short_term_debt=None, long_term_debt=None)) == 0


def test_total_debt_is_zero_without_a_balance_sheet():
    assert _total_debt(None) == 0


def test_total_debt_ignores_operating_liabilities():
    """The whole point of the fix: payables and deferred revenue are already in
    the projected free cash flow, so they must not hit the equity bridge."""
    sheet = make_sheet(total_debt=30, total_liabilities=500, account_payables=400, deferred_revenue=70)
    assert _total_debt(sheet) == 30


def test_valuation_template_only_reads_fields_that_exist():
    """Jinja renders an unknown attribute as an empty string rather than
    raising, so renaming a dataclass field silently blanks a tile. This pins the
    template's reads to the dataclasses instead of waiting for someone to notice.
    """
    import re
    from pathlib import Path

    source = Path("templates/partials/valuation.html").read_text()
    unknown = {
        f"result.{name}" for name in re.findall(r"result\.(\w+)", source) if name not in DCFResult.__dataclass_fields__
    } | {
        f"inputs.{name}" for name in re.findall(r"inputs\.(\w+)", source) if name not in DCFInputs.__dataclass_fields__
    }
    assert not unknown


def test_present_values_are_discounted_and_decreasing_when_growth_is_below_discount_rate():
    from dataclasses import replace

    result = value(replace(BASE, growth_rate=2, discount_rate=0.12))
    assert result.present_values == sorted(result.present_values, reverse=True)
    assert all(pv < cf for pv, cf in zip(result.present_values, result.projected_free_cash_flows))
