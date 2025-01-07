from dataclasses import dataclass, field
from datetime import date, datetime
from mysql.connector import Error
import pandas as pd
from typing import Optional

@dataclass
class IncomeStatement:
    company_id: int
    currency: str
    period: str
    fiscal_date: date
    revenue: float
    cost_of_revenue: float
    gross_profit: float
    gross_profit_ratio: float
    research_and_development_expenses: float
    general_and_administrative_expenses: float
    selling_and_marketing_expenses: float
    selling_general_and_administrative_expenses: float
    other_expenses: float
    operating_expenses: float
    cost_and_expenses: float
    interest_income: float
    interest_expense: float
    depreciation_and_amortization: float
    ebitda: float
    ebitda_ratio: float
    operating_income: float
    operating_income_ratio: float
    total_other_income_expenses_net: float
    income_before_tax: float
    income_before_tax_ratio: float
    income_tax_expense: float
    net_income: float
    net_income_ratio: float
    owners_earnings: float
    owners_earnings_per_share: float
    eps: float
    eps_diluted: float
    weighted_average_shs_out_dil: float
    created: Optional[datetime] = field(default_factory=datetime.now)
    id: Optional[int] = field(default=None)

    def insert_into_db(self, connection):
        query = """
        INSERT INTO income_statements (
            company_id, currency, period, fiscal_date, revenue, cost_of_revenue, gross_profit,
            gross_profit_ratio, research_and_development_expenses, general_and_administrative_expenses,
            selling_and_marketing_expenses, selling_general_and_administrative_expenses, other_expenses,
            operating_expenses, cost_and_expenses, interest_income, interest_expense,
            depreciation_and_amortization, ebitda, ebitda_ratio, operating_income, operating_income_ratio,
            total_other_income_expenses_net, income_before_tax, income_before_tax_ratio, income_tax_expense,
            net_income, net_income_ratio, owners_earnings, owners_earnings_per_share, eps, eps_diluted,
            weighted_average_shs_out_dil
        ) VALUES (
            %(company_id)s, %(currency)s, %(period)s, %(fiscal_date)s, %(revenue)s, %(cost_of_revenue)s, %(gross_profit)s,
            %(gross_profit_ratio)s, %(research_and_development_expenses)s, %(general_and_administrative_expenses)s,
            %(selling_and_marketing_expenses)s, %(selling_general_and_administrative_expenses)s, %(other_expenses)s,
            %(operating_expenses)s, %(cost_and_expenses)s, %(interest_income)s, %(interest_expense)s,
            %(depreciation_and_amortization)s, %(ebitda)s, %(ebitda_ratio)s, %(operating_income)s, %(operating_income_ratio)s,
            %(total_other_income_expenses_net)s, %(income_before_tax)s, %(income_before_tax_ratio)s, %(income_tax_expense)s,
            %(net_income)s, %(net_income_ratio)s, %(owners_earnings)s, %(owners_earnings_per_share)s, %(eps)s, %(eps_diluted)s,
            %(weighted_average_shs_out_dil)s
        )"""

        try:
            with connection.cursor() as cursor:
                cursor.execute(query, self.__dict__)
            connection.commit()
        except Exception as e:
            connection.rollback()
            print(f"Error inserting into database: {e}")
