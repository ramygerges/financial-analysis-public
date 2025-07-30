from dataclasses import dataclass, field, asdict
from datetime import date, datetime
from typing import Optional

@dataclass
class BalanceSheet:
    company_id: int
    currency: str
    period: str
    fiscal_date: date
    total_current_assets: int
    property_plant_equipment_net: int
    total_non_current_assets: int
    total_assets: int
    total_current_liabilities: int
    total_liabilities: int
    common_stock: int
    total_stockholders_equity: int
    wacc: Optional[float] = None
    cash_and_cash_equivalents: Optional[int] = None
    short_term_investments: Optional[int] = None
    cash_and_short_term_investments: Optional[int] = None
    net_receivables: Optional[int] = None
    inventory: Optional[int] = None
    other_current_assets: Optional[int] = None
    goodwill: Optional[int] = None
    intangible_assets: Optional[int] = None
    goodwill_and_intangible_assets: Optional[int] = None
    long_term_investments: Optional[int] = None
    tax_assets: Optional[int] = None
    other_non_current_assets: Optional[int] = None
    other_assets: Optional[int] = None
    account_payables: Optional[int] = None
    short_term_debt: Optional[int] = None
    tax_payables: Optional[int] = None
    deferred_revenue: Optional[int] = None
    other_current_liabilities: Optional[int] = None
    long_term_debt: Optional[int] = None
    deferred_revenue_non_current: Optional[int] = None
    deferred_tax_liabilities_non_current: Optional[int] = None
    other_non_current_liabilities: Optional[int] = None
    total_non_current_liabilities: Optional[int] = None
    other_liabilities: Optional[int] = None
    capital_lease_obligations: Optional[int] = None
    preferred_stock: Optional[int] = None
    retained_earnings: Optional[int] = None
    accumulated_other_comprehensive_income_loss: Optional[int] = None
    othertotal_stockholders_equity: Optional[int] = None
    total_equity: Optional[int] = None
    total_liabilities_and_stockholders_equity: Optional[int] = None
    minority_interest: Optional[int] = None
    total_liabilities_and_total_equity: Optional[int] = None
    total_investments: Optional[int] = None
    total_debt: Optional[int] = None
    net_debt: Optional[int] = None
    created: Optional[datetime] = field(default_factory=datetime.now)
    id: Optional[int] = field(default=None)

    # The list of fields required by the financial modeling prep API in order to create a balance sheet record.
    FMP_REQUIRED_FIELDS = [
        'date',
        'reportedCurrency',
        'totalCurrentAssets',
        'propertyPlantEquipmentNet',
        'totalNonCurrentAssets',
        'totalAssets',
        'totalCurrentLiabilities',
        'totalLiabilities',
        'commonStock',
        'totalStockholdersEquity',
    ]

    # TODO: Create a list of FMP balance sheet fields to this class's properties?
    # TODO: Create the list of require balance sheet fields?

    def insert_into_db(self, connection):
        query = """
        INSERT INTO balance_sheets (
            company_id, currency, period, fiscal_date, cash_and_cash_equivalents,
            short_term_investments, cash_and_short_term_investments, net_receivables,
            inventory, other_current_assets, total_current_assets, property_plant_equipment_net,
            goodwill, intangible_assets, goodwill_and_intangible_assets, long_term_investments,
            tax_assets, other_non_current_assets, total_non_current_assets, other_assets,
            total_assets, account_payables, short_term_debt, tax_payables, deferred_revenue,
            other_current_liabilities, total_current_liabilities, long_term_debt,
            deferred_revenue_non_current, deferred_tax_liabilities_non_current,
            other_non_current_liabilities, total_non_current_liabilities, other_liabilities,
            capital_lease_obligations, total_liabilities, preferred_stock, common_stock,
            retained_earnings, accumulated_other_comprehensive_income_loss,
            othertotal_stockholders_equity, total_stockholders_equity, total_equity,
            total_liabilities_and_stockholders_equity, minority_interest,
            total_liabilities_and_total_equity, total_investments, total_debt,
            net_debt, wacc, created
        ) VALUES (
            %(company_id)s, %(currency)s, %(period)s, %(fiscal_date)s, %(cash_and_cash_equivalents)s,
            %(short_term_investments)s, %(cash_and_short_term_investments)s, %(net_receivables)s,
            %(inventory)s, %(other_current_assets)s, %(total_current_assets)s,
            %(property_plant_equipment_net)s, %(goodwill)s, %(intangible_assets)s,
            %(goodwill_and_intangible_assets)s, %(long_term_investments)s, %(tax_assets)s,
            %(other_non_current_assets)s, %(total_non_current_assets)s, %(other_assets)s,
            %(total_assets)s, %(account_payables)s, %(short_term_debt)s, %(tax_payables)s,
            %(deferred_revenue)s, %(other_current_liabilities)s, %(total_current_liabilities)s,
            %(long_term_debt)s, %(deferred_revenue_non_current)s,
            %(deferred_tax_liabilities_non_current)s, %(other_non_current_liabilities)s,
            %(total_non_current_liabilities)s, %(other_liabilities)s,
            %(capital_lease_obligations)s, %(total_liabilities)s, %(preferred_stock)s,
            %(common_stock)s, %(retained_earnings)s, %(accumulated_other_comprehensive_income_loss)s,
            %(othertotal_stockholders_equity)s, %(total_stockholders_equity)s,
            %(total_equity)s, %(total_liabilities_and_stockholders_equity)s,
            %(minority_interest)s, %(total_liabilities_and_total_equity)s,
            %(total_investments)s, %(total_debt)s, %(net_debt)s, %(wacc)s, %(created)s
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
            FROM balance_sheets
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
        Fetch all balance sheets for a specific company.

        Parameters:
        connection: The database connection object.
        company_id (int): The ID of the company.

        Returns:
        List[BalanceSheet]: List of BalanceSheet instances.
        """
        query = """
        SELECT * FROM balance_sheets
        WHERE company_id = %s
        ORDER BY fiscal_date DESC
        """

        try:
            cursor = connection.cursor(dictionary=True)
            cursor.execute(query, (company_id,))
            records = cursor.fetchall()

            balance_sheets = []
            for record in records:
                # Convert datetime to date for fiscal_date
                if 'fiscal_date' in record and record['fiscal_date']:
                    if isinstance(record['fiscal_date'], datetime):
                        record['fiscal_date'] = record['fiscal_date'].date()
                balance_sheets.append(cls(**record))

            return balance_sheets

        except Exception as e:
            print(f"Error fetching balance sheets for company {company_id}: {e}")
            return []
        finally:
            cursor.close()

    @classmethod
    def fetch_all_for_company_and_period(cls, connection, company_id: int, period: str):
        """
        Fetch all balance sheets for a specific company and period.

        Parameters:
        connection: The database connection object.
        company_id (int): The ID of the company.
        period (str): The period (annual or quarter).

        Returns:
        List[BalanceSheet]: List of BalanceSheet instances.
        """
        query = """
        SELECT * FROM balance_sheets
        WHERE company_id = %s AND period = %s
        ORDER BY fiscal_date ASC
        """

        try:
            cursor = connection.cursor(dictionary=True)
            cursor.execute(query, (company_id, period))
            records = cursor.fetchall()

            balance_sheets = []
            for record in records:
                # Convert datetime to date for fiscal_date
                if 'fiscal_date' in record and record['fiscal_date']:
                    if isinstance(record['fiscal_date'], datetime):
                        record['fiscal_date'] = record['fiscal_date'].date()
                balance_sheets.append(cls(**record))

            return balance_sheets

        except Exception as e:
            print(f"Error fetching balance sheets for company {company_id} and period {period}: {e}")
            return []
        finally:
            cursor.close()
