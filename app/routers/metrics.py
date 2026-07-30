from fastapi import APIRouter, Depends, Request

from app.db.engine import get_connection
from app.db.repositories import balance_sheets, cash_flow_statements, companies, financial_metrics, income_statements
from app.display_specs import (
    BALANCE_SHEET_FIELDS,
    CASH_FLOW_STATEMENT_FIELDS,
    FINANCIAL_METRICS_FIELDS,
    INCOME_STATEMENT_FIELDS,
)
from app.templating import templates

router = APIRouter()


@router.get("/metrics", name="metrics_list_page")
def metrics_list_page(request: Request, conn=Depends(get_connection)):
    return templates.TemplateResponse(
        request,
        "metrics_list.html",
        {"active_page": "metrics", "companies": companies.fetch_all(conn)},
    )


@router.get("/metrics/{company_id}", name="metrics_detail_page")
def metrics_detail_page(request: Request, company_id: int, conn=Depends(get_connection)):
    company = companies.fetch_by_id(conn, company_id)
    context = {"active_page": "metrics", "company": company, "company_id": company_id}

    if company is not None:
        context.update(
            metrics=financial_metrics.fetch_all_for_company(conn, company_id),
            income_statements=income_statements.fetch_all_for_company(conn, company_id),
            balance_sheets=balance_sheets.fetch_all_for_company(conn, company_id),
            cash_flow_statements=cash_flow_statements.fetch_all_for_company(conn, company_id),
            financial_metrics_fields=FINANCIAL_METRICS_FIELDS,
            income_statement_fields=INCOME_STATEMENT_FIELDS,
            balance_sheet_fields=BALANCE_SHEET_FIELDS,
            cash_flow_statement_fields=CASH_FLOW_STATEMENT_FIELDS,
        )

    return templates.TemplateResponse(
        request, "metrics_detail.html", context, status_code=200 if company else 404
    )
