import csv
import io

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.db.engine import get_connection
from app.db.repositories import companies, screener, screener_columns
from app.db.repositories.screener import ScreenerFilters, parse_exchanges
from app.query_types import OptionalFloat, OptionalInt, OptionalStr
from app.services import screener_columns as columns_service
from app.services import usd_rates
from app.templating import query_string_with, templates

router = APIRouter()

PAGE_SIZE = 50

CSV_COLUMNS = [
    "ticker",
    "name",
    "industry",
    "stock_exchange_short_name",
    "currency",
    "statement_currency",
    "fiscal_date",
    "market_cap",
    "usd_rate",
    "market_cap_usd",
    "enterprise_value",
    "ramy_enterprise_value",
    "revenue",
    "operating_income",
    "net_income",
    "pe_ratio",
    "ev_oi",
    "roce",
    "net_profit_margin",
    "shares_buyback_cagr_5y",
    "seen",
]


def _filters_from_query(
    period: str,
    exclude_seen: str,
    fiscal_year_min: int | None,
    fiscal_year_max: int | None,
    pe_ratio_min: float | None,
    pe_ratio_max: float | None,
    ev_oi_min: float | None,
    ev_oi_max: float | None,
    market_cap_min: int | None,
    market_cap_max: int | None,
    roce_min: float | None,
    roce_max: float | None,
    net_profit_margin_min: float | None,
    net_profit_margin_max: float | None,
    stock_exchange: str | None,
    industry: str | None,
    market_cap_less_than_cash: str | None,
    market_cap_less_than_net_cash: str | None,
    tangible_book_greater_than_price: bool,
    operating_income_greater_than_market_cap: bool,
    market_cap_less_than_working_capital: bool,
    shares_dropping_cagr_5pct: bool,
    sort_by: str,
    sort_order: str,
) -> ScreenerFilters:
    return ScreenerFilters(
        period=period if period in ("annual", "quarter") else "annual",
        exclude_seen=exclude_seen == "true",
        fiscal_year_min=fiscal_year_min,
        fiscal_year_max=fiscal_year_max,
        pe_ratio_min=pe_ratio_min,
        pe_ratio_max=pe_ratio_max,
        ev_oi_min=ev_oi_min,
        ev_oi_max=ev_oi_max,
        market_cap_min=market_cap_min,
        market_cap_max=market_cap_max,
        roce_min=roce_min,
        roce_max=roce_max,
        net_profit_margin_min=net_profit_margin_min,
        net_profit_margin_max=net_profit_margin_max,
        stock_exchanges=parse_exchanges(stock_exchange),
        # As the dropdown sends it, unstripped: it is matched against the stored name.
        industry=industry or None,
        market_cap_less_than_cash=market_cap_less_than_cash or None,
        market_cap_less_than_net_cash=market_cap_less_than_net_cash or None,
        tangible_book_greater_than_price=tangible_book_greater_than_price,
        operating_income_greater_than_market_cap=operating_income_greater_than_market_cap,
        market_cap_less_than_working_capital=market_cap_less_than_working_capital,
        shares_dropping_cagr_5pct=shares_dropping_cagr_5pct,
        sort_by=sort_by,
        sort_order=sort_order if sort_order in ("asc", "desc") else "asc",
    )


def _validate(filters: ScreenerFilters) -> str | None:
    pairs = [
        ("PE Ratio", filters.pe_ratio_min, filters.pe_ratio_max),
        ("EV/OI", filters.ev_oi_min, filters.ev_oi_max),
        ("Market cap", filters.market_cap_min, filters.market_cap_max),
        ("ROCE", filters.roce_min, filters.roce_max),
        ("Net Profit Margin", filters.net_profit_margin_min, filters.net_profit_margin_max),
        ("Fiscal Year", filters.fiscal_year_min, filters.fiscal_year_max),
    ]
    for label, minimum, maximum in pairs:
        if minimum is not None and maximum is not None and minimum > maximum:
            return f"{label} minimum must be less than or equal to its maximum."
    return None


def page_numbers(page: int, total_pages: int, around: int = 2) -> list[int | None]:
    """
    The pages to offer links to, None where a run of them is left out: the
    first and the last, and `around` either side of the current one -
    page 6 of 278 is [1, None, 4, 5, 6, 7, 8, None, 278]. A gap of a single page
    shows that page instead, since a link takes no more room than the dots.
    """
    wanted = sorted({1, total_pages, *range(page - around, page + around + 1)} & set(range(1, total_pages + 1)))
    numbers: list[int | None] = []
    previous = 0
    for number in wanted:
        if number - previous == 2:
            numbers.append(number - 1)
        elif number - previous > 2:
            numbers.append(None)
        numbers.append(number)
        previous = number
    return numbers


async def _usd_rates(conn, filters: ScreenerFilters) -> screener.UsdRates:
    """The rates that put this period's market caps into dollars (app/services/usd_rates.py)."""
    return await usd_rates.fetch_usd_rates(screener.statement_currency_dates(conn, filters.period))


@router.get("/screener", name="screener_page")
async def screener_page(
    request: Request,
    searched: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    period: str = Query(default="annual"),
    exclude_seen: str = Query(default="true"),
    fiscal_year_min: OptionalInt = None,
    fiscal_year_max: OptionalInt = None,
    pe_ratio_min: OptionalFloat = None,
    pe_ratio_max: OptionalFloat = None,
    ev_oi_min: OptionalFloat = None,
    ev_oi_max: OptionalFloat = None,
    market_cap_min: OptionalInt = None,
    market_cap_max: OptionalInt = None,
    roce_min: OptionalFloat = None,
    roce_max: OptionalFloat = None,
    net_profit_margin_min: OptionalFloat = None,
    net_profit_margin_max: OptionalFloat = None,
    stock_exchange: OptionalStr = None,
    industry: OptionalStr = None,
    market_cap_less_than_cash: OptionalStr = None,
    market_cap_less_than_net_cash: OptionalStr = None,
    tangible_book_greater_than_price: bool = Query(default=False),
    operating_income_greater_than_market_cap: bool = Query(default=False),
    market_cap_less_than_working_capital: bool = Query(default=False),
    shares_dropping_cagr_5pct: bool = Query(default=False),
    sort_by: str = Query(default="ticker"),
    sort_order: str = Query(default="asc"),
    conn=Depends(get_connection),
):
    filters = _filters_from_query(
        period, exclude_seen, fiscal_year_min, fiscal_year_max, pe_ratio_min, pe_ratio_max,
        ev_oi_min, ev_oi_max, market_cap_min, market_cap_max, roce_min, roce_max,
        net_profit_margin_min, net_profit_margin_max, stock_exchange, industry, market_cap_less_than_cash,
        market_cap_less_than_net_cash, tangible_book_greater_than_price,
        operating_income_greater_than_market_cap, market_cap_less_than_working_capital,
        shares_dropping_cagr_5pct, sort_by, sort_order,
    )
    error = _validate(filters)

    rows, total, total_pages = None, 0, 0
    if searched and not error:
        rates = await _usd_rates(conn, filters)
        total = screener.count(conn, filters, usd_rates=rates)
        total_pages = max(1, -(-total // PAGE_SIZE))
        page = min(page, total_pages)
        rows = screener.search(conn, filters, limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE, usd_rates=rates)

    saved_order = screener_columns.fetch_order(conn)
    saved_visibility = screener_columns.fetch_visibility(conn)

    context = {
        "active_page": "screener",
        "filters": filters,
        "stock_exchange_raw": stock_exchange or "",
        "industries": screener.industries(conn),
        "rows": rows,
        "total": total,
        "page": page,
        "total_pages": total_pages,
        "page_size": PAGE_SIZE,
        "searched": searched,
        "error": error,
        "query_string": str(request.query_params),
        "pinned_column": columns_service.PINNED,
        "columns": [columns_service.BY_KEY[key] for key in columns_service.arrange(saved_order)],
        "hidden_columns": sorted(columns_service.hidden_columns(saved_visibility)),
        "columns_customized": bool(saved_order) or bool(saved_visibility),
        # Link builders that preserve every active filter (see app/templating.py).
        "sort_link": lambda key, order: query_string_with(request, sort_by=key, sort_order=order, page=1, searched="true"),
        "page_link": lambda target_page: query_string_with(request, page=target_page, searched="true"),
        "page_numbers": page_numbers(page, total_pages) if total_pages > 1 else [],
        # Everything the go-to-page box sends besides the page it asks for, so
        # the jump keeps every filter and the sort.
        "page_jump_fields": [
            (key, value) for key, value in request.query_params.multi_items() if key not in ("page", "searched")
        ],
    }
    return templates.TemplateResponse(request, "screener.html", context)


@router.get("/screener.csv", name="screener_csv")
async def screener_csv(
    period: str = Query(default="annual"),
    exclude_seen: str = Query(default="true"),
    fiscal_year_min: OptionalInt = None,
    fiscal_year_max: OptionalInt = None,
    pe_ratio_min: OptionalFloat = None,
    pe_ratio_max: OptionalFloat = None,
    ev_oi_min: OptionalFloat = None,
    ev_oi_max: OptionalFloat = None,
    market_cap_min: OptionalInt = None,
    market_cap_max: OptionalInt = None,
    roce_min: OptionalFloat = None,
    roce_max: OptionalFloat = None,
    net_profit_margin_min: OptionalFloat = None,
    net_profit_margin_max: OptionalFloat = None,
    stock_exchange: OptionalStr = None,
    industry: OptionalStr = None,
    market_cap_less_than_cash: OptionalStr = None,
    market_cap_less_than_net_cash: OptionalStr = None,
    tangible_book_greater_than_price: bool = Query(default=False),
    operating_income_greater_than_market_cap: bool = Query(default=False),
    market_cap_less_than_working_capital: bool = Query(default=False),
    shares_dropping_cagr_5pct: bool = Query(default=False),
    sort_by: str = Query(default="ticker"),
    sort_order: str = Query(default="asc"),
    conn=Depends(get_connection),
):
    """Full result set (not just the current page) as CSV."""
    filters = _filters_from_query(
        period, exclude_seen, fiscal_year_min, fiscal_year_max, pe_ratio_min, pe_ratio_max,
        ev_oi_min, ev_oi_max, market_cap_min, market_cap_max, roce_min, roce_max,
        net_profit_margin_min, net_profit_margin_max, stock_exchange, industry, market_cap_less_than_cash,
        market_cap_less_than_net_cash, tangible_book_greater_than_price,
        operating_income_greater_than_market_cap, market_cap_less_than_working_capital,
        shares_dropping_cagr_5pct, sort_by, sort_order,
    )

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(screener.search(conn, filters, usd_rates=await _usd_rates(conn, filters)))
    buffer.seek(0)

    return StreamingResponse(
        buffer,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="screener_{filters.period}.csv"'},
    )


@router.post("/companies/{company_id}/seen", name="mark_company_seen")
def mark_company_seen(
    request: Request,
    company_id: int,
    seen: bool = Form(default=True),
    conn=Depends(get_connection),
):
    """Toggle a company's `seen` flag; returns the replacement cell for htmx."""
    companies.set_seen(conn, company_id, seen)
    return templates.TemplateResponse(
        request,
        "partials/seen_toggle.html",
        {"row": {"company_id": company_id, "seen": seen}},
    )


@router.post("/screener/column-order", name="screener_column_order_save")
def screener_column_order_save(column: list[str] = Form(default=[]), conn=Depends(get_connection)):
    """
    Saves the order of the results' columns, as dragged
    (static/js/screener-columns.js): every column but the pinned Ticker, left to
    right, hidden ones included where they sit. The whole order rather than
    "move this one left", so saving the same order twice changes nothing.

    An order that does not name every column exactly once - a page loaded
    before a column was added - is refused with a 409, and the page reloads on
    it rather than saving columns it never showed.
    """
    if not columns_service.is_whole_order(column):
        raise HTTPException(409, "The screener's columns have changed since this page was loaded.")
    screener_columns.save_order(conn, [] if column == columns_service.DEFAULT_ORDER else column)
    return {"order": column}


@router.post("/screener/column-visibility", name="screener_column_visibility_save")
def screener_column_visibility_save(
    column: str = Form(default=""), hidden: bool = Form(default=True), conn=Depends(get_connection)
):
    """
    Hides one of the results' columns - it goes under Hidden columns - or shows
    it again. Kept as a change from the default, and dropped once the column is
    back to it. A column the screener does not have is refused with a 409, and
    the page reloads on it.
    """
    if column not in columns_service.BY_KEY:
        raise HTTPException(409, "The screener's columns have changed since this page was loaded.")
    if hidden == (column in columns_service.DEFAULT_HIDDEN):
        screener_columns.clear_visibility(conn, column)
    else:
        screener_columns.save_visibility(conn, column, hidden)
    return {"column": column, "hidden": hidden}


@router.post("/screener/columns/reset", name="screener_columns_reset")
def screener_columns_reset(conn=Depends(get_connection)):
    """Every column back in its default place, and shown or hidden as by default."""
    screener_columns.reset(conn)
    return {"reset": True}
