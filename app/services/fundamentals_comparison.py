"""
Compare Fundamentals: up to four of Consolidated Analysis' figures for two
companies, each over a window of its own - Apple's 2011 to 2016 beside Lever
Style's 2021 to 2026 - read against each other by how far each grew from where
its window began.

Pure functions over already-fetched statements, like the engine they borrow
from, so every figure here can be tested without a database.

THE FIGURES ARE THE TABLE'S. Each metric is one of Consolidated Analysis' rows,
worked out by the same formula but kept as a number: the table rounds to two
decimals and a suffix ("108.25B"), which is too coarse to divide by. Only rows
whose growth means something are offered - amounts, per-share figures and the
share count. A margin or a return is already a ratio, and "ROCE grew 40%" from
10% to 14% reads as something it is not. tests/test_fundamentals_comparison.py
checks every metric against the table's own row, so the two cannot drift.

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
figures it filed, not by what they would have bought.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from app.services.consolidated_analysis import (
    StatementBundle,
    _format_decimal,
    _format_large_number,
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
    # In the reporting currency - all but the share count.
    monetary: bool = True

    def format(self, value: float | None) -> str:
        return (_format_decimal if self.per_share else _format_large_number)(value)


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
    Metric("total_liab", "Total Liab", "Balance sheet", lambda b: _when(b.balance_sheet, lambda s: s.total_liabilities)),
    Metric("retained_earnings", "Retained Earnings", "Balance sheet", lambda b: _or_zero(b.balance_sheet, "retained_earnings")),
    Metric("goodwill", "Goodwill", "Balance sheet", lambda b: _or_zero(b.balance_sheet, "goodwill")),
    Metric("market_cap", "Market Cap", "Market and per share", lambda b: _when(b.financial_metrics, lambda s: s.market_cap)),
    Metric("enterprise_value", "Enterprise Value", "Market and per share", lambda b: _when(b.financial_metrics, lambda s: s.enterprise_value)),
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
    # Percent since the series' first figure; None without one to measure from.
    growth: float | None


@dataclass(frozen=True, slots=True)
class Series:
    """One metric for one company across its window."""

    metric: Metric
    points: tuple[Point, ...]
    # The figure growth is measured from: the first in the window that has one.
    base: Point | None
    # Why there is no growth, when there is none: "empty" (no figure anywhere
    # in the window) or "sign" (the first figure is zero, or on the wrong side
    # of it - a loss, or a payment out that was not one).
    unmeasured: str | None = None

    @property
    def starts_late(self) -> bool:
        return self.base is not None and self.base is not self.points[0]

    @property
    def last(self) -> Point | None:
        """The last point with a growth figure - where the line ends."""
        return next((point for point in reversed(self.points) if point.growth is not None), None)


def measure(metric: Metric, bundles: list[StatementBundle], offsets: list[int]) -> Series:
    """`metric` across `bundles` (ascending), with each figure's growth since the first."""
    values = [metric.value(bundle) for bundle in bundles]
    base_index = next((i for i, value in enumerate(values) if value is not None), None)
    base = values[base_index] if base_index is not None else None

    unmeasured = None
    if base is None:
        unmeasured = "empty"
    elif (base >= 0) if metric.outflow else (base <= 0):
        unmeasured = "sign"

    points = tuple(
        Point(
            fiscal_date=bundle_date(bundle),
            offset=offset,
            value=value,
            growth=(value / base - 1) * 100 if unmeasured is None and value is not None else None,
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
        if point.growth is None or point.offset > span:
            continue
        slots[point.offset] = {
            "growth": round(point.growth, 3),
            "value": series.metric.format(point.value),
            "date": point.fiscal_date.isoformat(),
        }
    return slots
