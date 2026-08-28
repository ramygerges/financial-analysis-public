"""
Converting raw FMP JSON into our model objects.

The original scattered this across `financial_statements_controller.py` as long
chains of defensive `.get()`/`isinstance`/`.isdigit()` checks inline in each
constructor call. Here the coercion helpers and the required-field lists are
named and testable, and each `parse_*` returns None when a required field is
missing (same outcome as before: that statement is skipped and logged).

Field-for-field faithful to the original, including its quirks:
- `owners_earnings`/`growth_capex`/`maintenance_capex`/`owners_earnings_per_share`
  are never populated (FMP's owner_earnings endpoint has no callers), so they
  stay NULL.
- `depreciation_and_amortization` on cash flow statements WAS a required int in
  the original (a bare `int()`, not its int-or-none helper). It is now optional,
  because DART has no value to give: Korean filers report a single "adjustments"
  line in the cash flow statement instead of itemising depreciation, so requiring
  it would skip every DART cash flow statement outright. Every FMP payload still
  carries the field, so nothing changes for FMP-sourced companies.
"""

import logging
from datetime import datetime

from app.models import BalanceSheet, CashFlowStatement, Company, FinancialMetrics, IncomeStatement

logger = logging.getLogger(__name__)

COMPANY_REQUIRED_FIELDS = ["companyName", "symbol", "exchange", "exchangeShortName"]

INCOME_STATEMENT_REQUIRED_FIELDS = [
    "date", "revenue", "costOfRevenue", "grossProfit", "operatingExpenses",
    "operatingIncome", "netIncome", "epsdiluted", "weightedAverageShsOutDil",
]

BALANCE_SHEET_REQUIRED_FIELDS = [
    "date", "totalCurrentAssets", "propertyPlantEquipmentNet", "totalNonCurrentAssets",
    "totalAssets", "totalCurrentLiabilities", "totalLiabilities", "commonStock",
    "totalStockholdersEquity",
]

CASH_FLOW_REQUIRED_FIELDS = ["date", "netIncome"]


def int_or_none(value):
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def float_or_none(value):
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def _fiscal_date(raw: dict):
    return datetime.strptime(raw["date"], "%Y-%m-%d").date()


def _missing_required(raw: dict, required: list[str], label: str, ticker: str) -> bool:
    for field in required:
        if raw.get(field) is None:
            logger.warning("Skipping %s for %s: required field '%s' is missing or null", label, ticker, field)
            return True
    return False


def parse_company(profile: dict) -> Company | None:
    # The original falls back to exchangeShortName when `exchange` is blank.
    exchange = profile.get("exchange")
    if not exchange or not str(exchange).strip():
        exchange = profile.get("exchangeShortName", "")

    for field in COMPANY_REQUIRED_FIELDS:
        value = exchange if field == "exchange" else profile.get(field)
        if value is None or not str(value).strip():
            logger.warning("Cannot create company: required field '%s' is missing or blank", field)
            return None

    market_cap = profile.get("mktCap")
    currency = profile.get("currency")
    industry = profile.get("industry")
    description = profile.get("description")
    employees = profile.get("fullTimeEmployees")

    return Company(
        name=profile["companyName"],
        ticker=profile["symbol"],
        market_cap=market_cap if isinstance(market_cap, int) and market_cap > 0 else None,
        currency=currency if isinstance(currency, str) and currency else None,
        industry=industry if isinstance(industry, str) and industry else None,
        description=description if isinstance(description, str) and description else None,
        stock_exchange=exchange,
        stock_exchange_short_name=profile["exchangeShortName"],
        full_time_employees=int(employees) if isinstance(employees, str) and employees.isdigit() and int(employees) > 0 else None,
    )


def parse_income_statement(raw: dict, company_id: int, period: str, ticker: str = "") -> IncomeStatement | None:
    if _missing_required(raw, INCOME_STATEMENT_REQUIRED_FIELDS, "income statement", ticker):
        return None
    return IncomeStatement(
        company_id=company_id,
        currency=raw.get("reportedCurrency") or "USD",
        period=period,
        fiscal_date=_fiscal_date(raw),
        revenue=int(raw["revenue"]),
        cost_of_revenue=int(raw["costOfRevenue"]),
        gross_profit=int(raw["grossProfit"]),
        gross_profit_ratio=float_or_none(raw.get("grossProfitRatio")),
        research_and_development_expenses=int_or_none(raw.get("researchAndDevelopmentExpenses")),
        general_and_administrative_expenses=int_or_none(raw.get("generalAndAdministrativeExpenses")),
        selling_and_marketing_expenses=int_or_none(raw.get("sellingAndMarketingExpenses")),
        selling_general_and_administrative_expenses=int_or_none(raw.get("sellingGeneralAndAdministrativeExpenses")),
        other_expenses=int_or_none(raw.get("otherExpenses")),
        operating_expenses=int_or_none(raw.get("operatingExpenses")),
        cost_and_expenses=int_or_none(raw.get("costAndExpenses")),
        interest_income=int_or_none(raw.get("interestIncome")),
        interest_expense=int_or_none(raw.get("interestExpense")),
        depreciation_and_amortization=int_or_none(raw.get("depreciationAndAmortization")),
        ebitda=int_or_none(raw.get("ebitda")),
        ebitda_ratio=float_or_none(raw.get("ebitdaratio")),
        operating_income=int_or_none(raw.get("operatingIncome")),
        operating_income_ratio=float_or_none(raw.get("operatingIncomeRatio")),
        total_other_income_expenses_net=int_or_none(raw.get("totalOtherIncomeExpensesNet")),
        income_before_tax=int_or_none(raw.get("incomeBeforeTax")),
        income_before_tax_ratio=float_or_none(raw.get("incomeBeforeTaxRatio")),
        income_tax_expense=int_or_none(raw.get("incomeTaxExpense")),
        net_income=int_or_none(raw.get("netIncome")),
        net_income_ratio=float_or_none(raw.get("netIncomeRatio")),
        eps_diluted=float_or_none(raw.get("epsdiluted")),
        weighted_average_shs_out_dil=int(raw["weightedAverageShsOutDil"]),
    )


def parse_balance_sheet(raw: dict, company_id: int, period: str, wacc: float | None, ticker: str = "") -> BalanceSheet | None:
    if _missing_required(raw, BALANCE_SHEET_REQUIRED_FIELDS, "balance sheet", ticker):
        return None
    return BalanceSheet(
        company_id=company_id,
        currency=raw.get("reportedCurrency") or "USD",
        period=period,
        fiscal_date=_fiscal_date(raw),
        total_current_assets=int(raw["totalCurrentAssets"]),
        property_plant_equipment_net=int(raw["propertyPlantEquipmentNet"]),
        total_non_current_assets=int(raw["totalNonCurrentAssets"]),
        total_assets=int(raw["totalAssets"]),
        total_current_liabilities=int(raw["totalCurrentLiabilities"]),
        total_liabilities=int(raw["totalLiabilities"]),
        common_stock=int(raw["commonStock"]),
        total_stockholders_equity=int(raw["totalStockholdersEquity"]),
        wacc=wacc,
        cash_and_cash_equivalents=int_or_none(raw.get("cashAndCashEquivalents")),
        short_term_investments=int_or_none(raw.get("shortTermInvestments")),
        cash_and_short_term_investments=int_or_none(raw.get("cashAndShortTermInvestments")),
        net_receivables=int_or_none(raw.get("netReceivables")),
        inventory=int_or_none(raw.get("inventory")),
        other_current_assets=int_or_none(raw.get("otherCurrentAssets")),
        goodwill=int_or_none(raw.get("goodwill")),
        intangible_assets=int_or_none(raw.get("intangibleAssets")),
        goodwill_and_intangible_assets=int_or_none(raw.get("goodwillAndIntangibleAssets")),
        long_term_investments=int_or_none(raw.get("longTermInvestments")),
        tax_assets=int_or_none(raw.get("taxAssets")),
        other_non_current_assets=int_or_none(raw.get("otherNonCurrentAssets")),
        other_assets=int_or_none(raw.get("otherAssets")),
        account_payables=int_or_none(raw.get("accountPayables")),
        short_term_debt=int_or_none(raw.get("shortTermDebt")),
        tax_payables=int_or_none(raw.get("taxPayables")),
        deferred_revenue=int_or_none(raw.get("deferredRevenue")),
        other_current_liabilities=int_or_none(raw.get("otherCurrentLiabilities")),
        long_term_debt=int_or_none(raw.get("longTermDebt")),
        deferred_revenue_non_current=int_or_none(raw.get("deferredRevenueNonCurrent")),
        deferred_tax_liabilities_non_current=int_or_none(raw.get("deferredTaxLiabilitiesNonCurrent")),
        other_non_current_liabilities=int_or_none(raw.get("otherNonCurrentLiabilities")),
        total_non_current_liabilities=int_or_none(raw.get("totalNonCurrentLiabilities")),
        other_liabilities=int_or_none(raw.get("otherLiabilities")),
        capital_lease_obligations=int_or_none(raw.get("capitalLeaseObligations")),
        preferred_stock=int_or_none(raw.get("preferredStock")),
        retained_earnings=int_or_none(raw.get("retainedEarnings")),
        accumulated_other_comprehensive_income_loss=int_or_none(raw.get("accumulatedOtherComprehensiveIncomeLoss")),
        othertotal_stockholders_equity=int_or_none(raw.get("othertotalStockholdersEquity")),
        total_equity=int_or_none(raw.get("totalEquity")),
        total_liabilities_and_stockholders_equity=int_or_none(raw.get("totalLiabilitiesAndStockholdersEquity")),
        minority_interest=int_or_none(raw.get("minorityInterest")),
        total_liabilities_and_total_equity=int_or_none(raw.get("totalLiabilitiesAndTotalEquity")),
        total_investments=int_or_none(raw.get("totalInvestments")),
        total_debt=int_or_none(raw.get("totalDebt")),
        net_debt=int_or_none(raw.get("netDebt")),
    )


def parse_cash_flow_statement(raw: dict, company_id: int, period: str, ticker: str = "") -> CashFlowStatement | None:
    if _missing_required(raw, CASH_FLOW_REQUIRED_FIELDS, "cash flow statement", ticker):
        return None
    return CashFlowStatement(
        company_id=company_id,
        currency=raw.get("reportedCurrency") or "USD",
        period=period,
        fiscal_date=_fiscal_date(raw),
        net_income=int_or_none(raw.get("netIncome")),
        depreciation_and_amortization=int_or_none(raw.get("depreciationAndAmortization")),
        operating_cash_flow=int_or_none(raw.get("operatingCashFlow")),
        capital_expenditure=int_or_none(raw.get("capitalExpenditure")),
        free_cash_flow=int_or_none(raw.get("freeCashFlow")),
        deferred_income_tax=int_or_none(raw.get("deferredIncomeTax")),
        stock_based_compensation=int_or_none(raw.get("stockBasedCompensation")),
        change_in_working_capital=int_or_none(raw.get("changeInWorkingCapital")),
        accounts_receivables=int_or_none(raw.get("accountsReceivables")),
        inventory=int_or_none(raw.get("inventory")),
        accounts_payables=int_or_none(raw.get("accountsPayables")),
        other_working_capital=int_or_none(raw.get("otherWorkingCapital")),
        other_non_cash_items=int_or_none(raw.get("otherNonCashItems")),
        net_cash_provided_by_operating_activities=int_or_none(raw.get("netCashProvidedByOperatingActivities")),
        investments_in_property_plant_and_equipment=int_or_none(raw.get("investmentsInPropertyPlantAndEquipment")),
        acquisitions_net=int_or_none(raw.get("acquisitionsNet")),
        purchases_of_investments=int_or_none(raw.get("purchasesOfInvestments")),
        sales_maturities_of_investments=int_or_none(raw.get("salesMaturitiesOfInvestments")),
        other_investing_activites=int_or_none(raw.get("otherInvestingActivites")),
        net_cash_used_for_investing_activites=int_or_none(raw.get("netCashUsedForInvestingActivites")),
        debt_repayment=int_or_none(raw.get("debtRepayment")),
        common_stock_issued=int_or_none(raw.get("commonStockIssued")),
        common_stock_repurchased=int_or_none(raw.get("commonStockRepurchased")),
        dividends_paid=int_or_none(raw.get("dividendsPaid")),
        other_financing_activites=int_or_none(raw.get("otherFinancingActivites")),
        net_cash_used_provided_by_financing_activities=int_or_none(raw.get("netCashUsedProvidedByFinancingActivities")),
        effect_of_forex_changes_on_cash=int_or_none(raw.get("effectOfForexChangesOnCash")),
        net_change_in_cash=int_or_none(raw.get("netChangeInCash")),
        cash_at_end_of_period=int_or_none(raw.get("cashAtEndOfPeriod")),
        cash_at_beginning_of_period=int_or_none(raw.get("cashAtBeginningOfPeriod")),
    )


def parse_financial_metrics(raw: dict, company_id: int, period: str, ticker: str = "") -> FinancialMetrics | None:
    if raw.get("date") is None:
        return None
    return FinancialMetrics(
        company_id=company_id,
        period=period,
        fiscal_date=_fiscal_date(raw),
        revenue_per_share=float_or_none(raw.get("revenuePerShare")),
        net_income_per_share=float_or_none(raw.get("netIncomePerShare")),
        operating_cash_flow_per_share=float_or_none(raw.get("operatingCashFlowPerShare")),
        free_cash_flow_per_share=float_or_none(raw.get("freeCashFlowPerShare")),
        cash_per_share=float_or_none(raw.get("cashPerShare")),
        book_value_per_share=float_or_none(raw.get("bookValuePerShare")),
        tangible_book_value_per_share=float_or_none(raw.get("tangibleBookValuePerShare")),
        shareholders_equity_per_share=float_or_none(raw.get("shareholdersEquityPerShare")),
        interest_debt_per_share=float_or_none(raw.get("interestDebtPerShare")),
        market_cap=int_or_none(raw.get("marketCap")),
        enterprise_value=int_or_none(raw.get("enterpriseValue")),
        pe_ratio=float_or_none(raw.get("peRatio")),
        price_to_sales_ratio=float_or_none(raw.get("priceToSalesRatio")),
        pocfratio=float_or_none(raw.get("pocfratio")),
        pfcf_ratio=float_or_none(raw.get("pfcfRatio")),
        pb_ratio=float_or_none(raw.get("pbRatio")),
        ptb_ratio=float_or_none(raw.get("ptbRatio")),
        ev_to_sales=float_or_none(raw.get("evToSales")),
        enterprise_value_over_ebitda=float_or_none(raw.get("enterpriseValueOverEbitda")),
        ev_to_operating_cash_flow=float_or_none(raw.get("evToOperatingCashFlow")),
        ev_to_free_cash_flow=float_or_none(raw.get("evToFreeCashFlow")),
        earnings_yield=float_or_none(raw.get("earningsYield")),
        free_cash_flow_yield=float_or_none(raw.get("freeCashFlowYield")),
        debt_to_equity=float_or_none(raw.get("debtToEquity")),
        debt_to_assets=float_or_none(raw.get("debtToAssets")),
        net_debt_to_ebitda=float_or_none(raw.get("netDebtToEbitda")),
        current_ratio=float_or_none(raw.get("currentRatio")),
        interest_coverage=float_or_none(raw.get("interestCoverage")),
        income_quality=float_or_none(raw.get("incomeQuality")),
        dividend_yield=float_or_none(raw.get("dividendYield")),
        payout_ratio=float_or_none(raw.get("payoutRatio")),
        sales_general_and_administrative_to_revenue=float_or_none(raw.get("salesGeneralAndAdministrativeToRevenue")),
        research_and_ddevelopement_to_revenue=float_or_none(raw.get("researchAndDdevelopementToRevenue")),
        intangibles_to_total_assets=float_or_none(raw.get("intangiblesToTotalAssets")),
        capex_to_operating_cash_flow=float_or_none(raw.get("capexToOperatingCashFlow")),
        capex_to_revenue=float_or_none(raw.get("capexToRevenue")),
        capex_to_depreciation=float_or_none(raw.get("capexToDepreciation")),
        stock_based_compensation_to_revenue=float_or_none(raw.get("stockBasedCompensationToRevenue")),
        graham_number=float_or_none(raw.get("grahamNumber")),
        return_on_invested_capital=float_or_none(raw.get("roic")),
        return_on_tangible_assets=float_or_none(raw.get("returnOnTangibleAssets")),
        return_on_equity=float_or_none(raw.get("roe")),
        graham_net_net=float_or_none(raw.get("grahamNetNet")),
        working_capital=int_or_none(raw.get("workingCapital")),
        tangible_asset_value=int_or_none(raw.get("tangibleAssetValue")),
        net_current_asset_value=int_or_none(raw.get("netCurrentAssetValue")),
        invested_capital=int_or_none(raw.get("investedCapital")),
        average_receivables=int_or_none(raw.get("averageReceivables")),
        average_payables=int_or_none(raw.get("averagePayables")),
        average_inventory=int_or_none(raw.get("averageInventory")),
        days_sales_outstanding=float_or_none(raw.get("daysSalesOutstanding")),
        days_payables_outstanding=float_or_none(raw.get("daysPayablesOutstanding")),
        days_of_inventory_on_hand=float_or_none(raw.get("daysOfInventoryOnHand")),
        receivables_turnover=int_or_none(raw.get("receivablesTurnover")),
        payables_turnover=int_or_none(raw.get("payablesTurnover")),
        inventory_turnover=int_or_none(raw.get("inventoryTurnover")),
        capex_per_share=float_or_none(raw.get("capexPerShare")),
    )


def wacc_by_year(dcf_rows: list[dict]) -> dict[int, float]:
    """
    {fiscal year -> WACC} from one advanced-DCF payload.

    The original re-fetched this whole payload once per balance-sheet row being
    backfilled, then picked a single year out of it - so ingesting 10 years of
    statements meant 10 identical API calls. Fetching once and indexing here
    makes it one.
    """
    result: dict[int, float] = {}
    for row in dcf_rows:
        year = int_or_none(row.get("year"))
        wacc = float_or_none(row.get("wacc"))
        if year is not None and wacc is not None:
            result[year] = wacc
    return result
