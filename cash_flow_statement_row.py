from datetime import datetime, timedelta

class CashFlowStatementRow():

    def __init__(
        self,
        fiscal_date_ending: datetime,
        capital_expenditures: float,
        dividend_payout_common_stock: float,
        operating_cashflow: float
    ):

        self.capital_expenditures = capital_expenditures
        self.dividend_payout_common_stock = dividend_payout_common_stock
        self.operating_cashflow = operating_cashflow

    @property
    def getFiscalDateEnding(self) -> datetime:
        return self.fiscal_date_ending

    @property
    def getNetIncome(self) -> float:
        return self.net_income
        
    @property
    def getOperatingIncome(self) -> float:
        return self.operating_income
        
    @property
    def getGrossProfit(self) -> float:
        return self.gross_profit
        
    @property
    def getTotalRevenue(self) -> float:
        return self.total_revenue
        
    @staticmethod
    def createFromAlphaVantage(
        fiscal_date_ending: datetime,
        exchange_rate: float,
        capital_expenditures: str,
        dividend_payout_common_stock: str,
        operating_cashflow: str
    )->'CashFlowStatementRow':

        # Convert all the numeric strings to floats, otherwise set them to 0.
        capital_expenditures = int(capital_expenditures) * exchange_rate if capital_expenditures != "None" else 0
        dividend_payout_common_stock = float(dividend_payout_common_stock) * exchange_rate if dividend_payout_common_stock != "None" else 0
        operating_cashflow = float(operating_cashflow) * exchange_rate if operating_cashflow != "None" else 0

        return CashFlowStatementRow(
            fiscal_date_ending,
            capital_expenditures,
            dividend_payout_common_stock,
            operating_cashflow
        )
