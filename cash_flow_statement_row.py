from dataclasses import dataclass
from datetime import datetime, timedelta
from financial_statement_row import FinancialStatementRow

@dataclass
class CashFlowStatementRow(FinancialStatementRow):
    fiscal_date_ending: datetime
    operating_cash_flow: float
    capital_expenditures: float
    dividend_payout_common_stock: float
    free_cash_flow: float
    operating_cash_flow_growth: float | None
    capital_expenditures_growth: float | None
    free_cash_flow_growth: float | None

    def get_operating_cash_flow_formatted(self) -> str:
        return self.format_big_number(self.operating_cash_flow)

    def get_capital_expenditures_formatted(self) -> str:
        return self.format_big_number(self.capital_expenditures)

    def get_free_cash_flow_formatted(self) -> str:
        return self.format_big_number(self.free_cash_flow)

    def get_free_cash_flow_margin(self, revenue: float) -> float:
        return self.free_cash_flow/revenue

    def get_free_cash_flow_margin_formatted(self, revenue: float) -> str:
        try:
            fcf_margin = self.get_free_cash_flow_margin(revenue)
            fcf_margin_formatted = self.format_2d(fcf_margin)
        except ZeroDivisionError as e:
            fcf_margin_formatted = "N/A"
        return fcf_margin_formatted

    def get_operating_cash_flow_yoy_growth(self) -> str:
        return self.format_growth_as_percentage(self.operating_cash_flow_growth)

    def get_capital_expenditures_yoy_growth(self) -> str:
        return self.format_growth_as_percentage(self.capital_expenditures_growth)

    def get_free_cash_flow_yoy_growth(self) -> str:
        return self.format_growth_as_percentage(self.free_cash_flow_growth)

    def get_dividend_per_share(self, shares_outstanding: int) -> float:
        return self.dividend_payout_common_stock/shares_outstanding
        
    @staticmethod
    def createFromAlphaVantage(
        fiscal_date_ending: datetime,
        exchange_rate: float,
        operating_cash_flow: str,
        capital_expenditures: str,
        dividend_payout_common_stock: str,
        prev_operating_cash_flow: float | None,
        prev_capital_expenditures: float | None,
        prev_free_cash_flow: float | None
    )->'CashFlowStatementRow':

        # Convert all the numeric strings to floats, otherwise set them to 0.
        operating_cash_flow = float(operating_cash_flow) * exchange_rate if operating_cash_flow != "None" else 0.0
        capital_expenditures = float(capital_expenditures) * exchange_rate if capital_expenditures != "None" else 0.0
        dividend_payout_common_stock = float(dividend_payout_common_stock) * exchange_rate if dividend_payout_common_stock != "None" else 0.0
        free_cash_flow = operating_cash_flow - capital_expenditures

        # If the previous values for the financial metrics were provided, set the growth of each of them compared to the previous year.
        operating_cash_flow_growth = FinancialStatementRow.calculate_growth_percentage(prev_operating_cash_flow, operating_cash_flow) if prev_operating_cash_flow is not None else None
        capital_expenditures_growth = FinancialStatementRow.calculate_growth_percentage(prev_capital_expenditures, capital_expenditures) if prev_capital_expenditures is not None else None
        free_cash_flow_growth = FinancialStatementRow.calculate_growth_percentage(prev_free_cash_flow, free_cash_flow) if prev_free_cash_flow is not None else None

        return CashFlowStatementRow(
            fiscal_date_ending = fiscal_date_ending,
            operating_cash_flow = operating_cash_flow,
            capital_expenditures = capital_expenditures,
            dividend_payout_common_stock = dividend_payout_common_stock,
            free_cash_flow = free_cash_flow,
            operating_cash_flow_growth = operating_cash_flow_growth,
            capital_expenditures_growth = capital_expenditures_growth,
            free_cash_flow_growth = free_cash_flow_growth
        )
