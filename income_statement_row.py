from datetime import datetime, timedelta

class IncomeStatementRow():

    def __init__(
        self,
        fiscal_date_ending: datetime,
        net_income: float,
        operating_income: float,
        gross_profit: float,
        total_revenue: float
    ):

        # Whether it is quarterly or annually
        self.fiscal_date_ending = fiscal_date_ending
        self.net_income = net_income
        self.operating_income = operating_income
        self.gross_profit = gross_profit
        self.total_revenue = total_revenue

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
        net_income: str,
        operating_income: str,
        gross_profit: str,
        total_revenue: str
    ) -> 'IncomeStatementRow':

        # Convert all the numeric strings to floats, otherwise set them to 0.
        net_income = float(net_income) * exchange_rate if net_income != "None" else 0.0
        operating_income = float(operating_income) * exchange_rate if operating_income != "None" else 0.0
        gross_profit = float(gross_profit) * exchange_rate if gross_profit != "None" else 0.0
        total_revenue = float(total_revenue) * exchange_rate if total_revenue != "None" else 0.0

        # Return an income statement row.
        return IncomeStatementRow(
            fiscal_date_ending,
            net_income,
            operating_income,
            gross_profit,
            total_revenue
        )
