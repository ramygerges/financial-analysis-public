from dataclasses import dataclass, field, asdict
from datetime import date, datetime
from typing import Optional

@dataclass
class CashFlowStatement:
    company_id: int
    currency: str
    period: str
    fiscal_date: date
    net_income: int
    operating_cash_flow: int
    capital_expenditure: int
    free_cash_flow: int
    depreciation_and_amortization: int
    deferred_income_tax: Optional[int] = None
    stock_based_compensation: Optional[int] = None
    change_in_working_capital: Optional[int] = None
    accounts_receivables: Optional[int] = None
    inventory: Optional[int] = None
    accounts_payables: Optional[int] = None
    other_working_capital: Optional[int] = None
    other_non_cash_items: Optional[int] = None
    net_cash_provided_by_operating_activities: Optional[int] = None
    investments_in_property_plant_and_equipment: Optional[int] = None
    acquisitions_net: Optional[int] = None
    purchases_of_investments: Optional[int] = None
    sales_maturities_of_investments: Optional[int] = None
    other_investing_activites: Optional[int] = None
    net_cash_used_for_investing_activites: Optional[int] = None
    debt_repayment: Optional[int] = None
    common_stock_issued: Optional[int] = None
    common_stock_repurchased: Optional[int] = None
    dividends_paid: Optional[int] = None
    other_financing_activites: Optional[int] = None
    net_cash_used_provided_by_financing_activities: Optional[int] = None
    effect_of_forex_changes_on_cash: Optional[int] = None
    net_change_in_cash: Optional[int] = None
    cash_at_end_of_period: Optional[int] = None
    cash_at_beginning_of_period: Optional[int] = None
    created: Optional[str] = field(default_factory=datetime.now)
    id: Optional[int] = field(default=None)

    # The list of fields required by the financial modeling prep API in order to create a cash flow statement record.
    FMP_REQUIRED_FIELDS = [
        'date',
        'reportedCurrency',
        'netIncome',
        'operatingCashFlow',
        'capitalExpenditure',
        'freeCashFlow',
        'depreciationAndAmortization'
    ]

    def insert_into_db(self, connection):
        query = """
        INSERT INTO cash_flow_statements (
            company_id, currency, period, fiscal_date, net_income,
            depreciation_and_amortization, deferred_income_tax, stock_based_compensation,
            change_in_working_capital, accounts_receivables, inventory, accounts_payables,
            other_working_capital, other_non_cash_items, net_cash_provided_by_operating_activities,
            investments_in_property_plant_and_equipment, acquisitions_net, purchases_of_investments,
            sales_maturities_of_investments, other_investing_activites, net_cash_used_for_investing_activites,
            debt_repayment, common_stock_issued, common_stock_repurchased, dividends_paid,
            other_financing_activites, net_cash_used_provided_by_financing_activities, effect_of_forex_changes_on_cash,
            net_change_in_cash, cash_at_end_of_period, cash_at_beginning_of_period,
            operating_cash_flow, capital_expenditure, free_cash_flow
        ) VALUES (
            %(company_id)s, %(currency)s, %(period)s, %(fiscal_date)s, %(net_income)s,
            %(depreciation_and_amortization)s, %(deferred_income_tax)s, %(stock_based_compensation)s,
            %(change_in_working_capital)s, %(accounts_receivables)s, %(inventory)s, %(accounts_payables)s,
            %(other_working_capital)s, %(other_non_cash_items)s, %(net_cash_provided_by_operating_activities)s,
            %(investments_in_property_plant_and_equipment)s, %(acquisitions_net)s, %(purchases_of_investments)s,
            %(sales_maturities_of_investments)s, %(other_investing_activites)s, %(net_cash_used_for_investing_activites)s,
            %(debt_repayment)s, %(common_stock_issued)s, %(common_stock_repurchased)s, %(dividends_paid)s,
            %(other_financing_activites)s, %(net_cash_used_provided_by_financing_activities)s, %(effect_of_forex_changes_on_cash)s,
            %(net_change_in_cash)s, %(cash_at_end_of_period)s, %(cash_at_beginning_of_period)s,
            %(operating_cash_flow)s, %(capital_expenditure)s, %(free_cash_flow)s
        )
        """

        try:
            with connection.cursor() as cursor:
                cursor.execute(query, asdict(self))
            connection.commit()
            # Optionally fetch the new ID if auto-increment is used
            self.id = cursor.lastrowid
        except Exception as e:
            connection.rollback()
            print(f"Error inserting into database: {e}")

    def fetch_fiscal_dates_for_company_and_period(connection, company_id: int, period: str):
            query = """
            SELECT fiscal_date
            FROM cash_flow_statements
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
        Fetch all cash flow statements for a specific company.

        Parameters:
        connection: The database connection object.
        company_id (int): The ID of the company.

        Returns:
        List[CashFlowStatement]: List of CashFlowStatement instances.
        """
        query = """
        SELECT * FROM cash_flow_statements
        WHERE company_id = %s
        ORDER BY fiscal_date DESC
        """

        try:
            cursor = connection.cursor(dictionary=True)
            cursor.execute(query, (company_id,))
            records = cursor.fetchall()

            cash_flow_statements = []
            for record in records:
                # Convert datetime to date for fiscal_date
                if 'fiscal_date' in record and record['fiscal_date']:
                    if isinstance(record['fiscal_date'], datetime):
                        record['fiscal_date'] = record['fiscal_date'].date()
                cash_flow_statements.append(cls(**record))

            return cash_flow_statements

        except Exception as e:
            print(f"Error fetching cash flow statements for company {company_id}: {e}")
            return []
        finally:
            cursor.close()

    @classmethod
    def fetch_all_for_company_and_period(cls, connection, company_id: int, period: str):
        """
        Fetch all cash flow statements for a specific company and period.

        Parameters:
        connection: The database connection object.
        company_id (int): The ID of the company.
        period (str): The period (annual or quarter).

        Returns:
        List[CashFlowStatement]: List of CashFlowStatement instances.
        """
        query = """
        SELECT * FROM cash_flow_statements
        WHERE company_id = %s AND period = %s
        ORDER BY fiscal_date ASC
        """

        try:
            cursor = connection.cursor(dictionary=True)
            cursor.execute(query, (company_id, period))
            records = cursor.fetchall()

            cash_flow_statements = []
            for record in records:
                # Convert datetime to date for fiscal_date
                if 'fiscal_date' in record and record['fiscal_date']:
                    if isinstance(record['fiscal_date'], datetime):
                        record['fiscal_date'] = record['fiscal_date'].date()
                cash_flow_statements.append(cls(**record))

            return cash_flow_statements

        except Exception as e:
            print(f"Error fetching cash flow statements for company {company_id} and period {period}: {e}")
            return []
        finally:
            cursor.close()
