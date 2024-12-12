from datetime import datetime, timedelta
import pandas as pd
from pandas import Series
from dataclasses import dataclass
from financial_modeling_prep_api import FinancialModelingPrepAPI

@dataclass
class StockPrices():
    ticker: str
    historical_stock_prices: pd.DataFrame

    def getPricesDataOnDate(self, on_date: datetime)->pd.Series: 
        """
        Returns the price data (object) of the stock price's ticker on the provided date, or the one closest date after that.

        Args:
            on_date (datetime): The date we are trying to find the stock price on, or the closest date after it.

        Returns:
            pd.Series: A pandas series containing the price data for the given date.
        """
        # Initialize the variable for the price data to be returned.
        price_data = None

        # While the on_date is not in te list of indexed dates of the historical stock prices, or we have reached the end of the list...
        while on_date not in self.historical_stock_prices.index and on_date < self.historical_stock_prices.index[-1]:
            on_date = on_date + timedelta(days=1)

        # If the on_date exists in the historical stock prices, get the price data for that date.
        if on_date in self.historical_stock_prices.index:
            price_data = self.historical_stock_prices.loc[on_date]

        # Otherwise, raise an error.
        else:
            raise TypeError(f"A price was not found for date {on_date}.")

        # Return the price data.
        return price_data

    def getClosePriceOnDate(self, on_date: datetime)->float:
        """
        Returns the stock's closing price on the provided date, or the one closest date after that.

        Args:
            on_date (datetime): The date we are trying to find the stock price on, or the closest date after that.

        Returns:
            float: The close price of the stock.
        """

        prices_data = self.getPricesDataOnDate(on_date)
        return prices_data['close']


    @staticmethod
    def createFromTickerAndDate(ticker: str, from_date: datetime, FMP: FinancialModelingPrepAPI)->'StockPrices':
        """
        Returns an instance of this StockPrices class using the provided ticker, from date, and Financail Modeling Prep API instance.

        Args:
            ticker (str): The stock ticker we are trying to get the historical prices for.
            from_date (datetime): The date starting point from which we will retrieve all future (historical) price data.

        Returns:
            StockPrices: This class with the ticker and historical prices in a dataframe.
        """

        # Use the first day of the provided date's month.
        first_date_of_month = datetime(from_date.year, from_date.month, 1)

        # Get the historical prices starting from the first day of the month in the provided date.
        historical_prices = FMP.getHistoricalStockPrices(first_date_of_month)

        # Order the prices by their date values in ascending porder.
        historical_prices = historical_prices.sort_values(by='date', ascending=True)
        historical_prices['fiscalDateEnding'] = pd.to_datetime(historical_prices['date'])

        # Set their index to the "fiscal date ending" column, for easy reference.
        historical_prices.set_index('fiscalDateEnding', inplace=True)

        # Return the newly created stock prices object.
        return StockPrices(ticker, historical_prices)