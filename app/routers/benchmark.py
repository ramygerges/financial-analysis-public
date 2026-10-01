"""
Portfolio vs S&P 500: what your holdings returned since a date, against what
the index returned over the same days - the whole portfolio, or whichever of
its positions you pick.

TWO REQUESTS, NOT ONE, and for the same reason the portfolio table has two: the
comparison needs a full daily price history for every holding, every currency it
trades in and the index itself, which is a dozen Yahoo requests on a cold cache.
Blocking the page on that would mean staring at a white screen. So the page
renders immediately with its controls, and an htmx trigger fetches the result
into it - and because `portfolio_refresh` caches the series for six hours,
changing the date afterwards recomputes from memory without touching the
network.

WHICH POSITIONS travels as a comma-separated `tickers` list, and a blank list is
the whole portfolio: blank rather than every ticker spelled out, so a bookmark
of everything goes on meaning everything as positions are added. Each result
puts the choice in the address bar as well, so a reload, the back button or a
link to one position's comparison comes back to it.

EVERY POSITION IS ALSO MEASURED ON ITS OWN, whichever are picked, for the table
the picking is done in. Those figures are not part of the fragment: the table
sits outside it, so a tick box is never re-rendered under the pointer clicking
it, and they travel to it in an event (HX-Trigger) instead.
"""

import json
import logging
import re
from datetime import date, datetime, timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request

from app.config import get_settings
from app.db.engine import get_connection
from app.db.repositories import portfolio as portfolio_repo
from app.services import benchmark as compare_service
from app.services import portfolio as valuation
from app.services import portfolio_refresh
from app.services.yahoo_client import YahooClient
from app.templating import templates

logger = logging.getLogger(__name__)

router = APIRouter()

# The named windows above the date field. Days rather than calendar arithmetic
# because a window is only ever used to pick a start date, and "1826 days ago"
# and "five years ago" differ by at most a day on a chart spanning five years.
PRESETS = (("1M", 30), ("6M", 182), ("1Y", 365), ("3Y", 1095), ("5Y", 1826))

# Up to this many picked positions are named on the headline card and the
# chart's legend; beyond it they are counted, as a list would no longer fit.
NAMED_POSITIONS = 3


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


def parse_tickers(raw: str | None) -> list[str]:
    """The `tickers` value, upper-cased and de-duplicated in the order given."""
    tickers: list[str] = []
    for part in re.split(r"[,\s]+", raw or ""):
        ticker = part.strip().upper()
        if ticker and ticker not in tickers:
            tickers.append(ticker)
    return tickers


def select(requested: list[str], held: list[str]) -> tuple[list[str], list[str]]:
    """
    (picked, not held): the requested tickers the portfolio has, in its own
    order so one choice always reads the same way, and the ones it has not.
    Nothing requested is the whole portfolio.

    `held` is every ticker with a lot on record, sold-out ones included - their
    history is still in the window before the sale.
    """
    if not requested:
        return list(held), []
    return [t for t in held if t in requested], [t for t in requested if t not in held]


def _label(picked: list[str], held: list[str]) -> str:
    """What the picked positions are called on the headline card and the chart."""
    if len(picked) == len(held):
        return "My portfolio"
    if len(picked) <= NAMED_POSITIONS:
        return ", ".join(picked)
    return f"{len(picked)} positions"


def _head_start_notice(picked: list[str], held: list[str], started: date, requested: date) -> str:
    if len(picked) == len(held):
        opened, whose = f"Your first purchase was on {started:%-d %b %Y}", "the portfolio"
    elif len(picked) == 1:
        opened, whose = f"You first bought {picked[0]} on {started:%-d %b %Y}", "the position"
    else:
        opened, whose = f"The first of these positions was bought on {started:%-d %b %Y}", "they"
    return (
        f"{opened}, so the comparison starts there rather than {requested:%-d %b %Y} - the index "
        f"cannot be given a head start {whose} never had."
    )


def _sold_out_notice(picked: list[str], held: list[str], day: date) -> str:
    if len(picked) == len(held):
        sold = f"You had sold everything by {day:%-d %b %Y}"
    elif len(picked) == 1:
        sold = f"You sold the last of {picked[0]} on {day:%-d %b %Y}"
    else:
        sold = f"You had sold the last of these positions by {day:%-d %b %Y}"
    return (
        f"{sold}, so the comparison ends there - the index is measured over the same days, not on "
        f"through the months after it."
    )


def _rounded(value: float | None) -> float | None:
    """
    To the two places the table shows, and here rather than in the browser, so
    a row and the headline card - formatted by Python - print the same number
    the same way. Rounded to three here and to two there, -11.7649 came out as
    -11.76 on the card and -11.77 on its own row.
    """
    return None if value is None else round(value, 2)


def _figures(results: dict[str, compare_service.Comparison]) -> dict[str, dict]:
    """Each position's own comparison, as the table's cells read it."""
    return {
        ticker: {
            "percent": _rounded(result.portfolio_percent),
            "benchmark": _rounded(result.benchmark_percent),
            "difference": _rounded(result.difference),
            "start": result.start.isoformat(),
            "end": result.end.isoformat(),
            "sold_out": result.sold_out_on is not None,
            "missing": bool(result.missing),
        }
        for ticker, result in results.items()
    }


def _page_url(
    request: Request, picked: list[str], held: list[str], start: date | None, total_return: bool
) -> str:
    """The page URL that rebuilds this comparison, for htmx to put in the address bar."""
    params = {}
    if len(picked) != len(held):
        params["tickers"] = ",".join(picked)
    if start:
        params["start"] = start.isoformat()
    if not total_return:
        params["mode"] = "price"
    path = request.app.url_path_for("benchmark_page")
    # Commas and carets left readable: "?tickers=AAPL,7203.T" rather than escaped.
    return f"{path}?{urlencode(params, safe=',^')}" if params else str(path)


@router.get("/portfolio/benchmark", name="benchmark_page")
def benchmark_page(
    request: Request,
    tickers: str = Query(default=""),
    start: str = Query(default=""),
    mode: str = Query(default="total"),
    conn=Depends(get_connection),
):
    """
    The shell: heading, controls, the positions to pick from, and an empty
    result panel htmx fills.

    Everything here comes from the database - the positions are valued from
    their stored quotes, as on My Portfolio - and nothing waits on Yahoo; the
    expensive part is the fragment.
    """
    holdings = portfolio_repo.fetch_all_holdings(conn)
    started = compare_service.inception(holdings)
    today = date.today()

    positions = valuation.value_positions(
        holdings,
        portfolio_repo.fetch_quotes(conn),
        portfolio_repo.fetch_dividends(conn),
        portfolio_repo.fetch_sales(conn),
        today,
    )
    held = [p.ticker for p in positions]
    # A link naming only positions no longer on record opens on the whole
    # portfolio rather than on nothing at all.
    picked = select(parse_tickers(tickers), held)[0] or held

    # Only a start the date field can hold: one outside its min and max would
    # fail the form's validation, and htmx would drop every request after it.
    requested = _parse_date(start)
    if requested and not (started and started <= requested <= today):
        requested = None
    # What the date field shows before Alpine takes over: the date asked for,
    # or since inception's, which is the first purchase of what is picked.
    first_purchases = [p.first_purchase for p in positions if p.ticker in picked]
    shown_start = requested or min(first_purchases, default=started)

    return templates.TemplateResponse(
        request,
        "benchmark.html",
        {
            "active_page": "benchmark",
            "inception": started,
            "today": today,
            "presets": _presets(today, started) if started else [],
            "positions": positions,
            "weights": valuation.position_weights(positions),
            "total_return": _is_total_return(mode),
            # The hidden inputs' values before Alpine binds them, for the
            # comparison htmx asks for on load.
            "tickers_param": "" if len(picked) == len(held) else ",".join(picked),
            "start_param": requested.isoformat() if requested else "",
            "shown_start": shown_start.isoformat() if shown_start else "",
            # Everything the page's Alpine component starts from - see
            # static/js/benchmark-view.js.
            "view": {
                "positions": [
                    {"ticker": p.ticker, "first_purchase": p.first_purchase.isoformat()} for p in positions
                ],
                "selected": picked,
                "start": requested.isoformat() if requested else "",
                "inception": started.isoformat() if started else "",
            },
        },
    )


@router.get("/portfolio/benchmark/result", name="benchmark_result_fragment")
async def benchmark_result_fragment(
    request: Request,
    start: str = Query(default=""),
    mode: str = Query(default="total"),
    tickers: str = Query(default=""),
    conn=Depends(get_connection),
):
    """
    The comparison itself: fetch the histories, run the arithmetic for the
    picked positions and for each position alone, render the numbers and the
    chart series.
    """
    holdings = portfolio_repo.fetch_all_holdings(conn)
    held = sorted({h.ticker for h in holdings})
    picked, not_held = select(parse_tickers(tickers), held)
    lots = [h for h in holdings if h.ticker in picked]
    # Since inception means since the first purchase of what is being compared.
    started = compare_service.inception(lots)
    total_return = _is_total_return(mode)
    requested = _parse_date(start)
    notices: list[str] = []

    if not_held and picked:
        notices.append(
            f"{', '.join(not_held)} "
            + (
                "is not in your portfolio, so it is"
                if len(not_held) == 1
                else "are not in your portfolio, so they are"
            )
            + " left out."
        )

    def rendered(figures: dict | None = None, **extra):
        context = {
            "inception": started,
            "today": date.today(),
            "total_return": total_return,
            "comparison": None,
            "notices": notices,
            "error": None,
            "label": _label(picked, held),
            "picked": picked,
            "whole": len(picked) == len(held),
            **extra,
        }
        response = templates.TemplateResponse(request, "partials/benchmark_result.html", context)
        # Always sent, empty when there is nothing to show, so the table never
        # keeps figures from a window or measure that is no longer on screen.
        response.headers["HX-Trigger"] = json.dumps({"benchmark-drawn": {"positions": figures or {}}})
        if picked:
            response.headers["HX-Replace-Url"] = _page_url(request, picked, held, requested, total_return)
        return response

    if not holdings:
        return rendered(
            error="Your portfolio is empty. Add a holding and this compares it against the index."
        )
    if not picked:
        return rendered(
            error=(
                f"{', '.join(not_held)} {'is' if len(not_held) == 1 else 'are'} not in your portfolio, "
                f"so there is nothing to compare."
            )
        )

    today = date.today()

    # A date before what is being compared existed is clamped rather than
    # refused. Left alone it would give the index a head start the holdings
    # could not have run - months of index return against a portfolio that was
    # not yet holding anything - and the difference between the two lines would
    # be that head start rather than anything either of them did.
    if requested is None:
        chosen = started
    elif requested < started:
        chosen = started
        notices.append(_head_start_notice(picked, held, started, requested))
    elif requested > today:
        chosen = today
        notices.append("That date is in the future; showing today instead.")
    else:
        chosen = requested

    quotes = portfolio_repo.fetch_quotes(conn)
    currencies = {ticker: quote.currency for ticker, quote in quotes.items()}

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
            # Every position's history, not only the picked ones': the table
            # shows each of them against the index whichever are picked.
            closes = await portfolio_refresh.fetch_histories(client, held)
            fx = await portfolio_refresh.fetch_fx_histories(
                client, [c for c in currencies.values() if c]
            )
            index = await portfolio_refresh.fetch_history(client, wanted)
            if not index and wanted != compare_service.SP500_PRICE:
                index = await portfolio_refresh.fetch_history(client, compare_service.SP500_PRICE)
                if index:
                    wanted = compare_service.SP500_PRICE
                    notices.append(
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

    sales = portfolio_repo.fetch_sales(conn)
    dividends = portfolio_repo.fetch_dividends(conn)
    arguments = dict(
        sales=sales,
        dividends=dividends,
        closes=closes,
        fx=fx,
        currencies=currencies,
        benchmark_closes=index,
        end=today,
        total_return=total_return,
        benchmark_symbol=wanted,
    )

    comparison = compare_service.compare(holdings=lots, start=chosen, **arguments)
    if comparison.sold_out_on:
        notices.append(_sold_out_notice(picked, held, comparison.sold_out_on))

    # Each row from the requested date - or its own first purchase when none
    # was asked for, or when it was bought later (see compare_positions).
    positions = compare_service.compare_positions(
        holdings=holdings, start=min(requested, today) if requested else None, **arguments
    )

    return rendered(
        figures=_figures(positions),
        start=chosen,
        comparison=comparison,
        names={ticker: quote.name for ticker, quote in quotes.items()},
    )
