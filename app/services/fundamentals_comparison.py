"""
Compare Fundamentals: up to four of Consolidated Analysis' figures for two
companies, each over a window of its own - Apple's 2011 to 2016 beside Lever
Style's 2021 to 2026 - read against each other by how far each grew from where
its window began.

Pure functions over already-fetched statements, like the engine they borrow
from, so every figure here can be tested without a database.

THE FIGURES ARE THE TABLE'S. Each metric is one of Consolidated Analysis' rows,
worked out by the same formula but kept as a number: the table rounds to two
decimals and a suffix ("108.25B"), which is too coarse to divide by.
tests/test_fundamentals_comparison.py checks every metric against the table's
own row, so the two cannot drift. The two growth rates are left out: each is
measured from the row before, which a window's first date does not have.

AN AMOUNT IS CHARTED BY ITS GROWTH, A RATIO AS ITSELF. Revenue or capex is
compared by how far it grew. A margin, a return or a multiple is a ratio
already, and its growth reads as something it is not: ROCE going from 10% to
14% is four points better, not "40% growth". So a ratio's line is the ratio,
on an axis of percent or of times, and how far a figure is from the first in
the window is the difference - +4.0 pts, or +5.00 on a PE. A ratio needs no
first figure above zero either: a negative margin is still a margin, and is
drawn. Everything below about growth is about amounts.

GROWTH IS MEASURED FROM THE FIRST FIGURE IN THE WINDOW: value / first - 1. It
needs a first figure on the right side of zero. A company that starts with a
loss has no growth to measure from - the arithmetic would call a loss shrinking
from 10 to 5 a fall of 50%, and a swing from -10 to +5 a fall of 150% - so it
gets no line, and the page says why; its figures are still in the table. A
payment out - capex, dividends - is reported as a negative number, so for those
the first figure has to be below zero, and growth is the payment's: capex going
from -10 to -20 is +100%. After the first figure anything goes: a profit that
turns into a loss is a fall of more than 100%, which is what it is.

A METRIC MISSING FROM THE FIRST DATE is measured from its first figure instead,
and flagged - the same rule Compare Stocks has for a ticker listed late.

THE TWO WINDOWS SHARE AN AXIS OF ELAPSED TIME, not of dates: years (or
quarters) since each window's first fiscal date, worked out from the days
between rather than by counting columns, so a year missing from the middle of
one company's history leaves a gap instead of sliding everything after it one
place to the left. Two dates that land on the same place - a company that moved
its year end - keep the later one on the chart; the table shows both.

Each company's figures are in the currency it reports in. Growth is a ratio of
two figures in the same currency, so it needs no conversion, and none is made -
a company reporting in a currency that fell against the dollar grew by the
figures it filed, not by what they would have bought. The ratios have no
currency at all.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from app.services.consolidated_analysis import (
    StatementBundle,
    _capital_employed,
    _format_decimal,
    _format_large_number,
    _format_percentage,
    _ramy_enterprise_value,
    _v,
)

MAX_METRICS = 4

# Annual or quarterly: how long one step along the axis is, in days.
PERIOD_DAYS = {"annual": 365.25, "quarter": 365.25 / 4}
PERIOD_UNITS = {"annual": "Year", "quarter": "Quarter"}


def _number(value) -> float | None:
    return None if value is None else float(value)


def _when(statement, read: Callable) -> float | None:
    """`read(statement)` as a float, or None when the statement itself is missing."""
    return None if statement is None else _number(read(statement))


def _or_zero(statement, attr: str) -> float | None:
    """
    The table's `or 0` rows - Goodwill, Capex, Dividend Paid and the like show
    0 for a figure the statement leaves empty. Kept, so the two pages agree;
    but a statement that is MISSING is no figure at all here, where the table
    shows 0 for that too, because a 0 would be charted as a collapse.
    """
    return _when(statement, lambda s: _v(s, attr) or 0)


def _ramy_fcf_da(b: StatementBundle) -> float | None:
    ocf, da = _v(b.cash_flow, "operating_cash_flow"), _v(b.cash_flow, "depreciation_and_amortization")
    return None if ocf is None or da is None else float(ocf) - abs(float(da))


def _ramy_fcf_capex(b: StatementBundle) -> float | None:
    ocf = _v(b.cash_flow, "operating_cash_flow")
    return None if ocf is None else float(ocf) - abs(float(_v(b.cash_flow, "capital_expenditure") or 0))


def _difference(b: StatementBundle, first: str, second: str) -> float | None:
    left, right = _v(b.balance_sheet, first), _v(b.balance_sheet, second)
    return None if left is None or right is None else float(left) - float(right)


def _price(b: StatementBundle) -> float | None:
    market_cap, shares = _v(b.financial_metrics, "market_cap"), _v(b.income_statement, "weighted_average_shs_out_dil")
    return float(market_cap) / float(shares) if market_cap and shares else None


def _net_cash_per_share(b: StatementBundle) -> float | None:
    cash = _v(b.balance_sheet, "cash_and_short_term_investments")
    liabilities = _v(b.balance_sheet, "total_liabilities")
    shares = _v(b.income_statement, "weighted_average_shs_out_dil")
    if not (cash and liabilities and shares):
        return None
    return (float(cash) - float(liabilities)) / float(shares)


# The ratios. Each mirrors its row's arithmetic and its conditions, zeros
# included, so a figure the table shows as N/A is no figure here either.


def _fraction(statement, attr: str) -> float | None:
    """A ratio stored as a fraction (0.15) as the percentage the table shows (15)."""
    value = _v(statement, attr)
    return None if value is None else float(value) * 100


def _reported(statement, attr: str) -> float | None:
    """A multiple as the provider reports it. The table shows N/A for a zero, so this does too."""
    return _number(_v(statement, attr) or None)


def _quotient(numerator, denominator) -> float | None:
    """The table's `a / b if a and b`: no figure when either is missing or zero."""
    return float(numerator) / float(denominator) if numerator and denominator else None


def _capital_employed_ex_cash(bs) -> float | None:
    """Assets less cash and short-term investments, less current liabilities - above zero, or no figure."""
    assets, current = _v(bs, "total_assets"), _v(bs, "total_current_liabilities")
    if assets is None or current is None:
        return None
    capital = (float(assets) - float(_v(bs, "cash_and_short_term_investments") or 0)) - float(current)
    return capital if capital > 0 else None


def _fcf_da_capex(cf) -> float | None:
    """Operating cash flow less the average of D&A and capex: the FCF the FCFROCE and MCAP/FCF rows divide."""
    ocf, da = _v(cf, "operating_cash_flow"), _v(cf, "depreciation_and_amortization")
    if ocf is None or da is None:
        return None
    return float(ocf) - (abs(float(da)) + abs(float(_v(cf, "capital_expenditure") or 0))) / 2


def _roce(b: StatementBundle) -> float | None:
    income, capital = _v(b.income_statement, "operating_income"), _capital_employed(b.balance_sheet, 1.0)
    return None if income is None or capital is None else float(income) / capital * 100


def _roce_ex_cash(b: StatementBundle) -> float | None:
    income, capital = _v(b.income_statement, "operating_income"), _capital_employed_ex_cash(b.balance_sheet)
    return None if income is None or capital is None else float(income) / capital * 100


def _fcfroce(b: StatementBundle) -> float | None:
    fcf, capital = _fcf_da_capex(b.cash_flow), _capital_employed(b.balance_sheet, 1.0)
    if fcf is None or capital is None or not _v(b.cash_flow, "operating_cash_flow"):
        return None
    return fcf / capital * 100


def _fcfroce_ex_cash(b: StatementBundle) -> float | None:
    fcf, capital = _fcf_da_capex(b.cash_flow), _capital_employed_ex_cash(b.balance_sheet)
    if (
        fcf is None
        or capital is None
        or not (_v(b.cash_flow, "operating_cash_flow") and _v(b.balance_sheet, "total_assets") and _v(b.balance_sheet, "total_current_liabilities"))
    ):
        return None
    return fcf / capital * 100


@dataclass(frozen=True, slots=True)
class Metric:
    """One of Consolidated Analysis' rows, as a number."""

    key: str  # what the address bar carries
    name: str  # the row's name on Consolidated Analysis
    group: str  # the statement it comes from, for the picker
    value: Callable[[StatementBundle], float | None]
    # Reported as a negative number - a payment out - so growth is measured on
    # how much is paid (see the module docstring).
    outflow: bool = False
    # Per share, so shown to two decimals rather than as 1.23B.
    per_share: bool = False
    # In the reporting currency - all but the share count and the ratios.
    monetary: bool = True
    # A ratio, drawn as itself rather than by its growth (see the module
    # docstring): "percent" for a margin, a return or a yield, "multiple" for
    # a PE or a leverage ratio. None for an amount.
    ratio: str | None = None

    def format(self, value: float | None) -> str:
        if self.ratio == "percent":
            return _format_percentage(value)
        return (_format_decimal if self.per_share or self.ratio == "multiple" else _format_large_number)(value)

    def format_change(self, change: float) -> str:
        """How far a figure is from the first: +40.0% for an amount, +4.0 pts for a percentage, +5.00 for a multiple."""
        sign = "+" if change > 0 else ""
        if self.ratio == "percent":
            return f"{sign}{change:,.1f} pts"
        if self.ratio == "multiple":
            return f"{sign}{change:,.2f}"
        return f"{sign}{change:,.1f}%"


def _percent(key: str, name: str, group: str, value: Callable[[StatementBundle], float | None]) -> Metric:
    return Metric(key, name, group, value, monetary=False, ratio="percent")


def _multiple(key: str, name: str, group: str, value: Callable[[StatementBundle], float | None]) -> Metric:
    return Metric(key, name, group, value, monetary=False, ratio="multiple")


METRICS: tuple[Metric, ...] = (
    Metric("revenue", "Revenue", "Income statement", lambda b: _when(b.income_statement, lambda s: s.revenue)),
    Metric("gross_profit", "Gross Profit", "Income statement", lambda b: _when(b.income_statement, lambda s: s.gross_profit)),
    Metric("operating_income", "Operating Income", "Income statement", lambda b: _when(b.income_statement, lambda s: s.operating_income)),
    Metric("operating_expenses", "Operating Expenses", "Income statement", lambda b: _when(b.income_statement, lambda s: s.operating_expenses)),
    Metric("net_income", "Net Income", "Income statement", lambda b: _when(b.income_statement, lambda s: s.net_income)),
    Metric("interest_expense", "Interest Expense", "Income statement", lambda b: _or_zero(b.income_statement, "interest_expense")),
    Metric("operating_cash_flow", "Operating Cash Flow", "Cash flow", lambda b: _when(b.cash_flow, lambda s: s.operating_cash_flow)),
    Metric("ramy_fcf_da", "Ramy FCF D&A", "Cash flow", _ramy_fcf_da),
    Metric("ramy_fcf_capex", "Ramy FCF Capex", "Cash flow", _ramy_fcf_capex),
    Metric("capex", "Capex", "Cash flow", lambda b: _or_zero(b.cash_flow, "capital_expenditure"), outflow=True),
    Metric("da", "D&A", "Cash flow", lambda b: _when(b.cash_flow, lambda s: s.depreciation_and_amortization)),
    Metric("dividend_paid", "Dividend Paid", "Cash flow", lambda b: _or_zero(b.cash_flow, "dividends_paid"), outflow=True),
    Metric("total_assets", "Total Assets", "Balance sheet", lambda b: _when(b.balance_sheet, lambda s: s.total_assets)),
    Metric("current_assets", "Current Assets", "Balance sheet", lambda b: _when(b.balance_sheet, lambda s: s.total_current_assets)),
    Metric("cash_invest", "Cash & Invest", "Balance sheet", lambda b: _or_zero(b.balance_sheet, "cash_and_short_term_investments")),
    Metric("cash_equivalents", "Cash & Equivalents", "Balance sheet", lambda b: _or_zero(b.balance_sheet, "cash_and_cash_equivalents")),
    Metric("cap_empl", "Cap Empl", "Balance sheet", lambda b: _difference(b, "total_assets", "total_current_liabilities")),
    Metric("working_capital", "Working Capital", "Balance sheet", lambda b: _difference(b, "total_current_assets", "total_current_liabilities")),
    Metric("current_liab", "Current Liab", "Balance sheet", lambda b: _when(b.balance_sheet, lambda s: s.total_current_liabilities)),
    Metric("long_term_debt", "Long Term Debt", "Balance sheet", lambda b: _or_zero(b.balance_sheet, "long_term_debt")),
    Metric("short_term_debt", "Short Term Debt", "Balance sheet", lambda b: _or_zero(b.balance_sheet, "short_term_debt")),
    Metric("total_liab", "Total Liab", "Balance sheet", lambda b: _when(b.balance_sheet, lambda s: s.total_liabilities)),
    Metric("retained_earnings", "Retained Earnings", "Balance sheet", lambda b: _or_zero(b.balance_sheet, "retained_earnings")),
    Metric("goodwill", "Goodwill", "Balance sheet", lambda b: _or_zero(b.balance_sheet, "goodwill")),
    Metric("market_cap", "Market Cap", "Market and per share", lambda b: _when(b.financial_metrics, lambda s: s.market_cap)),
    Metric("enterprise_value", "Enterprise Value", "Market and per share", lambda b: _when(b.financial_metrics, lambda s: s.enterprise_value)),
    Metric(
        "ramy_enterprise_value",
        "Ramy Enterprise Value",
        "Market and per share",
        lambda b: _ramy_enterprise_value(b.financial_metrics, b.balance_sheet, 1.0),
    ),
    Metric("price", "Price", "Market and per share", _price, per_share=True),
    Metric(
        "tangible_book_per_share",
        "Tangible Book Per Share",
        "Market and per share",
        # The table shows N/A for a zero here, so this does too.
        lambda b: _number(_v(b.financial_metrics, "tangible_book_value_per_share") or None),
        per_share=True,
    ),
    Metric("net_cash_per_share", "Net Cash per Share", "Market and per share", _net_cash_per_share, per_share=True),
    Metric(
        "shares_outstanding",
        "Shares Outstanding",
        "Market and per share",
        lambda b: _when(b.income_statement, lambda s: s.weighted_average_shs_out_dil),
        monetary=False,
    ),
    _percent("gross_profit_ratio", "Gross Profit Ratio", "Margins and returns", lambda b: _fraction(b.income_statement, "gross_profit_ratio")),
    _percent("operating_income_ratio", "Operating Income Ratio", "Margins and returns", lambda b: _fraction(b.income_statement, "operating_income_ratio")),
    _percent("roe", "ROE", "Margins and returns", lambda b: _fraction(b.financial_metrics, "return_on_equity")),
    _percent("roa", "ROA", "Margins and returns", lambda b: _fraction(b.financial_metrics, "return_on_tangible_assets")),
    _percent("roce", "ROCE", "Margins and returns", _roce),
    _percent("roce_ex_cash", "ROCE (ex cash)", "Margins and returns", _roce_ex_cash),
    _percent("fcfroce", "FCFROCE D&A & capex", "Margins and returns", _fcfroce),
    _percent("fcfroce_ex_cash", "FCFROCE D&A & capex (ex cash)", "Margins and returns", _fcfroce_ex_cash),
    _multiple("pe", "PE", "Valuation", lambda b: _reported(b.financial_metrics, "pe_ratio")),
    _multiple(
        "ev_oi",
        "EV/OI <= 7",
        "Valuation",
        lambda b: _quotient(_ramy_enterprise_value(b.financial_metrics, b.balance_sheet, 1.0), _v(b.income_statement, "operating_income")),
    ),
    _multiple("mcap_fcf", "MCAP/FCF <= 8", "Valuation", lambda b: _quotient(_v(b.financial_metrics, "market_cap"), _fcf_da_capex(b.cash_flow))),
    _percent("fcf_yield", "FCF Yield", "Valuation", lambda b: _fraction(b.financial_metrics, "free_cash_flow_yield")),
    _multiple("de_ratio", "DE Ratio", "Debt and cost of capital", lambda b: _reported(b.financial_metrics, "debt_to_equity")),
    _multiple(
        "liabilities_to_equity",
        "Liabilities to Equity",
        "Debt and cost of capital",
        lambda b: _quotient(_v(b.balance_sheet, "total_liabilities"), _v(b.balance_sheet, "total_equity")),
    ),
    _multiple("interest_coverage", "Interest Coverage", "Debt and cost of capital", lambda b: _reported(b.financial_metrics, "interest_coverage")),
    _percent("wacc", "WACC", "Debt and cost of capital", lambda b: _fraction(b.balance_sheet, "wacc")),
)

METRICS_BY_KEY = {metric.key: metric for metric in METRICS}

# What the page opens on.
DEFAULT_METRICS = ("revenue", "operating_income", "operating_cash_flow", "net_income")


def metric_groups() -> list[tuple[str, list[Metric]]]:
    """The metrics under their statements, in the order the picker lists them."""
    groups: dict[str, list[Metric]] = {}
    for metric in METRICS:
        groups.setdefault(metric.group, []).append(metric)
    return list(groups.items())


def parse_metrics(raw: str | None) -> list[Metric]:
    """The metrics a comma-separated list of keys names, in its order: unknown keys and repeats dropped, four at most."""
    chosen: list[Metric] = []
    for key in (raw or "").split(","):
        metric = METRICS_BY_KEY.get(key.strip())
        if metric is not None and metric not in chosen:
            chosen.append(metric)
    return chosen[:MAX_METRICS]


def bundle_date(bundle: StatementBundle) -> date:
    return (bundle.income_statement or bundle.balance_sheet or bundle.cash_flow or bundle.financial_metrics).fiscal_date


def period_offsets(dates: list[date], period: str) -> list[int]:
    """How many years (or quarters) after the first date each date falls, to the nearest one."""
    if not dates:
        return []
    step = PERIOD_DAYS.get(period, PERIOD_DAYS["annual"])
    return [round((day - dates[0]).days / step) for day in dates]


@dataclass(frozen=True, slots=True)
class Point:
    fiscal_date: date
    offset: int
    value: float | None
    # How far the figure is from the series' first: percent growth for an
    # amount, the difference for a ratio. None without one to measure from.
    change: float | None

    def y(self, metric: Metric) -> float | None:
        """Where the chart draws the point: an amount's growth, or the ratio itself."""
        if self.change is None:
            return None
        return self.value if metric.ratio else self.change


@dataclass(frozen=True, slots=True)
class Series:
    """One metric for one company across its window."""

    metric: Metric
    points: tuple[Point, ...]
    # The figure each change is measured from: the first in the window that has one.
    base: Point | None
    # Why there is no line, when there is none: "empty" (no figure anywhere
    # in the window) or "sign" (an amount whose first figure is zero, or on
    # the wrong side of it - a loss, or a payment out that was not one).
    unmeasured: str | None = None

    @property
    def starts_late(self) -> bool:
        return self.base is not None and self.base is not self.points[0]

    @property
    def last(self) -> Point | None:
        """The last point with a change figure - where the line ends."""
        return next((point for point in reversed(self.points) if point.change is not None), None)


def _change(metric: Metric, value: float | None, base: float) -> float | None:
    if value is None:
        return None
    return value - base if metric.ratio else (value / base - 1) * 100


def measure(metric: Metric, bundles: list[StatementBundle], offsets: list[int]) -> Series:
    """`metric` across `bundles` (ascending), with how far each figure is from the first."""
    values = [metric.value(bundle) for bundle in bundles]
    base_index = next((i for i, value in enumerate(values) if value is not None), None)
    base = values[base_index] if base_index is not None else None

    unmeasured = None
    if base is None:
        unmeasured = "empty"
    elif not metric.ratio and ((base >= 0) if metric.outflow else (base <= 0)):
        unmeasured = "sign"

    points = tuple(
        Point(
            fiscal_date=bundle_date(bundle),
            offset=offset,
            value=value,
            change=_change(metric, value, base) if unmeasured is None else None,
        )
        for bundle, value, offset in zip(bundles, values, offsets)
    )
    return Series(
        metric=metric,
        points=points,
        base=points[base_index] if base_index is not None else None,
        unmeasured=unmeasured,
    )


@dataclass(frozen=True, slots=True)
class Window:
    """One company's side of the comparison: its fiscal dates, and every chosen metric across them."""

    dates: tuple[date, ...]
    offsets: tuple[int, ...]
    series: tuple[Series, ...]
    currency: str | None

    @property
    def span(self) -> int:
        """How far along the axis the window reaches."""
        return self.offsets[-1] if self.offsets else 0


def statements_currency(bundles: list[StatementBundle]) -> str | None:
    """The currency the figures are reported in: the latest statement's that says."""
    for bundle in reversed(bundles):
        for statement in (bundle.income_statement, bundle.cash_flow, bundle.balance_sheet):
            if statement is not None and statement.currency:
                return statement.currency
    return None


def build_window(bundles: list[StatementBundle], metrics: list[Metric], period: str) -> Window:
    dates = [bundle_date(bundle) for bundle in bundles]
    offsets = period_offsets(dates, period)
    return Window(
        dates=tuple(dates),
        offsets=tuple(offsets),
        series=tuple(measure(metric, bundles, offsets) for metric in metrics),
        currency=statements_currency(bundles),
    )


def chart_values(series: Series, span: int) -> list[dict | None]:
    """
    The series as one chart line: a slot per step from 0 to `span`, holding
    what the tooltip shows for that step, or None where the company has no
    figure. The later of two dates landing on one step wins (see the module
    docstring).
    """
    slots: list[dict | None] = [None] * (span + 1)
    for point in series.points:
        y = point.y(series.metric)
        if y is None or point.offset > span:
            continue
        slots[point.offset] = {
            "y": round(y, 3),
            "value": series.metric.format(point.value),
            "date": point.fiscal_date.isoformat(),
        }
    return slots
