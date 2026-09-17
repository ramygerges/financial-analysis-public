"""
Perpetuity-growth discounted cash flow valuation.

A port of the repo's `discounted_cash_flow.py` + `perpetuity_discounted_cash_flow.py`,
which were fully written but had no callers anywhere - nothing in the web app or
the CLI scripts ever imported them. Surfacing them as a Valuation tab is the one
genuinely new feature here; the arithmetic is unchanged.

Two quirks carried over deliberately, with clearer names:
- `growth_rate` is in PERCENTAGE POINTS (5 means 5%) while `discount_rate` is a
  DECIMAL FRACTION (0.10 means 10%). The original used exactly this mismatched
  pair, so the numbers stay identical; the UI labels each accordingly.
- The original's `discounted_cash_flow_less_liabilities_value` did NOT subtract
  anything, despite the name (compare `discounted_cash_flow_value`, which does).
  Renamed here to `..._excluding_debt` so it reads the way it behaves.

One deliberate departure from the original: the enterprise-to-equity bridge now
subtracts TOTAL DEBT, not total liabilities. The original subtracted every
liability on the balance sheet, which double-counts operating liabilities -
payables, accruals and deferred revenue are already reflected in the free cash
flow being projected, so charging for them again at the bridge understates
equity value. It hits working-capital-heavy businesses hardest. The arithmetic
here is unchanged; what the caller feeds in is what changed.
"""

from dataclasses import dataclass

PERPETUAL_GROWTH_RATE = 0.025


@dataclass(frozen=True)
class DCFInputs:
    latest_annual_free_cash_flow: float
    growth_rate: float  # percentage points, e.g. 8 for 8%
    discount_rate: float  # decimal fraction, e.g. 0.1 for 10%
    years_projected: int
    shares_outstanding: int
    cash_and_cash_equivalents: float
    total_debt: float


@dataclass(frozen=True)
class DCFResult:
    projected_free_cash_flows: list[float]
    present_values: list[float]
    terminal_value: float
    present_value_of_terminal_value: float
    enterprise_value: float
    equity_value: float
    equity_value_excluding_debt: float
    value_per_share: float
    value_per_share_excluding_debt: float


def project_free_cash_flows(latest: float, growth_rate: float, years: int) -> list[float]:
    """Compound the latest FCF forward. `growth_rate` is percentage points."""
    projected, previous = [], latest
    for _ in range(years):
        previous = previous * (1 + (growth_rate / 100))
        projected.append(previous)
    return projected


def present_value(future_value: float, year: int, discount_rate: float) -> float:
    return future_value / ((1 + discount_rate) ** year)


def terminal_value(final_cash_flow: float, discount_rate: float) -> float:
    """Gordon growth. Undefined when the discount rate doesn't exceed perpetual growth."""
    if discount_rate <= PERPETUAL_GROWTH_RATE:
        raise ValueError(
            f"Discount rate must exceed the {PERPETUAL_GROWTH_RATE:.1%} perpetual growth rate "
            "for a terminal value to be meaningful."
        )
    return (final_cash_flow * (1 + PERPETUAL_GROWTH_RATE)) / (discount_rate - PERPETUAL_GROWTH_RATE)


def value(inputs: DCFInputs) -> DCFResult:
    if inputs.shares_outstanding <= 0:
        raise ValueError("Shares outstanding must be greater than zero.")
    if inputs.years_projected <= 0:
        raise ValueError("Projection horizon must be at least one year.")

    projected = project_free_cash_flows(
        inputs.latest_annual_free_cash_flow, inputs.growth_rate, inputs.years_projected
    )
    present_values = [present_value(cf, year, inputs.discount_rate) for year, cf in enumerate(projected, start=1)]

    tv = terminal_value(projected[-1], inputs.discount_rate)
    pv_tv = present_value(tv, inputs.years_projected + 1, inputs.discount_rate)

    enterprise = sum(present_values) + pv_tv
    equity = enterprise + inputs.cash_and_cash_equivalents - inputs.total_debt
    equity_excluding_debt = enterprise + inputs.cash_and_cash_equivalents

    return DCFResult(
        projected_free_cash_flows=projected,
        present_values=present_values,
        terminal_value=tv,
        present_value_of_terminal_value=pv_tv,
        enterprise_value=enterprise,
        equity_value=equity,
        equity_value_excluding_debt=equity_excluding_debt,
        value_per_share=equity / inputs.shares_outstanding,
        value_per_share_excluding_debt=equity_excluding_debt / inputs.shares_outstanding,
    )
