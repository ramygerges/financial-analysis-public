from dataclasses import dataclass, field, asdict
from datetime import date, datetime
from typing import Optional
import logging

logger = logging.getLogger(__name__)

@dataclass
class FinancialMetrics:
    company_id: int
    period: str
    fiscal_date: date
    revenue_per_share: Optional[float] = None
    net_income_per_share: Optional[float] = None
    operating_cash_flow_per_share: Optional[float] = None
    free_cash_flow_per_share: Optional[float] = None
    cash_per_share: Optional[float] = None
    book_value_per_share: Optional[float] = None
    tangible_book_value_per_share: Optional[float] = None
    shareholders_equity_per_share: Optional[float] = None
    interest_debt_per_share: Optional[float] = None
    market_cap: Optional[int] = None
    enterprise_value: Optional[int] = None
    pe_ratio: Optional[float] = None
    price_to_sales_ratio: Optional[float] = None
    pocfratio: Optional[float] = None
    pfcf_ratio: Optional[float] = None
    pb_ratio: Optional[float] = None
    ptb_ratio: Optional[float] = None
    ev_to_sales: Optional[float] = None
    enterprise_value_over_ebitda: Optional[float] = None
    ev_to_operating_cash_flow: Optional[float] = None
    ev_to_free_cash_flow: Optional[float] = None
    earnings_yield: Optional[float] = None
    free_cash_flow_yield: Optional[float] = None
    debt_to_equity: Optional[float] = None
    debt_to_assets: Optional[float] = None
    net_debt_to_ebitda: Optional[float] = None
    current_ratio: Optional[float] = None
    interest_coverage: Optional[float] = None
    income_quality: Optional[float] = None
    dividend_yield: Optional[float] = None
    payout_ratio: Optional[float] = None
    sales_general_and_administrative_to_revenue: Optional[float] = None
    research_and_ddevelopement_to_revenue: Optional[float] = None
    intangibles_to_total_assets: Optional[float] = None
    capex_to_operating_cash_flow: Optional[float] = None
    capex_to_revenue: Optional[float] = None
    capex_to_depreciation: Optional[float] = None
    stock_based_compensation_to_revenue: Optional[float] = None
    graham_number: Optional[float] = None
    return_on_capital_employed: Optional[float] = None
    return_on_invested_capital: Optional[float] = None
    return_on_tangible_assets: Optional[float] = None
    return_on_equity: Optional[float] = None
    graham_net_net: Optional[float] = None
    working_capital: Optional[int] = None
    tangible_asset_value: Optional[int] = None
    net_current_asset_value: Optional[int] = None
    invested_capital: Optional[int] = None
    average_receivables: Optional[int] = None
    average_payables: Optional[int] = None
    average_inventory: Optional[int] = None
    days_sales_outstanding: Optional[float] = None
    days_payables_outstanding: Optional[float] = None
    days_of_inventory_on_hand: Optional[float] = None
    receivables_turnover: Optional[int] = None
    payables_turnover: Optional[int] = None
    inventory_turnover: Optional[int] = None
    capex_per_share: Optional[float] = None
    created: Optional[datetime] = field(default_factory=datetime.now)
    id: Optional[int] = None

    # The list of fields required by the financial modeling prep API in order to create a cash flow statement record.
    FMP_REQUIRED_FIELDS = []

    def insert_into_db(self, connection):
        query = """
        INSERT INTO financial_metrics (
            company_id, period, fiscal_date, revenue_per_share, net_income_per_share,
            operating_cash_flow_per_share, free_cash_flow_per_share, cash_per_share,
            book_value_per_share, tangible_book_value_per_share, shareholders_equity_per_share,
            interest_debt_per_share, market_cap, enterprise_value, pe_ratio, price_to_sales_ratio,
            pocfratio, pfcf_ratio, pb_ratio, ptb_ratio, ev_to_sales, enterprise_value_over_ebitda,
            ev_to_operating_cash_flow, ev_to_free_cash_flow, earnings_yield, free_cash_flow_yield,
            debt_to_equity, debt_to_assets, net_debt_to_ebitda, current_ratio, interest_coverage,
            income_quality, dividend_yield, payout_ratio, sales_general_and_administrative_to_revenue,
            research_and_ddevelopement_to_revenue, intangibles_to_total_assets, capex_to_operating_cash_flow,
            capex_to_revenue, capex_to_depreciation, stock_based_compensation_to_revenue, graham_number,
            return_on_invested_capital, return_on_tangible_assets, return_on_equity, graham_net_net, working_capital, tangible_asset_value,
            net_current_asset_value, invested_capital, average_receivables, average_payables,
            average_inventory, days_sales_outstanding, days_payables_outstanding, days_of_inventory_on_hand,
            receivables_turnover, payables_turnover, inventory_turnover, capex_per_share
        ) VALUES (
            %(company_id)s, %(period)s, %(fiscal_date)s, %(revenue_per_share)s, %(net_income_per_share)s,
            %(operating_cash_flow_per_share)s, %(free_cash_flow_per_share)s, %(cash_per_share)s,
            %(book_value_per_share)s, %(tangible_book_value_per_share)s, %(shareholders_equity_per_share)s,
            %(interest_debt_per_share)s, %(market_cap)s, %(enterprise_value)s, %(pe_ratio)s, %(price_to_sales_ratio)s,
            %(pocfratio)s, %(pfcf_ratio)s, %(pb_ratio)s, %(ptb_ratio)s, %(ev_to_sales)s, %(enterprise_value_over_ebitda)s,
            %(ev_to_operating_cash_flow)s, %(ev_to_free_cash_flow)s, %(earnings_yield)s, %(free_cash_flow_yield)s,
            %(debt_to_equity)s, %(debt_to_assets)s, %(net_debt_to_ebitda)s, %(current_ratio)s, %(interest_coverage)s,
            %(income_quality)s, %(dividend_yield)s, %(payout_ratio)s, %(sales_general_and_administrative_to_revenue)s,
            %(research_and_ddevelopement_to_revenue)s, %(intangibles_to_total_assets)s, %(capex_to_operating_cash_flow)s,
            %(capex_to_revenue)s, %(capex_to_depreciation)s, %(stock_based_compensation_to_revenue)s, %(graham_number)s,
            %(return_on_invested_capital)s, %(return_on_tangible_assets)s, %(return_on_equity)s, %(graham_net_net)s, %(working_capital)s, %(tangible_asset_value)s,
            %(net_current_asset_value)s, %(invested_capital)s, %(average_receivables)s, %(average_payables)s,
            %(average_inventory)s, %(days_sales_outstanding)s, %(days_payables_outstanding)s, %(days_of_inventory_on_hand)s,
            %(receivables_turnover)s, %(payables_turnover)s, %(inventory_turnover)s, %(capex_per_share)s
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
            logger.error(f"Error inserting into database: {e}")

    def fetch_fiscal_dates_for_company_and_period(connection, company_id: int, period: str):
        query = """
        SELECT fiscal_date
        FROM financial_metrics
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
        Fetch all financial metrics for a specific company.

        Parameters:
        connection: The database connection object.
        company_id (int): The ID of the company.

        Returns:
        List[FinancialMetrics]: List of FinancialMetrics instances.
        """
        query = """
        SELECT * FROM financial_metrics
        WHERE company_id = %s
        ORDER BY fiscal_date DESC
        """

        try:
            cursor = connection.cursor(dictionary=True)
            cursor.execute(query, (company_id,))
            records = cursor.fetchall()

            metrics_list = []
            for record in records:
                # Convert datetime to date for fiscal_date
                if 'fiscal_date' in record and record['fiscal_date']:
                    if isinstance(record['fiscal_date'], datetime):
                        record['fiscal_date'] = record['fiscal_date'].date()
                metrics_list.append(cls(**record))

            return metrics_list

        except Exception as e:
            logger.error(f"Error fetching financial metrics for company {company_id}: {e}")
            return []
        finally:
            cursor.close()

    @classmethod
    def fetch_all_for_company_and_period(cls, connection, company_id: int, period: str):
        """
        Fetch all financial metrics for a specific company and period.

        Parameters:
        connection: The database connection object.
        company_id (int): The ID of the company.
        period (str): The period (annual or quarter).

        Returns:
        List[FinancialMetrics]: List of FinancialMetrics instances.
        """
        query = """
        SELECT * FROM financial_metrics
        WHERE company_id = %s AND period = %s
        ORDER BY fiscal_date ASC
        """

        try:
            cursor = connection.cursor(dictionary=True)
            cursor.execute(query, (company_id, period))
            records = cursor.fetchall()

            metrics_list = []
            for record in records:
                # Convert datetime to date for fiscal_date
                if 'fiscal_date' in record and record['fiscal_date']:
                    if isinstance(record['fiscal_date'], datetime):
                        record['fiscal_date'] = record['fiscal_date'].date()
                metrics_list.append(cls(**record))

            return metrics_list

        except Exception as e:
            logger.error(f"Error fetching financial metrics for company {company_id} and period {period}: {e}")
            return []
        finally:
            cursor.close()
