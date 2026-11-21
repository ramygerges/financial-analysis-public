"""
The consolidated-analysis calculation engine: one row of ~50 computed metrics
per fiscal date, combining that date's income statement / balance sheet /
cash flow statement / financial metrics into the investor's own valuation
heuristics (the "Limit Price"/"Limit Market Cap" ceilings, ROCE variants,
FCFROCE variants, etc).

This is a line-by-line port of the old app.py's `calculate_financial_metrics`
/ `get_consolidated_financial_data` / `NON_MONETARY_COLUMNS` - deliberately
NOT reworked, because these are the user's own bespoke financial formulas and
changing one silently would be a correctness regression, not an improvement.
What *did* change: this module takes already-fetched statement lists and
returns plain dicts - no DB access inside it - which is what makes it
possible to unit test every formula and edge case below without a database.
See tests/test_consolidated_analysis.py.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import date as Date

from app.models import BalanceSheet, CashFlowStatement, FinancialMetrics, IncomeStatement

# Columns that should NOT have the conversion multiplier applied: ratios,
# percentages, or counts that are unitless or not monetary values. (ROCE,
# FCFROCE, EV/OI, MCAP/FCF, and Liabilities to Equity are also ratios, but
# both their numerator and denominator get multiplied, which cancels out
# mathematically - so they're absent from this set on purpose.)
NON_MONETARY_COLUMNS = {
    "PE",
    "Gross Profit Ratio",
    "Operating Income Ratio",
    "Revenue Growth Rate",
    "ROE",
    "ROA",
    "Oper Inc. growth rate",
    "FCF Yield",
    "DE Ratio",
    "Interest Coverage",
    "WACC",
    "Shares Outstanding",
}

# Column order for the consolidated-analysis table/CSV export. Excludes the
# `_revenue_raw`/`_operating_income_raw` bookkeeping keys `calculate_row`
# stashes in each result for the next row's growth-rate calculation.
COLUMN_ORDER = [
    "Fiscal Date",
    "PE",
    "Price",
    "Limit Price FCF DAxCapex",
    "Limit Price OI MCAP",
    "Limit Price OI EV",
    "Limit Market Cap MC/OI",
    "Limit Market Cap EV/OI",
    "Limit Market Cap MC/FCF",
    "MCAP/FCF <= 8",
    "EV/OI <= 7",
    "Market Cap",
    "Enterprise Value",
    "Ramy Enterprise Value",
    "Revenue",
    "Gross Profit Ratio",
    "Operating Income Ratio",
    "Revenue Growth Rate",
    "ROE",
    "ROA",
    "ROCE",
    "ROCE (ex cash)",
    "FCFROCE D&A & capex",
    "FCFROCE D&A & capex (ex cash)",
    "Gross Profit",
    "Operating Income",
    "Operating Expenses",
    "Oper Inc. growth rate",
    "Net Income",
    "Ramy FCF D&A",
    "Ramy FCF Capex",
    "Goodwill",
    "Capex",
    "D&A",
    "Retained Earnings",
    "Cap Empl",
    "Working Capital",
    "Total Assets",
    "Current Assets",
    "Cash & Invest",
    "Cash & Equivalents",
    "Current Liab",
    "Long Term Debt",
    "Short Term Debt",
    "Total Liab",
    "Dividend Paid",
    "Operating Cash Flow",
    "Tangible Book Per Share",
    "Net Cash per Share",
    "FCF Yield",
    "Shares Outstanding",
    "DE Ratio",
    "Interest Coverage",
    "Interest Expense",
    "Liabilities to Equity",
    "WACC",
]


# The table's rows: every column but the fiscal date, which heads the columns.
ROW_METRICS = tuple(column for column in COLUMN_ORDER if column != "Fiscal Date")


@dataclass(frozen=True, slots=True)
class RowGroup:
    """
    A run of the table's rows that is dragged within itself: one `<tbody>` on
    the page, saved whole when a row in it is dropped. `label` heads it, when
    its view has more than one.
    """

    key: str
    label: str | None
    icon: str | None
    metrics: tuple[str, ...]


# The page's two views of the same rows. Financials reads like the company's
# own statements, a section for each, top line to bottom line, and then the
# returns on the capital they show; Valuation is what the market's price is
# measured with - the limit prices and market caps, the multiples and the
# per-share figures - in the order the table has always had them. Every metric
# is in exactly one view.
VIEWS: dict[str, tuple[RowGroup, ...]] = {
    "statements": (
        RowGroup(
            "income",
            "Income statement",
            "receipt",
            (
                "Revenue",
                "Revenue Growth Rate",
                "Gross Profit",
                "Gross Profit Ratio",
                "Operating Expenses",
                "Operating Income",
                "Operating Income Ratio",
                "Oper Inc. growth rate",
                "Interest Expense",
                "Net Income",
                "Shares Outstanding",
            ),
        ),
        RowGroup(
            "balance",
            "Balance sheet",
            "scale",
            (
                "Total Assets",
                "Current Assets",
                "Cash & Invest",
                "Cash & Equivalents",
                "Goodwill",
                "Total Liab",
                "Current Liab",
                "Long Term Debt",
                "Short Term Debt",
                "Working Capital",
                "Cap Empl",
                "Retained Earnings",
            ),
        ),
        RowGroup(
            "cash_flow",
            "Cash flow",
            "banknote",
            (
                "Operating Cash Flow",
                "D&A",
                "Capex",
                "Ramy FCF D&A",
                "Ramy FCF Capex",
                "Dividend Paid",
            ),
        ),
        RowGroup(
            "returns",
            "Returns on capital",
            "trending-up",
            (
                "ROCE",
                "ROCE (ex cash)",
                "FCFROCE D&A & capex",
                "FCFROCE D&A & capex (ex cash)",
                "ROE",
                "ROA",
            ),
        ),
    ),
    "valuation": (
        RowGroup(
            "valuation",
            None,
            None,
            (
                "PE",
                "Price",
                "Limit Price FCF DAxCapex",
                "Limit Price OI MCAP",
                "Limit Price OI EV",
                "Limit Market Cap MC/OI",
                "Limit Market Cap EV/OI",
                "Limit Market Cap MC/FCF",
                "MCAP/FCF <= 8",
                "EV/OI <= 7",
                "Market Cap",
                "Enterprise Value",
                "Ramy Enterprise Value",
                "Tangible Book Per Share",
                "Net Cash per Share",
                "FCF Yield",
                "DE Ratio",
                "Interest Coverage",
                "Liabilities to Equity",
                "WACC",
            ),
        ),
    ),
}
DEFAULT_VIEW = "statements"
ROW_GROUPS = tuple(group for groups in VIEWS.values() for group in groups)

if sorted(metric for group in ROW_GROUPS for metric in group.metrics) != sorted(ROW_METRICS):
    raise RuntimeError("Every consolidated-analysis metric must be in exactly one view")

# Rows the page leaves out until they are asked for: listed under its view's
# Hidden rows, a tick away from coming back.
DEFAULT_HIDDEN = frozenset({"FCF Yield", "ROE", "ROA"})


def hidden_rows(overrides: dict[str, bool]) -> set[str]:
    """
    The rows the page leaves out: DEFAULT_HIDDEN, as changed by the rows
    hidden or shown since - `overrides`, metric to whether it is hidden. One
    the code no longer has is ignored.
    """
    hidden = set(DEFAULT_HIDDEN)
    for metric, is_hidden in overrides.items():
        if metric in ROW_METRICS:
            (hidden.add if is_hidden else hidden.discard)(metric)
    return hidden


def view_metrics(view: str) -> tuple[str, ...]:
    """A view's rows in their default order: its sections' rows, one after another."""
    return tuple(metric for group in VIEWS[view] for metric in group.metrics)


def arrange_rows(saved: list[str], metrics: tuple[str, ...] = ROW_METRICS) -> list[str]:
    """
    `metrics` in the order they were dragged into, from `saved` - the names top
    to bottom, as stored. Empty is `metrics`' own order, the default.

    A metric the saved order does not have - added to the code since - goes in
    after the metric it follows by default, so it turns up among its usual
    neighbours rather than at the bottom. A saved name not among `metrics` is
    dropped, and one saved twice counts once.
    """
    arranged = list(dict.fromkeys(metric for metric in saved if metric in metrics))
    for index, metric in enumerate(metrics):
        if metric in arranged:
            continue
        before = next((metrics[i] for i in range(index - 1, -1, -1) if metrics[i] in arranged), None)
        arranged.insert(arranged.index(before) + 1 if before else 0, metric)
    return arranged


def arrange_groups(saved: list[str]) -> dict[str, list[str]]:
    """
    Every group's rows in the order they were dragged into, by key. One stored
    list holds them all, so an order saved before the table had views - every
    metric in one list - still gives each group its rows' order from it.
    """
    return {group.key: arrange_rows(saved, group.metrics) for group in ROW_GROUPS}


def order_to_store(arranged: dict[str, list[str]]) -> list[str]:
    """
    What to save for these groups' orders: every group's rows, one group after
    another - or nothing at all once each is back in its default order.
    """
    if all(arranged[group.key] == list(group.metrics) for group in ROW_GROUPS):
        return []
    return [metric for group in ROW_GROUPS for metric in arranged[group.key]]


def group_of(order: list[str]) -> RowGroup | None:
    """The group whose rows `order` lists, each exactly once - or None when it is no group's."""
    return next((group for group in ROW_GROUPS if sorted(order) == sorted(group.metrics)), None)


@dataclass(frozen=True, slots=True)
class PeriodLength:
    """
    How many months a fiscal date's figures cover - 12 for a year, 6 for a half,
    3 for a quarter, None when there is no telling - and, for an interim
    period, how that was told, for its limit prices' workings.
    """

    months: int | None = 12
    told_by: str = ""

    @property
    def per_year(self) -> int | None:
        """How many of these periods make a year: 4 quarters, 2 halves, 1 year."""
        return 12 // self.months if self.months else None


A_YEAR = PeriodLength()


@dataclass
class StatementBundle:
    """Whatever's available for one fiscal date - any of the 4 may be missing."""

    income_statement: IncomeStatement | None = None
    balance_sheet: BalanceSheet | None = None
    cash_flow: CashFlowStatement | None = None
    financial_metrics: FinancialMetrics | None = None
    # A year unless bundles_in_range says otherwise, for an interim period.
    length: PeriodLength = A_YEAR


def safe_multiply(value, multiplier):
    """Multiply a value (int/float/Decimal/None) by a multiplier, returning float or None."""
    if value is None:
        return None
    value_float = float(value)
    multiplier_float = float(multiplier)
    return value_float * multiplier_float


def _v(stmt, attr: str, default=None):
    """Safe attribute access that also treats a stored NULL the same as a missing statement."""
    if stmt is None:
        return default
    val = getattr(stmt, attr, default)
    return val if val is not None else default


def _format_large_number(value) -> str:
    if value is None or not isinstance(value, (int, float)):
        return "N/A"
    if abs(value) >= 1e12:
        return f"{value / 1e12:.2f}T"
    if abs(value) >= 1e9:
        return f"{value / 1e9:.2f}B"
    if abs(value) >= 1e6:
        return f"{value / 1e6:.2f}M"
    if abs(value) >= 1e3:
        return f"{value / 1e3:.2f}K"
    return f"{value:,.0f}"


def _format_percentage(value) -> str:
    if value is None or not isinstance(value, (int, float)):
        return "N/A"
    return f"{value:.2f}%"


def _format_decimal(value) -> str:
    if value is None or not isinstance(value, (int, float)):
        return "N/A"
    return f"{value:.2f}"


def _limit_price_fcf_da_capex(cf_data, is_data, conversion_multiplier: float) -> float | None:
    """Eight years of FCF net of the average of D&A and capex, per diluted share."""
    if not (
        _v(cf_data, "operating_cash_flow")
        and _v(cf_data, "depreciation_and_amortization") is not None
        and _v(is_data, "weighted_average_shs_out_dil")
    ):
        return None
    return (
        8
        * (
            safe_multiply(_v(cf_data, "operating_cash_flow"), conversion_multiplier)
            - (
                abs(safe_multiply(_v(cf_data, "depreciation_and_amortization") or 0, conversion_multiplier))
                + abs(safe_multiply(_v(cf_data, "capital_expenditure") or 0, conversion_multiplier))
            )
            / 2
        )
    ) / _v(is_data, "weighted_average_shs_out_dil")


def _limit_price_oi_mcap(fm_data, is_data, conversion_multiplier: float) -> float | None:
    """The price at which market cap would be seven times operating income."""
    if not (
        _v(fm_data, "market_cap")
        and _v(is_data, "weighted_average_shs_out_dil")
        and _v(is_data, "operating_income")
        and safe_multiply(_v(fm_data, "market_cap"), conversion_multiplier) not in (None, 0)
    ):
        return None
    return (safe_multiply(_v(fm_data, "market_cap"), conversion_multiplier) / _v(is_data, "weighted_average_shs_out_dil")) * (
        7 / (safe_multiply(_v(fm_data, "market_cap"), conversion_multiplier) / safe_multiply(_v(is_data, "operating_income"), conversion_multiplier))
    )


def _net_cash(bs_data: BalanceSheet) -> int:
    """
    Cash & short-term investments less debt, short-term and long-term - the
    table's Cash & Invest, Short Term Debt and Long Term Debt rows, a missing
    figure the 0 its row shows. Debt is borrowing, not every current
    liability: payables and the like are left out.
    """
    debt = (_v(bs_data, "short_term_debt") or 0) + (_v(bs_data, "long_term_debt") or 0)
    return (_v(bs_data, "cash_and_short_term_investments") or 0) - debt


def _ramy_enterprise_value(fm_data, bs_data, conversion_multiplier: float) -> float | None:
    """
    The investor's own enterprise value: market cap less net cash, net cash
    being cash & short-term investments less debt, short-term and long-term -
    the table's own Market Cap, Cash & Invest, Short Term Debt and Long Term
    Debt rows, so it reconciles with them. Debt is borrowing, not every
    current liability: payables and the like are left out. FMP's, the
    Enterprise Value row, takes off cash & equivalents alone, leaving
    short-term investments in.

    A balance, like the market cap it starts from, so an interim period's is
    not annualized. None without a market cap or a balance sheet: market cap
    alone would pass for an enterprise value with no cash or debt.
    """
    if not _v(fm_data, "market_cap") or bs_data is None:
        return None
    return safe_multiply(_v(fm_data, "market_cap") - _net_cash(bs_data), conversion_multiplier)


def _limit_market_cap_oi_ev(bs_data, is_data, conversion_multiplier: float, length: PeriodLength) -> float | None:
    """
    The market cap at which the Ramy enterprise value - market cap less net
    cash - would be seven times a year's operating income: seven times it,
    plus net cash. An interim period's operating income is made a year's
    first; net cash is a balance on the day, so it is not annualized. None
    without operating income or a balance sheet, or with no telling how long
    the period is.
    """
    operating_income = _v(is_data, "operating_income")
    if not operating_income or bs_data is None or length.per_year is None:
        return None
    return safe_multiply(7 * operating_income * length.per_year + _net_cash(bs_data), conversion_multiplier)


def _limit_price_oi_ev(bs_data, is_data, conversion_multiplier: float, length: PeriodLength) -> float | None:
    """
    The price at which the Ramy enterprise value would be seven times a year's
    operating income: that market cap, over diluted shares. It does not
    depend on today's market cap - only on operating income and net cash - so
    a company holding more net cash than it is worth still has one.
    """
    market_cap = _limit_market_cap_oi_ev(bs_data, is_data, conversion_multiplier, length)
    shares = _v(is_data, "weighted_average_shs_out_dil")
    return market_cap / shares if market_cap is not None and shares else None


def annualized(figure: float | None, length: PeriodLength) -> float | None:
    """
    A limit price or limit market cap worked out from one period's figures, as
    if the year were that period over and over: a quarter's × 4, a half's × 2,
    a year's as it is. Each formula it is used on is a multiple of one flow -
    free cash flow, or operating income - so scaling the figure scales that
    flow. Not the EV ones, which add net cash to seven times a year's
    operating income and annualize that alone (`_limit_market_cap_oi_ev`).
    None when there is no telling how long the period is.
    """
    if figure is None or length.per_year is None:
        return None
    return figure if length.per_year == 1 else figure * length.per_year


def on_a_years_flow(multiple: float | None, length: PeriodLength) -> float | None:
    """
    A multiple of one period's flow - EV/OI, MCAP/FCF - as the multiple of a
    year's: a quarter's ÷ 4, a half's ÷ 2, a year's as it is. The value it is
    a multiple of is a single day's, so only the flow is scaled.
    """
    if multiple is None or length.per_year is None:
        return None
    return multiple if length.per_year == 1 else multiple / length.per_year


def _capital_employed(bs_data: BalanceSheet | None, conversion_multiplier: float) -> float | None:
    """Assets - current liabilities; None if either is missing or the result is zero
    (both callers divide by this, so zero must behave like "unavailable", not a
    ZeroDivisionError)."""
    total_assets = safe_multiply(_v(bs_data, "total_assets"), conversion_multiplier)
    total_current_liabilities = safe_multiply(_v(bs_data, "total_current_liabilities"), conversion_multiplier)
    if total_assets is None or total_current_liabilities is None:
        return None
    capital_employed = total_assets - total_current_liabilities
    return capital_employed if capital_employed != 0 else None


def calculate_row(
    bundle: StatementBundle,
    previous_results: list[dict],
    conversion_multiplier: float | None = None,
) -> dict:
    """
    One consolidated-analysis row for a single fiscal date. `previous_results` is
    the list of rows already computed for earlier dates (ascending order) - the
    prior row's raw revenue/operating income (stashed under the `_revenue_raw`/
    `_operating_income_raw` keys) drives this row's YoY growth-rate fields.
    """
    is_data = bundle.income_statement
    bs_data = bundle.balance_sheet
    cf_data = bundle.cash_flow
    fm_data = bundle.financial_metrics

    first_available = is_data or bs_data or cf_data or fm_data
    fiscal_date: Date = first_available.fiscal_date

    conversion_multiplier = 1.0 if conversion_multiplier is None else float(conversion_multiplier)

    # --- Growth rates (need an income statement here and a previous row) ---
    revenue_growth_rate = None
    operating_income_growth_rate = None
    if previous_results and is_data:
        prev_revenue_raw = previous_results[-1].get("_revenue_raw", 0)
        prev_operating_income_raw = previous_results[-1].get("_operating_income_raw", 0)

        if prev_revenue_raw and prev_revenue_raw != 0 and _v(is_data, "revenue"):
            current_revenue = safe_multiply(_v(is_data, "revenue"), conversion_multiplier)
            revenue_growth_rate = ((current_revenue - prev_revenue_raw) / prev_revenue_raw) * 100

        if prev_operating_income_raw and prev_operating_income_raw != 0 and _v(is_data, "operating_income"):
            current_operating_income = safe_multiply(_v(is_data, "operating_income"), conversion_multiplier)
            operating_income_growth_rate = (
                (current_operating_income - prev_operating_income_raw) / prev_operating_income_raw
            ) * 100

    # --- FCF net of the average of D&A and capex (needs a cash flow statement) ---
    # D&A is nullable since DART, which reports a single "adjustments" line in the
    # cash flow statement rather than itemising depreciation. `dart_notes` recovers
    # it from the filing's notes for annual periods, but quarterly DART rows and
    # years with no such note still have none. Treating a missing D&A as zero would
    # halve the deduction and inflate every figure derived from it, so anything
    # that needs D&A reports "N/A" instead of a plausible wrong number. FMP
    # payloads always carry it, so FMP-sourced rows are unaffected.
    if cf_data and _v(cf_data, "operating_cash_flow") is not None and _v(cf_data, "depreciation_and_amortization") is not None:
        da_capex_avg = (abs(_v(cf_data, "depreciation_and_amortization")) + abs(_v(cf_data, "capital_expenditure") or 0)) / 2
        fcf_da_capex = safe_multiply(_v(cf_data, "operating_cash_flow") - da_capex_avg, conversion_multiplier)
    else:
        fcf_da_capex = None

    # The investor's own enterprise value, which the EV limits and EV/OI are measured on.
    ramy_enterprise_value = _ramy_enterprise_value(fm_data, bs_data, conversion_multiplier)

    result = {
        "Fiscal Date": fiscal_date.strftime("%Y-%m-%d"),
        "_revenue_raw": safe_multiply(_v(is_data, "revenue"), conversion_multiplier),
        "_operating_income_raw": safe_multiply(_v(is_data, "operating_income"), conversion_multiplier),
        "PE": _v(fm_data, "pe_ratio") if _v(fm_data, "pe_ratio") else "N/A",
        "Price": _format_decimal(
            safe_multiply(_v(fm_data, "market_cap"), conversion_multiplier) / _v(is_data, "weighted_average_shs_out_dil")
            if _v(fm_data, "market_cap") and _v(is_data, "weighted_average_shs_out_dil")
            else None
        ),
        "Limit Price FCF DAxCapex": _format_decimal(annualized(_limit_price_fcf_da_capex(cf_data, is_data, conversion_multiplier), bundle.length)),
        "Limit Price OI MCAP": _format_decimal(annualized(_limit_price_oi_mcap(fm_data, is_data, conversion_multiplier), bundle.length)),
        "Limit Price OI EV": _format_decimal(_limit_price_oi_ev(bs_data, is_data, conversion_multiplier, bundle.length)),
        # The limit market caps and the multiples below are annualized like the
        # limit prices: each is a multiple of one period's flow, against a
        # market cap or enterprise value that is a single day's, not a period's.
        "Limit Market Cap MC/OI": _format_large_number(
            annualized(
                safe_multiply(_v(is_data, "operating_income") * 7, conversion_multiplier) if _v(is_data, "operating_income") else None,
                bundle.length,
            )
        ),
        # Seven times a year's operating income, plus net cash: the market cap
        # at which the Ramy enterprise value would be seven times it.
        "Limit Market Cap EV/OI": _format_large_number(_limit_market_cap_oi_ev(bs_data, is_data, conversion_multiplier, bundle.length)),
        # fcf_da_capex already carries the currency multiplier. The legacy code
        # applied it a second time here, so with ×1.25 this row read 1.25 times
        # too high; without a multiplier the two agree.
        "Limit Market Cap MC/FCF": _format_large_number(annualized(fcf_da_capex * 8 if fcf_da_capex else None, bundle.length)),
        "MCAP/FCF <= 8": _format_decimal(
            on_a_years_flow(
                safe_multiply(_v(fm_data, "market_cap"), conversion_multiplier) / fcf_da_capex
                if _v(fm_data, "market_cap") and fcf_da_capex
                else None,
                bundle.length,
            )
        ),
        "EV/OI <= 7": _format_decimal(
            on_a_years_flow(
                ramy_enterprise_value / safe_multiply(_v(is_data, "operating_income"), conversion_multiplier)
                if ramy_enterprise_value and _v(is_data, "operating_income")
                else None,
                bundle.length,
            )
        ),
        "Market Cap": _format_large_number(safe_multiply(_v(fm_data, "market_cap"), conversion_multiplier)),
        "Enterprise Value": _format_large_number(safe_multiply(_v(fm_data, "enterprise_value"), conversion_multiplier)),
        "Ramy Enterprise Value": _format_large_number(ramy_enterprise_value),
        "Revenue": _format_large_number(safe_multiply(_v(is_data, "revenue"), conversion_multiplier)),
        "Gross Profit Ratio": f"{_v(is_data, 'gross_profit_ratio') * 100:.2f}%" if _v(is_data, "gross_profit_ratio") is not None else "N/A",
        "Operating Income Ratio": f"{_v(is_data, 'operating_income_ratio') * 100:.2f}%" if _v(is_data, "operating_income_ratio") is not None else "N/A",
        "Revenue Growth Rate": f"{revenue_growth_rate:.2f}%" if revenue_growth_rate is not None else "N/A",
        "ROE": f"{_v(fm_data, 'return_on_equity') * 100:.2f}%" if _v(fm_data, "return_on_equity") is not None else "N/A",
        "ROA": f"{_v(fm_data, 'return_on_tangible_assets') * 100:.2f}%" if _v(fm_data, "return_on_tangible_assets") is not None else "N/A",
        # The returns on capital are a year's: one period's operating income or
        # free cash flow, annualized like the limit prices, over the capital
        # employed on its fiscal date - a balance, not earned over the period.
        "ROCE": (
            _format_percentage(annualized(safe_multiply(_v(is_data, "operating_income"), conversion_multiplier) / _capital_employed(bs_data, conversion_multiplier) * 100, bundle.length))
            if _v(is_data, "operating_income") is not None and _capital_employed(bs_data, conversion_multiplier) is not None
            else "N/A"
        ),
        "ROCE (ex cash)": (
            _format_percentage(
                annualized(
                    safe_multiply(_v(is_data, "operating_income"), conversion_multiplier)
                    / (
                        (
                            safe_multiply(_v(bs_data, "total_assets"), conversion_multiplier)
                            - safe_multiply(_v(bs_data, "cash_and_short_term_investments") or 0, conversion_multiplier)
                        )
                        - safe_multiply(_v(bs_data, "total_current_liabilities"), conversion_multiplier)
                    )
                    * 100,
                    bundle.length,
                )
            )
            if _v(is_data, "operating_income") is not None
            and _v(bs_data, "total_assets") is not None
            and _v(bs_data, "total_current_liabilities") is not None
            and (
                safe_multiply(_v(bs_data, "total_assets"), conversion_multiplier)
                - safe_multiply(_v(bs_data, "cash_and_short_term_investments") or 0, conversion_multiplier)
                - safe_multiply(_v(bs_data, "total_current_liabilities"), conversion_multiplier)
            )
            > 0
            else "N/A"
        ),
        "FCFROCE D&A & capex": (
            _format_percentage(
                annualized(
                    (
                        safe_multiply(_v(cf_data, "operating_cash_flow"), conversion_multiplier)
                        - (
                            abs(safe_multiply(_v(cf_data, "depreciation_and_amortization") or 0, conversion_multiplier))
                            + abs(safe_multiply(_v(cf_data, "capital_expenditure") or 0, conversion_multiplier))
                        )
                        / 2
                    )
                    / _capital_employed(bs_data, conversion_multiplier)
                    * 100,
                    bundle.length,
                )
            )
            if _v(cf_data, "operating_cash_flow")
            and _v(cf_data, "depreciation_and_amortization") is not None
            and _capital_employed(bs_data, conversion_multiplier) is not None
            else "N/A"
        ),
        "FCFROCE D&A & capex (ex cash)": (
            _format_percentage(
                annualized(
                    (
                        safe_multiply(_v(cf_data, "operating_cash_flow"), conversion_multiplier)
                        - (
                            abs(safe_multiply(_v(cf_data, "depreciation_and_amortization") or 0, conversion_multiplier))
                            + abs(safe_multiply(_v(cf_data, "capital_expenditure") or 0, conversion_multiplier))
                        )
                        / 2
                    )
                    / (
                        (
                            safe_multiply(_v(bs_data, "total_assets"), conversion_multiplier)
                            - safe_multiply(_v(bs_data, "cash_and_short_term_investments") or 0, conversion_multiplier)
                        )
                        - safe_multiply(_v(bs_data, "total_current_liabilities"), conversion_multiplier)
                    )
                    * 100,
                    bundle.length,
                )
            )
            if _v(cf_data, "operating_cash_flow")
            and _v(cf_data, "depreciation_and_amortization") is not None
            and _v(bs_data, "total_assets")
            and _v(bs_data, "total_current_liabilities")
            and (
                safe_multiply(_v(bs_data, "total_assets"), conversion_multiplier)
                - safe_multiply(_v(bs_data, "cash_and_short_term_investments") or 0, conversion_multiplier)
                - safe_multiply(_v(bs_data, "total_current_liabilities"), conversion_multiplier)
            )
            > 0
            else "N/A"
        ),
        "Gross Profit": _format_large_number(safe_multiply(_v(is_data, "gross_profit"), conversion_multiplier)),
        "Operating Income": _format_large_number(safe_multiply(_v(is_data, "operating_income"), conversion_multiplier)),
        "Operating Expenses": _format_large_number(safe_multiply(_v(is_data, "operating_expenses"), conversion_multiplier)),
        "Oper Inc. growth rate": f"{operating_income_growth_rate:.2f}%" if operating_income_growth_rate is not None else "N/A",
        "Net Income": _format_large_number(safe_multiply(_v(is_data, "net_income"), conversion_multiplier)),
        "Ramy FCF D&A": (
            _format_large_number(
                safe_multiply(_v(cf_data, "operating_cash_flow"), conversion_multiplier)
                - abs(safe_multiply(_v(cf_data, "depreciation_and_amortization"), conversion_multiplier))
            )
            if _v(cf_data, "operating_cash_flow") is not None and _v(cf_data, "depreciation_and_amortization") is not None
            else "N/A"
        ),
        "Ramy FCF Capex": (
            _format_large_number(
                safe_multiply(_v(cf_data, "operating_cash_flow"), conversion_multiplier)
                - abs(safe_multiply(_v(cf_data, "capital_expenditure") or 0, conversion_multiplier))
            )
            if _v(cf_data, "operating_cash_flow") is not None
            else "N/A"
        ),
        "Goodwill": _format_large_number(safe_multiply(_v(bs_data, "goodwill") or 0, conversion_multiplier)),
        "Capex": _format_large_number(safe_multiply(_v(cf_data, "capital_expenditure") or 0, conversion_multiplier)),
        "D&A": _format_large_number(safe_multiply(_v(cf_data, "depreciation_and_amortization"), conversion_multiplier)),
        "Retained Earnings": _format_large_number(safe_multiply(_v(bs_data, "retained_earnings") or 0, conversion_multiplier)),
        "Cap Empl": (
            _format_large_number(
                safe_multiply(_v(bs_data, "total_assets"), conversion_multiplier)
                - safe_multiply(_v(bs_data, "total_current_liabilities"), conversion_multiplier)
            )
            if _v(bs_data, "total_assets") is not None and _v(bs_data, "total_current_liabilities") is not None
            else "N/A"
        ),
        "Working Capital": _format_large_number(
            safe_multiply(
                _v(bs_data, "total_current_assets") - _v(bs_data, "total_current_liabilities")
                if _v(bs_data, "total_current_assets") is not None and _v(bs_data, "total_current_liabilities") is not None
                else None,
                conversion_multiplier,
            )
        ),
        "Total Assets": _format_large_number(safe_multiply(_v(bs_data, "total_assets"), conversion_multiplier)),
        "Current Assets": _format_large_number(safe_multiply(_v(bs_data, "total_current_assets"), conversion_multiplier)),
        "Cash & Invest": _format_large_number(safe_multiply(_v(bs_data, "cash_and_short_term_investments") or 0, conversion_multiplier)),
        "Cash & Equivalents": _format_large_number(safe_multiply(_v(bs_data, "cash_and_cash_equivalents") or 0, conversion_multiplier)),
        "Current Liab": _format_large_number(safe_multiply(_v(bs_data, "total_current_liabilities"), conversion_multiplier)),
        "Short Term Debt": _format_large_number(safe_multiply(_v(bs_data, "short_term_debt") or 0, conversion_multiplier)),
        "Long Term Debt": _format_large_number(safe_multiply(_v(bs_data, "long_term_debt") or 0, conversion_multiplier)),
        "Total Liab": _format_large_number(safe_multiply(_v(bs_data, "total_liabilities"), conversion_multiplier)),
        "Dividend Paid": _format_large_number(safe_multiply(_v(cf_data, "dividends_paid") or 0, conversion_multiplier)),
        "Operating Cash Flow": _format_large_number(safe_multiply(_v(cf_data, "operating_cash_flow"), conversion_multiplier)),
        "Tangible Book Per Share": (
            safe_multiply(_v(fm_data, "tangible_book_value_per_share"), conversion_multiplier)
            if _v(fm_data, "tangible_book_value_per_share")
            else "N/A"
        ),
        "Net Cash per Share": _format_decimal(
            (
                safe_multiply(_v(bs_data, "cash_and_short_term_investments") or 0, conversion_multiplier)
                - safe_multiply(_v(bs_data, "total_liabilities"), conversion_multiplier)
            )
            / _v(is_data, "weighted_average_shs_out_dil")
            if _v(bs_data, "cash_and_short_term_investments") and _v(bs_data, "total_liabilities") and _v(is_data, "weighted_average_shs_out_dil")
            else None
        ),
        "FCF Yield": f"{_v(fm_data, 'free_cash_flow_yield') * 100:.2f}%" if _v(fm_data, "free_cash_flow_yield") is not None else "N/A",
        "Shares Outstanding": _format_large_number(_v(is_data, "weighted_average_shs_out_dil")),
        "DE Ratio": _v(fm_data, "debt_to_equity") if _v(fm_data, "debt_to_equity") else "N/A",
        "Interest Coverage": _v(fm_data, "interest_coverage") if _v(fm_data, "interest_coverage") else "N/A",
        "Interest Expense": _format_large_number(safe_multiply(_v(is_data, "interest_expense") or 0, conversion_multiplier)),
        "Liabilities to Equity": _format_decimal(
            safe_multiply(_v(bs_data, "total_liabilities"), conversion_multiplier) / safe_multiply(_v(bs_data, "total_equity"), conversion_multiplier)
            if _v(bs_data, "total_liabilities") and _v(bs_data, "total_equity")
            else None
        ),
        "WACC": f"{_v(bs_data, 'wacc') * 100:.2f}%" if _v(bs_data, "wacc") is not None else "N/A",
    }

    return result


# ---------------------------------------------------------- interim periods
#
# Every interim report is stored as a "quarter", and not every one is: most
# Hong Kong companies report halves. Which it is the statements don't say, so
# it is told from the dates - a report three months after the one before it
# covers a quarter, six months after it a half.

# 89 to 92 days, and a 52/53-week year's 12- and 14-week quarters.
QUARTER_DAYS = range(80, 104)
# 181 to 184 days, and 26- or 27-week halves.
HALF_DAYS = range(170, 196)
_MONTHS_IN_WORDS = {3: "three", 6: "six"}


def _months_apart(earlier: Date, later: Date) -> int | None:
    """3 or 6 when two fiscal dates are a quarter or a half apart; None for anything else."""
    days = (later - earlier).days
    return 3 if days in QUARTER_DAYS else 6 if days in HALF_DAYS else None


def interim_lengths(fiscal_dates) -> dict[Date, PeriodLength]:
    """
    How many months each of a company's interim reports covers, by fiscal date.
    Pass every date it has, not only those on show: the first on show is told
    by the one before it.

    By the report before it, first - a period runs from the last one's end to
    its own. Where there is none before it, or it is further back than a half -
    reports missing between, or a fiscal year moved - by the report after it.
    Failing both, by how far apart the company's reports mostly are; and with
    no two of them a quarter or a half apart, there is no telling.

    A quarter whose predecessor is missing from the data reads as a half, six
    months after the one before. Dates cannot tell the two apart - across the
    stored companies such gaps among quarters are as often one as the other -
    so the gap is taken as it is, and the workings say what it was.
    """
    days = sorted(set(fiscal_dates))
    apart = [_months_apart(earlier, later) for earlier, later in zip(days, days[1:])]
    counted = Counter(months for months in apart if months)
    usual = counted.most_common(1)[0][0] if counted else None

    lengths = {}
    for index, day in enumerate(days):
        before = days[index - 1] if index > 0 else None
        after = days[index + 1] if index + 1 < len(days) else None
        since = apart[index - 1] if before else None
        until = apart[index] if after else None
        if since:
            lengths[day] = PeriodLength(since, f"{_MONTHS_IN_WORDS[since].capitalize()} months after the report before it, {before:%-d %b %Y}")
        elif until:
            why = "it is the first stored" if before is None else f"the one before it is {(day - before).days} days back"
            lengths[day] = PeriodLength(
                until, f"{_MONTHS_IN_WORDS[until].capitalize()} months before the report after it, {after:%-d %b %Y}: {why}"
            )
        elif usual:
            lengths[day] = PeriodLength(usual, f"No report a quarter or a half either side of it; most of the company's are {_MONTHS_IN_WORDS[usual]} months apart")
        else:
            lengths[day] = PeriodLength(None)
    return lengths


def _is_interim(bundle: StatementBundle) -> bool:
    statement = bundle.income_statement or bundle.balance_sheet or bundle.cash_flow or bundle.financial_metrics
    return statement.period != "annual"


def bundles_in_range(
    income_statements: list[IncomeStatement],
    balance_sheets: list[BalanceSheet],
    cash_flows: list[CashFlowStatement],
    financial_metrics: list[FinancialMetrics],
    from_date: Date | None,
    to_date: Date | None,
) -> list[StatementBundle]:
    """
    One bundle per fiscal date in ANY of the 4 inputs, ascending, within the
    range - each interim one with how long a period it covers, told from every
    date in the inputs, in the range or not.
    """
    data_by_date: dict[Date, StatementBundle] = {}

    def bundle_for(fiscal_date: Date) -> StatementBundle:
        return data_by_date.setdefault(fiscal_date, StatementBundle())

    for statement in income_statements:
        bundle_for(statement.fiscal_date).income_statement = statement
    for statement in balance_sheets:
        bundle_for(statement.fiscal_date).balance_sheet = statement
    for statement in cash_flows:
        bundle_for(statement.fiscal_date).cash_flow = statement
    for statement in financial_metrics:
        bundle_for(statement.fiscal_date).financial_metrics = statement

    interim = [fiscal_date for fiscal_date, bundle in data_by_date.items() if _is_interim(bundle)]
    for fiscal_date, length in interim_lengths(interim).items():
        data_by_date[fiscal_date].length = length

    return [
        data_by_date[fiscal_date]
        for fiscal_date in sorted(data_by_date)
        if not (from_date and fiscal_date < from_date) and not (to_date and fiscal_date > to_date)
    ]


def build_consolidated_rows(
    income_statements: list[IncomeStatement],
    balance_sheets: list[BalanceSheet],
    cash_flows: list[CashFlowStatement],
    financial_metrics: list[FinancialMetrics],
    from_date: Date | None = None,
    to_date: Date | None = None,
    conversion_multiplier: float | None = None,
) -> list[dict]:
    """
    One row per fiscal date that appears in ANY of the 4 inputs (a date isn't
    dropped just because, say, the cash flow statement for it hasn't been
    ingested yet - that date's cash-flow-derived fields just come back "N/A").
    Pure function: no DB access, so every edge case here is unit-testable.
    """
    results: list[dict] = []
    for bundle in bundles_in_range(income_statements, balance_sheets, cash_flows, financial_metrics, from_date, to_date):
        results.append(calculate_row(bundle, results, conversion_multiplier))
    return results


# ------------------------------------------------------------- limit prices
#
# The three "Limit Price" rows are the investor's cheap-price targets, which the
# page compares with today's price. The table's figures are rounded to two
# decimals, which is too coarse to compare with - a 0.19 limit price is anywhere
# from 0.185 to 0.195, a 5% spread - so these are the same formulas at full
# precision. They are also in the currency each figure was REPORTED in, with no
# currency multiplier: a price quoted in another currency is converted to meet
# them, and the multiplier would cancel out of the comparison anyway.
#
# An interim period's are annualized, as the table's are: a quarter's cash flow
# or operating income is a quarter of what the formulas multiply, and compared
# as it is every stock would look four times as dear.

LIMIT_PRICE_COLUMNS = ("Limit Price FCF DAxCapex", "Limit Price OI MCAP", "Limit Price OI EV")


@dataclass(frozen=True, slots=True)
class LimitPrice:
    """
    One limit price at full precision, in the currency of the statement its
    money came from - annualized, from an interim period of `length`.
    """

    value: float | None
    currency: str | None
    length: PeriodLength = A_YEAR


def limit_prices(bundle: StatementBundle) -> dict[str, LimitPrice]:
    """
    A fiscal date's three limit prices, keyed by column. The FCF limit is built
    from the cash flow statement and the other two from operating income, so
    each takes that statement's currency - the two can differ in a provider's
    data, and a price converted into the wrong one would be wrong by the rate.
    """
    is_data, cf_data, fm_data = bundle.income_statement, bundle.cash_flow, bundle.financial_metrics
    bs_data = bundle.balance_sheet
    income_currency, length = _v(is_data, "currency"), bundle.length

    def limit(value, currency):
        return LimitPrice(annualized(value, length), currency, length)

    return {
        "Limit Price FCF DAxCapex": limit(_limit_price_fcf_da_capex(cf_data, is_data, 1.0), _v(cf_data, "currency")),
        "Limit Price OI MCAP": limit(_limit_price_oi_mcap(fm_data, is_data, 1.0), income_currency),
        # Annualized in the formula itself, its operating income alone.
        "Limit Price OI EV": LimitPrice(_limit_price_oi_ev(bs_data, is_data, 1.0, length), income_currency, length),
    }


def build_limit_prices(
    income_statements: list[IncomeStatement],
    balance_sheets: list[BalanceSheet],
    cash_flows: list[CashFlowStatement],
    financial_metrics: list[FinancialMetrics],
    from_date: Date | None = None,
    to_date: Date | None = None,
) -> dict[str, dict[str, LimitPrice]]:
    """{fiscal date as the table shows it -> its limit prices}, for the dates `build_consolidated_rows` returns."""
    bundles = bundles_in_range(income_statements, balance_sheets, cash_flows, financial_metrics, from_date, to_date)
    return {
        (bundle.income_statement or bundle.balance_sheet or bundle.cash_flow or bundle.financial_metrics)
        .fiscal_date.strftime("%Y-%m-%d"): limit_prices(bundle)
        for bundle in bundles
    }


# ------------------------------------------------------- today's market cap
#
# Beside the price box: what the company is worth at the box's price. The
# price times the diluted share count the limit prices divide by - so it meets
# the Limit Market Cap rows the way the price meets the limit prices - in the
# currency the box shows the price in.


@dataclass(frozen=True, slots=True)
class MarketCap:
    """A price, in `currency`, times `shares` - the diluted weighted average for the period ending `fiscal_date`."""

    value: float
    currency: str | None
    shares: float
    fiscal_date: Date


def todays_market_cap(price: float | None, currency: str | None, income_statements: list[IncomeStatement]) -> MarketCap | None:
    """
    `price`, in `currency`, as a market cap: times the diluted share count of
    the latest income statement that has one. None without a price, or without
    any share count to multiply it by.
    """
    if price is None:
        return None
    latest = max(
        (statement for statement in income_statements if statement.weighted_average_shs_out_dil),
        key=lambda statement: statement.fiscal_date,
        default=None,
    )
    if latest is None:
        return None
    shares = latest.weighted_average_shs_out_dil
    return MarketCap(price * shares, currency, shares, latest.fiscal_date)
