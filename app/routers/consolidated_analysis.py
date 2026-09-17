import csv
import io
from datetime import date

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import StreamingResponse

from app.db.engine import get_connection
from app.db.repositories import (
    balance_sheets,
    cash_flow_statements,
    companies,
    financial_metrics,
    fiscal_dates,
    income_statements,
)
from app.query_types import OptionalDate, OptionalFloat
from app.routers.commands import run_ingestion
from app.services import jobs
from app.services.consolidated_analysis import COLUMN_ORDER, NON_MONETARY_COLUMNS, build_consolidated_rows
from app.templating import templates

router = APIRouter()


def _load_rows(conn, company, period, from_date, to_date, conversion_multiplier):
    return build_consolidated_rows(
        income_statements.fetch_all_for_company_and_period(conn, company.id, period),
        balance_sheets.fetch_all_for_company_and_period(conn, company.id, period),
        cash_flow_statements.fetch_all_for_company_and_period(conn, company.id, period),
        financial_metrics.fetch_all_for_company_and_period(conn, company.id, period),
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
    conn=Depends(get_connection),
):
    context = {
        "active_page": "consolidated",
        "ticker": (ticker or "").strip().upper(),
        "period": period if period in ("annual", "quarter") else "annual",
        "from_date": from_date,
        "to_date": to_date,
        "conversion_multiplier": conversion_multiplier,
        "company": None,
        "rows": None,
        "columns": COLUMN_ORDER,
        "non_monetary_columns": NON_MONETARY_COLUMNS,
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
            context["rows"] = _load_rows(
                conn, company, context["period"], from_date, to_date, conversion_multiplier
            )

    return templates.TemplateResponse(request, "consolidated_analysis.html", context)


@router.get("/consolidated-analysis.csv", name="consolidated_analysis_csv")
def consolidated_analysis_csv(
    ticker: str = Query(...),
    period: str = Query(default="annual"),
    from_date: OptionalDate = None,
    to_date: OptionalDate = None,
    conversion_multiplier: OptionalFloat = None,
    conn=Depends(get_connection),
):
    ticker = ticker.strip().upper()
    company = companies.fetch_from_ticker(conn, ticker)
    if company is None:
        return StreamingResponse(iter([""]), media_type="text/csv")

    rows = _load_rows(conn, company, period, from_date, to_date, conversion_multiplier)

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=COLUMN_ORDER, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    buffer.seek(0)

    return StreamingResponse(
        buffer,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{ticker}_{period}_consolidated_analysis.csv"'},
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
