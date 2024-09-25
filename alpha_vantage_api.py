from alpha_vantage.fundamentaldata import FundamentalData
from alpha_vantage.foreignexchange import ForeignExchange
import os
import pandas as pd

class AlphaVantageAPI():

    # Will be used to make requests to the Alpha Vantage API
        # Will need the API Key.
        # Should make requests to the company overview information for PE ratio.
        # Should make request to the time series.
        # Should be used to request things like the income, balance and cash flow statements.
    
    # Should make requests to the API -> income statement, balance sheet, etc
    # 
    def __init__(self, 
                 ticker, 
                 alpha_vantage_api_key
                ):

        self.ticker = ticker
        self.alpha_vantage_api_key = alpha_vantage_api_key
        self.FundamentalData = FundamentalData(key=alpha_vantage_api_key, output_format='pandas')

    # Get the company overview data, such as the PE Ratio, EPS, 52W High or Low. 
    def getCompanyOverview(self)->pd.DataFrame:

        # Return the first row because there should only be one.
        return self.FundamentalData.get_company_overview(self.ticker)[0]

    # Get the exchange rate from one currency to another.
    def getExchangeRate(self, from_currency: str, to_currency: str)->float:

        foreignExchange = ForeignExchange(key=self.alpha_vantage_api_key, output_format='pandas')
        exhange_rate_response = foreignExchange.get_currency_exchange_rate(from_currency, to_currency)[0]
        return float(exhange_rate_response['5. Exchange Rate']['Realtime Currency Exchange Rate'])

    # Get the a
    def getIncomeStatementAnnual(self):
        return self.FundamentalData.get_income_statement_annual(self.ticker)[0]

    # Get the annual balance sheet
    def getBalanceSheetAnnual(self):
        return self.FundamentalData.get_balance_sheet_annual(self.ticker)[0]

    # Get the annual cash flow statement
    def getCashFlowStatementAnnual(self):
        return self.FundamentalData.get_cash_flow_annual(self.ticker)[0]

        
