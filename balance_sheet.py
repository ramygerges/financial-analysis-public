import pandas as pd
from balance_sheet_row import BalanceSheetRow

class BalanceSheet():

    def __init__(self, 
                 ticker, 
                 balance_sheet_rows
                ):

        self.ticker = ticker
        self.balance_sheet_rows = balance_sheet_rows

    @staticmethod
    def createFromAlphaVantage(ticker: str, exchange_rate: float, balance_sheet: pd.DataFrame)->'BalanceSheet':

        # Format the fiscal ending dates as datetime objects.
        balance_sheet['fiscalDateEnding'] = pd.to_datetime(balance_sheet['fiscalDateEnding'])

        # Initialize the list of fiscal date ending, to be used to index the balance sheet rows.
        fiscal_date_ending_indexes = []

        # Initialize the list of balance sheet rows.
        list_of_balance_sheet_rows = []

        # Loop through each dataframe row
        for i, current_balance_sheet_row in balance_sheet.iterrows():

            # Add the fiscal date ending to the list of index
            fiscal_date_ending_indexes.append(current_balance_sheet_row['fiscalDateEnding'])

            # Create the balance sheet row record, indexed by the fiscal ending date.
            balance_sheet_row = BalanceSheetRow.createFromAlphaVantage(
                current_balance_sheet_row['fiscalDateEnding'],
                exchange_rate,
                current_balance_sheet_row['commonStockSharesOutstanding'],
                current_balance_sheet_row['totalAssets'],
                current_balance_sheet_row['totalLiabilities'],
                current_balance_sheet_row['totalCurrentAssets'],
                current_balance_sheet_row['totalCurrentLiabilities'],
                current_balance_sheet_row['treasuryStock'],
                current_balance_sheet_row['intangibleAssets'],
                current_balance_sheet_row['totalShareholderEquity'],
                current_balance_sheet_row['longTermDebt'],
                current_balance_sheet_row['cashAndCashEquivalentsAtCarryingValue']
            )

            # Add the newly created balance sheet row to the list 
            list_of_balance_sheet_rows.append(balance_sheet_row)

        # Create a series from the list of balance sheet rows, indexed by the fiscal date endings.
        balance_sheet_series = pd.Series(list_of_balance_sheet_rows, index=fiscal_date_ending_indexes)

        # Return the balance sheet object.
        return BalanceSheet(ticker, balance_sheet_series)
        