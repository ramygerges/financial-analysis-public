from dataclasses import dataclass
from datetime import datetime, timedelta
import os
import pandas as pd
import requests
from typing import List
from urllib.parse import urlencode

# TODO: Make all the methods in here static.

@dataclass
class FinancialModelingPrepAPI():
    ticker: str
    api_key: str

    # Get the annual income statement
    def getIncomeStatement(self, period: str)->pd.DataFrame:
        return FinancialModelingPrepAPI.getStockIncomeStatement(self.api_key, self.ticker, period)

    @staticmethod
    def getStockIncomeStatement(api_key, ticker, period: str)->pd.DataFrame:
        url = f"https://financialmodelingprep.com/api/v3/income-statement/{ticker}?apikey={api_key}&period={period}"
        response = requests.get(url)
        income_statements = response.json()
        return pd.DataFrame(income_statements)

    @staticmethod
    def getStockIncomeStatementDict(api_key, ticker, period: str)->pd.DataFrame:
        url = f"https://financialmodelingprep.com/api/v3/income-statement/{ticker}?apikey={api_key}&period={period}"
        response = requests.get(url)
        income_statements = response.json()
        return pd.DataFrame(income_statements)

    @staticmethod
    def getStockBalanceSheet(api_key, ticker, period: str)->pd.DataFrame:
        url = f"https://financialmodelingprep.com/api/v3/balance-sheet-statement/{ticker}?apikey={api_key}&period={period}"
        response = requests.get(url)
        return pd.DataFrame(response.json())

    def getBalanceSheet(self, period: str)->pd.DataFrame:
        return FinancialModelingPrepAPI.getStockBalanceSheet(self.api_key, self.ticker, period)

    def getStockCashFlowStatement(api_key, ticker, period: str)->pd.DataFrame:
        url = f"https://financialmodelingprep.com/api/v3/cash-flow-statement/{ticker}?apikey={api_key}&period={period}"
        response = requests.get(url)
        return pd.DataFrame(response.json())

    def getCashFlowStatement(self, period: str)->pd.DataFrame:
        return FinancialModelingPrepAPI.getStockCashFlowStatement(self.api_key, self.ticker, period)

    def getFinancialRatios(self, period: str)->pd.DataFrame:
        url = f"https://financialmodelingprep.com/api/v3/ratios/{self.ticker}?apikey={self.api_key}&period={period}"
        response = requests.get(url)
        return pd.DataFrame(response.json())

    @staticmethod
    def getFinancialRatiosForTicker(ticker: str, period: str)->pd.DataFrame:
        api_key = os.environ.get("FINANCIAL_MODELING_PREP_API_KEY")
        url = f"https://financialmodelingprep.com/api/v3/ratios/{ticker}?apikey={api_key}&period={period}"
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

    @staticmethod
    def getStockScreenerStocks(marketCapLowerLimit: int, marketCapUpperLimit: int, limit: int):
        api_key = os.environ.get("FINANCIAL_MODELING_PREP_API_KEY")
        query_parameters = [
            ("apikey", api_key),
            ("marketCapMoreThan", marketCapLowerLimit),
            ("marketCapLowerThan", marketCapUpperLimit),
            ("limit", limit),
            ("isActivelyTrading", True)
        ]
        url = f"https://financialmodelingprep.com/api/v3/stock-screener?{urlencode(query_parameters)}"
        response = requests.get(url)
        return pd.DataFrame(response.json())

    @staticmethod
    def getStockOwnerEarnings(api_key, ticker):
        query_parameters = [
            ("apikey", api_key),
            ("symbol", ticker)
        ]
        url = f"https://financialmodelingprep.com/api/v4/owner_earnings?{urlencode(query_parameters)}"
        response = requests.get(url)
        return pd.DataFrame(response.json())

### NEW METHODS
    @staticmethod
    def screen_stocks(api_key: str, marketCapLowerLimit: int=None, marketCapUpperLimit: int=None, limit: int=None)->List[object]:

        # Define the required query parameters.
        query_parameters = [
            ('apikey', api_key),
            ('isActivelyTrading', True)
        ]

        # Add the market cap lower limit query parameter if it is set.
        if marketCapLowerLimit is not None:
            query_parameters.append(('marketCapMoreThan', marketCapLowerLimit))

        # Add the market cap upper limit query parameter if it is set.
        if marketCapUpperLimit is not None:
            query_parameters.append(('marketCapLowerThan', marketCapUpperLimit))

        # Add the limit query parameter if it is set.
        if limit is not None:
            query_parameters.append(('limit', limit))

        # Define the stock screener endpoint URL with the query parameters.
        url = f'https://financialmodelingprep.com/api/v3/stock-screener?{urlencode(query_parameters)}'

        # return the response from the stock screener endpoint.
        response = requests.get(url)
        return response.json()

    @staticmethod
    def get_company_profile(api_key: str, ticker: str)->object:
        url = f'https://financialmodelingprep.com/api/v3/profile/{ticker}?apikey={api_key}'
        response = requests.get(url)
        return response.json()[0]

    @staticmethod
    def get_income_statements(api_key: str, ticker: str, period: str)->List[object]:
        url = f'https://financialmodelingprep.com/api/v3/income-statement/{ticker}?apikey={api_key}&period={period}'
        response = requests.get(url)
        return response.json()

    @staticmethod
    def get_balance_sheets(api_key: str, ticker: str, period: str)->List[object]:
        url = f'https://financialmodelingprep.com/api/v3/balance-sheet-statement/{ticker}?apikey={api_key}&period={period}'
        response = requests.get(url)
        return response.json()

    @staticmethod
    def get_cash_flow_statements(api_key: str, ticker: str, period: str)->List[object]:
        url = f'https://financialmodelingprep.com/api/v3/cash-flow-statement/{ticker}?apikey={api_key}&period={period}'
        response = requests.get(url)
        return response.json()

    @staticmethod
    def get_key_metrics(api_key: str, ticker: str, period: str)->List[object]:
        url = f'https://financialmodelingprep.com/api/v3/key-metrics/{ticker}?period={period}&apikey={api_key}'
        response = requests.get(url)
        return response.json()

    @staticmethod
    def get_owners_earnings(api_key, ticker):
        query_parameters = [
            ('apikey', api_key),
            ('symbol', ticker)
        ]
        url = f'https://financialmodelingprep.com/api/v4/owner_earnings?{urlencode(query_parameters)}'
        response = requests.get(url)
        return response.json()

    @staticmethod
    def get_advanced_dcf(api_key, ticker):
        url = f'https://financialmodelingprep.com/api/v4/advanced_discounted_cash_flow?symbol={ticker}&apikey={api_key}'
        response = requests.get(url)
        return response.json()
