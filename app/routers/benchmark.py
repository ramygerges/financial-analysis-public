"""
Portfolio vs S&P 500: what your holdings returned since a date, against what
the index returned over the same days.

TWO REQUESTS, NOT ONE, and for the same reason the portfolio table has two: the
comparison needs a full daily price history for every holding, every currency it
trades in and the index itself, which is a dozen Yahoo requests on a cold cache.
Blocking the page on that would mean staring at a white screen. So the page
renders immediately with its controls, and an htmx trigger fetches the result
into it - and because `portfolio_refresh` caches the series for six hours,
changing the date afterwards recomputes from memory without touching the
network.
"""

import logging
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, Query, Request

from app.config import get_settings
from app.db.engine import get_connection
from app.db.repositories import portfolio as portfolio_repo
from app.services import benchmark as compare_service
from app.services import portfolio_refresh
from app.services.yahoo_client import YahooClient
from app.templating import templates

logger = logging.getLogger(__name__)

router = APIRouter()

# The named windows above the date field. Days rather than calendar arithmetic
# because a window is only ever used to pick a start date, and "1826 days ago"
# and "five years ago" differ by at most a day on a chart spanning five years.
PRESETS = (("1M", 30), ("6M", 182), ("1Y", 365), ("3Y", 1095), ("5Y", 1826))


def _presets(today: date, started: date) -> list[tuple[str, date]]:
    """
    (label, start date) for each window the portfolio is actually old enough
    for. A "5Y" button on a two-year-old portfolio would clamp straight back to
    inception and look broken rather than informative, so it is not offered.
    """
    return [
        (label, today - timedelta(days=days))
        for label, days in PRESETS
        if today - timedelta(days=days) > started
    ]


def _open_client() -> YahooClient:
    settings = get_settings()
    return YahooClient(timeout=settings.yahoo_timeout_seconds, concurrency=settings.fmp_concurrency)


def _parse_date(raw: str | None) -> date | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        return None


def _is_total_return(raw: str | None) -> bool:
    """Total return is the default, so only an explicit "price" turns it off."""
    return (raw or "").strip().lower() not in ("price", "price_only", "0", "false")


@router.get("/portfolio/benchmark", name="benchmark_page")
def benchmark_page(request: Request, conn=Depends(get_connection)):
    """
    The shell: heading, controls, and an empty result panel htmx fills.

    Reads holdings only to find the inception date, which the date field needs
    as its default and its minimum. That is one cheap query; the expensive part
    is the fragment.
    """
    holdings = portfolio_repo.fetch_all_holdings(conn)
    started = compare_service.inception(holdings)

    return templates.TemplateResponse(
        request,
        "benchmark.html",
        {
            "active_page": "benchmark",
            "inception": started,
            "today": date.today(),
            "presets": _presets(date.today(), started) if started else [],
            "holding_count": len(holdings),
            "position_count": len({h.ticker for h in holdings}),
        },
    )


@router.get("/portfolio/benchmark/result", name="benchmark_result_fragment")
async def benchmark_result_fragment(
    request: Request,
    start: str = Query(default=""),
    mode: str = Query(default="total"),
    conn=Depends(get_connection),
):
    """
    The comparison itself: fetch the histories, run the arithmetic, render the
    numbers and the chart series.
    """
    holdings = portfolio_repo.fetch_all_holdings(conn)
    started = compare_service.inception(holdings)
    total_return = _is_total_return(mode)

    def rendered(**extra):
        context = {
            "inception": started,
            "today": date.today(),
            "total_return": total_return,
            "comparison": None,
            "notice": None,
            "error": None,
            **extra,
        }
        return templates.TemplateResponse(request, "partials/benchmark_result.html", context)

    if started is None:
        return rendered(
            error="Your portfolio is empty. Add a holding and this compares it against the index."
        )

    today = date.today()
    requested = _parse_date(start)
    notice = None

    # A date before the portfolio existed is clamped rather than refused. Left
    # alone it would give the index a head start the portfolio could not have
    # run - months of index return against a portfolio that was not yet holding
    # anything - and the difference between the two lines would be that head
    # start rather than anything either of them did.
    if requested is None:
        chosen = started
    elif requested < started:
        chosen, notice = started, (
            f"Your first purchase was on {started:%-d %b %Y}, so the comparison starts there "
            f"rather than {requested:%-d %b %Y} - the index cannot be given a head start the "
            f"portfolio never had."
        )
    elif requested > today:
        chosen, notice = today, "That date is in the future; showing today instead."
    else:
        chosen = requested

    quotes = portfolio_repo.fetch_quotes(conn)
    currencies = {ticker: quote.currency for ticker, quote in quotes.items()}
    tickers = sorted({h.ticker for h in holdings})

    # Total return needs the total-return index, price-only needs the price
    # index. Both are asked for so the choice can flip without a second request
    # once they are cached, and so the fallback below has something to fall back
    # to - see the module docstring in services/benchmark.py for why mixing the
    # two would quietly hand the portfolio the index's dividend yield.
    wanted = (
        compare_service.SP500_TOTAL_RETURN if total_return else compare_service.SP500_PRICE
    )

    try:
        async with _open_client() as client:
            closes = await portfolio_refresh.fetch_histories(client, tickers)
            fx = await portfolio_refresh.fetch_fx_histories(
                client, [c for c in currencies.values() if c]
            )
            index = await portfolio_refresh.fetch_history(client, wanted)
            if not index and wanted != compare_service.SP500_PRICE:
                index = await portfolio_refresh.fetch_history(client, compare_service.SP500_PRICE)
                if index:
                    wanted = compare_service.SP500_PRICE
                    notice = (
                        "Yahoo would not serve the S&P 500 total-return index, so this compares "
                        "against the price index. Your dividends are still counted, which "
                        "flatters the portfolio by roughly the index's yield."
                    )
    except Exception as exc:  # pragma: no cover - network failure path
        logger.warning("Benchmark comparison failed: %s", exc)
        return rendered(
            start=chosen,
            error="Could not reach Yahoo for the price histories. Try again in a moment.",
        )

    if not index:
        return rendered(start=chosen, error="Yahoo returned no S&P 500 history to compare against.")

    comparison = compare_service.compare(
        holdings=holdings,
        sales=portfolio_repo.fetch_sales(conn),
        dividends=portfolio_repo.fetch_dividends(conn),
        closes=closes,
        fx=fx,
        currencies=currencies,
        benchmark_closes=index,
        start=chosen,
        end=today,
        total_return=total_return,
        benchmark_symbol=wanted,
    )

    return rendered(
        start=chosen,
        comparison=comparison,
        notice=notice,
        names={ticker: quote.name for ticker, quote in quotes.items()},
    )
