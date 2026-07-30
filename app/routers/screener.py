import csv
import io

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import StreamingResponse

from app.db.engine import get_connection
from app.db.repositories import companies, screener
from app.db.repositories.screener import ScreenerFilters, parse_exchanges
from app.templating import query_string_with, templates

router = APIRouter()

PAGE_SIZE = 50

CSV_COLUMNS = [
    "ticker",
    "name",
    "industry",
    "stock_exchange_short_name",
    "currency",
    "fiscal_date",
    "market_cap",
    "enterprise_value",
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
        ("Market Cap", filters.market_cap_min, filters.market_cap_max),
        ("ROCE", filters.roce_min, filters.roce_max),
        ("Net Profit Margin", filters.net_profit_margin_min, filters.net_profit_margin_max),
        ("Fiscal Year", filters.fiscal_year_min, filters.fiscal_year_max),
    ]
    for label, minimum, maximum in pairs:
        if minimum is not None and maximum is not None and minimum > maximum:
            return f"{label} minimum must be less than or equal to its maximum."
    return None


@router.get("/screener", name="screener_page")
def screener_page(
    request: Request,
    searched: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    period: str = Query(default="annual"),
    exclude_seen: str = Query(default="true"),
    fiscal_year_min: int | None = Query(default=None),
    fiscal_year_max: int | None = Query(default=None),
    pe_ratio_min: float | None = Query(default=None),
    pe_ratio_max: float | None = Query(default=None),
    ev_oi_min: float | None = Query(default=None),
    ev_oi_max: float | None = Query(default=None),
    market_cap_min: int | None = Query(default=None),
    market_cap_max: int | None = Query(default=None),
    roce_min: float | None = Query(default=None),
    roce_max: float | None = Query(default=None),
    net_profit_margin_min: float | None = Query(default=None),
    net_profit_margin_max: float | None = Query(default=None),
    stock_exchange: str | None = Query(default=None),
    market_cap_less_than_cash: str | None = Query(default=None),
    market_cap_less_than_net_cash: str | None = Query(default=None),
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
        net_profit_margin_min, net_profit_margin_max, stock_exchange, market_cap_less_than_cash,
        market_cap_less_than_net_cash, tangible_book_greater_than_price,
        operating_income_greater_than_market_cap, market_cap_less_than_working_capital,
        shares_dropping_cagr_5pct, sort_by, sort_order,
    )
    error = _validate(filters)

    rows, total, total_pages = None, 0, 0
    if searched and not error:
        total = screener.count(conn, filters)
        total_pages = max(1, -(-total // PAGE_SIZE))
        page = min(page, total_pages)
        rows = screener.search(conn, filters, limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE)

    context = {
        "active_page": "screener",
        "filters": filters,
        "stock_exchange_raw": stock_exchange or "",
        "rows": rows,
        "total": total,
        "page": page,
        "total_pages": total_pages,
        "page_size": PAGE_SIZE,
        "searched": searched,
        "error": error,
        "query_string": str(request.query_params),
        # Link builders that preserve every active filter (see app/templating.py).
        "sort_link": lambda key, order: query_string_with(request, sort_by=key, sort_order=order, page=1, searched="true"),
        "page_link": lambda target_page: query_string_with(request, page=target_page, searched="true"),
    }
    return templates.TemplateResponse(request, "screener.html", context)


@router.get("/screener.csv", name="screener_csv")
def screener_csv(
    period: str = Query(default="annual"),
    exclude_seen: str = Query(default="true"),
    fiscal_year_min: int | None = Query(default=None),
    fiscal_year_max: int | None = Query(default=None),
    pe_ratio_min: float | None = Query(default=None),
    pe_ratio_max: float | None = Query(default=None),
    ev_oi_min: float | None = Query(default=None),
    ev_oi_max: float | None = Query(default=None),
    market_cap_min: int | None = Query(default=None),
    market_cap_max: int | None = Query(default=None),
    roce_min: float | None = Query(default=None),
    roce_max: float | None = Query(default=None),
    net_profit_margin_min: float | None = Query(default=None),
    net_profit_margin_max: float | None = Query(default=None),
    stock_exchange: str | None = Query(default=None),
    market_cap_less_than_cash: str | None = Query(default=None),
    market_cap_less_than_net_cash: str | None = Query(default=None),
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
        net_profit_margin_min, net_profit_margin_max, stock_exchange, market_cap_less_than_cash,
        market_cap_less_than_net_cash, tangible_book_greater_than_price,
        operating_income_greater_than_market_cap, market_cap_less_than_working_capital,
        shares_dropping_cagr_5pct, sort_by, sort_order,
    )

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(screener.search(conn, filters))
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
