from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request

from app.db.engine import get_connection
from app.db.repositories import balance_sheets, cash_flow_statements, companies, financial_metrics, income_statements
from app.display_specs import (
    BALANCE_SHEET_FIELDS,
    CASH_FLOW_STATEMENT_FIELDS,
    FINANCIAL_METRICS_FIELDS,
    INCOME_STATEMENT_FIELDS,
)
from app.query_types import OptionalFloat, OptionalInt
from app.services import market_prices
from app.services.dcf_valuation import DCFInputs, value
from app.templating import templates

router = APIRouter()


PAGE_SIZE = 20


def _company_list_context(conn, query: str, page: int) -> dict:
    """
    One page of the company list, shared by the full page and the htmx fragment.

    `page` is clamped rather than trusted: narrowing the search from page 7 of a
    browse down to a two-page result has to land somewhere real.
    """
    total = companies.count_matching(conn, query)
    total_pages = max(1, -(-total // PAGE_SIZE))
    page = min(max(page, 1), total_pages)
    return {
        "active_page": "metrics",
        "companies": companies.fetch_page(conn, query, limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE),
        "query": query,
        "total": total,
        "page": page,
        "total_pages": total_pages,
    }


@router.get("/metrics", name="metrics_list_page")
def metrics_list_page(
    request: Request,
    q: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    conn=Depends(get_connection),
):
    return templates.TemplateResponse(request, "metrics_list.html", _company_list_context(conn, q, page))


@router.get("/fragments/metrics-companies", name="metrics_companies_fragment")
def metrics_companies_fragment(
    request: Request,
    q: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    conn=Depends(get_connection),
):
    """
    The list on its own, re-fetched as you type or page.

    Under /fragments rather than /metrics/... so `metrics_detail_page`'s path
    parameter can never mistake it for a company id.
    """
    context = _company_list_context(conn, q, page)
    response = templates.TemplateResponse(request, "partials/company_list.html", context)

    # Point the address bar at the page, not at this fragment, so a reload - or
    # the back button after opening a company - returns to the same search and
    # page rather than to a bare list of rows.
    params = urlencode({k: v for k, v in (("q", q), ("page", context["page"])) if v and v != 1})
    response.headers["HX-Push-Url"] = f"{request.url_for('metrics_list_page').path}{'?' + params if params else ''}"
    return response


@router.get("/metrics/{company_id}", name="metrics_detail_page")
def metrics_detail_page(
    request: Request, company_id: int, period: str = Query(default="annual"), conn=Depends(get_connection)
):
    """
    `period` picks the statements the four statement tabs show - annual, or
    quarterly. One at a time: a table holding both puts a year's figures beside
    a quarter's, with nothing but the column's date to tell them apart.
    """
    company = companies.fetch_by_id(conn, company_id)
    period = period if period in ("annual", "quarter") else "annual"
    context = {"active_page": "metrics", "company": company, "company_id": company_id, "period": period}

    def newest_first(repository):
        return list(reversed(repository.fetch_all_for_company_and_period(conn, company_id, period)))

    if company is not None:
        context.update(
            metrics=newest_first(financial_metrics),
            income_statements=newest_first(income_statements),
            balance_sheets=newest_first(balance_sheets),
            cash_flow_statements=newest_first(cash_flow_statements),
            financial_metrics_fields=FINANCIAL_METRICS_FIELDS,
            income_statement_fields=INCOME_STATEMENT_FIELDS,
            balance_sheet_fields=BALANCE_SHEET_FIELDS,
            cash_flow_statement_fields=CASH_FLOW_STATEMENT_FIELDS,
            # For the valuation's price box - annual, whichever period the tabs show, as the valuation is.
            statements_currency=_values_currency(
                cash_flow_statements.fetch_all_for_company_and_period(conn, company_id, "annual")
            ),
        )

    return templates.TemplateResponse(
        request, "metrics_detail.html", context, status_code=200 if company else 404
    )


@router.get("/metrics/{company_id}/trends.json", name="metrics_trends_json")
def metrics_trends_json(company_id: int, period: str = Query(default="annual"), conn=Depends(get_connection)):
    """Series for the Chart.js trend charts on the detail page."""
    income = income_statements.fetch_all_for_company_and_period(conn, company_id, period)
    balance = {b.fiscal_date: b for b in balance_sheets.fetch_all_for_company_and_period(conn, company_id, period)}
    cash_flow = {c.fiscal_date: c for c in cash_flow_statements.fetch_all_for_company_and_period(conn, company_id, period)}

    labels, revenue, operating_income, net_income, roce, fcf, margin = [], [], [], [], [], [], []
    for statement in income:
        labels.append(statement.fiscal_date.strftime("%Y-%m-%d"))
        revenue.append(statement.revenue)
        operating_income.append(statement.operating_income)
        net_income.append(statement.net_income)
        margin.append(round(statement.operating_income / statement.revenue * 100, 2) if statement.revenue else None)

        sheet = balance.get(statement.fiscal_date)
        capital_employed = (
            sheet.total_assets - sheet.total_current_liabilities
            if sheet and sheet.total_assets is not None and sheet.total_current_liabilities is not None
            else None
        )
        roce.append(
            round(statement.operating_income / capital_employed * 100, 2)
            if capital_employed and statement.operating_income is not None
            else None
        )

        flow = cash_flow.get(statement.fiscal_date)
        fcf.append(flow.free_cash_flow if flow else None)

    return {
        "labels": labels,
        "series": {
            "revenue": revenue,
            "operating_income": operating_income,
            "net_income": net_income,
            "free_cash_flow": fcf,
            "roce": roce,
            "operating_margin": margin,
        },
    }


def _total_debt(sheet) -> int:
    """
    Interest-bearing debt for the enterprise-to-equity bridge.

    Prefers the provider's own `totalDebt`, which already folds in capital lease
    obligations for filers that report them separately - summing the components
    ourselves would double-count those. Falls back to short + long term debt
    only when `totalDebt` is missing.
    """
    if sheet is None:
        return 0
    if sheet.total_debt is not None:
        return sheet.total_debt
    return (sheet.short_term_debt or 0) + (sheet.long_term_debt or 0)


def _values_currency(cash_flows) -> str | None:
    """
    The currency the valuation's values are in, for the price box to show its
    price in: the latest annual cash flow statement's, whose free cash flow
    the DCF is built from.
    """
    return cash_flows[-1].currency if cash_flows else None


@router.get("/metrics/{company_id}/valuation", name="metrics_valuation_fragment")
async def metrics_valuation_fragment(
    request: Request,
    company_id: int,
    growth_rate: OptionalFloat = None,
    discount_rate: OptionalFloat = None,
    years_projected: OptionalInt = None,
    price: OptionalFloat = None,
    price_currency: str = Query(default=""),
    conn=Depends(get_connection),
):
    """
    DCF valuation, seeded from the company's most recent annual statements.
    Recomputed via htmx whenever an assumption changes; a cleared input falls
    back to its default rather than erroring.

    Both values per share are also compared with today's price - `price` when
    one is typed in, and Yahoo's latest otherwise - converted into the currency
    the statements report in. The values come from the cash flow statement's
    free cash flow, so theirs is the currency they are in.

    The box shows its price in that currency, or the one the stock trades in -
    `price_currency` says which, and so which one a typed `price` is in.
    Anything but the values' currency is the trading one.
    """
    growth_rate = 5.0 if growth_rate is None else growth_rate
    discount_rate = 0.10 if discount_rate is None else discount_rate
    years_projected = 10 if years_projected is None else min(max(years_projected, 1), 50)

    company = companies.fetch_by_id(conn, company_id)
    context = {
        "company": company,
        "growth_rate": growth_rate,
        "discount_rate": discount_rate,
        "years_projected": years_projected,
        "result": None,
        "inputs": None,
        "error": None,
        "basis": None,
        "statements_currency": None,
    }
    if company is None:
        context["error"] = "Company not found."
        return templates.TemplateResponse(request, "partials/valuation.html", context)

    income = income_statements.fetch_all_for_company_and_period(conn, company_id, "annual")
    cash_flows = cash_flow_statements.fetch_all_for_company_and_period(conn, company_id, "annual")
    sheets = balance_sheets.fetch_all_for_company_and_period(conn, company_id, "annual")

    latest_cash_flow = cash_flows[-1] if cash_flows else None
    latest_income = income[-1] if income else None
    latest_sheet = sheets[-1] if sheets else None

    # Asked for even when no DCF can be built, so the price box still shows
    # Yahoo's price rather than waiting on one that never comes.
    statements_currency = _values_currency(cash_flows)
    currencies = [statements_currency] if statements_currency else []
    in_statements_currency = bool(statements_currency) and price_currency.strip() == statements_currency
    basis = await market_prices.fetch_price_basis(
        company.ticker,
        typed=price,
        typed_currency=statements_currency if in_statements_currency else None,
        fallback_currency=company.currency,
        value_currencies=currencies,
    )
    context.update(
        basis=basis,
        currencies=currencies,
        statements_currency=statements_currency,
        # The currency the box shows: the line under the values gives the price in the others.
        shown=statements_currency if in_statements_currency else basis.currency,
    )

    if latest_cash_flow is None or latest_cash_flow.free_cash_flow is None:
        context["error"] = "No annual free cash flow stored for this company, so a DCF can't be built."
        return templates.TemplateResponse(request, "partials/valuation.html", context)
    if latest_income is None or not latest_income.weighted_average_shs_out_dil:
        context["error"] = "No annual diluted share count stored for this company."
        return templates.TemplateResponse(request, "partials/valuation.html", context)

    inputs = DCFInputs(
        latest_annual_free_cash_flow=latest_cash_flow.free_cash_flow,
        growth_rate=growth_rate,
        discount_rate=discount_rate,
        years_projected=years_projected,
        shares_outstanding=latest_income.weighted_average_shs_out_dil,
        cash_and_cash_equivalents=(latest_sheet.cash_and_short_term_investments or 0) if latest_sheet else 0,
        total_debt=_total_debt(latest_sheet),
    )
    context["inputs"] = inputs
    context["based_on"] = latest_cash_flow.fiscal_date
    context["value_currency"] = latest_cash_flow.currency

    try:
        context["result"] = value(inputs)
    except ValueError as exc:
        context["error"] = str(exc)

    return templates.TemplateResponse(request, "partials/valuation.html", context)

