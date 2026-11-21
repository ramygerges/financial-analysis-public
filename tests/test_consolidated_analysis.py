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
    PeriodLength,
    VIEWS,
    StatementBundle,
    build_consolidated_rows,
    arrange_rows,
    bundles_in_range,
    build_limit_prices,
    _format_decimal,
    _format_large_number,
    _v,
    calculate_row,
    interim_lengths,
    limit_prices,
    safe_multiply,
    view_metrics,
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


# And one fix: the legacy MC/FCF limit market cap applied the currency
# multiplier twice - to the free cash flow, then to eight times it - so with a
# multiplier of 1.25 it read 1.25 times too high. Without a multiplier the two
# agree. The legacy figure is replaced by the fixed one before comparing.
MC_FCF = "Limit Market Cap MC/FCF"


def fixed_mc_fcf(bundle: StatementBundle, multiplier) -> str:
    """Eight times the table's free cash flow, multiplied by the currency multiplier once."""
    cf = bundle.cash_flow
    if cf is None or _v(cf, "operating_cash_flow") is None or _v(cf, "depreciation_and_amortization") is None:
        return "N/A"
    average = (abs(_v(cf, "depreciation_and_amortization")) + abs(_v(cf, "capital_expenditure") or 0)) / 2
    fcf = safe_multiply(_v(cf, "operating_cash_flow") - average, 1.0 if multiplier is None else multiplier)
    return _format_large_number(fcf * 8 if fcf else None)


# And two rows the legacy table never had: short-term debt, beside long-term
# debt, and the investor's own enterprise value - market cap less net cash,
# cash & short-term investments less short- and long-term debt.
SHORT_TERM_DEBT = "Short Term Debt"
RAMY_EV = "Ramy Enterprise Value"


def ramy_enterprise_value(bundle: StatementBundle, multiplier) -> str:
    """Market cap - (cash & short-term investments - (short-term debt + long-term debt)), written out afresh."""
    fm, bs = bundle.financial_metrics, bundle.balance_sheet
    if fm is None or not fm.market_cap or bs is None:
        return "N/A"
    net_cash = (bs.cash_and_short_term_investments or 0) - ((bs.short_term_debt or 0) + (bs.long_term_debt or 0))
    return _format_large_number((fm.market_cap - net_cash) * (1.0 if multiplier is None else multiplier))


def short_term_debt(bundle: StatementBundle, multiplier) -> str:
    """The balance sheet's short-term debt, a missing one as zero like Long Term Debt."""
    debt = getattr(bundle.balance_sheet, "short_term_debt", None) or 0
    return _format_large_number(debt * (1.0 if multiplier is None else multiplier))


# And the EV rows are the investor's own: EV/OI on the Ramy enterprise value,
# and the EV limit price and limit market cap where it would be seven times
# operating income - seven times it, plus net cash - not FMP's, scaled.
RAMY_EV_ROWS = ("Limit Price OI EV", "Limit Market Cap EV/OI", "EV/OI <= 7")


def on_ramy_enterprise_value(bundle: StatementBundle, multiplier) -> dict[str, str]:
    """A year's three EV rows, written out afresh, in the table's own order of operations."""
    rate = 1.0 if multiplier is None else multiplier
    fm, bs, income = bundle.financial_metrics, bundle.balance_sheet, bundle.income_statement
    net_cash = None
    if bs is not None:
        net_cash = (bs.cash_and_short_term_investments or 0) - ((bs.short_term_debt or 0) + (bs.long_term_debt or 0))
    enterprise_value = float(fm.market_cap - net_cash) * rate if fm is not None and fm.market_cap and net_cash is not None else None
    shares = income.weighted_average_shs_out_dil if income is not None else None
    raw_income = income.operating_income if income is not None else None
    limit_cap = float(7 * raw_income + net_cash) * rate if raw_income and net_cash is not None else None
    operating_income = float(raw_income) * rate if raw_income else None
    return {
        "Limit Price OI EV": _format_decimal(limit_cap / shares if limit_cap is not None and shares else None),
        "Limit Market Cap EV/OI": _format_large_number(limit_cap),
        "EV/OI <= 7": _format_decimal(enterprise_value / operating_income if enterprise_value and operating_income else None),
    }


def legacy_row(bundle: StatementBundle, previous, multiplier) -> dict:
    """The legacy function's row: its double-multiplied MC/FCF limit fixed, its EV rows on Ramy EV, two new rows added."""
    row = legacy_calculate(bundle_to_legacy_dict(bundle), previous, multiplier)
    # A missing D&A is the other divergence, above: legacy read it as zero.
    if multiplier in (None, 1.0) and getattr(bundle.cash_flow, "depreciation_and_amortization", None) is not None:
        assert row[MC_FCF] == fixed_mc_fcf(bundle, multiplier), "without a multiplier the fix changes nothing"
    row[MC_FCF] = fixed_mc_fcf(bundle, multiplier)
    assert RAMY_EV not in row and SHORT_TERM_DEBT not in row
    row[RAMY_EV] = ramy_enterprise_value(bundle, multiplier)
    row[SHORT_TERM_DEBT] = short_term_debt(bundle, multiplier)
    row.update(on_ramy_enterprise_value(bundle, multiplier))
    return row


def assert_matches_legacy(bundle: StatementBundle, previous=None, multiplier=None):
    previous = previous or []
    new_result = calculate_row(bundle, previous, multiplier)
    legacy_result = legacy_row(bundle, previous, multiplier)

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
        legacy_rows.append(legacy_row(bundle, legacy_rows, 1.15))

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
# Ramy Enterprise Value: market cap less net cash
# --------------------------------------------------------------------------


def test_ramy_enterprise_value_is_market_cap_less_net_cash():
    """600M - (40M cash & short-term investments - (10M short-term + 25M long-term debt)) = 595M; FMP's stays 650M."""
    row = calculate_row(full_bundle(balance={"short_term_debt": 10_000_000}), [], None)
    assert (row["Ramy Enterprise Value"], row["Enterprise Value"]) == ("595.00M", "650.00M")


def test_ramy_enterprise_value_reconciles_with_the_rows_it_is_built_from():
    row = calculate_row(full_bundle(balance={"short_term_debt": 10_000_000}), [], 2.0)
    shown = (row["Market Cap"], row["Cash & Invest"], row["Short Term Debt"], row["Long Term Debt"])
    assert shown == ("1.20B", "80.00M", "20.00M", "50.00M")
    assert row["Ramy Enterprise Value"] == "1.19B"  # 1.20B - (80M - (20M + 50M)), the multiplier on all four


def test_ramy_enterprise_value_counts_short_term_investments_and_short_term_debt():
    """Cash & equivalents are 30M of the 40M; the other 10M is short-term investments, and counts."""
    row = calculate_row(full_bundle(balance={"short_term_debt": 100_000_000}), [], None)
    assert row["Ramy Enterprise Value"] == "685.00M"  # 600M - (40M - (100M + 25M))


def test_ramy_enterprise_value_leaves_out_current_liabilities_that_are_not_debt():
    """Payables and the like are not borrowing: 480M more current liabilities, and no more debt, change nothing."""
    row = calculate_row(full_bundle(balance={"total_current_liabilities": 500_000_000}), [], None)
    assert row["Ramy Enterprise Value"] == "585.00M"  # 600M - (40M - 25M)


def test_ramy_enterprise_value_with_more_debt_than_cash_is_above_market_cap():
    row = calculate_row(full_bundle(balance={"long_term_debt": 90_000_000}), [], None)
    assert row["Ramy Enterprise Value"] == "650.00M"  # 600M - (40M - 90M)


def test_ramy_enterprise_value_reads_missing_cash_or_debt_as_zero_like_their_rows():
    no_debt = calculate_row(full_bundle(balance={"short_term_debt": None, "long_term_debt": None}), [], None)
    no_cash = calculate_row(full_bundle(balance={"cash_and_short_term_investments": None}), [], None)
    assert (no_debt["Short Term Debt"], no_debt["Long Term Debt"], no_debt["Ramy Enterprise Value"]) == ("0", "0", "560.00M")
    assert (no_cash["Cash & Invest"], no_cash["Ramy Enterprise Value"]) == ("0", "625.00M")


def test_ramy_enterprise_value_needs_a_market_cap_and_a_balance_sheet():
    """Without the balance sheet, market cap alone would pass for an enterprise value with no cash or debt."""
    no_balance_sheet = StatementBundle(
        income_statement=make_income_statement(COMPANY_ID, FISCAL_DATE),
        financial_metrics=make_financial_metrics(COMPANY_ID, FISCAL_DATE),
    )
    assert calculate_row(no_balance_sheet, [], None)["Ramy Enterprise Value"] == "N/A"
    assert calculate_row(full_bundle(metrics={"market_cap": None}), [], None)["Ramy Enterprise Value"] == "N/A"


def test_short_term_debt_follows_long_term_debt_even_in_a_saved_order():
    """A new row goes in after its default neighbour, so one saved before it existed has it under Long Term Debt."""
    saved = ["Cash & Invest", "Long Term Debt", "Cap Empl", "Current Liab"]
    balance = next(group for group in VIEWS["statements"] if group.key == "balance").metrics
    arranged = arrange_rows([m for m in saved if m in balance] + [m for m in balance if m not in saved and m != "Short Term Debt"], balance)
    assert arranged[arranged.index("Long Term Debt") + 1] == "Short Term Debt"


def test_ramy_enterprise_value_sits_under_fmps_on_the_valuation_view():
    rows = view_metrics("valuation")
    assert rows[rows.index("Enterprise Value") + 1] == "Ramy Enterprise Value"


# --------------------------------------------------------------------------
# The limit prices at full precision, which today's price is compared with
# --------------------------------------------------------------------------


def test_limit_prices_are_the_tables_figures_before_rounding():
    """
    With the fixtures' figures: 8 x (28M - (5M + 6M) / 2) / 10M shares,
    7 x 30M / 10M, and (7 x 30M + 15M) / 10M - 15M being the net cash, 40M of
    cash & short-term investments less 25M of long-term debt.
    """
    bundle = full_bundle()
    prices = limit_prices(bundle)
    assert prices["Limit Price FCF DAxCapex"].value == pytest.approx(18.0)
    assert prices["Limit Price OI MCAP"].value == pytest.approx(21.0)
    assert prices["Limit Price OI EV"].value == pytest.approx(22.5)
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
# An interim period's limit prices, annualized
# --------------------------------------------------------------------------
#
# The fixtures' limit prices are 18.00, 21.00 and 22.50 ((7 × 30M + 15M of net
# cash) / 10M) on a year's figures: a quarter's are four times the first two, a
# half's twice - and the EV one's operating income alone, its net cash a balance.

QUARTER_ENDS = [date(2024, 3, 31), date(2024, 6, 30), date(2024, 9, 30), date(2024, 12, 31)]
HALF_ENDS = [date(2023, 6, 30), date(2023, 12, 31), date(2024, 6, 30), date(2024, 12, 31)]


def months_of(fiscal_dates):
    return {day: length.months for day, length in interim_lengths(fiscal_dates).items()}


def interim_statements(days):
    """The fixtures' four statements for each of `days`, stored as interim reports."""
    return (
        [make_income_statement(COMPANY_ID, day, "quarter") for day in days],
        [make_balance_sheet(COMPANY_ID, day, "quarter") for day in days],
        [make_cash_flow_statement(COMPANY_ID, day, "quarter") for day in days],
        [make_financial_metrics(COMPANY_ID, day, "quarter") for day in days],
    )


def test_reports_three_months_apart_are_quarters_and_six_apart_halves():
    assert set(months_of(QUARTER_ENDS).values()) == {3}
    assert set(months_of(HALF_ENDS).values()) == {6}
    lengths = interim_lengths(QUARTER_ENDS)
    assert lengths[date(2024, 9, 30)].told_by == "Three months after the report before it, 30 Jun 2024"
    assert lengths[date(2024, 9, 30)].per_year == 4


def test_the_first_report_is_told_by_the_one_after_it():
    first = interim_lengths(HALF_ENDS)[date(2023, 6, 30)]
    assert (first.months, first.told_by) == (6, "Six months before the report after it, 31 Dec 2023: it is the first stored")


def test_after_reports_missing_between_it_is_told_by_the_one_after():
    """SHEIN's: Q1 and Q2 of 2025 and of 2026, nine months between them."""
    days = [date(2025, 3, 31), date(2025, 6, 30), date(2026, 3, 31), date(2026, 6, 30)]
    after_gap = interim_lengths(days)[date(2026, 3, 31)]
    assert after_gap.months == 3
    assert after_gap.told_by == "Three months before the report after it, 30 Jun 2026: the one before it is 274 days back"


def test_a_company_that_moved_from_halves_to_quarters_is_told_report_by_report():
    days = [date(2019, 6, 30), date(2019, 12, 31), date(2020, 3, 31), date(2020, 6, 30)]
    assert months_of(days) == {
        date(2019, 6, 30): 6,
        date(2019, 12, 31): 6,
        date(2020, 3, 31): 3,
        date(2020, 6, 30): 3,
    }


def test_a_52_week_years_12_and_14_week_quarters_are_quarters():
    days = [date(2023, 12, 30), date(2024, 3, 23), date(2024, 6, 29)]  # 84 and 98 days
    assert set(months_of(days).values()) == {3}


def test_with_neither_neighbour_a_quarter_or_half_away_it_is_the_companys_usual():
    days = [*QUARTER_ENDS, date(2025, 12, 31), date(2026, 12, 31)]
    lonely = interim_lengths(days)[date(2025, 12, 31)]
    assert (lonely.months, lonely.told_by) == (
        3, "No report a quarter or a half either side of it; most of the company's are three months apart"
    )


def test_with_no_two_reports_a_quarter_or_half_apart_there_is_no_telling():
    assert months_of([date(2024, 12, 31)]) == {date(2024, 12, 31): None}
    assert months_of([date(2022, 12, 31), date(2024, 3, 31)]) == {date(2022, 12, 31): None, date(2024, 3, 31): None}


def test_the_first_date_on_show_is_told_by_the_report_before_it():
    """From 2024-06-30: shown alone, a half; the March quarter before it says it is a quarter."""
    bundles = bundles_in_range(*interim_statements([date(2024, 3, 31), date(2024, 6, 30)]), date(2024, 6, 1), None)
    assert [bundle.length.months for bundle in bundles] == [3]


def test_annual_figures_are_a_year_whatever_their_spacing():
    days = [date(2024, 6, 30), date(2024, 12, 31)]  # a fiscal year moved
    bundles = bundles_in_range([make_income_statement(COMPANY_ID, day) for day in days], [], [], [], None, None)
    assert [bundle.length for bundle in bundles] == [PeriodLength(), PeriodLength()]


@pytest.mark.parametrize("days, per_year", [(QUARTER_ENDS, 4), (HALF_ENDS, 2)])
def test_an_interim_periods_limit_prices_are_a_years(days, per_year):
    rows = build_consolidated_rows(*interim_statements(days))
    prices = build_limit_prices(*interim_statements(days))
    for row in rows:
        assert [row[column] for column in LIMIT_PRICE_COLUMNS] == [
            f"{18.0 * per_year:.2f}", f"{21.0 * per_year:.2f}", f"{(210 * per_year + 15) / 10:.2f}"
        ]
        limits = prices[row["Fiscal Date"]]
        assert limits["Limit Price OI MCAP"].value == pytest.approx(21.0 * per_year)
        assert limits["Limit Price OI MCAP"].length.per_year == per_year


# What a quarter's figures change: the limit prices, the limit market caps, the
# two multiples of a flow and the returns on capital - and nothing else.
ANNUALIZED = {
    **{column: None for column in LIMIT_PRICE_COLUMNS},
    "Limit Market Cap MC/OI": ("210.00M", "840.00M"),
    "Limit Market Cap EV/OI": ("225.00M", "855.00M"),
    "Limit Market Cap MC/FCF": ("180.00M", "720.00M"),
    "MCAP/FCF <= 8": ("26.67", "6.67"),
    "EV/OI <= 7": ("19.50", "4.88"),
    # 30M of operating income and 22.5M of free cash flow over 130M of capital
    # employed, or 90M without its 40M of cash.
    "ROCE": ("23.08%", "92.31%"),
    "ROCE (ex cash)": ("33.33%", "133.33%"),
    "FCFROCE D&A & capex": ("17.31%", "69.23%"),
    "FCFROCE D&A & capex (ex cash)": ("25.00%", "100.00%"),
}


def test_the_limit_market_caps_and_returns_are_a_years_and_the_multiples_of_a_years_flow():
    """
    Operating income of 30M a quarter, 22.5M of free cash flow, a 600M market
    cap and 585M Ramy enterprise value: the caps and returns × 4 - the EV/OI cap
    7 × 120M plus its 15M of net cash - and the multiples ÷ 4.
    Treated as a year's, the same figures fail both screens.
    """
    quarter = build_consolidated_rows(*interim_statements(QUARTER_ENDS))[-1]
    as_a_year = calculate_row(full_bundle(), [])
    for column, figures in ANNUALIZED.items():
        if figures:
            assert (as_a_year[column], quarter[column]) == figures, column


def test_nothing_else_is_annualized():
    annual = calculate_row(StatementBundle(*(statements[0] for statements in interim_statements([FISCAL_DATE]))), [])
    # The first quarter: with none before it, it has no growth rates to differ by either.
    quarter = build_consolidated_rows(*interim_statements(QUARTER_ENDS))[0]
    assert {column for column in COLUMN_ORDER if annual[column] != quarter[column]} == {"Fiscal Date", *ANNUALIZED}


def test_a_halfs_returns_are_doubled_over_the_same_capital():
    half = build_consolidated_rows(*interim_statements(HALF_ENDS))[-1]
    assert (half["ROCE"], half["FCFROCE D&A & capex (ex cash)"], half["Cap Empl"]) == ("46.15%", "50.00%", "130.00M")


def test_a_limit_market_cap_is_its_limit_price_times_the_shares_again():
    """True of a year's figures, and now of a quarter's: 72.00 × 10M shares is 720M; 84.00 × 10M, 840M; 85.50, 855M."""
    quarter = build_consolidated_rows(*interim_statements(QUARTER_ENDS))[-1]
    assert (quarter["Limit Price FCF DAxCapex"], quarter["Limit Market Cap MC/FCF"]) == ("72.00", "720.00M")
    assert (quarter["Limit Price OI MCAP"], quarter["Limit Market Cap MC/OI"]) == ("84.00", "840.00M")
    assert (quarter["Limit Price OI EV"], quarter["Limit Market Cap EV/OI"]) == ("85.50", "855.00M")


def test_the_ev_limit_is_seven_times_operating_income_plus_net_cash():
    """(7 × 30M + 40M - 10M - 25M) / 10M shares: 21.50, at a market cap of 215M."""
    row = calculate_row(full_bundle(balance={"short_term_debt": 10_000_000}), [], None)
    assert (row["Limit Price OI EV"], row["Limit Market Cap EV/OI"]) == ("21.50", "215.00M")


def test_the_ev_limit_needs_no_market_cap():
    """Seven times operating income plus net cash does not depend on today's market cap."""
    row = calculate_row(full_bundle(metrics={"market_cap": None}), [], None)
    assert (row["Limit Price OI EV"], row["Ramy Enterprise Value"]) == ("22.50", "N/A")


def test_more_net_cash_than_market_cap_still_has_an_ev_limit():
    """700M of cash less 25M of debt on a 600M market cap: a Ramy EV of -75M, and a limit of (210M + 675M) / 10M."""
    row = calculate_row(full_bundle(balance={"cash_and_short_term_investments": 700_000_000}), [], None)
    assert (row["Ramy Enterprise Value"], row["Limit Price OI EV"], row["Limit Market Cap EV/OI"]) == ("-75.00M", "88.50", "885.00M")


def test_the_mc_fcf_limit_takes_the_currency_multiplier_once():
    """22.5M of free cash flow × 2 is 45M; eight times that is 360M - not the legacy 720M."""
    row = calculate_row(full_bundle(), [], 2.0)
    assert row["Limit Market Cap MC/FCF"] == "360.00M"
    # Its limit price, 36.00 × 10M shares, agrees.
    assert row["Limit Price FCF DAxCapex"] == "36.00"


def test_an_interim_period_of_no_telling_length_has_no_limit_figures():
    rows = build_consolidated_rows(*interim_statements([date(2024, 12, 31)]))
    assert [rows[0][column] for column in ANNUALIZED] == ["N/A"] * len(ANNUALIZED)
    assert {limit.value for limit in build_limit_prices(*interim_statements([date(2024, 12, 31)]))["2024-12-31"].values()} == {None}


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
