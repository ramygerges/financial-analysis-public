"""
Compare Fundamentals: two companies' Consolidated Analysis figures, each over
fiscal dates of its own choosing, as a table per company and a chart per metric
of how far each grew from the start of its window - or, for a ratio, of the
ratio itself (see services/fundamentals_comparison.py for the arithmetic).

Everything comes from the database, so unlike Compare Stocks there is no slow
fetch to wait for: the page renders the comparison it is asked for, and every
change to the controls swaps a fresh one in underneath them - the same
fragment, from /compare-fundamentals/result.

THE ADDRESS BAR CARRIES THE COMPARISON, as on Compare Stocks: each result
replaces the page's URL with one that rebuilds it, so a reload, a bookmark or
the back button comes back to the same two companies, windows and metrics.
"""

from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request

from app.db.engine import get_connection
from app.db.repositories import (
    balance_sheets,
    cash_flow_statements,
    companies,
    financial_metrics,
    fiscal_dates,
    income_statements,
)
from app.models import Company
from app.services import fundamentals_comparison as comparison
from app.services.consolidated_analysis import bundles_in_range
from app.templating import templates

router = APIRouter()

# The two companies' keys - the prefix of their query parameters - in the
# order they are shown, which is also their colour slot.
SIDES = ("a", "b")
PERIODS = (("annual", "Annual"), ("quarter", "Quarterly"))


@dataclass
class Side:
    """One company's half of the form and of the result."""

    key: str
    slot: int
    ticker: str
    from_date: date | None
    to_date: date | None
    company: Company | None = None
    # Every fiscal date the company has for the period, newest first - the
    # From and To options.
    available: list[date] = field(default_factory=list)
    window: comparison.Window | None = None
    error: str | None = None
    label: str = ""


def _period(raw: str | None) -> str:
    return raw if raw in dict(PERIODS) else "annual"


def _parse_date(raw: str | None) -> date | None:
    try:
        return date.fromisoformat((raw or "").strip())
    except ValueError:
        return None


def _read_side(params, key: str, slot: int) -> Side:
    """A side's ticker and dates from the query: `a`, `a_from` and `a_to` for the first."""
    return Side(
        key=key,
        slot=slot,
        ticker=(params.get(key) or "").strip().upper(),
        from_date=_parse_date(params.get(f"{key}_from")),
        to_date=_parse_date(params.get(f"{key}_to")),
    )


def _load(conn, side: Side, period: str, metrics: list[comparison.Metric]) -> Side:
    """Fill a side in from the database: its company, its dates on offer, and its window's figures."""
    if not side.ticker:
        return side
    side.company = companies.fetch_from_ticker(conn, side.ticker)
    if side.company is None:
        side.error = f"No company found with ticker '{side.ticker}'."
        return side
    side.available = fiscal_dates.available_for_company_and_period(conn, side.company.id, period)
    # The dates are the selects' options, and a date the company does not have
    # in this period - chosen for the last ticker, or for annual figures before
    # a switch to quarterly - would show as Earliest or Latest in its select
    # while bounding the figures. So it is dropped, and what the select shows
    # is what is measured. A year end is usually a quarter end too, and stays.
    if side.from_date not in side.available:
        side.from_date = None
    if side.to_date not in side.available:
        side.to_date = None
    if side.from_date and side.to_date and side.from_date > side.to_date:
        side.error = f"{side.ticker}'s From date is after its To date."
        return side

    company_id = side.company.id
    bundles = bundles_in_range(
        income_statements.fetch_all_for_company_and_period(conn, company_id, period),
        balance_sheets.fetch_all_for_company_and_period(conn, company_id, period),
        cash_flow_statements.fetch_all_for_company_and_period(conn, company_id, period),
        financial_metrics.fetch_all_for_company_and_period(conn, company_id, period),
        side.from_date,
        side.to_date,
    )
    if not bundles:
        side.error = f"No {'annual' if period == 'annual' else 'quarterly'} statements stored for {side.ticker} in these dates."
        return side
    side.window = comparison.build_window(bundles, metrics, period)
    return side


def _label(sides: list[Side]) -> None:
    """
    Each line is named by its ticker - and by its years too when both sides are
    the same company, which is how a company is compared with its own past.
    """
    tickers = [side.ticker for side in sides if side.window]
    for side in sides:
        side.label = side.ticker
        if side.window and tickers.count(side.ticker) > 1:
            first, last = side.window.dates[0], side.window.dates[-1]
            side.label = f"{side.ticker} {first.year}" + (f"–{last.year}" if last.year != first.year else "")


def _charts(sides: list[Side], metrics: list[comparison.Metric], period: str) -> list[dict]:
    """
    One chart per metric, every company with a window a line on it: what the
    canvas draws (static/js/compare-fundamentals.js) and what the card around
    it says - each line's end point, and why a company has no line.
    """
    drawn = [side for side in sides if side.window]
    span = max((side.window.span for side in drawn), default=0)
    unit = comparison.PERIOD_UNITS[period]
    charts = []
    for index, metric in enumerate(metrics):
        lines = [{"side": side, "series": side.window.series[index]} for side in drawn]
        charts.append(
            {
                "metric": metric,
                "lines": lines,
                "drawable": any(line["series"].unmeasured is None for line in lines),
                "data": {
                    "unit": unit,
                    # What the y-axis is: "growth", or a ratio's "percent" or "multiple".
                    "kind": metric.ratio or "growth",
                    "labels": list(range(span + 1)),
                    "series": [
                        {
                            "label": line["side"].label,
                            "slot": line["side"].slot,
                            "currency": line["side"].window.currency if metric.monetary else None,
                            "points": comparison.chart_values(line["series"], span),
                        }
                        for line in lines
                        if line["series"].unmeasured is None
                    ],
                },
            }
        )
    return charts


def _page_url(request: Request, sides: list[Side], period: str, metrics: list[comparison.Metric]) -> str:
    params: dict[str, str] = {}
    for side in sides:
        if side.ticker:
            params[side.key] = side.ticker
        if side.from_date:
            params[f"{side.key}_from"] = side.from_date.isoformat()
        if side.to_date:
            params[f"{side.key}_to"] = side.to_date.isoformat()
    params["period"] = period
    params["metrics"] = ",".join(metric.key for metric in metrics)
    return f"{request.app.url_path_for('compare_fundamentals_page')}?{urlencode(params, safe=',')}"


def _comparison(request: Request, conn) -> dict:
    """Everything the result fragment shows, from the query string the form sends."""
    params = request.query_params
    period = _period(params.get("period"))
    # Opened without a list, the page starts on the four most asked for; a
    # list emptied by removing every metric stays empty.
    raw_metrics = params.get("metrics")
    metrics = comparison.parse_metrics(",".join(comparison.DEFAULT_METRICS) if raw_metrics is None else raw_metrics)
    sides = [_load(conn, _read_side(params, key, slot), period, metrics) for slot, key in enumerate(SIDES)]
    _label(sides)
    return {
        "period": period,
        "unit": comparison.PERIOD_UNITS[period],
        "metrics": metrics,
        "sides": sides,
        "drawn": [side for side in sides if side.window],
        "charts": _charts(sides, metrics, period) if metrics else [],
        "page_url": _page_url(request, sides, period, metrics),
    }


@router.get("/compare-fundamentals", name="compare_fundamentals_page")
def compare_fundamentals_page(request: Request, conn=Depends(get_connection)):
    context = _comparison(request, conn)
    context.update(
        {
            "active_page": "compare_fundamentals",
            # The ticker fields' hints: the first names one example, the second the other.
            "ticker_examples": companies.example_tickers(conn),
            "periods": PERIODS,
            "groups": comparison.metric_groups(),
            "max_metrics": comparison.MAX_METRICS,
            # What the metric picker's Alpine component starts from.
            "picker": {
                "metrics": [metric.key for metric in context["metrics"]],
                "names": {metric.key: metric.name for metric in comparison.METRICS},
                "limit": comparison.MAX_METRICS,
            },
        }
    )
    return templates.TemplateResponse(request, "compare_fundamentals.html", context)


@router.get("/compare-fundamentals/result", name="compare_fundamentals_result_fragment")
def compare_fundamentals_result_fragment(request: Request, conn=Depends(get_connection)):
    context = _comparison(request, conn)
    # With each company's From and To, out of band: see the form's comment.
    context["oob"] = True
    response = templates.TemplateResponse(request, "partials/compare_fundamentals_result.html", context)
    response.headers["HX-Replace-Url"] = context["page_url"]
    return response
