"""
Synthetic fixture-data factories for a fictional company. Every value is
made up - these exist only to exercise the repository/service layer against
the throwaway test database, never real financial data.
"""

from datetime import date

from app.models import BalanceSheet, CashFlowStatement, Company, FinancialMetrics, IncomeStatement


def make_company(**overrides) -> Company:
    defaults = dict(
        name="Testonic Widgets Inc",
        ticker="TSTX",
        stock_exchange="TEST STOCK EXCHANGE",
        stock_exchange_short_name="TSX_FAKE",
        market_cap=1_000_000_000,
        currency="USD",
        industry="Widgets",
        description="A fictional company used only in tests.",
        full_time_employees=500,
        seen=False,
    )
    defaults.update(overrides)
    return Company(**defaults)


def make_income_statement(company_id: int, fiscal_date: date, period: str = "annual", **overrides) -> IncomeStatement:
    defaults = dict(
        company_id=company_id,
        currency="USD",
        period=period,
        fiscal_date=fiscal_date,
        revenue=100_000_000,
        cost_of_revenue=40_000_000,
        gross_profit=60_000_000,
        gross_profit_ratio=0.6,
        operating_expenses=30_000_000,
        operating_income=30_000_000,
        operating_income_ratio=0.3,
        net_income=20_000_000,
        net_income_ratio=0.2,
        eps_diluted=2.0,
        weighted_average_shs_out_dil=10_000_000,
        interest_expense=1_000_000,
        depreciation_and_amortization=5_000_000,
    )
    defaults.update(overrides)
    return IncomeStatement(**defaults)


def make_balance_sheet(company_id: int, fiscal_date: date, period: str = "annual", **overrides) -> BalanceSheet:
    defaults = dict(
        company_id=company_id,
        currency="USD",
        period=period,
        fiscal_date=fiscal_date,
        total_current_assets=80_000_000,
        property_plant_equipment_net=50_000_000,
        total_non_current_assets=70_000_000,
        total_assets=150_000_000,
        total_current_liabilities=20_000_000,
        total_liabilities=50_000_000,
        common_stock=1_000_000,
        total_stockholders_equity=100_000_000,
        cash_and_short_term_investments=40_000_000,
        cash_and_cash_equivalents=30_000_000,
        goodwill=5_000_000,
        long_term_debt=25_000_000,
        retained_earnings=60_000_000,
        total_equity=100_000_000,
        wacc=0.09,
    )
    defaults.update(overrides)
    return BalanceSheet(**defaults)


def make_cash_flow_statement(company_id: int, fiscal_date: date, period: str = "annual", **overrides) -> CashFlowStatement:
    defaults = dict(
        company_id=company_id,
        currency="USD",
        period=period,
        fiscal_date=fiscal_date,
        net_income=20_000_000,
        depreciation_and_amortization=5_000_000,
        operating_cash_flow=28_000_000,
        capital_expenditure=-6_000_000,
        free_cash_flow=22_000_000,
        dividends_paid=-3_000_000,
        common_stock_repurchased=-2_000_000,
    )
    defaults.update(overrides)
    return CashFlowStatement(**defaults)


def make_financial_metrics(company_id: int, fiscal_date: date, period: str = "annual", **overrides) -> FinancialMetrics:
    defaults = dict(
        company_id=company_id,
        period=period,
        fiscal_date=fiscal_date,
        market_cap=600_000_000,
        enterprise_value=650_000_000,
        pe_ratio=15.0,
        return_on_equity=0.2,
        return_on_tangible_assets=0.13,
        debt_to_equity=0.5,
        interest_coverage=12.0,
        free_cash_flow_yield=0.036,
        tangible_book_value_per_share=8.5,
    )
    defaults.update(overrides)
    return FinancialMetrics(**defaults)
