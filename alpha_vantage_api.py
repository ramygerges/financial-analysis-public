from alpha_vantage.fundamentaldata import FundamentalData
from alpha_vantage.foreignexchange import ForeignExchange
from alpha_vantage.econindicators import EconIndicators
from alpha_vantage.timeseries import TimeSeries
from datetime import datetime, timedelta
import requests
import os
import pandas as pd

class AlphaVantageAPI():

    def __init__(self, 
                 ticker, 
                 alpha_vantage_api_key
                ):

        self.ticker = ticker
        self.alpha_vantage_api_key = alpha_vantage_api_key
        self.FundamentalData = FundamentalData(key=alpha_vantage_api_key, output_format='pandas')
        self.EconIndicators = EconIndicators(key=alpha_vantage_api_key, output_format='pandas')

        # The monthly time series is lazy-loaded
        self.monthly_time_series = None

    # Get the company overview data, such as the PE Ratio, EPS, 52W High or Low. 
    def getCompanyOverview(self)->pd.DataFrame:

        # Return the first row because there should only be one.
        return self.FundamentalData.get_company_overview(self.ticker)[0]

    # Get the exchange rate from one currency to another.
    def getExchangeRate(self, from_currency: str, to_currency: str)->float:

        foreignExchange = ForeignExchange(key=self.alpha_vantage_api_key, output_format='pandas')
        exhange_rate_response = foreignExchange.get_currency_exchange_rate(from_currency, to_currency)[0]
        return float(exhange_rate_response['5. Exchange Rate']['Realtime Currency Exchange Rate'])

    # Get the annual income statement
    def getIncomeStatementAnnual(self):
        return self.FundamentalData.get_income_statement_annual(self.ticker)[0]

    # Get the quarterly income statement
    def getIncomeStatementQuarterly(self):
        return self.FundamentalData.get_income_statement_quarterly(self.ticker)[0]

    # Get the annual balance sheet
    def getBalanceSheetAnnual(self):
        return self.FundamentalData.get_balance_sheet_annual(self.ticker)[0]

    # Get the quarterly balance sheet
    def getBalanceSheetQuarterly(self):
        return self.FundamentalData.get_balance_sheet_quarterly(self.ticker)[0]

    # Get the annual cash flow statement
    def getCashFlowStatementAnnual(self):
        return self.FundamentalData.get_cash_flow_annual(self.ticker)[0]

    # Get the quarterly cash flow statement
    def getCashFlowStatementQuarterly(self):
        return self.FundamentalData.get_cash_flow_quarterly(self.ticker)[0]

    # Get the price for the ticket for the given datetime's month.
    def getPriceForMonth(self, for_date: datetime) -> float:

        # If the supplied date is the first day of the month, use the previous day instead.
        if for_date.day == 1:
            for_date = for_date - timedelta(days=1)

        # Get the month we are trying to find the price for.
        target_month = for_date.strftime("%Y-%m")

        # Set the default price for the month to None
        price_for_month = None

        # Get the monthly time series for the ticker.
        time_series = TimeSeries(key=self.alpha_vantage_api_key, output_format='pandas')

        # Lazy-load the monthly time series.
        if self.monthly_time_series is None:
            self.monthly_time_series = time_series.get_monthly(self.ticker)

        # Loop through the list of months until we find one with a matching 
        for month_date, month_values in self.monthly_time_series[0].iterrows():

            # If the price of the targeted month matches the current iterated month...
            if target_month == month_date.strftime("%Y-%m"):

                # Set the price and break
                price_for_month = month_values['4. close']
                break

        # If the price for the month could not be found, throw an exception.
        if price_for_month is None:
            raise TypeError("A price was not found.")

        # Return the price.
        return float(price_for_month)

    # Returns the Treasury Yield for 10Y years.
    def getLatest10YTreasuryYield(self)->float:
        return float(self.EconIndicators.get_treasury_yield(interval="daily")[0].iloc[0]['value'])

        
