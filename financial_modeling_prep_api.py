from datetime import datetime, timedelta
import requests
import os
import pandas as pd
from dataclasses import dataclass
import sys

@dataclass
class FinancialModelingPrepAPI():
    ticker: str
    api_key: str

    # Get the annual income statement
    def getIncomeStatement(self, period: str)->pd.DataFrame:
        url = f"https://financialmodelingprep.com/api/v3/income-statement/{self.ticker}?apikey={self.api_key}&period={period}"
        response = requests.get(url)
        income_statements = response.json()
        return pd.DataFrame(income_statements)

    def getBalanceSheet(self, period: str)->pd.DataFrame:
        url = f"https://financialmodelingprep.com/api/v3/balance-sheet-statement/{self.ticker}?apikey={self.api_key}&period={period}"
        response = requests.get(url)
        if response.status_code == 200:
            return pd.DataFrame(response.json())

    def getCashFlowStatement(self, period: str)->pd.DataFrame:
        url = f"https://financialmodelingprep.com/api/v3/cash-flow-statement/{self.ticker}?apikey={self.api_key}&period={period}"
        response = requests.get(url)
        return pd.DataFrame(response.json())

    def getFinancialRatios(self, period: str)->pd.DataFrame:
        url = f"https://financialmodelingprep.com/api/v3/ratios/{self.ticker}?apikey={self.api_key}&period={period}"
        response = requests.get(url)
        return pd.DataFrame(response.json())

    def getHistoricalStockPrices(self, from_date: datetime)->datetime:
        from_date_as_string = from_date.strftime("%Y-%m-%d")
        url = f"https://financialmodelingprep.com/api/v3/historical-price-full/{self.ticker}?apikey={self.api_key}&from={from_date_as_string}"
        response = requests.get(url)
        return pd.DataFrame(response.json()["historical"])

    def getAdvancedDCF(self):
        url = f"https://financialmodelingprep.com/api/v4/advanced_discounted_cash_flow?symbol={self.ticker}&apikey={self.api_key}"
        response = requests.get(url)
        return pd.DataFrame(response.json())

    @staticmethod
    def getExchangeRate(from_currency: str, to_currency: str):
        api_key = os.environ.get("FINANCIAL_MODELING_PREP_API_KEY")
        url = f"https://financialmodelingprep.com/api/v3/quote/{from_currency}{to_currency}?apikey={api_key}"
        response = requests.get(url)
        return pd.DataFrame(response.json())
        