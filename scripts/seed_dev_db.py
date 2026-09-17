"""
Seed the throwaway `financial_analysis_dev` database with a handful of
fictional companies and multi-year statement histories, so the app has
something to look at when browsing it manually during development.

Entirely synthetic data. Refuses to run against anything but the known
throwaway dev database, as a belt-and-suspenders guard against ever pointing
this at something real.
"""

import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings
from app.db.engine import get_engine
from app.db.repositories import balance_sheets, cash_flow_statements, companies, financial_metrics, income_statements
from app.models import BalanceSheet, CashFlowStatement, Company, FinancialMetrics, IncomeStatement

GUARD_DB_NAME = "financial_analysis_dev"


@dataclass
class CompanyProfile:
    ticker: str
    name: str
    industry: str
    exchange: str
    base_revenue: int
    revenue_growth: float
    base_shares: int
    share_change_per_year: float  # <1.0 means a buying-back-shares company


def build_statements(company_id: int, profile: CompanyProfile, years: list[int]):
    income_rows, balance_rows, cashflow_rows, metrics_rows = [], [], [], []
    revenue, shares = profile.base_revenue, profile.base_shares

    for i, year in enumerate(years):
        revenue = int(revenue * profile.revenue_growth)
        shares = int(shares * profile.share_change_per_year)
        fiscal_date = date(year, 12, 31)

        gross_profit = int(revenue * 0.55)
        operating_income = int(revenue * 0.22)
        net_income = int(revenue * 0.16)
        d_and_a = int(revenue * 0.04)
        op_cash_flow = int(net_income * 1.3)
        capex = -int(revenue * 0.05)
        total_assets = int(revenue * 1.8)
        current_liabilities = int(revenue * 0.3)
        cash = int(revenue * 0.4)
        market_cap = int(net_income * (12 + i))

        income_rows.append(
            IncomeStatement(
                company_id=company_id,
                currency="USD",
                period="annual",
                fiscal_date=fiscal_date,
                revenue=revenue,
                cost_of_revenue=revenue - gross_profit,
                gross_profit=gross_profit,
                gross_profit_ratio=gross_profit / revenue,
                operating_expenses=gross_profit - operating_income,
                operating_income=operating_income,
                operating_income_ratio=operating_income / revenue,
                net_income=net_income,
                net_income_ratio=net_income / revenue,
                eps_diluted=round(net_income / shares, 2),
                weighted_average_shs_out_dil=shares,
                interest_expense=int(revenue * 0.01),
                depreciation_and_amortization=d_and_a,
                ebitda=operating_income + d_and_a,
                ebitda_ratio=(operating_income + d_and_a) / revenue,
            )
        )

        balance_rows.append(
            BalanceSheet(
                company_id=company_id,
                currency="USD",
                period="annual",
                fiscal_date=fiscal_date,
                total_current_assets=int(total_assets * 0.5),
                property_plant_equipment_net=int(total_assets * 0.35),
                total_non_current_assets=int(total_assets * 0.5),
                total_assets=total_assets,
                total_current_liabilities=current_liabilities,
                total_liabilities=int(total_assets * 0.4),
                common_stock=1_000_000,
                total_stockholders_equity=int(total_assets * 0.6),
                cash_and_short_term_investments=cash,
                cash_and_cash_equivalents=int(cash * 0.7),
                goodwill=int(total_assets * 0.05),
                long_term_debt=int(total_assets * 0.15),
                retained_earnings=int(total_assets * 0.3),
                total_equity=int(total_assets * 0.6),
                wacc=0.085 + (i * 0.001),
            )
        )

        cashflow_rows.append(
            CashFlowStatement(
                company_id=company_id,
                currency="USD",
                period="annual",
                fiscal_date=fiscal_date,
                net_income=net_income,
                depreciation_and_amortization=d_and_a,
                operating_cash_flow=op_cash_flow,
                capital_expenditure=capex,
                free_cash_flow=op_cash_flow + capex,
                dividends_paid=-int(net_income * 0.1),
                common_stock_repurchased=-int(net_income * 0.15),
            )
        )

        metrics_rows.append(
            FinancialMetrics(
                company_id=company_id,
                period="annual",
                fiscal_date=fiscal_date,
                market_cap=market_cap,
                enterprise_value=market_cap + int(total_assets * 0.15) - cash,
                pe_ratio=round(market_cap / net_income, 2),
                return_on_equity=round(net_income / (total_assets * 0.6), 4),
                return_on_tangible_assets=round(net_income / total_assets, 4),
                debt_to_equity=round((total_assets * 0.4) / (total_assets * 0.6), 2),
                interest_coverage=round(operating_income / max(revenue * 0.01, 1), 2),
                free_cash_flow_yield=round((op_cash_flow + capex) / market_cap, 4),
                tangible_book_value_per_share=round((total_assets * 0.55) / shares, 2),
                current_ratio=round((total_assets * 0.5) / current_liabilities, 2),
                dividend_yield=0.012,
                book_value_per_share=round((total_assets * 0.6) / shares, 2),
            )
        )

    return income_rows, balance_rows, cashflow_rows, metrics_rows


def seed_company(conn, profile: CompanyProfile, years: list[int]) -> None:
    company = companies.insert(
        conn,
        Company(
            name=profile.name,
            ticker=profile.ticker,
            stock_exchange=f"{profile.exchange} Stock Exchange",
            stock_exchange_short_name=profile.exchange,
            market_cap=int(profile.base_revenue * 6),
            currency="USD",
            industry=profile.industry,
            description=f"{profile.name} is a fictional company used only for local development/browsing.",
            full_time_employees=2500,
            seen=False,
        ),
    )

    income_rows, balance_rows, cashflow_rows, metrics_rows = build_statements(company.id, profile, years)
    income_statements.bulk_insert_new(conn, income_rows)
    balance_sheets.bulk_insert_new(conn, balance_rows)
    cash_flow_statements.bulk_insert_new(conn, cashflow_rows)
    financial_metrics.bulk_insert_new(conn, metrics_rows)
    print(f"Seeded {profile.ticker}: {len(years)} years of annual statements (company_id={company.id})")


PROFILES = [
    CompanyProfile("ACME", "Acme Corporation", "Industrial Machinery", "NASDAQ_FAKE", 400_000_000, 1.09, 80_000_000, 0.97),
    CompanyProfile("GBLX", "Globex Corporation", "Consumer Electronics", "NYSE_FAKE", 1_200_000_000, 1.14, 300_000_000, 1.005),
    CompanyProfile("INTH", "Initech Holdings", "Enterprise Software", "NASDAQ_FAKE", 150_000_000, 1.22, 40_000_000, 0.94),
]


def main():
    settings = get_settings()
    if settings.db_name != GUARD_DB_NAME:
        raise SystemExit(
            f"Refusing to seed: DB_NAME is '{settings.db_name}', expected the throwaway "
            f"'{GUARD_DB_NAME}'. This script only ever writes fake data to the dev database."
        )

    years = list(range(2019, 2025))
    with get_engine().connect() as conn:
        for profile in PROFILES:
            seed_company(conn, profile, years)

    print("Done.")


if __name__ == "__main__":
    main()
