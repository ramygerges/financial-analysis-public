import csv
import io
from datetime import date

from fastapi import APIRouter, Depends, Query, Request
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
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    conversion_multiplier: float | None = Query(default=None),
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
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    conversion_multiplier: float | None = Query(default=None),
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
