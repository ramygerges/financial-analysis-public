"""
DCF tests, including a differential check against the original (unused but
fully written) `PerpetuityDiscountedCashFlow` class, so surfacing it in the UI
doesn't quietly change any number it would have produced.
"""

import pytest

from app.services.dcf_valuation import (
    PERPETUAL_GROWTH_RATE,
    DCFInputs,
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
        liabilities=inputs.liabilities,
    )


BASE = DCFInputs(
    latest_annual_free_cash_flow=50_000_000,
    growth_rate=8,
    discount_rate=0.10,
    years_projected=10,
    shares_outstanding=10_000_000,
    cash_and_cash_equivalents=25_000_000,
    liabilities=40_000_000,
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
        {"cash_and_cash_equivalents": 0, "liabilities": 0},
        {"liabilities": 500_000_000},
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
    assert result.equity_value_excluding_liabilities == pytest.approx(
        legacy.discounted_cash_flow_less_liabilities_value()
    )
    assert result.value_per_share_excluding_liabilities == pytest.approx(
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


def test_excluding_liabilities_variant_is_higher_by_exactly_the_liabilities():
    result = value(BASE)
    assert result.equity_value_excluding_liabilities - result.equity_value == pytest.approx(BASE.liabilities)


def test_present_values_are_discounted_and_decreasing_when_growth_is_below_discount_rate():
    from dataclasses import replace

    result = value(replace(BASE, growth_rate=2, discount_rate=0.12))
    assert result.present_values == sorted(result.present_values, reverse=True)
    assert all(pv < cf for pv, cf in zip(result.present_values, result.projected_free_cash_flows))
