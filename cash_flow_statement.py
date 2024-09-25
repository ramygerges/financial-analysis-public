import pandas as pd
from cash_flow_statement_row import CashFlowStatementRow

class CashFlowStatement():

    def __init__(self, 
                 ticker, 
                 cash_flow_statement_rows
                ):

        self.ticker = ticker
        self.cash_flow_statement_rows = cash_flow_statement_rows

    @staticmethod
    def createFromAlphaVantage(ticker: str, exchange_rate: float, cash_flow_statement: pd.DataFrame)->'CashFlowStatement':

        # Format the fiscal ending dates as datetime objects.
        cash_flow_statement['fiscalDateEnding'] = pd.to_datetime(cash_flow_statement['fiscalDateEnding'])

        # Initialize the list of fiscal date ending, to be used to index the cash flow statement rows.
        fiscal_date_ending_indexes = []

        # Initialize the list of cash flow statement rows.
        list_of_cash_flow_statement_rows = []

        # Loop through each dataframe row
        for i, current_cash_flow_statement_row in cash_flow_statement.iterrows():

            # Add the fiscal date ending to the list of index
            fiscal_date_ending_indexes.append(current_cash_flow_statement_row['fiscalDateEnding'])

            # Create the cash flow statement row record, indexed by the fiscal ending date.
            cash_flow_statement_row = CashFlowStatementRow.createFromAlphaVantage(
                current_cash_flow_statement_row['fiscalDateEnding'],
                exchange_rate,
                current_cash_flow_statement_row['capitalExpenditures'],
                current_cash_flow_statement_row['dividendPayoutCommonStock'],
                current_cash_flow_statement_row['operatingCashflow']
            )

            # Add the newly created cash flow statement row to the list 
            list_of_cash_flow_statement_rows.append(cash_flow_statement_row)

        # Create a series from the list of cash flow statement rows, indexed by the fiscal date endings.
        cash_flow_statement_series = pd.Series(list_of_cash_flow_statement_rows, index=fiscal_date_ending_indexes)

        # Return the cash flow statement object.
        return CashFlowStatement(ticker, cash_flow_statement_series)
        
# Todo: Create a method to return the cash flow statement rows ordered by the date in ascending or descending order, up until a certain date.
# Todo: Calculate