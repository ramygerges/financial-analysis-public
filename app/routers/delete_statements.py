from datetime import date, datetime

from fastapi import APIRouter, Depends, Form, Query, Request

from app.db.engine import get_connection
from app.db.repositories import (
    balance_sheets,
    cash_flow_statements,
    companies,
    financial_metrics,
    fiscal_dates,
    income_statements,
)
from app.templating import templates

router = APIRouter()

_STATEMENT_REPOSITORIES = [
    ("income_statements", "income statements", income_statements),
    ("balance_sheets", "balance sheets", balance_sheets),
    ("cash_flow_statements", "cash flow statements", cash_flow_statements),
    ("financial_metrics", "financial metrics", financial_metrics),
]


def _parse_date(raw: str | None) -> date | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        return None


def _base_context(conn, ticker: str, period: str, from_date, to_date):
    return {
        "active_page": "delete",
        "ticker_examples": companies.example_tickers(conn),
        "ticker": ticker,
        "period": period,
        "selected_from": from_date or "",
        "selected_to": to_date or "",
        "dates": [],
        "company": None,
        "deleted": None,
        "message": None,
        "error": None,
    }


@router.get("/delete-statements", name="delete_statements_page")
def delete_statements_page(
    request: Request,
    ticker: str = Query(default=""),
    period: str = Query(default="annual"),
    from_date: str = Query(default=""),
    to_date: str = Query(default=""),
    conn=Depends(get_connection),
):
    ticker = ticker.strip().upper()
    period = period if period in ("annual", "quarter") else "annual"
    context = _base_context(conn, ticker, period, from_date, to_date)

    if ticker:
        company = companies.fetch_from_ticker(conn, ticker)
        if company is None:
            context["error"] = f"No company found with ticker '{ticker}'."
        else:
            context["company"] = company
            context["dates"] = fiscal_dates.available_for_company_and_period(conn, company.id, period)

    return templates.TemplateResponse(request, "delete_statements.html", context)


@router.post("/delete-statements", name="delete_statements_run")
def delete_statements_run(
    request: Request,
    ticker: str = Form(...),
    period: str = Form(default="annual"),
    from_date: str = Form(default=""),
    to_date: str = Form(default=""),
    conn=Depends(get_connection),
):
    ticker = ticker.strip().upper()
    period = period if period in ("annual", "quarter") else "annual"
    context = _base_context(conn, ticker, period, from_date, to_date)

    company = companies.fetch_from_ticker(conn, ticker)
    if company is None:
        context["error"] = f"No company found with ticker '{ticker}'."
        return templates.TemplateResponse(request, "delete_statements.html", context)

    context["company"] = company
    parsed_from, parsed_to = _parse_date(from_date), _parse_date(to_date)

    if parsed_from and parsed_to and parsed_from > parsed_to:
        context["error"] = "The 'from' date must be on or before the 'to' date."
        context["dates"] = fiscal_dates.available_for_company_and_period(conn, company.id, period)
        return templates.TemplateResponse(request, "delete_statements.html", context)

    # Bound parameters throughout - the original interpolated the date range
    # into the SQL string.
    deleted = {
        key: repo.delete_for_company_period_range(conn, company.id, period, parsed_from, parsed_to)
        for key, _, repo in _STATEMENT_REPOSITORIES
    }
    total = sum(deleted.values())

    if total:
        parts = ", ".join(f"{deleted[key]} {label}" for key, label, _ in _STATEMENT_REPOSITORIES)
        scope = f"period: {period}"
        if parsed_from and parsed_to:
            scope += f", {parsed_from} to {parsed_to}"
        elif parsed_from:
            scope += f", from {parsed_from}"
        elif parsed_to:
            scope += f", until {parsed_to}"
        context["message"] = f"Deleted {total} record(s) for {ticker} ({scope}): {parts}."
    else:
        context["message"] = f"Nothing to delete for {ticker} in this period/date range."

    context["deleted"] = deleted
    context["dates"] = fiscal_dates.available_for_company_and_period(conn, company.id, period)
    return templates.TemplateResponse(request, "delete_statements.html", context)


@router.get("/fragments/delete-fiscal-dates", name="delete_fiscal_dates_fragment")
def delete_fiscal_dates_fragment(
    request: Request,
    ticker: str = Query(default=""),
    period: str = Query(default="annual"),
    from_date: str = Query(default=""),
    to_date: str = Query(default=""),
    conn=Depends(get_connection),
):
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
