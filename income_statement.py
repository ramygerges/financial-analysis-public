import pandas as pd
from income_statement_row import IncomeStatementRow

class IncomeStatement():

    def __init__(self, 
                 ticker, 
                 income_statement_rows
                ):

        self.ticker = ticker
        self.income_statement_rows = income_statement_rows

    @staticmethod
    def createFromAlphaVantage(ticker: str, exchange_rate: float, income_statement: pd.DataFrame)->'IncomeStatement':

        # Format the fiscal ending dates as datetime objects.
        income_statement['fiscalDateEnding'] = pd.to_datetime(income_statement['fiscalDateEnding'])

        # Initialize the list of fiscal date ending, to be used to index the income statement rows.
        fiscal_date_ending_indexes = []

        # Initialize the list of income statement rows.
        list_of_income_statement_rows = []

        # Loop through each dataframe row
        for i, current_income_statement_row in income_statement.iterrows():

            # Add the fiscal date ending to the list of index
            fiscal_date_ending_indexes.append(current_income_statement_row['fiscalDateEnding'])

            # Create the income statement row record, indexed by the fiscal ending date.
            income_statement_row = IncomeStatementRow.createFromAlphaVantage(
                current_income_statement_row['fiscalDateEnding'],
                exchange_rate,
                current_income_statement_row['netIncome'],
                current_income_statement_row['operatingIncome'],
                current_income_statement_row['grossProfit'],
                current_income_statement_row['totalRevenue']
            )

            # Add the newly created income statement row to the list 
            list_of_income_statement_rows.append(income_statement_row)

        # Create a series from the list of income statement rows, indexed by the fiscal date endings.
        income_statement_series = pd.Series(list_of_income_statement_rows, index=fiscal_date_ending_indexes)

        # Return the income statement object.
        return IncomeStatement(ticker, income_statement_series)
        
# Todo: Create a method to return the income statement rows ordered by the date in ascending or descending order, up until a certain date.
# Todo: Calculate