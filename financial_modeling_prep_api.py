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

    def getHistoricalStockPrices(self, from_date: datetime)->datetime:
        from_date_as_string = from_date.strftime("%Y-%m-%d")
        url = f"https://financialmodelingprep.com/api/v3/historical-price-full/{self.ticker}?apikey={self.api_key}&from={from_date_as_string}"
        response = requests.get(url)

        # Check if the request was successful
        if response.status_code != 200:
            print(f"API request failed for historical prices of {self.ticker} with status code: {response.status_code}")
            return pd.DataFrame()

        json_response = response.json()

        # Handle empty response or missing historical data
        if not json_response or "historical" not in json_response or not json_response["historical"]:
            print(f"No historical price data found for ticker {self.ticker}")
            return pd.DataFrame()  # Return empty DataFrame

        return pd.DataFrame(json_response["historical"])

    @staticmethod
    def getExchangeRate(from_currency: str, to_currency: str):
        api_key = os.environ.get("FINANCIAL_MODELING_PREP_API_KEY")
        url = f"https://financialmodelingprep.com/api/v3/quote/{from_currency}{to_currency}?apikey={api_key}"
        response = requests.get(url)
        return pd.DataFrame(response.json())

### NEW METHODS
    @staticmethod
    def screen_stocks(api_key: str, country: str=None, marketCapLowerLimit: int=None, marketCapUpperLimit: int=None, limit: int=None)->List[object]:

        # Define the required query parameters.
        query_parameters = [
            ('apikey', api_key),
            ('isActivelyTrading', True)
        ]

        # Add the country query parameter if it is set.
        if country is not None:
            query_parameters.append(('country', country))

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

        # Check if the request was successful
        if response.status_code != 200:
            print(f"API request failed for ticker {ticker} with status code: {response.status_code}")
            return None

        json_response = response.json()

        # Handle empty list response
        if not json_response or len(json_response) == 0:
            print(f"No company profile found for ticker {ticker}")
            return None

        return json_response[0]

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
