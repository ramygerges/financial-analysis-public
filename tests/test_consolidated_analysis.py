"""
Tests for the consolidated-analysis calculation engine.

Two layers:
1. Differential tests proving the rewritten engine produces byte-identical
   output to the original implementation (tests/reference/legacy_consolidated.py)
   across a wide matrix of inputs, including randomized ones. This is what
   makes "ported verbatim" a verified claim rather than an assertion.
2. Behavioural tests pinning down the edge cases that are easy to regress:
   missing statement types, first-row growth rates, zero/negative denominators,
   and the currency-multiplier exemption set.
"""

import random
from datetime import date

import pytest

from app.services.consolidated_analysis import (
    COLUMN_ORDER,
    LIMIT_PRICE_COLUMNS,
    NON_MONETARY_COLUMNS,
    ROW_METRICS,
    LimitPrice,
    StatementBundle,
    build_consolidated_rows,
    arrange_rows,
    build_limit_prices,
    calculate_row,
    limit_prices,
)
from tests.fixtures.sample_data import (
    make_balance_sheet,
    make_cash_flow_statement,
    make_financial_metrics,
    make_income_statement,
)
from tests.reference.legacy_consolidated import calculate_financial_metrics as legacy_calculate

COMPANY_ID = 1
FISCAL_DATE = date(2023, 12, 31)


def bundle_to_legacy_dict(bundle: StatementBundle) -> dict:
    """The legacy function took this exact dict shape."""
    return {
        "income_statement": bundle.income_statement,
        "balance_sheet": bundle.balance_sheet,
        "cash_flow": bundle.cash_flow,
        "financial_metrics": bundle.financial_metrics,
    }


# The only columns where we deliberately diverge from the legacy implementation,
# and only when depreciation & amortisation is unavailable. The legacy code read a
# missing D&A as zero, which silently halves the (D&A + capex) / 2 deduction and
# inflates everything downstream of it. D&A became nullable when DART ingestion
# landed - Korean filers report a single "adjustments" line rather than itemising
# depreciation - so a missing value is now genuinely unknown, and these report
# "N/A" rather than a plausible wrong number. Every FMP payload carries D&A, so
# for FMP-sourced rows this divergence never triggers.
DEPRECIATION_DEPENDENT_COLUMNS = {
    "D&A",
    "Ramy FCF D&A",
    "FCFROCE D&A & capex",
    "FCFROCE D&A & capex (ex cash)",
    "Limit Price FCF DAxCapex",
    "Limit Market Cap MC/FCF",
    "MCAP/FCF <= 8",
}


def assert_matches_legacy(bundle: StatementBundle, previous=None, multiplier=None):
    previous = previous or []
    new_result = calculate_row(bundle, previous, multiplier)
    legacy_result = legacy_calculate(bundle_to_legacy_dict(bundle), previous, multiplier)

    depreciation = getattr(bundle.cash_flow, "depreciation_and_amortization", None)
    if depreciation is not None:
        assert new_result == legacy_result
        return new_result

    # Parity still has to hold everywhere else - the point of this suite is that
    # nothing ELSE moved, so narrow the exemption to exactly those columns.
    assert {k: v for k, v in new_result.items() if k not in DEPRECIATION_DEPENDENT_COLUMNS} == {
        k: v for k, v in legacy_result.items() if k not in DEPRECIATION_DEPENDENT_COLUMNS
    }
    assert all(new_result[column] == "N/A" for column in DEPRECIATION_DEPENDENT_COLUMNS), {
        column: new_result[column] for column in DEPRECIATION_DEPENDENT_COLUMNS
    }
    return new_result


def full_bundle(**overrides) -> StatementBundle:
    return StatementBundle(
        income_statement=make_income_statement(COMPANY_ID, FISCAL_DATE, **overrides.get("income", {})),
        balance_sheet=make_balance_sheet(COMPANY_ID, FISCAL_DATE, **overrides.get("balance", {})),
        cash_flow=make_cash_flow_statement(COMPANY_ID, FISCAL_DATE, **overrides.get("cashflow", {})),
        financial_metrics=make_financial_metrics(COMPANY_ID, FISCAL_DATE, **overrides.get("metrics", {})),
    )


# --------------------------------------------------------------------------
# 1. Differential tests against the original implementation
# --------------------------------------------------------------------------


def test_matches_legacy_on_a_complete_bundle():
    result = assert_matches_legacy(full_bundle())
    assert result["Fiscal Date"] == "2023-12-31"


@pytest.mark.parametrize("multiplier", [None, 1.0, 1.25, 0.85, 3.7, 150.0])
def test_matches_legacy_across_conversion_multipliers(multiplier):
    assert_matches_legacy(full_bundle(), multiplier=multiplier)


@pytest.mark.parametrize(
    "present",
    [
        ("income",),
        ("balance",),
        ("cashflow",),
        ("metrics",),
        ("income", "balance"),
        ("income", "cashflow"),
        ("income", "metrics"),
        ("balance", "cashflow"),
        ("balance", "metrics"),
        ("cashflow", "metrics"),
        ("income", "balance", "cashflow"),
        ("income", "balance", "metrics"),
        ("income", "cashflow", "metrics"),
        ("balance", "cashflow", "metrics"),
        ("income", "balance", "cashflow", "metrics"),
    ],
)
def test_matches_legacy_for_every_combination_of_missing_statements(present):
    """A fiscal date may exist in any subset of the 4 tables - all 15 non-empty subsets."""
    bundle = StatementBundle(
        income_statement=make_income_statement(COMPANY_ID, FISCAL_DATE) if "income" in present else None,
        balance_sheet=make_balance_sheet(COMPANY_ID, FISCAL_DATE) if "balance" in present else None,
        cash_flow=make_cash_flow_statement(COMPANY_ID, FISCAL_DATE) if "cashflow" in present else None,
        financial_metrics=make_financial_metrics(COMPANY_ID, FISCAL_DATE) if "metrics" in present else None,
    )
    assert_matches_legacy(bundle, multiplier=1.35)


@pytest.mark.parametrize(
    "overrides",
    [
        {"income": {"operating_income": 0}},
        {"income": {"operating_income": -5_000_000}},
        {"income": {"revenue": 0, "gross_profit_ratio": 0.0}},
        {"income": {"weighted_average_shs_out_dil": 1}},
        {"balance": {"total_assets": 20_000_000, "total_current_liabilities": 20_000_000}},  # cap employed == 0
        {"balance": {"total_assets": 10_000_000, "total_current_liabilities": 50_000_000}},  # negative cap employed
        {"balance": {"cash_and_short_term_investments": 500_000_000}},  # ex-cash denominator goes negative
        {"balance": {"total_equity": 0}},
        {"balance": {"wacc": None}},
        {"balance": {"goodwill": None, "retained_earnings": None, "long_term_debt": None}},
        {"cashflow": {"operating_cash_flow": 0}},
        {"cashflow": {"operating_cash_flow": -1_000_000}},
        {"cashflow": {"capital_expenditure": None, "depreciation_and_amortization": 0}},
        {"metrics": {"market_cap": 0}},
        {"metrics": {"enterprise_value": 0}},
        {"metrics": {"pe_ratio": None, "debt_to_equity": None, "interest_coverage": None}},
        {"metrics": {"return_on_equity": None, "return_on_tangible_assets": None, "free_cash_flow_yield": None}},
        {"metrics": {"tangible_book_value_per_share": None}},
    ],
)
def test_matches_legacy_on_degenerate_values(overrides):
    """Zeroes, negatives and NULLs in the denominators/inputs the formulas divide by."""
    assert_matches_legacy(full_bundle(**overrides), multiplier=1.1)


def test_matches_legacy_on_randomized_inputs():
    """Fuzz a wide value space, including zeros/negatives/None, against the reference."""
    rng = random.Random(20260730)

    def maybe(value):
        return rng.choice([value, None, 0, -abs(value) if isinstance(value, (int, float)) else value])

    for _ in range(300):
        bundle = StatementBundle(
            income_statement=make_income_statement(
                COMPANY_ID,
                FISCAL_DATE,
                revenue=rng.choice([0, 1, 10**4, 10**9, 10**12]),
                operating_income=maybe(rng.randint(-10**8, 10**9)),
                gross_profit_ratio=rng.choice([None, 0.0, 0.42, -0.1]),
                operating_income_ratio=rng.choice([None, 0.0, 0.31]),
                weighted_average_shs_out_dil=rng.choice([1, 10**3, 10**7, 10**10]),
                interest_expense=maybe(rng.randint(0, 10**7)),
            )
            if rng.random() > 0.15
            else None,
            balance_sheet=make_balance_sheet(
                COMPANY_ID,
                FISCAL_DATE,
                total_assets=rng.choice([0, 10**6, 10**9]),
                total_current_liabilities=rng.choice([0, 10**5, 10**9]),
                cash_and_short_term_investments=maybe(rng.randint(0, 10**9)),
                total_liabilities=rng.choice([0, 10**8]),
                total_equity=rng.choice([None, 0, 10**8]),
                wacc=rng.choice([None, 0.0, 0.075]),
            )
            if rng.random() > 0.15
            else None,
            cash_flow=make_cash_flow_statement(
                COMPANY_ID,
                FISCAL_DATE,
                operating_cash_flow=maybe(rng.randint(-10**8, 10**9)),
                capital_expenditure=maybe(-rng.randint(0, 10**8)),
                depreciation_and_amortization=maybe(rng.randint(0, 10**8)),
                dividends_paid=maybe(-rng.randint(0, 10**7)),
            )
            if rng.random() > 0.15
            else None,
            financial_metrics=make_financial_metrics(
                COMPANY_ID,
                FISCAL_DATE,
                market_cap=maybe(rng.randint(0, 10**11)),
                enterprise_value=maybe(rng.randint(0, 10**11)),
                pe_ratio=rng.choice([None, 0.0, 15.5, -3.0]),
                return_on_equity=rng.choice([None, 0.0, 0.21]),
                free_cash_flow_yield=rng.choice([None, 0.0, 0.05]),
                tangible_book_value_per_share=rng.choice([None, 0.0, 12.25]),
                debt_to_equity=rng.choice([None, 0.0, 1.4]),
                interest_coverage=rng.choice([None, 0.0, 9.0]),
            )
            if rng.random() > 0.15
            else None,
        )
        if not any([bundle.income_statement, bundle.balance_sheet, bundle.cash_flow, bundle.financial_metrics]):
            continue  # a date only exists if at least one statement does

        multiplier = rng.choice([None, 1.0, 0.5, 2.5, 1.2345])
        previous = [
            {
                "_revenue_raw": rng.choice([None, 0, 10**8]),
                "_operating_income_raw": rng.choice([None, 0, -10**6, 10**7]),
            }
        ] if rng.random() > 0.5 else []

        assert_matches_legacy(bundle, previous, multiplier)


def test_matches_legacy_for_multi_year_growth_rate_chains():
    """Growth rates depend on the previous row, so check a whole sequence, not one row."""
    years = [2019, 2020, 2021, 2022, 2023]
    revenues = [100_000_000, 0, 130_000_000, 125_000_000, 180_000_000]
    operating_incomes = [20_000_000, -5_000_000, 0, 30_000_000, 45_000_000]

    new_rows, legacy_rows = [], []
    for year, revenue, operating_income in zip(years, revenues, operating_incomes):
        bundle = StatementBundle(
            income_statement=make_income_statement(
                COMPANY_ID, date(year, 12, 31), revenue=revenue, operating_income=operating_income
            ),
            balance_sheet=make_balance_sheet(COMPANY_ID, date(year, 12, 31)),
            cash_flow=make_cash_flow_statement(COMPANY_ID, date(year, 12, 31)),
            financial_metrics=make_financial_metrics(COMPANY_ID, date(year, 12, 31)),
        )
        new_rows.append(calculate_row(bundle, new_rows, 1.15))
        legacy_rows.append(legacy_calculate(bundle_to_legacy_dict(bundle), legacy_rows, 1.15))

    assert new_rows == legacy_rows


# --------------------------------------------------------------------------
# 2. Behavioural tests
# --------------------------------------------------------------------------


def test_first_row_has_no_growth_rates():
    row = calculate_row(full_bundle(), [], None)
    assert row["Revenue Growth Rate"] == "N/A"
    assert row["Oper Inc. growth rate"] == "N/A"


def test_growth_rates_computed_from_previous_row():
    rows = build_consolidated_rows(
        income_statements=[
            make_income_statement(COMPANY_ID, date(2022, 12, 31), revenue=100_000_000, operating_income=20_000_000),
            make_income_statement(COMPANY_ID, date(2023, 12, 31), revenue=125_000_000, operating_income=26_000_000),
        ],
        balance_sheets=[],
        cash_flows=[],
        financial_metrics=[],
    )
    assert rows[1]["Revenue Growth Rate"] == "25.00%"
    assert rows[1]["Oper Inc. growth rate"] == "30.00%"


def test_missing_statements_yield_na_not_a_crash():
    row = calculate_row(StatementBundle(balance_sheet=make_balance_sheet(COMPANY_ID, FISCAL_DATE)), [], None)
    assert row["Fiscal Date"] == "2023-12-31"
    assert row["Revenue"] == "N/A"
    assert row["PE"] == "N/A"
    assert row["Operating Cash Flow"] == "N/A"
    assert row["Total Assets"] != "N/A"  # the one statement we do have still renders


def test_zero_capital_employed_yields_na_not_zero_division():
    row = calculate_row(
        full_bundle(balance={"total_assets": 50_000_000, "total_current_liabilities": 50_000_000}), [], None
    )
    assert row["ROCE"] == "N/A"
    assert row["FCFROCE D&A & capex"] == "N/A"


def test_negative_ex_cash_capital_employed_yields_na():
    row = calculate_row(full_bundle(balance={"cash_and_short_term_investments": 10**12}), [], None)
    assert row["ROCE (ex cash)"] == "N/A"
    assert row["FCFROCE D&A & capex (ex cash)"] == "N/A"


def test_blank_multiplier_is_distinct_state_but_equivalent_to_one():
    """`None` means "no conversion"; 1.0 means "convert at parity". Same numbers, different intent."""
    without = calculate_row(full_bundle(), [], None)
    explicit_one = calculate_row(full_bundle(), [], 1.0)
    assert without == explicit_one


def test_conversion_multiplier_scales_monetary_columns_only():
    base = calculate_row(full_bundle(), [], None)
    converted = calculate_row(full_bundle(), [], 2.0)

    for column in NON_MONETARY_COLUMNS:
        assert base[column] == converted[column], f"{column} must not change with the multiplier"

    # And a representative monetary column must actually scale.
    assert base["Revenue"] == "100.00M"
    assert converted["Revenue"] == "200.00M"
    assert base["Market Cap"] == "600.00M"
    assert converted["Market Cap"] == "1.20B"


def test_ratio_columns_are_multiplier_invariant_because_units_cancel():
    """EV/OI, MCAP/FCF, ROCE and Liabilities to Equity aren't in NON_MONETARY_COLUMNS
    because both sides scale - verify that reasoning actually holds."""
    base = calculate_row(full_bundle(), [], None)
    converted = calculate_row(full_bundle(), [], 3.0)
    for column in ["EV/OI <= 7", "MCAP/FCF <= 8", "ROCE", "ROCE (ex cash)", "Liabilities to Equity"]:
        assert base[column] == converted[column], f"{column} should cancel out under conversion"


def test_large_number_formatting_thresholds():
    cases = [
        (999, "999"),
        (1_500, "1.50K"),
        (2_500_000, "2.50M"),
        (3_250_000_000, "3.25B"),
        (4_100_000_000_000, "4.10T"),
    ]
    for revenue, expected in cases:
        row = calculate_row(
            StatementBundle(income_statement=make_income_statement(COMPANY_ID, FISCAL_DATE, revenue=revenue)), [], None
        )
        assert row["Revenue"] == expected


def test_build_rows_includes_dates_present_in_only_one_table():
    rows = build_consolidated_rows(
        income_statements=[make_income_statement(COMPANY_ID, date(2022, 12, 31))],
        balance_sheets=[make_balance_sheet(COMPANY_ID, date(2023, 12, 31))],
        cash_flows=[],
        financial_metrics=[],
    )
    assert [r["Fiscal Date"] for r in rows] == ["2022-12-31", "2023-12-31"]
    assert rows[0]["Total Assets"] == "N/A"  # no balance sheet for 2022
    assert rows[1]["Revenue"] == "N/A"  # no income statement for 2023


def test_build_rows_applies_date_range_filter():
    statements = [make_income_statement(COMPANY_ID, date(year, 12, 31)) for year in (2020, 2021, 2022, 2023)]
    rows = build_consolidated_rows(
        statements, [], [], [], from_date=date(2021, 1, 1), to_date=date(2022, 12, 31)
    )
    assert [r["Fiscal Date"] for r in rows] == ["2021-12-31", "2022-12-31"]


def test_build_rows_returns_ascending_dates():
    statements = [make_income_statement(COMPANY_ID, date(year, 12, 31)) for year in (2023, 2020, 2022, 2021)]
    rows = build_consolidated_rows(statements, [], [], [])
    assert [r["Fiscal Date"] for r in rows] == ["2020-12-31", "2021-12-31", "2022-12-31", "2023-12-31"]


def test_column_order_covers_every_public_key():
    row = calculate_row(full_bundle(), [], None)
    public_keys = {k for k in row if not k.startswith("_")}
    assert set(COLUMN_ORDER) == public_keys


# --------------------------------------------------------------------------
# Missing depreciation & amortisation (DART-sourced companies)
# --------------------------------------------------------------------------


def test_missing_depreciation_reports_na_rather_than_treating_it_as_zero():
    """
    DART reports a single "adjustments" line in the cash flow statement instead
    of itemising depreciation, so D&A is genuinely unknown for those companies -
    not zero. Reading it as zero would halve the (D&A + capex) / 2 deduction and
    inflate every figure built on it, which is a wrong number wearing the
    costume of a right one.
    """
    row = calculate_row(full_bundle(cashflow={"depreciation_and_amortization": None}), [], 1.0)
    for column in DEPRECIATION_DEPENDENT_COLUMNS:
        assert row[column] == "N/A", f"{column} should be N/A when D&A is unknown"


def test_missing_depreciation_leaves_every_other_column_intact():
    """The blast radius has to stop at the seven - a DART company still gets the rest."""
    # The growth rates need a prior year to compare against, which is a separate
    # concern from D&A, so seed one.
    previous = [{"_revenue_raw": 100_000_000, "_operating_income_raw": 10_000_000}]
    row = calculate_row(full_bundle(cashflow={"depreciation_and_amortization": None}), previous, 1.0)
    untouched = [c for c in COLUMN_ORDER if c not in DEPRECIATION_DEPENDENT_COLUMNS]
    assert [c for c in untouched if row[c] == "N/A"] == []


def test_capex_only_figures_survive_a_missing_depreciation():
    """
    `Ramy FCF Capex` and `Capex` need no D&A, so they must keep working - this is
    what keeps a DART company's free cash flow, and therefore its DCF, usable.
    """
    row = calculate_row(full_bundle(cashflow={"depreciation_and_amortization": None}), [], 1.0)
    assert row["Ramy FCF Capex"] != "N/A"
    assert row["Capex"] != "N/A"
    assert row["Operating Cash Flow"] != "N/A"


def test_zero_depreciation_is_not_treated_as_missing():
    """
    A genuine reported zero is data, not absence, so it must still compute. The
    `or 0` idiom this replaced could not tell the two apart.
    """
    row = calculate_row(full_bundle(cashflow={"depreciation_and_amortization": 0}), [], 1.0)
    for column in DEPRECIATION_DEPENDENT_COLUMNS:
        assert row[column] != "N/A", f"{column} should compute when D&A is a reported zero"


def test_absent_cash_flow_statement_also_reports_na():
    """
    Previously a fiscal date with no cash flow statement at all showed D&A as
    '0'. It shows 'N/A' now, for the same reason: not yet ingested is unknown,
    not zero. This affects FMP companies with partial history too.
    """
    bundle = StatementBundle(
        income_statement=make_income_statement(COMPANY_ID, FISCAL_DATE),
        balance_sheet=make_balance_sheet(COMPANY_ID, FISCAL_DATE),
        financial_metrics=make_financial_metrics(COMPANY_ID, FISCAL_DATE),
    )
    assert calculate_row(bundle, [], 1.0)["D&A"] == "N/A"


# --------------------------------------------------------------------------
# The limit prices at full precision, which today's price is compared with
# --------------------------------------------------------------------------


def test_limit_prices_are_the_tables_figures_before_rounding():
    """
    With the fixtures' figures: 8 x (28M - (5M + 6M) / 2) / 10M shares,
    7 x 30M / 10M, and 7 x 30M x 600M / (650M x 10M).
    """
    bundle = full_bundle()
    prices = limit_prices(bundle)
    assert prices["Limit Price FCF DAxCapex"].value == pytest.approx(18.0)
    assert prices["Limit Price OI MCAP"].value == pytest.approx(21.0)
    assert prices["Limit Price OI EV"].value == pytest.approx(21 * 600 / 650)
    row = calculate_row(bundle, [], None)
    assert [f"{prices[column].value:.2f}" for column in LIMIT_PRICE_COLUMNS] == [row[c] for c in LIMIT_PRICE_COLUMNS]


def test_limit_prices_are_the_same_formulas_as_the_table():
    """
    The table's formulas themselves, not a copy of them that could drift:
    wherever the table shows a limit price this has it unrounded, and wherever
    the table says N/A this has none - across zeros, negatives and gaps.
    """
    rng = random.Random(20260921)

    def maybe(value):
        return rng.choice([value, None, 0, -value])

    for _ in range(400):
        bundle = StatementBundle(
            income_statement=make_income_statement(
                COMPANY_ID,
                FISCAL_DATE,
                operating_income=maybe(rng.randint(1, 10**9)),
                weighted_average_shs_out_dil=rng.choice([None, 0, 1, 10**7]),
            )
            if rng.random() > 0.15
            else None,
            cash_flow=make_cash_flow_statement(
                COMPANY_ID,
                FISCAL_DATE,
                operating_cash_flow=maybe(rng.randint(1, 10**9)),
                depreciation_and_amortization=maybe(rng.randint(1, 10**8)),
                capital_expenditure=maybe(-rng.randint(1, 10**8)),
            )
            if rng.random() > 0.15
            else None,
            financial_metrics=make_financial_metrics(
                COMPANY_ID,
                FISCAL_DATE,
                market_cap=maybe(rng.randint(1, 10**11)),
                enterprise_value=maybe(rng.randint(1, 10**11)),
            )
            if rng.random() > 0.15
            else None,
        )
        if not any([bundle.income_statement, bundle.cash_flow, bundle.financial_metrics]):
            continue
        row = calculate_row(bundle, [], None)
        prices = limit_prices(bundle)
        for column in LIMIT_PRICE_COLUMNS:
            value = prices[column].value
            assert row[column] == ("N/A" if value is None else f"{value:.2f}"), (column, bundle)


def test_the_currency_multiplier_scales_the_table_not_the_limit_prices_compared():
    """
    The percentages are ratios of a limit price to a price, so the multiplier
    would cancel out of them: they are worked out from the reported figures.
    """
    bundle = full_bundle()
    row = calculate_row(bundle, [], 2.5)
    prices = limit_prices(bundle)
    assert [row[column] for column in LIMIT_PRICE_COLUMNS] == [
        f"{prices[column].value * 2.5:.2f}" for column in LIMIT_PRICE_COLUMNS
    ]


def test_each_limit_price_is_in_the_currency_its_money_was_reported_in():
    """The FCF limit comes from the cash flow statement, the other two from operating income."""
    prices = limit_prices(full_bundle(income={"currency": "CNY"}, cashflow={"currency": "HKD"}))
    assert prices["Limit Price FCF DAxCapex"].currency == "HKD"
    assert prices["Limit Price OI MCAP"].currency == "CNY"
    assert prices["Limit Price OI EV"].currency == "CNY"


def test_build_limit_prices_covers_the_same_dates_as_the_table():
    dates = [date(year, 12, 31) for year in (2021, 2022, 2023)]
    incomes = [make_income_statement(COMPANY_ID, day) for day in dates]
    flows = [make_cash_flow_statement(COMPANY_ID, day) for day in dates[1:]]

    rows = build_consolidated_rows(incomes, [], flows, [], from_date=dates[1])
    prices = build_limit_prices(incomes, [], flows, [], from_date=dates[1])
    assert list(prices) == [row["Fiscal Date"] for row in rows] == ["2022-12-31", "2023-12-31"]

    # A year with no cash flow statement has no FCF limit, and no currency for one.
    everything = build_limit_prices(incomes, [], flows, [])
    assert everything["2021-12-31"]["Limit Price FCF DAxCapex"] == LimitPrice(None, None)
    assert everything["2022-12-31"]["Limit Price FCF DAxCapex"] == LimitPrice(pytest.approx(18.0), "USD")


# --------------------------------------------------------------------------
# The order the table's rows are dragged into
# --------------------------------------------------------------------------


def test_nothing_saved_is_the_default_order():
    assert arrange_rows([]) == list(ROW_METRICS)


def test_a_saved_order_is_kept_as_it_is():
    reversed_order = list(reversed(ROW_METRICS))
    assert arrange_rows(reversed_order) == reversed_order


def test_a_name_the_code_no_longer_has_is_dropped_and_one_saved_twice_counts_once():
    saved = ["ROCE", "Retired metric", "PE", "ROCE"] + [m for m in ROW_METRICS if m not in ("ROCE", "PE")]
    arranged = arrange_rows(saved)
    assert arranged[:2] == ["ROCE", "PE"]
    assert sorted(arranged) == sorted(ROW_METRICS)


def test_a_metric_added_since_goes_in_after_its_usual_neighbour():
    """Saved before "ROCE (ex cash)" existed: it turns up after ROCE, not at the bottom."""
    saved = [m for m in reversed(ROW_METRICS) if m != "ROCE (ex cash)"]
    arranged = arrange_rows(saved)
    assert arranged.index("ROCE (ex cash)") == arranged.index("ROCE") + 1


def test_a_new_first_metric_goes_first():
    saved = [m for m in reversed(ROW_METRICS) if m != "PE"]
    assert arrange_rows(saved)[0] == "PE"
