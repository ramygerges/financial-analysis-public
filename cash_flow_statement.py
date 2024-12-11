from cash_flow_statement_row import CashFlowStatementRow
from dataclasses import dataclass
import pandas as pd
from pandas import Series
from financial_statement import FinancialStatement
from alpha_vantage_api import AlphaVantageAPI
import os

@dataclass
class CashFlowStatement(FinancialStatement):
    list_of_free_cash_flow_growth_rates: list

    @staticmethod
    def createFromAlphaVantage(ticker: str, exchange_rate: float, cash_flow_statement: pd.DataFrame, from_year=None, until_year=None)->'CashFlowStatement':

        # Format the fiscal ending dates as datetime objects.
        cash_flow_statement['fiscalDateEnding'] = pd.to_datetime(cash_flow_statement['fiscalDateEnding'])

        # Initialize the list of fiscal date ending, to be used to index the cash flow statement rows.
        fiscal_date_ending_indexes = []

        # Initialize the list of cash flow statement rows.
        list_of_cash_flow_statement_rows = []

        # Initialize the list of free cash flow growth rates.
        list_of_free_cash_flow_growth_rates = []

        # Initialize the list of "previous" values for the columns, used to calculate the growth percentage.
        prev_operating_cash_flow = prev_capital_expenditures = prev_free_cash_flow = None

        # Loop through each dataframe row
        for i, current_cash_flow_statement_row in cash_flow_statement.iterrows():

            if from_year is not None and current_cash_flow_statement_row['fiscalDateEnding'].year < from_year:
                continue

            if until_year and current_cash_flow_statement_row['fiscalDateEnding'].year > until_year:
                break

            # Add the fiscal date ending to the list of index
            fiscal_date_ending_indexes.append(current_cash_flow_statement_row['fiscalDateEnding'])

            # Create the cash flow statement row record, indexed by the fiscal ending date.
            cash_flow_statement_row = CashFlowStatementRow.createFromAlphaVantage(
                fiscal_date_ending = current_cash_flow_statement_row['fiscalDateEnding'],
                exchange_rate = exchange_rate,
                operating_cash_flow = current_cash_flow_statement_row['operatingCashflow'],
                capital_expenditures = current_cash_flow_statement_row['capitalExpenditures'],
                dividend_payout_common_stock = current_cash_flow_statement_row['dividendPayoutCommonStock'],
                prev_operating_cash_flow = prev_operating_cash_flow,
                prev_capital_expenditures = prev_capital_expenditures,
                prev_free_cash_flow = prev_free_cash_flow
            )

            if prev_free_cash_flow is not None:
                list_of_free_cash_flow_growth_rates.append(cash_flow_statement_row.free_cash_flow_growth)

            # Set the "previous" values to be used in the next iteration.
            prev_operating_cash_flow = cash_flow_statement_row.operating_cash_flow
            prev_capital_expenditures = cash_flow_statement_row.capital_expenditures
            prev_free_cash_flow = cash_flow_statement_row.free_cash_flow

            # Add the newly created cash flow statement row to the list 
            list_of_cash_flow_statement_rows.append(cash_flow_statement_row)

        # Create a series from the list of cash flow statement rows, indexed by the fiscal date endings.
        cash_flow_statement_series = pd.Series(list_of_cash_flow_statement_rows, index=fiscal_date_ending_indexes)

        # Return the cash flow statement object.
        return CashFlowStatement(ticker, cash_flow_statement_series, list_of_free_cash_flow_growth_rates, from_year, until_year)

    @staticmethod
    def createFromFMP(ticker: str, cash_flow_statement: pd.DataFrame, from_year=None, until_year=None)->'CashFlowStatement':

        # Format the fiscal ending dates as datetime objects.
        cash_flow_statement['fiscalDateEnding'] = pd.to_datetime(cash_flow_statement['date'])

        # Initialize the list of fiscal date ending, to be used to index the cash flow statement rows.
        fiscal_date_ending_indexes = []

        # Initialize the list of cash flow statement rows.
        list_of_cash_flow_statement_rows = []

        # Initialize the list of free cash flow growth rates.
        list_of_free_cash_flow_growth_rates = []

        # Initialize the list of "previous" values for the columns, used to calculate the growth percentage.
        prev_operating_cash_flow = prev_capital_expenditures = prev_free_cash_flow = None

        # Loop through each dataframe row
        for i, current_cash_flow_statement_row in cash_flow_statement.iterrows():

            if from_year is not None and current_cash_flow_statement_row['fiscalDateEnding'].year < from_year:
                continue

            if until_year and current_cash_flow_statement_row['fiscalDateEnding'].year > until_year:
                break

            # Add the fiscal date ending to the list of index
            fiscal_date_ending_indexes.append(current_cash_flow_statement_row['fiscalDateEnding'])

            # Set the default currency exchange rate to 1.
            exchange_rate = 1

            # Get the currency used in the balance sheet.
            reported_currency = current_cash_flow_statement_row['reportedCurrency']
            
            # If the currency used is different than the wanted currency (USD), get the exchange rate to use.
            if reported_currency != FinancialStatement.WANTED_CURRENCY:
                exchange_rate = FinancialStatement.getExchangeRate(reported_currency, FinancialStatement.WANTED_CURRENCY)
                print(f"Exchange rate: {exchange_rate}")

            # Create the cash flow statement row record, indexed by the fiscal ending date.
            cash_flow_statement_row = CashFlowStatementRow.createFromAlphaVantage(
                fiscal_date_ending = current_cash_flow_statement_row['fiscalDateEnding'],
                exchange_rate = exchange_rate,
                operating_cash_flow = current_cash_flow_statement_row['operatingCashFlow'],
                capital_expenditures = abs(current_cash_flow_statement_row['capitalExpenditure']),
                dividend_payout_common_stock = abs(current_cash_flow_statement_row['dividendsPaid']),
                prev_operating_cash_flow = prev_operating_cash_flow,
                prev_capital_expenditures = prev_capital_expenditures,
                prev_free_cash_flow = prev_free_cash_flow
            )

            if prev_free_cash_flow is not None:
                list_of_free_cash_flow_growth_rates.append(cash_flow_statement_row.free_cash_flow_growth)

            # Set the "previous" values to be used in the next iteration.
            prev_operating_cash_flow = cash_flow_statement_row.operating_cash_flow
            prev_capital_expenditures = cash_flow_statement_row.capital_expenditures
            prev_free_cash_flow = cash_flow_statement_row.free_cash_flow

            # Add the newly created cash flow statement row to the list 
            list_of_cash_flow_statement_rows.append(cash_flow_statement_row)

        # Create a series from the list of cash flow statement rows, indexed by the fiscal date endings.
        cash_flow_statement_series = pd.Series(list_of_cash_flow_statement_rows, index=fiscal_date_ending_indexes)

        # Return the cash flow statement object.
        return CashFlowStatement(ticker, cash_flow_statement_series, list_of_free_cash_flow_growth_rates, from_year, until_year)
