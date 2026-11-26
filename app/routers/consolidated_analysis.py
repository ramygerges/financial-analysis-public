import csv
import io
from datetime import date

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, StreamingResponse

from app import demo_data
from app.db.engine import get_connection
from app.db.repositories import (
    balance_sheets,
    cash_flow_statements,
    companies,
    consolidated_row_order,
    consolidated_row_visibility,
    financial_metrics,
    fiscal_dates,
    income_statements,
)
from app.query_types import OptionalDate, OptionalFloat
from app.routers.commands import run_ingestion
from app.services import jobs, market_prices
from app.services.consolidated_analysis import (
    COLUMN_ORDER,
    DEFAULT_HIDDEN,
    DEFAULT_VIEW,
    LIMIT_PRICE_COLUMNS,
    NON_MONETARY_COLUMNS,
    ROW_METRICS,
    VIEWS,
    arrange_groups,
    build_consolidated_rows,
    build_limit_prices,
    group_of,
    hidden_rows,
    order_to_store,
    todays_market_cap,
    view_metrics,
)
from app.services.limit_workings import against_todays_price, against_year_end_close, build_limit_workings
from app.templating import templates

router = APIRouter()


def _load_statements(conn, company, period):
    """The four statement lists, in the order `build_consolidated_rows` takes them."""
    return (
        income_statements.fetch_all_for_company_and_period(conn, company.id, period),
        balance_sheets.fetch_all_for_company_and_period(conn, company.id, period),
        cash_flow_statements.fetch_all_for_company_and_period(conn, company.id, period),
        financial_metrics.fetch_all_for_company_and_period(conn, company.id, period),
    )


def _statements_currency(statements) -> str | None:
    """
    The currency the limit prices are in, for the price box to show its price
    in: the latest income statement's - the one operating income, and so two of
    the three, come from - or the latest cash flow statement's without one.
    """
    incomes, _, cash_flows, _ = statements
    latest = (incomes or cash_flows or [None])[-1]
    return latest.currency if latest else None


def _view(view: str | None) -> str:
    """The view asked for, or the default for anything that is not one."""
    return view if view in VIEWS else DEFAULT_VIEW


def _load_rows(conn, company, period, from_date, to_date, conversion_multiplier):
    return build_consolidated_rows(
        *_load_statements(conn, company, period),
        from_date=from_date,
        to_date=to_date,
        conversion_multiplier=conversion_multiplier,
    )


@router.get("/consolidated-analysis", name="consolidated_analysis_page")
def consolidated_analysis_page(
    request: Request,
    ticker: str | None = Query(default=None),
    period: str = Query(default="annual"),
    from_date: OptionalDate = None,
    to_date: OptionalDate = None,
    conversion_multiplier: OptionalFloat = None,
    view: str | None = Query(default=None),
    conn=Depends(get_connection),
):
    arranged = arrange_groups(consolidated_row_order.fetch(conn))
    context = {
        "active_page": "consolidated",
        "ticker_examples": companies.example_tickers(conn),
        "ticker": (ticker or "").strip().upper(),
        "period": period if period in ("annual", "quarter") else "annual",
        "from_date": from_date,
        "to_date": to_date,
        "conversion_multiplier": conversion_multiplier,
        # The view shown first; the page switches between the two itself.
        "view": _view(view),
        "views": VIEWS,
        "company": None,
        "rows": None,
        # Each group's rows, in the order they were dragged into (see arrange_groups).
        "row_order": arranged,
        # Per view: whether any of its groups is out of its default order, which
        # is when it offers to put them back.
        "custom_row_order": {
            name: any(arranged[group.key] != list(group.metrics) for group in groups) for name, groups in VIEWS.items()
        },
        # Rows left out of the tables, under each view's Hidden rows instead.
        "hidden_rows": sorted(hidden_rows(consolidated_row_visibility.fetch(conn))),
        "view_metrics": {name: list(view_metrics(name)) for name in VIEWS},
        "non_monetary_columns": NON_MONETARY_COLUMNS,
        "limit_columns": LIMIT_PRICE_COLUMNS,
        # How each limit price was worked out, by fiscal date then column - the
        # workings a limit price's cell opens when the pointer rests on it.
        "limit_workings": {},
        "latest_fiscal_date": None,
        "statements_currency": None,
        # names the shared partials/fiscal_date_fields.html partial expects
        "dates": [],
        "selected_from": from_date,
        "selected_to": to_date,
        "error": None,
    }

    if conversion_multiplier is not None and conversion_multiplier <= 0:
        context["error"] = "Conversion multiplier must be greater than 0."
        return templates.TemplateResponse(request, "consolidated_analysis.html", context)

    if context["ticker"]:
        company = companies.fetch_from_ticker(conn, context["ticker"])
        if company is None:
            context["error"] = f"No company found with ticker '{context['ticker']}'."
        else:
            context["company"] = company
            context["dates"] = fiscal_dates.available_for_company_and_period(conn, company.id, context["period"])
            # Most recent first: the latest year is the one compared with today's price.
            context["latest_fiscal_date"] = context["dates"][0].isoformat() if context["dates"] else None
            statements = _load_statements(conn, company, context["period"])
            context["rows"] = build_consolidated_rows(
                *statements, from_date=from_date, to_date=to_date, conversion_multiplier=conversion_multiplier
            )
            context["limit_workings"] = build_limit_workings(
                *statements, from_date=from_date, to_date=to_date, conversion_multiplier=conversion_multiplier
            )
            context["statements_currency"] = _statements_currency(statements)

    return templates.TemplateResponse(request, "consolidated_analysis.html", context)


@router.get("/consolidated-analysis/price-gaps", name="consolidated_price_gaps_fragment")
async def consolidated_price_gaps_fragment(
    request: Request,
    ticker: str = Query(default=""),
    period: str = Query(default="annual"),
    from_date: OptionalDate = None,
    to_date: OptionalDate = None,
    price: OptionalFloat = None,
    price_currency: str = Query(default=""),
    conn=Depends(get_connection),
):
    """
    How far the price is below or above each limit price, for the price box
    above the table: Yahoo's latest price for the box, anything wrong with the
    price beside it, and each percentage out of band into its cell
    (partials/price_gaps.html).

    The box shows its price in the currency the limit prices are in, or the one
    the stock trades in - `price_currency` says which, and so which one a typed
    `price` is in. Anything but the statements' currency is the trading one.

    The latest period's limit prices are compared with today's price - `price`
    when one is typed into the box, in the currency the stock trades in, and
    Yahoo's latest otherwise. Each earlier period's are compared with what the
    stock closed at on that period's fiscal date, converted at that day's
    rate: its figures were what the market had to go on then, and judging them
    by today's price would credit them with everything that came after.

    Each slot also carries how its percentage was reached (limit_workings),
    for the workings its cell opens when the pointer rests on it.

    Beside the box, out of band too, the market cap at its price: in the
    currency the box shows - the statements', or the one the stock trades in,
    in its major unit, pounds rather than pence.

    Its own request, so the table never waits on Yahoo - the Compare Stocks
    arrangement - and a changed price recomputes these alone, not the page.
    Quarterly figures' limit prices are annualized (build_limit_prices), so a
    quarter's or a half's meet the price on the same footing as a year's.
    """
    company = companies.fetch_from_ticker(conn, ticker.strip().upper()) if ticker.strip() else None
    if company is None:
        return HTMLResponse("")

    period = period if period in ("annual", "quarter") else "annual"
    statements = _load_statements(conn, company, period)
    limit_prices = build_limit_prices(*statements, from_date=from_date, to_date=to_date)
    currencies = sorted(
        {limit.currency for prices in limit_prices.values() for limit in prices.values() if limit.value is not None and limit.currency}
    )
    # The company's latest period, whichever dates are on show: it alone is
    # compared with today's price.
    latest = max((statement.fiscal_date for group in statements for statement in group), default=None)
    latest_date = latest.isoformat() if latest else None
    statements_currency = _statements_currency(statements)
    in_statements_currency = bool(statements_currency) and price_currency.strip() == statements_currency
    basis = await market_prices.fetch_price_basis(
        company.ticker,
        typed=price,
        typed_currency=statements_currency if in_statements_currency else None,
        fallback_currency=company.currency,
        value_currencies=currencies,
        year_ends=[date.fromisoformat(day) for day in limit_prices if day != latest_date],
    )
    closes = {day.isoformat(): close for day, close in basis.closes.items()}
    workings = {
        day: {
            column: (
                against_todays_price(limit, basis, statements_currency if in_statements_currency else None)
                if day == latest_date
                else against_year_end_close(limit, closes.get(day))
            )
            for column, limit in prices.items()
        }
        for day, prices in limit_prices.items()
    }

    # The currency the box shows its price in: the statements', unless it is
    # showing the trading one - or has to, without a rate into the statements'.
    shown = (
        statements_currency
        if in_statements_currency and basis.in_currency(statements_currency) is not None
        else basis.major_currency
    )

    context = {
        "basis": basis,
        "market_cap": todays_market_cap(basis.in_currency(shown), shown, statements[0]),
        "currencies": currencies,
        "limit_prices": limit_prices,
        "limit_columns": LIMIT_PRICE_COLUMNS,
        "latest_date": latest_date,
        "closes": closes,
        "workings": workings,
        "statements_currency": statements_currency,
    }
    return templates.TemplateResponse(request, "partials/price_gaps.html", context)


@router.post("/consolidated-analysis/row-order", name="consolidated_row_order_save")
def consolidated_row_order_save(row: list[str] = Form(default=[]), conn=Depends(get_connection)):
    """
    Saves the order of one group of the table's rows, as dragged
    (static/js/reorder.js): every metric in the group, top to bottom, as the
    page now shows them - each of a view's sections is dragged on its own. The
    whole group rather than "move this one up", so saving the same order twice
    changes nothing, and the other groups keep the order they had.

    An order that does not name exactly one group's metrics, each once - a page
    loaded before a metric was added or moved - is refused with a 409, and the
    page reloads on it rather than saving rows it never showed.
    """
    group = group_of(row)
    if group is None:
        raise HTTPException(409, "The table's rows have changed since this page was loaded.")
    arranged = arrange_groups(consolidated_row_order.fetch(conn))
    arranged[group.key] = row
    consolidated_row_order.save(conn, order_to_store(arranged))
    return {"order": row}


@router.post("/consolidated-analysis/row-visibility", name="consolidated_row_visibility_save")
def consolidated_row_visibility_save(
    metric: str = Form(default=""), hidden: bool = Form(default=True), conn=Depends(get_connection)
):
    """
    Hides one of the table's rows - it goes under its view's Hidden rows - or
    shows it again (static/js/consolidated-view.js). Kept as a change from the
    default, and dropped once the row is back to it. A metric the table does
    not have - a page loaded before one was renamed - is refused with a 409,
    and the page reloads on it.
    """
    if metric not in ROW_METRICS:
        raise HTTPException(409, "The table's rows have changed since this page was loaded.")
    if hidden == (metric in DEFAULT_HIDDEN):
        consolidated_row_visibility.clear(conn, metric)
    else:
        consolidated_row_visibility.save(conn, metric, hidden)
    return {"metric": metric, "hidden": hidden}


@router.post("/consolidated-analysis/row-order/reset", name="consolidated_row_order_reset")
def consolidated_row_order_reset(view: str = Form(default=""), conn=Depends(get_connection)):
    """
    One view's rows back to their default order - the other view's stay as
    dragged. The answer tells htmx to reload the page, which then shows it.
    """
    if view not in VIEWS:
        raise HTTPException(422, "Unknown view.")
    arranged = arrange_groups(consolidated_row_order.fetch(conn))
    for group in VIEWS[view]:
        arranged[group.key] = list(group.metrics)
    consolidated_row_order.save(conn, order_to_store(arranged))
    return HTMLResponse("", headers={"HX-Refresh": "true"})


@router.get("/consolidated-analysis.csv", name="consolidated_analysis_csv")
def consolidated_analysis_csv(
    ticker: str = Query(...),
    period: str = Query(default="annual"),
    from_date: OptionalDate = None,
    to_date: OptionalDate = None,
    conversion_multiplier: OptionalFloat = None,
    view: str | None = Query(default=None),
    conn=Depends(get_connection),
):
    """
    The table as a CSV, one row per fiscal date. With a `view`, that view's
    columns but the hidden ones - the page's export of what it shows - in
    their default order whatever the rows were dragged into, so what reads the
    file is not upset by a drag. Without one, every column.
    """
    ticker = ticker.strip().upper()
    company = companies.fetch_from_ticker(conn, ticker)
    if company is None:
        return StreamingResponse(iter([""]), media_type="text/csv")

    rows = _load_rows(conn, company, period, from_date, to_date, conversion_multiplier)
    if view in VIEWS:
        hidden = hidden_rows(consolidated_row_visibility.fetch(conn))
        columns = ["Fiscal Date", *(metric for metric in view_metrics(view) if metric not in hidden)]
    else:
        columns = COLUMN_ORDER
    suffix = f"_{view}" if view in VIEWS else ""

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    buffer.seek(0)

    return StreamingResponse(
        buffer,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{ticker}_{period}_consolidated_analysis{suffix}.csv"'},
    )


@router.post("/consolidated-analysis/update", name="consolidated_analysis_update")
async def consolidated_analysis_update(
    request: Request,
    ticker: str = Form(default=""),
    period: str = Form(default="annual"),
    conn=Depends(get_connection),
):
    """
    Fetch the statements not stored yet for the ticker and period in the form -
    Execute Commands' normal run, without leaving the analysis.

    The source is the one the company was ADDED with rather than a choice made
    here: a DART company updated through FMP fails on a profile FMP doesn't
    have, and the analysis form has no business offering that mistake. For the
    same reason a ticker that isn't stored yet is refused - adding a company is
    where its source gets chosen, and that is Execute Commands' job.

    A second click while the first fetch is still running shows that fetch's
    card rather than racing it: both would find the same dates missing, and the
    loser's insert would fail on the unique (company, date, period) key.
    """
    ticker = ticker.strip().upper()
    period = period if period in ("annual", "quarter") else "annual"

    def progress(job=None, error=None):
        return templates.TemplateResponse(
            request, "partials/analysis_update_progress.html", {"job": job, "error": error}
        )

    if not ticker:
        return progress(error="Enter a ticker symbol.")

    company = companies.fetch_from_ticker(conn, ticker)
    if company is None:
        return progress(
            error=f"No company found with ticker '{ticker}'. Add it from Execute Commands, where its data source is chosen."
        )

    if company.data_source == demo_data.DEMO_SOURCE:
        return progress(error=f"{company.ticker} is a made-up demo company, so there is nowhere to fetch more statements from.")

    key = f"update:{company.ticker}:{period}"
    job = jobs.registry.running(key)
    if job is None:
        source = company.data_source
        job = jobs.registry.create(f"Update {company.ticker} ({period}, {source})", total=1, key=key)
        jobs.run_in_background(run_ingestion(job, company.ticker, period, source))

    return progress(job)


@router.get("/consolidated-analysis/update/{job_id}", name="consolidated_analysis_update_progress")
def consolidated_analysis_update_progress(request: Request, job_id: str):
    """Same as Execute Commands' progress fragment, but the finished card refreshes the analysis."""
    job = jobs.registry.get(job_id)
    return templates.TemplateResponse(
        request,
        "partials/analysis_update_progress.html",
        {"job": job, "error": None if job else "That job is no longer available."},
    )


@router.get("/fragments/company-search", name="company_search_fragment")
def company_search_fragment(
    q: str = Query(default=""),
    limit: int = Query(default=8, ge=1, le=25),
    conn=Depends(get_connection),
):
    """
    Ticker/name suggestions for the analysis form's autocomplete.

    JSON rather than an HTML fragment because the dropdown needs keyboard
    navigation over the results, which is state the client owns - htmx would
    have to re-fetch to move a highlight.
    """
    matches = companies.search(conn, q, limit)
    return {
        "results": [
            {
                # Only the metrics page's company switcher uses this, to build
                # the /metrics/{id} link it navigates to - every other consumer
                # of this endpoint keys off the ticker.
                "id": company.id,
                "ticker": company.ticker,
                "name": company.name,
                "exchange": company.stock_exchange_short_name,
                # Lets Execute Commands preselect the provider that produced a
                # company, so re-ingesting a DART ticker doesn't silently go to
                # FMP and fail.
                "source": company.data_source,
            }
            for company in matches
        ]
    }


@router.get("/fragments/fiscal-dates", name="fiscal_dates_fragment")
def fiscal_dates_fragment(
    request: Request,
    ticker: str = Query(default=""),
    period: str = Query(default="annual"),
    from_date: str = Query(default=""),
    to_date: str = Query(default=""),
    conn=Depends(get_connection),
):
    """Both fiscal-date selects, swapped in by htmx when the ticker or period changes."""
    dates: list[date] = []
    ticker = ticker.strip().upper()
    if ticker:
        company = companies.fetch_from_ticker(conn, ticker)
        if company is not None:
            dates = fiscal_dates.available_for_company_and_period(conn, company.id, period)

    return templates.TemplateResponse(
        request,
        "partials/fiscal_date_fields.html",
        {"dates": dates, "selected_from": from_date, "selected_to": to_date},
    )
