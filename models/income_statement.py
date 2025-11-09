from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional
import logging

logger = logging.getLogger(__name__)

@dataclass
class IncomeStatement:
    company_id: int
    currency: str
    period: str
    fiscal_date: date
    revenue: int
    cost_of_revenue: int
    gross_profit: int
    gross_profit_ratio: float
    operating_expenses: int
    operating_income: int
    net_income: int
    eps_diluted: float
    weighted_average_shs_out_dil: int
    research_and_development_expenses: Optional[int] = field(default=None)
    general_and_administrative_expenses: Optional[int] = field(default=None)
    selling_and_marketing_expenses: Optional[int] = field(default=None)
    selling_general_and_administrative_expenses: Optional[int] = field(default=None)
    other_expenses: Optional[int] = field(default=None)
    cost_and_expenses: Optional[int] = field(default=None)
    interest_income: Optional[int] = field(default=None)
    interest_expense: Optional[int] = field(default=None)
    depreciation_and_amortization: Optional[int] = field(default=None)
    ebitda: Optional[int] = field(default=None)
    ebitda_ratio: Optional[float] = field(default=None)
    operating_income_ratio: Optional[float] = field(default=None)
    total_other_income_expenses_net: Optional[int] = field(default=None)
    income_before_tax: Optional[int] = field(default=None)
    income_before_tax_ratio: Optional[float] = field(default=None)
    income_tax_expense: Optional[int] = field(default=None)
    net_income_ratio: Optional[float] = field(default=None)
    owners_earnings: Optional[int] = field(default=None)
    growth_capex: Optional[int] = field(default=None)
    maintenance_capex: Optional[int] = field(default=None)
    owners_earnings_per_share: Optional[float] = field(default=None)
    created: Optional[datetime] = field(default_factory=datetime.now)
    id: Optional[int] = field(default=None)

    # The list of fields required by the financial modeling prep API in order to create an income statement record.
    FMP_REQUIRED_FIELDS = [
        'date',
        'revenue',
        'costOfRevenue',
        'grossProfit',
        'operatingExpenses',
        'operatingIncome',
        'netIncome',
        'epsdiluted',
        'weightedAverageShsOutDil'
    ]

    def insert_into_db(self, connection):
        query = """
        INSERT INTO income_statements (
            company_id, currency, period, fiscal_date, revenue, cost_of_revenue, gross_profit,
            gross_profit_ratio, operating_expenses, operating_income, net_income, eps_diluted,
            weighted_average_shs_out_dil, research_and_development_expenses,
            general_and_administrative_expenses, selling_and_marketing_expenses,
            selling_general_and_administrative_expenses, other_expenses, cost_and_expenses,
            interest_income, interest_expense, depreciation_and_amortization, ebitda,
            ebitda_ratio, operating_income_ratio, total_other_income_expenses_net,
            income_before_tax, income_before_tax_ratio, income_tax_expense, net_income_ratio,
            owners_earnings, growth_capex, maintenance_capex, owners_earnings_per_share
        ) VALUES (
            %(company_id)s, %(currency)s, %(period)s, %(fiscal_date)s, %(revenue)s,
            %(cost_of_revenue)s, %(gross_profit)s, %(gross_profit_ratio)s, %(operating_expenses)s,
            %(operating_income)s, %(net_income)s, %(eps_diluted)s, %(weighted_average_shs_out_dil)s,
            %(research_and_development_expenses)s, %(general_and_administrative_expenses)s,
            %(selling_and_marketing_expenses)s, %(selling_general_and_administrative_expenses)s,
            %(other_expenses)s, %(cost_and_expenses)s, %(interest_income)s, %(interest_expense)s,
            %(depreciation_and_amortization)s, %(ebitda)s, %(ebitda_ratio)s, %(operating_income_ratio)s,
            %(total_other_income_expenses_net)s, %(income_before_tax)s, %(income_before_tax_ratio)s,
            %(income_tax_expense)s, %(net_income_ratio)s, %(owners_earnings)s, %(growth_capex)s,
            %(maintenance_capex)s, %(owners_earnings_per_share)s
        )
        """

        try:
            with connection.cursor() as cursor:
                cursor.execute(query, self.__dict__)
            connection.commit()
            # Optionally fetch the new ID if auto-increment is used
            self.id = cursor.lastrowid
        except Exception as e:
            connection.rollback()
            logger.error(f"Error inserting into database: {e}")

    def fetch_fiscal_dates_for_company_and_period(connection, company_id: int, period: str):
        query = """
        SELECT fiscal_date
        FROM income_statements
        WHERE
            company_id = %s
            AND
            period = %s
        """
        with connection.cursor() as cursor:
            cursor.execute(query, (company_id, period))
            existing_records = cursor.fetchall()

        return {row[0].strftime('%Y-%m-%d') for row in existing_records}

    @classmethod
    def fetch_all_for_company(cls, connection, company_id: int):
        """
        Fetch all income statements for a specific company.

        Parameters:
        connection: The database connection object.
        company_id (int): The ID of the company.

        Returns:
        List[IncomeStatement]: List of IncomeStatement instances.
        """
        query = """
        SELECT * FROM income_statements
        WHERE company_id = %s
        ORDER BY fiscal_date DESC
        """

        try:
            cursor = connection.cursor(dictionary=True)
            cursor.execute(query, (company_id,))
            records = cursor.fetchall()

            income_statements = []
            for record in records:
                # Convert datetime to date for fiscal_date
                if 'fiscal_date' in record and record['fiscal_date']:
                    if isinstance(record['fiscal_date'], datetime):
                        record['fiscal_date'] = record['fiscal_date'].date()
                income_statements.append(cls(**record))

            return income_statements

        except Exception as e:
            logger.error(f"Error fetching income statements for company {company_id}: {e}")
            return []
        finally:
            cursor.close()

    @classmethod
    def fetch_all_for_company_and_period(cls, connection, company_id: int, period: str):
        """
        Fetch all income statements for a specific company and period.

        Parameters:
        connection: The database connection object.
        company_id (int): The ID of the company.
        period (str): The period (annual or quarter).

        Returns:
        List[IncomeStatement]: List of IncomeStatement instances.
        """
        query = """
        SELECT * FROM income_statements
        WHERE company_id = %s AND period = %s
        ORDER BY fiscal_date ASC
        """

        try:
            cursor = connection.cursor(dictionary=True)
            cursor.execute(query, (company_id, period))
            records = cursor.fetchall()

            income_statements = []
            for record in records:
                # Convert datetime to date for fiscal_date
                if 'fiscal_date' in record and record['fiscal_date']:
                    if isinstance(record['fiscal_date'], datetime):
                        record['fiscal_date'] = record['fiscal_date'].date()
                income_statements.append(cls(**record))

            return income_statements

        except Exception as e:
            logger.error(f"Error fetching income statements for company {company_id} and period {period}: {e}")
            return []
        finally:
            cursor.close()
