from dataclasses import dataclass
import pandas as pd
from balance_sheet_row import BalanceSheetRow
from financial_statement import FinancialStatement
from alpha_vantage_api import AlphaVantageAPI
import os

@dataclass
class BalanceSheet(FinancialStatement):

    @staticmethod
    def createFromAlphaVantage(ticker: str, exchange_rate: float, balance_sheet: pd.DataFrame, from_year=None, until_year=None)->'BalanceSheet':

        # Format the fiscal ending dates as datetime objects.
        balance_sheet['fiscalDateEnding'] = pd.to_datetime(balance_sheet['fiscalDateEnding'])

        # Initialize the list of fiscal date ending, to be used to index the balance sheet rows.
        fiscal_date_ending_indexes = []

        # Initialize the list of balance sheet rows.
        list_of_balance_sheet_rows = []

        # Initialize the list of "previous" values for the columns, used to calculate the growth percentage.
        prev_common_stock_shares_outstanding = prev_assets = prev_liabilities = prev_current_assets = None
        prev_current_liabilities = prev_long_term_debt = prev_cash_and_cash_equivalents_at_carrying_value = None

        # Loop through each dataframe row
        for i, current_balance_sheet_row in balance_sheet.iterrows():

            if from_year is not None and current_balance_sheet_row['fiscalDateEnding'].year < from_year:
                continue

            if until_year and current_balance_sheet_row['fiscalDateEnding'].year > until_year:
                break

            # Add the fiscal date ending to the list of index
            fiscal_date_ending_indexes.append(current_balance_sheet_row['fiscalDateEnding'])

            # Create the balance sheet row record, indexed by the fiscal ending date.
            balance_sheet_row = BalanceSheetRow.createFromAlphaVantage(
                fiscal_date_ending = current_balance_sheet_row['fiscalDateEnding'],
                exchange_rate = exchange_rate,
                common_stock_shares_outstanding = current_balance_sheet_row['commonStockSharesOutstanding'],
                assets = current_balance_sheet_row['totalAssets'],
                liabilities = current_balance_sheet_row['totalLiabilities'],
                current_assets = current_balance_sheet_row['totalCurrentAssets'],
                inventory = current_balance_sheet_row['inventory'],
                current_liabilities = current_balance_sheet_row['totalCurrentLiabilities'],
                short_term_debt = current_balance_sheet_row['shortTermDebt'],
                treasury_stock = current_balance_sheet_row['treasuryStock'],
                intangible_assets = current_balance_sheet_row['intangibleAssets'],
                shareholder_equity = current_balance_sheet_row['totalShareholderEquity'],
                long_term_debt = current_balance_sheet_row['longTermDebt'],
                cash_and_cash_equivalents_at_carrying_value = current_balance_sheet_row['cashAndCashEquivalentsAtCarryingValue'],
                prev_common_stock_shares_outstanding = prev_common_stock_shares_outstanding,
                prev_assets = prev_assets,
                prev_liabilities = prev_liabilities,
                prev_current_assets = prev_current_assets,
                prev_current_liabilities = prev_current_liabilities,
                prev_long_term_debt = prev_long_term_debt,
                prev_cash_and_cash_equivalents_at_carrying_value = prev_cash_and_cash_equivalents_at_carrying_value
            )

            # Set the "previous" values to be used in the next iteration.
            prev_common_stock_shares_outstanding = balance_sheet_row.common_stock_shares_outstanding
            prev_assets = balance_sheet_row.assets
            prev_liabilities = balance_sheet_row.liabilities
            prev_current_assets = balance_sheet_row.current_assets
            prev_current_liabilities = balance_sheet_row.current_liabilities
            prev_long_term_debt = balance_sheet_row.long_term_debt
            prev_cash_and_cash_equivalents_at_carrying_value = balance_sheet_row.cash_and_cash_equivalents_at_carrying_value

            # Add the newly created balance sheet row to the list 
            list_of_balance_sheet_rows.append(balance_sheet_row)

        # Create a series from the list of balance sheet rows, indexed by the fiscal date endings.
        balance_sheet_series = pd.Series(list_of_balance_sheet_rows, index=fiscal_date_ending_indexes)

        # Return the balance sheet object.
        return BalanceSheet(ticker, balance_sheet_series, from_year, until_year)
        
    @staticmethod
    def createFromFMP(ticker: str, balance_sheet: pd.DataFrame, from_year=None, until_year=None)->'BalanceSheet':

        # Format the fiscal ending dates as datetime objects.
        balance_sheet['fiscalDateEnding'] = pd.to_datetime(balance_sheet['date'])

        # Initialize the list of fiscal date ending, to be used to index the balance sheet rows.
        fiscal_date_ending_indexes = []

        # Initialize the list of balance sheet rows.
        list_of_balance_sheet_rows = []

        # Initialize the list of "previous" values for the columns, used to calculate the growth percentage.
        prev_common_stock_shares_outstanding = prev_assets = prev_liabilities = prev_current_assets = None
        prev_current_liabilities = prev_long_term_debt = prev_cash_and_cash_equivalents_at_carrying_value = None

        # Loop through each dataframe row
        for i, current_balance_sheet_row in balance_sheet.iterrows():

            if from_year is not None and current_balance_sheet_row['fiscalDateEnding'].year < from_year:
                continue

            if until_year and current_balance_sheet_row['fiscalDateEnding'].year > until_year:
                break

            # Add the fiscal date ending to the list of index
            fiscal_date_ending_indexes.append(current_balance_sheet_row['fiscalDateEnding'])

            # Set the default currency exchange rate to 1.
            exchange_rate = 1

            # Get the currency used in the balance sheet.
            reported_currency = current_balance_sheet_row['reportedCurrency']
            
            # If the currency used is different than the wanted currency (USD), get the exchange rate to use.
            if reported_currency != FinancialStatement.WANTED_CURRENCY:
                exchange_rate = FinancialStatement.getExchangeRate(reported_currency, FinancialStatement.WANTED_CURRENCY)
                print(f"Exchange rate: {exchange_rate}")

            # Create the balance sheet row record, indexed by the fiscal ending date.
            balance_sheet_row = BalanceSheetRow.createFromAlphaVantage(
                fiscal_date_ending = current_balance_sheet_row['fiscalDateEnding'],
                exchange_rate = exchange_rate,
                common_stock_shares_outstanding = 1,
                assets = current_balance_sheet_row['totalAssets'],
                liabilities = current_balance_sheet_row['totalLiabilities'],
                current_assets = current_balance_sheet_row['totalCurrentAssets'],
                inventory = current_balance_sheet_row['inventory'],
                current_liabilities = current_balance_sheet_row['totalCurrentLiabilities'],
                short_term_debt = current_balance_sheet_row['shortTermDebt'],
                treasury_stock = 0, # Unavailable for this API
                intangible_assets = current_balance_sheet_row['intangibleAssets'],
                shareholder_equity = current_balance_sheet_row['totalStockholdersEquity'],
                long_term_debt = current_balance_sheet_row['longTermDebt'],
                cash_and_cash_equivalents_at_carrying_value = current_balance_sheet_row['cashAndCashEquivalents'],
                prev_common_stock_shares_outstanding = prev_common_stock_shares_outstanding,
                prev_assets = prev_assets,
                prev_liabilities = prev_liabilities,
                prev_current_assets = prev_current_assets,
                prev_current_liabilities = prev_current_liabilities,
                prev_long_term_debt = prev_long_term_debt,
                prev_cash_and_cash_equivalents_at_carrying_value = prev_cash_and_cash_equivalents_at_carrying_value
            )

            # Set the "previous" values to be used in the next iteration.
            prev_common_stock_shares_outstanding = balance_sheet_row.common_stock_shares_outstanding
            prev_assets = balance_sheet_row.assets
            prev_liabilities = balance_sheet_row.liabilities
            prev_current_assets = balance_sheet_row.current_assets
            prev_current_liabilities = balance_sheet_row.current_liabilities
            prev_long_term_debt = balance_sheet_row.long_term_debt
            prev_cash_and_cash_equivalents_at_carrying_value = balance_sheet_row.cash_and_cash_equivalents_at_carrying_value

            # Add the newly created balance sheet row to the list 
            list_of_balance_sheet_rows.append(balance_sheet_row)

        # Create a series from the list of balance sheet rows, indexed by the fiscal date endings.
        balance_sheet_series = pd.Series(list_of_balance_sheet_rows, index=fiscal_date_ending_indexes)

        # Return the balance sheet object.
        return BalanceSheet(ticker, balance_sheet_series, from_year, until_year)