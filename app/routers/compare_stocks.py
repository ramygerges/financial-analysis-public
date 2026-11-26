"""
Compare Stocks: how far up to five tickers' prices moved over the same window,
every line drawn from 0% on the day it opens.

Two requests rather than one, like the benchmark page and for the same reason:
a cold cache is a Yahoo request per ticker, so the page renders its controls at
once and an htmx trigger fetches the comparison into it. The histories are
cached for six hours (see portfolio_refresh), which makes every change after
the first - another window, a ticker removed - a recompute from memory.

THE ADDRESS BAR CARRIES THE COMPARISON. The picker's state lives in the
browser, so every result also replaces the page's URL with one that rebuilds
it: a reload, the back button or a bookmark comes back to the same tickers and
window instead of an empty form.
"""

import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request

from app.config import get_settings
from app.db.engine import get_connection
from app.db.repositories import companies
from app.db.repositories import portfolio as portfolio_repo
from app.services import portfolio_refresh
from app.services import stock_comparison as comparison_service
from app.services.yahoo_client import EPOCH_FROM, YahooClient
from app.templating import templates

logger = logging.getLogger(__name__)

router = APIRouter()

# One line per colour slot in static/css/input.css.
MAX_TICKERS = 5

# A Yahoo symbol: letters and digits, plus the punctuation of exchange
# suffixes, share classes, indices and currency pairs - 7203.T, BRK-B, ^GSPC,
# EURUSD=X, M&M.NS. Checked here before a symbol goes into a Yahoo URL, and by
# the picker before it becomes a chip.
SYMBOL_PATTERN = r"[A-Z0-9^][A-Z0-9.\-=&^]{0,19}"
_SYMBOL = re.compile(SYMBOL_PATTERN)

# (value, label) for the window buttons, in the order they are shown.
PERIODS = (("ytd", "YTD"), ("1y", "1Y"), ("2y", "2Y"), ("5y", "5Y"), ("custom", "Custom"))
DEFAULT_PERIOD = "1y"

# The Yahoo client asks for closes from this day on, so nothing earlier can be
# drawn - an earlier start opens on the first close instead, and says so.
HISTORY_BEGINS = datetime.fromtimestamp(EPOCH_FROM, timezone.utc).date()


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


def parse_tickers(raw: str | None) -> tuple[list[str], list[str]]:
    """
    (symbols, rejected) from the comma-separated query value: upper-cased and
    de-duplicated in the order given, with anything that cannot be a symbol set
    aside so the page can say it was left out.
    """
    symbols: list[str] = []
    rejected: list[str] = []
    for part in re.split(r"[,\s]+", raw or ""):
        symbol = part.strip().upper()
        if not symbol or symbol in symbols or symbol in rejected:
            continue
        (symbols if _SYMBOL.fullmatch(symbol) else rejected).append(symbol)
    return symbols, rejected


def _period(raw: str | None) -> str:
    value = (raw or "").strip().lower()
    return value if value in dict(PERIODS) else DEFAULT_PERIOD


def years_before(day: date, years: int) -> date:
    """The same calendar date `years` earlier; 29 February becomes the 28th."""
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return day.replace(year=day.year - years, day=28)


def preset_starts(today: date) -> dict[str, date]:
    """
    The day each named window opens on; all of them end today. Calendar years
    rather than day counts, so "1Y" on 18 September starts on 18 September.

    Year to date opens on 1 January, and the comparison measures from the last
    close on or before it - the previous year's final session - which is what
    year to date means everywhere else.
    """
    return {
        "ytd": date(today.year, 1, 1),
        "1y": years_before(today, 1),
        "2y": years_before(today, 2),
        "5y": years_before(today, 5),
    }


def _window(period: str, raw_start: str, raw_end: str, today: date) -> tuple[date, date, str | None]:
    """
    (start, end, notice) for the requested window. A custom range with no usable
    start, or one that ends before it begins, raises ValueError carrying the
    message to show. An end date in the future is pulled back to today and says so.
    """
    if period != "custom":
        return preset_starts(today)[period], today, None

    start = _parse_date(raw_start)
    end = _parse_date(raw_end) or today
    if start is None:
        raise ValueError("Pick a start date for the custom range.")

    notice = None
    if end > today:
        end, notice = today, "That end date is in the future, so the comparison runs to today."
    if start >= end:
        raise ValueError("The start date has to be before the end date.")
    return start, end, notice


def _page_url(request: Request, symbols: list[str], period: str, raw_start: str, raw_end: str) -> str:
    """The page URL that rebuilds this comparison, for htmx to put in the address bar."""
    params = {"tickers": ",".join(symbols)} if symbols else {}
    params["period"] = period
    if period == "custom":
        for key, value in (("start", raw_start), ("end", raw_end)):
            if value.strip():
                params[key] = value.strip()
    # Commas and carets left readable: "?tickers=AAPL,^GSPC" rather than escaped.
    return f"{request.app.url_path_for('compare_stocks_page')}?{urlencode(params, safe=',^')}"


def _chart(comparison: comparison_service.Comparison, slots: dict[str, int]) -> dict:
    """The series as the canvas reads them: rounded, each with its colour slot."""
    return {
        "labels": [day.isoformat() for day in comparison.days],
        "series": [
            {
                "symbol": performance.symbol,
                "slot": slots[performance.symbol],
                "values": [
                    None if value is None else round(value, 3)
                    for value in comparison.series[performance.symbol]
                ],
            }
            for performance in comparison.performances
        ],
    }


def hint(conn) -> str:
    """
    The ticker field's placeholder, naming stored companies - the ones the
    suggestions will find - rather than tickers that may not be there. The
    demo stores only made-up companies, so "e.g. AAPL" would send a visitor
    looking for a suggestion that never comes.
    """
    examples = companies.example_tickers(conn)
    return f"Add a ticker, e.g. {' or '.join(examples)}" if examples else "Add a ticker"


def _rank(query: str, ticker: str, name: str | None) -> int | None:
    """companies.search's order for one row: ticker prefix, name prefix, anywhere; None if no match."""
    query, ticker, name = query.upper(), ticker.upper(), (name or "").upper()
    if ticker.startswith(query):
        return 0
    if name.startswith(query):
        return 1
    if query in ticker or query in name:
        return 2
    return None


def suggestions(conn, query: str, limit: int) -> list[dict]:
    """
    Stored companies and the portfolio's holdings matching what was typed, best
    match first. A holding needs no stored statements to be compared, and in
    the demo the holdings are the only real stocks there are.
    """
    query = (query or "").strip()
    held = portfolio_repo.held_names(conn)
    found = [
        {"ticker": c.ticker, "name": c.name, "held": c.ticker in held}
        for c in companies.search(conn, query, limit)
    ]
    stored = {row["ticker"] for row in found}
    found += [
        {"ticker": ticker, "name": name, "held": True}
        for ticker, name in held.items()
        if ticker not in stored and query and _rank(query, ticker, name) is not None
    ]

    def order(row):
        rank = _rank(query, row["ticker"], row["name"])
        # A company the database's collation matched and Python's upper() didn't - an accent, say - goes last.
        return (2 if rank is None else rank, len(row["ticker"]), row["ticker"])

    return sorted(found, key=order)[:limit]


@router.get("/fragments/stock-search", name="stock_search_fragment")
def stock_search_fragment(
    q: str = Query(default=""),
    limit: int = Query(default=8, ge=1, le=25),
    conn=Depends(get_connection),
):
    """The picker's suggestions, as JSON for the same reason as company_search_fragment."""
    return {"results": suggestions(conn, q, limit)}


@router.get("/compare-stocks", name="compare_stocks_page")
def compare_stocks_page(
    request: Request,
    tickers: str = Query(default=""),
    period: str = Query(default=""),
    start: str = Query(default=""),
    end: str = Query(default=""),
    conn=Depends(get_connection),
):
    """
    The shell: the picker, filled in from the query string, and an empty panel
    htmx loads the comparison into. Nothing here touches the network.
    """
    today = date.today()
    symbols, _ = parse_tickers(tickers)
    chosen = _period(period)
    presets = preset_starts(today)

    # The custom fields open on the window being asked for - the dates given, or
    # one year when there are none - and never after today. A date past the
    # fields' max would fail the form's validation, and htmx would drop the
    # first request without a word.
    if chosen == "custom":
        first = min(_parse_date(start) or presets[DEFAULT_PERIOD], today)
        last = min(_parse_date(end) or today, today)
    else:
        first, last = presets[chosen], today

    return templates.TemplateResponse(
        request,
        "compare_stocks.html",
        {
            "active_page": "compare",
            "periods": PERIODS,
            "tickers": symbols[:MAX_TICKERS],
            "period": chosen,
            "start": first,
            "end": last,
            "today": today,
            "history_begins": HISTORY_BEGINS,
            "max_tickers": MAX_TICKERS,
            # Everything the picker's Alpine component starts from.
            "picker": {
                "tickers": symbols[:MAX_TICKERS],
                "period": chosen,
                "start": first.isoformat(),
                "end": last.isoformat(),
                "presets": {key: day.isoformat() for key, day in presets.items()},
                "today": today.isoformat(),
                "limit": MAX_TICKERS,
                "pattern": SYMBOL_PATTERN,
                "hint": hint(conn),
            },
        },
    )


@router.get("/compare-stocks/result", name="compare_stocks_result_fragment")
async def compare_stocks_result_fragment(
    request: Request,
    tickers: str = Query(default=""),
    period: str = Query(default=""),
    start: str = Query(default=""),
    end: str = Query(default=""),
):
    """
    The comparison itself: fetch each ticker's history, measure the window,
    render the list and the chart series.
    """
    today = date.today()
    symbols, rejected = parse_tickers(tickers)
    chosen = _period(period)
    notices: list[str] = []

    # The picker enforces both of these already. A hand-edited URL does not.
    if rejected:
        notices.append(
            f"{', '.join(rejected)} "
            + ("is not a ticker symbol and was" if len(rejected) == 1 else "are not ticker symbols and were")
            + " left out."
        )
    if len(symbols) > MAX_TICKERS:
        notices.append(f"Up to {MAX_TICKERS} tickers can be compared, so the first {MAX_TICKERS} are shown.")
        symbols = symbols[:MAX_TICKERS]

    # Colour follows the ticker's place in the list, on the chips and the chart
    # alike - never its rank, which changes with the window.
    slots = {symbol: index for index, symbol in enumerate(symbols)}

    def rendered(**extra):
        context = {
            "symbols": symbols,
            "slots": slots,
            "notices": notices,
            "comparison": None,
            "chart": None,
            "unknown": [],
            "error": None,
            **extra,
        }
        response = templates.TemplateResponse(request, "partials/compare_stocks_result.html", context)
        response.headers["HX-Replace-Url"] = _page_url(request, symbols, chosen, start, end)
        # The chips are outside this fragment, so the ones with no line to match
        # their colour are named in an event for the picker to grey out.
        comparison = context["comparison"]
        absent = context["unknown"] + list(comparison.missing if comparison else ())
        response.headers["HX-Trigger"] = json.dumps({"compare-drawn": {"absent": absent}})
        return response

    if not symbols:
        return rendered()

    try:
        first, last, notice = _window(chosen, start, end, today)
    except ValueError as exc:
        return rendered(error=str(exc))
    if notice:
        notices.append(notice)

    try:
        async with _open_client() as client:
            histories = await portfolio_refresh.fetch_price_histories(client, symbols)
    except Exception as exc:  # pragma: no cover - network failure path
        logger.warning("Stock comparison failed: %s", exc)
        return rendered(error="Could not reach Yahoo for the price histories. Try again in a moment.")

    unknown = [symbol for symbol in symbols if not (histories.get(symbol) and histories[symbol].closes)]
    comparison = comparison_service.compare(
        [histories[symbol] for symbol in symbols if symbol not in unknown], first, last
    )

    if comparison.start_moved:
        # Opening in the first week of HISTORY_BEGINS means the limit is the
        # fetch window, not the tickers - AAPL traded long before 2010.
        if comparison.start - HISTORY_BEGINS < timedelta(days=7):
            who = "Prices here go back to"
        elif len(comparison.performances) == 1:
            who = f"{comparison.performances[0].symbol} has no price before"
        else:
            who = "None of these tickers has a price before"
        notices.append(
            f"{who} {comparison.start:%-d %b %Y}, so the comparison starts there "
            f"rather than on {comparison.requested_start:%-d %b %Y}."
        )

    return rendered(
        comparison=comparison,
        unknown=unknown,
        chart=_chart(comparison, slots) if comparison.performances else None,
    )
