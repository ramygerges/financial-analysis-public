# Packages that come with python
from datetime import datetime, timedelta
import os
import pandas as pd
import sys
import time

# Installed packages
from alpha_vantage.fundamentaldata import FundamentalData
from dotenv import load_dotenv

# Import the valuation models
from alpha_vantage_api import AlphaVantageAPI
from dividend_discount_model import DividendDiscountModel
from exit_multiple_discounted_cash_flow import ExitMultipleDiscountedCashFlow
from graham_valuation import GrahamValuation
from perpetuity_discounted_cash_flow import PerpetuityDiscountedCashFlow
from financial_helper import FinancialHelper
from financial_statement_row import FinancialStatementRow

# Import the financial statement packages
from income_statement import IncomeStatement
from balance_sheet import BalanceSheet
from cash_flow_statement import CashFlowStatement

# Load the .env variables
load_dotenv()

# Get the API key
alpha_vantage_api_key = os.environ.get("ALPHA_VANTAGE_API_KEY")

# Get the stock ticker to lookup
ticker = input("Enter ticker: ")

# Instantiate an alpha vantage API object.
AlphaVantageAPI = AlphaVantageAPI(ticker, alpha_vantage_api_key)

# Get the company overview.
companyOverview = AlphaVantageAPI.getCompanyOverview()

# Display the PE ratio.
print(f"The P/E Ratio for {ticker} is: {companyOverview['PERatio'][None]}")

# Retrieve the annual financial statements
fd = FundamentalData(key=alpha_vantage_api_key, output_format='pandas')

# Get the financial statements.
income_statement_annual = AlphaVantageAPI.getIncomeStatementAnnual()
balance_sheet_annual = AlphaVantageAPI.getBalanceSheetAnnual()
cash_flow_annual = AlphaVantageAPI.getCashFlowStatementAnnual()

# Get the exchange rate.
exchange_rate = 1
if income_statement_annual['reportedCurrency'].ne("USA").all():
    from_currency = income_statement_annual['reportedCurrency'].iloc[0]
    exchange_rate = AlphaVantageAPI.getExchangeRate(from_currency, "USD")

print(f"The exchange rate is: {exchange_rate}")

# Create the annual income statement
IncomeStatement = IncomeStatement.createFromAlphaVantage(ticker, exchange_rate, income_statement_annual.sort_values(by='fiscalDateEnding', ascending=True))

# Create the annual balance sheet
BalanceSheet = BalanceSheet.createFromAlphaVantage(ticker, exchange_rate, balance_sheet_annual.sort_values(by='fiscalDateEnding', ascending=True))

# Create the annual cash flow statement
CashFlowStatement = CashFlowStatement.createFromAlphaVantage(ticker, exchange_rate, cash_flow_annual.sort_values(by='fiscalDateEnding', ascending=True))

# Initialize the variables that will be needed to perform some financial calculations during the financial statement objects's iteration
price_to_free_cash_flow_ratios = []
prev_dividend_per_share = None
list_of_dividends = []
list_of_dividend_growth_rates = []

# Initiate the complete financial statement
income_balance_sheet = pd.DataFrame()


# Iterate over the years of financial statement data.
for IncomeStatementRow, BalanceSheetRow, CashFlowStatementRow in zip(IncomeStatement.income_statement_rows, BalanceSheet.balance_sheet_rows, CashFlowStatement.cash_flow_statement_rows):

    # Get the price for the month of the fiscal end of year date.
    try:
        price_for_month = AlphaVantageAPI.getPriceForMonth(IncomeStatementRow.fiscal_date_ending)
        print(f"Price: {price_for_month}")
    except TypeError as e:
        continue

    # Add the current year's price to free cash flow ratio to the list.
    free_cash_flow_per_share = CashFlowStatementRow.free_cash_flow/BalanceSheetRow.common_stock_shares_outstanding
    price_to_free_cash_flow_ratios.append(price_for_month/free_cash_flow_per_share)

    # Calculate the dividends per share and store it in the list of dividends.
    dividend_per_share = CashFlowStatementRow.get_dividend_per_share(BalanceSheetRow.common_stock_shares_outstanding)
    list_of_dividends.append(dividend_per_share)

    # If there is a previous per share
    if prev_dividend_per_share is not None:
        list_of_dividend_growth_rates.append(CashFlowStatementRow.calculate_growth_percentage(prev_dividend_per_share, dividend_per_share))

    # Set the previous dividend per share to the current one.
    prev_dividend_per_share = dividend_per_share

    newRow = {
        'Fiscal Date': IncomeStatementRow.fiscal_date_ending,
        'Revenue': IncomeStatementRow.get_revenue_formatted(),
        'Revenue Growth %': IncomeStatementRow.get_revenue_yoy_growth(),
        'Cost of Rev': IncomeStatementRow.get_cost_of_revenue_formatted(),
        'COGS': IncomeStatementRow.get_cost_of_goods_and_services_sold_formatted(),
        'Inventory Turnover Ratio > 4': BalanceSheetRow.get_inventory_turnover_formatted(IncomeStatementRow.cost_of_revenue),
        'Gross Profit': IncomeStatementRow.get_gross_profit_formatted(),
        'Gross Profit Growth %': IncomeStatementRow.get_gross_profit_yoy_growth(),
        'Gross Profit Margin': IncomeStatementRow.get_gross_profit_margin_formatted(),
        'Operating Income': IncomeStatementRow.get_operating_income_formatted(),
        'Net Income': IncomeStatementRow.get_net_income_formatted(),
        'Net Income Growth %': IncomeStatementRow.get_net_income_yoy_growth(),
        'Net Profit Margin': IncomeStatementRow.get_net_income_margin_formatted(),
        'ROA (should grow)': IncomeStatementRow.get_return_on_tangible_assets_formatted(BalanceSheetRow.get_assets_less_intangibles()),
        'ROE (should grow) >= 0.08': IncomeStatementRow.get_return_on_equity_formatted(BalanceSheetRow.shareholder_equity),
        'ROCE (should grow)': IncomeStatementRow.get_return_on_capital_employed_formatted(BalanceSheetRow.get_assets_less_intangibles() - BalanceSheetRow.current_liabilities),
        'ROIC (should grow) >= 0.1': IncomeStatementRow.get_return_on_capital_formatted(BalanceSheetRow.get_invested_capital()),
        'Earnings Per Share': IncomeStatementRow.get_earnings_per_share_formatted(BalanceSheetRow.common_stock_shares_outstanding),
        'Capital Expenditures': CashFlowStatementRow.get_capital_expenditures_formatted(),
        'Capital Expenditures Growth %': CashFlowStatementRow.get_capital_expenditures_yoy_growth(),
        'Operating Cash Flow': CashFlowStatementRow.get_operating_cash_flow_formatted(),
        'Operating Cash Flow Growth %': CashFlowStatementRow.get_operating_cash_flow_yoy_growth(),
        'Free Cash Flow': CashFlowStatementRow.get_free_cash_flow_formatted(),
        'Free Cash Flow Growth %': CashFlowStatementRow.get_free_cash_flow_yoy_growth(),
        'Free Cash Flow Margin': CashFlowStatementRow.get_free_cash_flow_margin_formatted(IncomeStatementRow.revenue),
        'Assets to Liabilities': BalanceSheetRow.get_assets_less_intangibles_to_liabilities_formatted(),
        'Liabilities': BalanceSheetRow.get_liabilities_formatted(),
        'Liabilities Growth %': BalanceSheetRow.get_liabilities_yoy_growth(),
        'Current Assets': BalanceSheetRow.get_current_assets_formatted(),
        'Current Assets Growth %': BalanceSheetRow.get_current_assets_yoy_growth(),
        'Current Liabilities': BalanceSheetRow.get_current_liabilities_formatted(),
        'Current Liabilities Growth %': BalanceSheetRow.get_current_liabilities_yoy_growth(),
        'Current Ratio': BalanceSheetRow.get_current_ratio_formatted(),
        'Long Term Assets (less intangibles)': BalanceSheetRow.get_assets_less_intangibles_formatted(),
        'Long Term Debt': BalanceSheetRow.get_long_term_debt_formatted(),
        'Assets Less Liabilities': BalanceSheetRow.get_assets_less_intangibles_and_liabilities_formatted(),
        'Working Capital': BalanceSheetRow.get_working_capital_formatted(),
        'Working Capital Growth %': BalanceSheetRow.get_working_capital_yoy_growth(),
        'Shares Outstanding': BalanceSheetRow.get_common_stock_shares_outstanding_formatted(),
        'Shares Outstanding Growth %': BalanceSheetRow.get_common_stock_shares_outstanding_yoy_growth(),
        'Treasury Stock': BalanceSheetRow.get_treasury_stock_formatted(),
        'Book Per Share': BalanceSheetRow.get_book_per_share_formatted(),
        'WB Debt-to-equity (<1)': BalanceSheetRow.get_wb_debt_to_equity_formatted(),
        'Debt-to-equity (<1)': BalanceSheetRow.get_debt_to_equity_formatted(),
        'PFCF': FinancialStatementRow.format_to_two_decimals(price_for_month/free_cash_flow_per_share),
        'PE': IncomeStatementRow.get_price_to_earnings_formatted(price_for_month, BalanceSheetRow.common_stock_shares_outstanding),
        'Price': FinancialStatementRow.format_to_two_decimals(price_for_month),
        'Price To BookPerShare (<1 means buy)': BalanceSheetRow.get_price_to_book_per_share_formatted(price_for_month),
    }

    # Add the new row of consolidated financial statement information to the list.
    income_balance_sheet = pd.concat([income_balance_sheet, pd.DataFrame([newRow])], ignore_index=True)

# Get the list of free cash flow growth rates.
free_cash_flow_growth_rates = CashFlowStatement.list_of_free_cash_flow_growth_rates

# Get the average growth rate of free cash flows
if len(CashFlowStatement.list_of_free_cash_flow_growth_rates) > 0:
    average_fcf_growth_rate = FinancialHelper.geometric_mean_growth_rate(CashFlowStatement.list_of_free_cash_flow_growth_rates)
    user_message = f"Enter 'y' to use the average growth rate of {average_fcf_growth_rate}, otherwise enter a custom one."
else:
    user_message = f"There were no free cash flows to calculate growth rates from. Please enter a growth rate to use:"

use_average_growth_rate = input(user_message)

# If the user entered a positive integer, use that, otherwise, prompt the user for an integer
if use_average_growth_rate.lower() != "y":
    average_fcf_growth_rate = float(use_average_growth_rate)

print("Average Growth Rate")
print(FinancialStatementRow.format_to_two_decimals(average_fcf_growth_rate))

latest_free_cash_flow = CashFlowStatement.cash_flow_statement_rows.iloc[-1].free_cash_flow
latest_shares_outstanding = BalanceSheet.balance_sheet_rows.iloc[-1].common_stock_shares_outstanding
latest_cash_and_cash_equivalents_at_carrying_value = BalanceSheet.balance_sheet_rows.iloc[-1].cash_and_cash_equivalents_at_carrying_value
latest_liabilities = BalanceSheet.balance_sheet_rows.iloc[-1].liabilities
latest_earnings_per_share = IncomeStatement.income_statement_rows.iloc[-1].get_earnings_per_share(BalanceSheet.balance_sheet_rows.iloc[-1].common_stock_shares_outstanding)

# Get the total discounted cash flow value over the next 10 years
years = int(input("Enter years for the discounted cash flow valuations:"))

# discount_rate = float(input("Enter the discount rate for the discounted cash flow valuations:"))
discount_rate = 0.1

# Create the perpetuity discounted cash flow class
perpetuity_discounted_cash_flow = PerpetuityDiscountedCashFlow(
    ticker, 
    average_fcf_growth_rate, 
    latest_free_cash_flow,
    years,
    latest_shares_outstanding,
    discount_rate,
    latest_cash_and_cash_equivalents_at_carrying_value,
    latest_liabilities
)

# Calculated the perpetuity discounted cash flow value per share
perpetuity_discounted_cash_flow_value_per_share = perpetuity_discounted_cash_flow.discounted_cash_flow_value_per_share()
print("Perpetuity Discounted Cash Flow Per Share")
print(FinancialStatementRow.format_to_two_decimals(perpetuity_discounted_cash_flow_value_per_share))

# Calculate the perpetuity discounted cash flow value per share after a margin of safety has been applied
safety_margin = 0.3
safety_discounted_cash_flow_value_per_share = perpetuity_discounted_cash_flow_value_per_share * (1 - safety_margin)
print(f"Perpetuity Discounted Cash Flow Per Share after {safety_margin*100}% Margin")
print(FinancialStatementRow.format_to_two_decimals(safety_discounted_cash_flow_value_per_share))

# Get the average price to free cash 
average_pfcf_ratio = sum(price_to_free_cash_flow_ratios) / len(price_to_free_cash_flow_ratios)

print(f"Average Price to Free Cash Flow: {average_pfcf_ratio}")

exit_multiple_discounted_cash_flow = ExitMultipleDiscountedCashFlow(
    ticker, 
    average_fcf_growth_rate, 
    latest_free_cash_flow,
    years,
    latest_shares_outstanding,
    discount_rate,
    latest_cash_and_cash_equivalents_at_carrying_value,
    latest_liabilities,
    average_pfcf_ratio
)

exit_multiple_discounted_cash_flow_value_per_share = exit_multiple_discounted_cash_flow.discounted_cash_flow_value_per_share()
safety_exit_mutliple_discounted_cash_flow_value_per_share = exit_multiple_discounted_cash_flow_value_per_share * (1 - safety_margin)

print("")
print("NM Value per share")
print(FinancialStatementRow.format_to_two_decimals(exit_multiple_discounted_cash_flow_value_per_share))

print("")
print(f"NM Value per share {safety_margin*100}% margin")
print(FinancialStatementRow.format_to_two_decimals(safety_exit_mutliple_discounted_cash_flow_value_per_share))

growth_rate_estimate = average_fcf_growth_rate 
# input(f"What is the growth rate estimate of {ticker}?")
graham_valuation = GrahamValuation(
    ticker,
    latest_earnings_per_share,
    float(growth_rate_estimate),
    4.44,
    latest_shares_outstanding
)

print("")
print("Graham Value per share")
print(FinancialStatementRow.format_to_two_decimals(graham_valuation.value_per_share()))

print("")
print(f"Graham Value per share {safety_margin*100} margin")
print(FinancialStatementRow.format_to_two_decimals(graham_valuation.value_per_share_after_margin(safety_margin)))

print("")
print("Revised Graham Value per share")
print(FinancialStatementRow.format_to_two_decimals(graham_valuation.revised_value_per_share()))

print("")
print(f"Revised Graham Value per share {safety_margin*100}% margin")
print(FinancialStatementRow.format_to_two_decimals(graham_valuation.revised_value_per_share_after_margin(safety_margin)))

# Extract the current price
current_price = AlphaVantageAPI.getPriceForMonth(datetime.now())
market_cap = latest_shares_outstanding*current_price
market_cap_formatted = FinancialStatementRow.format_big_number(market_cap)
print(f"The current price of {ticker} is: ${current_price}")

newRow = {
    "Fiscal Date": f"Current Price: ${current_price}",
    "Revenue": f"PDCF {safety_margin*100}%: {safety_discounted_cash_flow_value_per_share:.2f}",
    "Revenue Growth %": f"NM {safety_margin*100}%: {safety_exit_mutliple_discounted_cash_flow_value_per_share:.2f}",
    "Gross Profit": f"GV {safety_margin*100}%: {graham_valuation.value_per_share_after_margin(safety_margin):.2f}",
    "Gross Profit Growth %": f"RGV {safety_margin*100}%: {graham_valuation.revised_value_per_share_after_margin(safety_margin):.2f}",
    "Gross Profit Margin": f"Average Growth Rate: {average_fcf_growth_rate:.2f}",
    "Net Income": f"Market Cap: {market_cap_formatted}"
}
income_balance_sheet = pd.concat([income_balance_sheet, pd.DataFrame([newRow])], ignore_index=True)

path_to_annual_report = os.path.join(f"annual_reports/{ticker}_annual_new.csv")
income_balance_sheet.to_csv(path_to_annual_report, index=False)

useDividendDiscountModel = "y" # input("Would you like to apply the DDM? (y/n)")

if useDividendDiscountModel.lower() == "y":

    last_5_year_dividend_growth_rates = list_of_dividend_growth_rates[-5:]
    # average_dividend_growth_rate = sum(last_5_year_dividend_growth_rates)/len(last_5_year_dividend_growth_rates)
    print(list_of_dividends[-10:])

    average_dividend_growth_rate = FinancialHelper.geometric_mean_growth_rate(last_5_year_dividend_growth_rates)
    print(f"Dividend Average Growth: {average_dividend_growth_rate}")

    # Calculate the weighted average cost of capital
    wacc = FinancialHelper.calculate_wacc(
        interest_expense_non_operating = IncomeStatement.income_statement_rows.iloc[-1].interest_expense,
        total_debt = BalanceSheet.balance_sheet_rows.iloc[-1].liabilities,
        income_tax_expense = IncomeStatement.income_statement_rows.iloc[-1].income_tax_expense,
        income_before_tax = IncomeStatement.income_statement_rows.iloc[-1].income_before_tax,
        beta = float(companyOverview['Beta'][None]),
        expected_market_return = 0.09,
        risk_free_rate = AlphaVantageAPI.getLatest10YTreasuryYield()/100,
        market_cap = market_cap
    )

    print(f"The WACC for {ticker} is {wacc}")

    dividend_discount_model = DividendDiscountModel(
        ticker,
        average_dividend_growth_rate/100,
        wacc,
        list_of_dividends[-1]
    )

    # Output the results
    print(f"Average Dividend Growth Rates: {average_dividend_growth_rate:.2f}")
    print("The intrinsic value is")
    print(FinancialStatementRow.format_to_two_decimals(dividend_discount_model.value()))

# Todo: Programmatically determine the projected growth rate of a company
# Todo: Programmatically find the AAA bond yield
# Todo: Create your own stock screener

# Ticket 1: I want to be sure about each one of my intrinsic value formulas:
    # Is there flawed logic? Compare against others.
    # Can improvements be made in terms of efficient or flexibility? For instance, calculating the WACC without asking user for the input.

# Ticket 2: I want to create 5 and 10year trends for some of the averages or growth rates.

# Ticket 3: I want to add markers to help determine the immediate investment score of a stock (this will be my own creation and modified over time).