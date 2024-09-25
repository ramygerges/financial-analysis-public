from datetime import datetime, timedelta

class BalanceSheetRow():

    def __init__(
        self,
        fiscal_date_ending: datetime,
        common_stock_shares_outstanding: float,
        total_assets: float,
        total_liabilities: float,
        total_current_assets: float,
        total_current_liabilities: float,
        treasury_stock: float,
        intangible_assets: float,
        total_shareholder_equity: float,
        long_term_debt: float,
        cash_and_cash_equivalents_at_carrying_value: float
    ):

        # Whether it is quarterly or annually
        self.fiscal_date_ending = fiscal_date_ending
        self.common_stock_shares_outstanding = common_stock_shares_outstanding
        self.total_assets = total_assets
        self.total_liabilities = total_liabilities
        self.total_current_assets = total_current_assets
        self.total_current_liabilities = total_current_liabilities
        self.treasury_stock = treasury_stock
        self.intangible_assets = intangible_assets
        self.total_shareholder_equity = total_shareholder_equity
        self.long_term_debt = long_term_debt
        self.cash_and_cash_equivalents_at_carrying_value = cash_and_cash_equivalents_at_carrying_value

    @property
    def getFiscalDateEnding(self) -> datetime:
        return self.fiscal_date_ending
        
    @staticmethod
    def createFromAlphaVantage(
        fiscal_date_ending: datetime,
        exchange_rate: float,
        common_stock_shares_outstanding: str,
        total_assets: str,
        total_liabilities: str,
        total_current_assets: str,
        total_current_liabilities: str,
        treasury_stock: str,
        intangible_assets: str,
        total_shareholder_equity: str,
        long_term_debt: str,
        cash_and_cash_equivalents_at_carrying_value: str
    )->'BalanceSheetRow':

        # Convert all the numeric strings to floats, otherwise set them to 0.
        common_stock_shares_outstanding = int(common_stock_shares_outstanding) * exchange_rate if common_stock_shares_outstanding != "None" else 0
        total_assets = float(total_assets) * exchange_rate if total_assets != "None" else 0
        total_liabilities = float(total_liabilities) * exchange_rate if total_liabilities != "None" else 0
        total_current_assets = float(total_current_assets) * exchange_rate if total_current_assets != "None" else 0
        total_current_liabilities = float(total_current_liabilities) * exchange_rate if total_current_liabilities != "None" else 0
        treasury_stock = float(treasury_stock) * exchange_rate if treasury_stock != "None" else 0
        intangible_assets = float(intangible_assets) * exchange_rate if intangible_assets != "None" else 0
        total_shareholder_equity = float(total_shareholder_equity) * exchange_rate if total_shareholder_equity != "None" else 0
        long_term_debt = float(long_term_debt) * exchange_rate if long_term_debt != "None" else 0
        cash_and_cash_equivalents_at_carrying_value = float(cash_and_cash_equivalents_at_carrying_value) * exchange_rate if cash_and_cash_equivalents_at_carrying_value != "None" else 0

        return BalanceSheetRow(
            fiscal_date_ending,
            common_stock_shares_outstanding,
            total_assets,
            total_liabilities,
            total_current_assets,
            total_current_liabilities,
            treasury_stock,
            intangible_assets,
            total_shareholder_equity,
            long_term_debt,
            cash_and_cash_equivalents_at_carrying_value
        )
