from dataclasses import dataclass
from income_statement_row import IncomeStatementRow
import pandas as pd
from financial_statement import FinancialStatement
from alpha_vantage_api import AlphaVantageAPI
from financial_modeling_prep_api import FinancialModelingPrepAPI
import os

@dataclass
class IncomeStatement(FinancialStatement):

    @staticmethod
    def createFromAlphaVantage(ticker: str, exchange_rate: float, income_statement: pd.DataFrame, from_year=None, until_year=None)->'IncomeStatement':

        # Format the fiscal ending dates as datetime objects.
        income_statement['fiscalDateEnding'] = pd.to_datetime(income_statement['fiscalDateEnding'])

        # Initialize the list of fiscal date ending, to be used to index the income statement rows.
        fiscal_date_ending_indexes = []

        # Initialize the list of income statement rows.
        list_of_income_statement_rows = []

        # Initialize the list of "previous" values for the columns, used to calculate the growth percentage.
        prev_revenue = prev_net_income = prev_gross_profit = None

        # Loop through each dataframe row
        for i, current_income_statement_row in income_statement.iterrows():

            if until_year is not None and current_income_statement_row['fiscalDateEnding'].year > until_year:
                break

            if from_year is not None and current_income_statement_row['fiscalDateEnding'].year < from_year:
                continue

            # Add the fiscal date ending to the list of index
            fiscal_date_ending_indexes.append(current_income_statement_row['fiscalDateEnding'])

            # Create the income statement row record, indexed by the fiscal ending date.
            income_statement_row = IncomeStatementRow.createFromAlphaVantage(
                fiscal_date_ending = current_income_statement_row['fiscalDateEnding'],
                exchange_rate = exchange_rate,
                revenue = current_income_statement_row['totalRevenue'],
                cost_of_revenue = current_income_statement_row['costOfRevenue'],
                cost_of_goods_and_services_sold = current_income_statement_row['costofGoodsAndServicesSold'],
                gross_profit = current_income_statement_row['grossProfit'],
                operating_expenses = current_income_statement_row['operatingExpenses'],
                operating_income = current_income_statement_row['operatingIncome'],
                ebit = current_income_statement_row['ebit'],
                interest_income = current_income_statement_row['interestIncome'],
                interest_expense = current_income_statement_row['interestExpense'],
                income_before_tax = current_income_statement_row['incomeBeforeTax'],
                income_tax_expense = current_income_statement_row['incomeTaxExpense'],
                net_income = current_income_statement_row['netIncome'],
                prev_revenue = prev_revenue,
                prev_gross_profit = prev_gross_profit,
                prev_net_income = prev_net_income
            )

            # Set the "previous" values to be used in the next iteration.
            prev_revenue = income_statement_row.revenue
            prev_gross_profit = income_statement_row.gross_profit
            prev_net_income = income_statement_row.net_income

            # Add the newly created income statement row to the list 
            list_of_income_statement_rows.append(income_statement_row)

        # Create a series from the list of income statement rows, indexed by the fiscal date endings.
        income_statement_series = pd.Series(list_of_income_statement_rows, index=fiscal_date_ending_indexes)

        # Return the income statement object.
        return IncomeStatement(ticker, income_statement_series, from_year, until_year)

    @staticmethod
    def createFromFMP(ticker: str, income_statement: pd.DataFrame, from_year=None, until_year=None)->'IncomeStatement':

        # Format the fiscal ending dates as datetime objects.
        income_statement['fiscalDateEnding'] = pd.to_datetime(income_statement['date'])

        # Initialize the list of fiscal date ending, to be used to index the income statement rows.
        fiscal_date_ending_indexes = []

        # Initialize the list of income statement rows.
        list_of_income_statement_rows = []

        # Initialize the list of "previous" values for the columns, used to calculate the growth percentage.
        prev_revenue = prev_net_income = prev_gross_profit = None

        # Loop through each dataframe row
        for i, current_income_statement_row in income_statement.iterrows():

            if until_year is not None and current_income_statement_row['fiscalDateEnding'].year > until_year:
                break

            if from_year is not None and current_income_statement_row['fiscalDateEnding'].year < from_year:
                continue

            # Add the fiscal date ending to the list of index
            fiscal_date_ending_indexes.append(current_income_statement_row['fiscalDateEnding'])

            # Set the default currency exchange rate to 1.
            exchange_rate = 1

            # Get the currency used in the balance sheet.
            reported_currency = current_income_statement_row['reportedCurrency']
            
            # If the currency used is different than the wanted currency (USD), get the exchange rate to use.
            if reported_currency != FinancialStatement.WANTED_CURRENCY:
                exchange_rate = FinancialStatement.getExchangeRate(reported_currency, FinancialStatement.WANTED_CURRENCY)
                print(f"Exchange rate: {exchange_rate}")

            # Create the income statement row record, indexed by the fiscal ending date.
            income_statement_row = IncomeStatementRow.createFromAlphaVantage(
                fiscal_date_ending = current_income_statement_row['fiscalDateEnding'],
                exchange_rate = exchange_rate,
                revenue = current_income_statement_row['revenue'],
                cost_of_revenue = current_income_statement_row['costOfRevenue'],
                cost_of_goods_and_services_sold = current_income_statement_row['costAndExpenses'],
                gross_profit = current_income_statement_row['grossProfit'],
                operating_expenses = current_income_statement_row['operatingExpenses'],
                operating_income = current_income_statement_row['operatingIncome'],
                ebit = current_income_statement_row['ebitda'],
                interest_income = current_income_statement_row['interestIncome'],
                interest_expense = current_income_statement_row['interestExpense'],
                income_before_tax = current_income_statement_row['incomeBeforeTax'],
                income_tax_expense = current_income_statement_row['incomeTaxExpense'],
                net_income = current_income_statement_row['netIncome'],
                diluted_shares_outstanding = current_income_statement_row['weightedAverageShsOutDil'],
                prev_revenue = prev_revenue,
                prev_gross_profit = prev_gross_profit,
                prev_net_income = prev_net_income
            )

            # Set the "previous" values to be used in the next iteration.
            prev_revenue = income_statement_row.revenue
            prev_gross_profit = income_statement_row.gross_profit
            prev_net_income = income_statement_row.net_income

            # Add the newly created income statement row to the list 
            list_of_income_statement_rows.append(income_statement_row)

        # Create a series from the list of income statement rows, indexed by the fiscal date endings.
        income_statement_series = pd.Series(list_of_income_statement_rows, index=fiscal_date_ending_indexes)

        # Return the income statement object.
        return IncomeStatement(ticker, income_statement_series, from_year, until_year)