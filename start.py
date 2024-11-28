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
from financial_statement import FinancialStatement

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
period = input("Enter y for yearly, q for quarterly")
if period != 'q':
    income_statement_periodic = AlphaVantageAPI.getIncomeStatementAnnual()
    balance_sheet_periodic = AlphaVantageAPI.getBalanceSheetAnnual()
    cash_flow_periodic = AlphaVantageAPI.getCashFlowStatementAnnual()
else:
    income_statement_periodic = AlphaVantageAPI.getIncomeStatementQuarterly()
    balance_sheet_periodic = AlphaVantageAPI.getBalanceSheetQuarterly()
    cash_flow_periodic = AlphaVantageAPI.getCashFlowStatementQuarterly()

# Get the exchange rate.
# exchange_rate = 1
if income_statement_periodic['reportedCurrency'].ne("USA").all():
    from_currency = income_statement_periodic['reportedCurrency'].iloc[0]
    exchange_rate = AlphaVantageAPI.getExchangeRate(from_currency, "USD")

print(f"The exchange rate is: {exchange_rate}")

from_year = 2012
# from_year = int(input("Enter from year: "))
until_year = 2024
# until_year = int(input("Enter until year: "))

# Create the annual income statement
IncomeStatement = IncomeStatement.createFromAlphaVantage(ticker, exchange_rate, income_statement_periodic.sort_values(by='fiscalDateEnding', ascending=True), from_year=from_year, until_year=until_year)

# Create the annual balance sheet
BalanceSheet = BalanceSheet.createFromAlphaVantage(ticker, exchange_rate, balance_sheet_periodic.sort_values(by='fiscalDateEnding', ascending=True), from_year=from_year, until_year=until_year)

# Create the annual cash flow statement
CashFlowStatement = CashFlowStatement.createFromAlphaVantage(ticker, exchange_rate, cash_flow_periodic.sort_values(by='fiscalDateEnding', ascending=True), from_year=from_year, until_year=until_year)

# Initialize the variables that will be needed to perform some financial calculations during the financial statement objects's iteration
price_to_free_cash_flow_ratios = []
prev_dividend_per_share = None
list_of_dividends = []
list_of_dividend_growth_rates = []

risk_free_rate = AlphaVantageAPI.getLatest10YTreasuryYield()/100

# Initiate the complete financial statement
income_balance_sheet = pd.DataFrame()

# Iterate over the years of financial statement data.
for IncomeStatementRow, BalanceSheetRow, CashFlowStatementRow in zip(IncomeStatement.financial_statement_rows, BalanceSheet.financial_statement_rows, CashFlowStatement.financial_statement_rows):

    # Get the price for the month of the fiscal end of year date.
    try:
        price_for_month = AlphaVantageAPI.getPriceForMonth(IncomeStatementRow.fiscal_date_ending)
        print(f"Price: {price_for_month}")
    except TypeError as e:
        continue

    # Add the current year's price to free cash flow ratio to the list.
    free_cash_flow_per_share = CashFlowStatementRow.free_cash_flow/BalanceSheetRow.common_stock_shares_outstanding
    free_cash_flow_yield = free_cash_flow_per_share/price_for_month
    try:
        pfcf = price_for_month/free_cash_flow_per_share
        price_to_free_cash_flow_ratios.append(pfcf)
    except ZeroDivisionError as e:
        pfcf = 0
        print("Zero division error for price_to_free_cash_flow_ratios")

    # Calculate the dividends per share and store it in the list of dividends.
    dividend_per_share = CashFlowStatementRow.get_dividend_per_share(BalanceSheetRow.common_stock_shares_outstanding)
    list_of_dividends.append(dividend_per_share)

    # If there is a previous per share
    if prev_dividend_per_share is not None:
        list_of_dividend_growth_rates.append(CashFlowStatementRow.calculate_growth_percentage(prev_dividend_per_share, dividend_per_share))

    # Set the previous dividend per share to the current one.
    prev_dividend_per_share = dividend_per_share

    dividend_payout_ratio = dividend_per_share / IncomeStatementRow.get_earnings_per_share(BalanceSheetRow.common_stock_shares_outstanding)

    market_cap = (BalanceSheetRow.common_stock_shares_outstanding * price_for_month)

    # Calculate the weighted average cost of capital
    wacc = FinancialHelper.calculate_wacc(
        interest_expense_non_operating = IncomeStatementRow.interest_expense,
        total_debt = BalanceSheetRow.liabilities,
        income_tax_expense = IncomeStatementRow.income_tax_expense,
        income_before_tax = IncomeStatementRow.income_before_tax,
        beta = float(companyOverview['Beta'][None]),
        expected_market_return = 0.09,
        risk_free_rate = risk_free_rate,
        market_cap = market_cap
    ) if BalanceSheetRow.liabilities > 0 else 0

    newRow = {
        'Fiscal Date': IncomeStatementRow.fiscal_date_ending,
        'Revenue': IncomeStatementRow.get_revenue_formatted(),
        'Revenue Growth %': IncomeStatementRow.get_revenue_yoy_growth(),
        'Cost of Rev': IncomeStatementRow.get_cost_of_revenue_formatted(),
        'COGS': IncomeStatementRow.get_cost_of_goods_and_services_sold_formatted(),
        'Inventory Turnover Ratio > 4': BalanceSheetRow.get_inventory_turnover_formatted(IncomeStatementRow.cost_of_revenue),
        'Gross Profit': IncomeStatementRow.get_gross_profit_formatted(),
        'Gross Profit Margin': IncomeStatementRow.get_gross_profit_margin_formatted(),
        'Operating Expense': IncomeStatementRow.get_operating_expenses_formatted(),
        'Operating Income': IncomeStatementRow.get_operating_income_formatted(),
        'Interest Expense': IncomeStatementRow.get_interest_expense_formatted(),
        'Interest Coverage Ratio > 5': IncomeStatementRow.get_interest_coverage_ratio_formatted(),
        'Interest Income': IncomeStatementRow.get_interest_income_formatted(),
        'Net Income': IncomeStatementRow.get_net_income_formatted(),
        'Net Income Growth %': IncomeStatementRow.get_net_income_yoy_growth(),
        'Net Profit Margin': IncomeStatementRow.get_net_income_margin_formatted(),
        'Earnings Per Share': IncomeStatementRow.get_earnings_per_share_formatted(BalanceSheetRow.common_stock_shares_outstanding),
        'Dividend Payout Ratio': FinancialStatementRow.format_decimal_as_percentage(dividend_payout_ratio),
        'Capital Expenditures': CashFlowStatementRow.get_capital_expenditures_formatted(),
        'Capital Expenditures Growth %': CashFlowStatementRow.get_capital_expenditures_yoy_growth(),
        'Operating Cash Flow': CashFlowStatementRow.get_operating_cash_flow_formatted(),
        'Operating Cash Flow Growth %': CashFlowStatementRow.get_operating_cash_flow_yoy_growth(),
        'Free Cash Flow': CashFlowStatementRow.get_free_cash_flow_formatted(),
        'Free Cash Flow Growth %': CashFlowStatementRow.get_free_cash_flow_yoy_growth(),
        'Free Cash Flow Yield': FinancialStatementRow.format_decimal_as_percentage(free_cash_flow_yield),
        'ROA (should grow)': IncomeStatementRow.get_return_on_tangible_assets_formatted(BalanceSheetRow.get_assets_less_intangibles()) if BalanceSheetRow.get_assets_less_intangibles() > 0 else "N/A",
        'ROE (should grow) >= 0.08': IncomeStatementRow.get_return_on_equity_formatted(BalanceSheetRow.shareholder_equity),
        'ROCE (should grow)': IncomeStatementRow.get_return_on_capital_employed_formatted(BalanceSheetRow.get_assets_less_intangibles() - BalanceSheetRow.current_liabilities),
        'ROIC (should grow) >= 0.1': IncomeStatementRow.get_return_on_capital_formatted(BalanceSheetRow.get_invested_capital()),
        'WACC': FinancialStatementRow.format_2d(wacc),
        'Shares Outstanding': BalanceSheetRow.get_common_stock_shares_outstanding_formatted(),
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
        'Treasury Stock': BalanceSheetRow.get_treasury_stock_formatted(),
        'Book Per Share': BalanceSheetRow.get_book_per_share_formatted(),
        'WB Debt-to-equity (<1)': BalanceSheetRow.get_wb_debt_to_equity_formatted(),
        'Debt-to-equity (<1)': BalanceSheetRow.get_debt_to_equity_formatted(),
        'PFCF': pfcf,
        'PE': IncomeStatementRow.get_price_to_earnings_formatted(price_for_month, BalanceSheetRow.common_stock_shares_outstanding),
        'Price': FinancialStatementRow.format_2d(price_for_month),
        'Price To BookPerShare (<1 means buy)': BalanceSheetRow.get_price_to_book_per_share_formatted(price_for_month),
    }

    # Add the new row of consolidated financial statement information to the list.
    income_balance_sheet = pd.concat([income_balance_sheet, pd.DataFrame([newRow])], ignore_index=True)


fcf_growth_rate = revenue_growth_rate = fcf_5y_growth_rate = revenue_5y_growth_rate = 1

# Try to get the FCF growth rate.
try:
    fcf_growth_rate = CashFlowStatement.get_property_growth_rate("free_cash_flow")
    print(f"FCF Growth Rate:\n {fcf_growth_rate:.2f}")
    fcf_5y_growth_rate = CashFlowStatement.get_property_5y_growth_rate("free_cash_flow")
    print(f"FCF 5Y Growth Rate:\n {fcf_5y_growth_rate:.2f}")
except ValueError as e:
    print(str(e))

# Try to get the revenue growth rate.
try:
    revenue_growth_rate = IncomeStatement.get_property_growth_rate("revenue")
    print(f"Revenue Growth Rate:\n {revenue_growth_rate:.2f}")
    revenue_5y_growth_rate = IncomeStatement.get_property_5y_growth_rate("revenue")
    print(f"Revenue 5Y Growth Rate:\n {revenue_5y_growth_rate:.2f}")
except ValueError as e:
    print(str(e))

if fcf_growth_rate:
    user_message = f"Enter 'y' to use the growth rate of {fcf_growth_rate:.2f}, otherwise enter a custom one."
else:
    user_message = f"There were no free cash flows to calculate growth rates from. Please enter a growth rate to use:"

use_average_growth_rate = input(user_message)

# If the user entered a positive integer, use that, otherwise, prompt the user for an integer
if use_average_growth_rate.lower() != "y":
    fcf_growth_rate = float(use_average_growth_rate)

latest_free_cash_flow = CashFlowStatement.financial_statement_rows.iloc[-1].free_cash_flow
latest_shares_outstanding = BalanceSheet.financial_statement_rows.iloc[-1].common_stock_shares_outstanding
latest_cash_and_cash_equivalents_at_carrying_value = BalanceSheet.financial_statement_rows.iloc[-1].cash_and_cash_equivalents_at_carrying_value
latest_liabilities = BalanceSheet.financial_statement_rows.iloc[-1].liabilities
latest_earnings_per_share = IncomeStatement.financial_statement_rows.iloc[-1].get_earnings_per_share(BalanceSheet.financial_statement_rows.iloc[-1].common_stock_shares_outstanding)

# Get the total discounted cash flow value over the next 10 years
years = int(input("Enter years for the discounted cash flow valuations:"))

# discount_rate = float(input("Enter the discount rate for the discounted cash flow valuations:"))
discount_rate = 0.1

# Create the perpetuity discounted cash flow class
perpetuity_discounted_cash_flow = PerpetuityDiscountedCashFlow(
    ticker, 
    fcf_growth_rate, 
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
print(FinancialStatementRow.format_2d(perpetuity_discounted_cash_flow_value_per_share))

# Calculated the perpetuity discounted cash flow less liabilities value per share
perpetuity_discounted_cash_flow_less_liabilities_value_per_share = perpetuity_discounted_cash_flow.discounted_cash_flow_less_liabilities_value_per_share()
print("Perpetuity Discounted Cash Flow Less Liabilities Per Share")
print(FinancialStatementRow.format_2d(perpetuity_discounted_cash_flow_less_liabilities_value_per_share))

# Calculate the perpetuity discounted cash flow value per share after a margin of safety has been applied
safety_margin = 0.3
safety_discounted_cash_flow_value_per_share = perpetuity_discounted_cash_flow_value_per_share * (1 - safety_margin)
print(f"Perpetuity Discounted Cash Flow Per Share after {safety_margin*100}% Margin")
print(FinancialStatementRow.format_2d(safety_discounted_cash_flow_value_per_share))

# Calculate the perpetuity discounted cash flow value per share after a margin of safety has been applied
safety_discounted_cash_flow_less_liabilities_value_per_share = perpetuity_discounted_cash_flow_less_liabilities_value_per_share * (1 - safety_margin)
print(f"Perpetuity Discounted Cash Flow Less Liabilities Per Share after {safety_margin*100}% Margin")
print(FinancialStatementRow.format_2d(safety_discounted_cash_flow_less_liabilities_value_per_share))

# Get the average price to free cash 
average_pfcf_ratio = sum(price_to_free_cash_flow_ratios) / len(price_to_free_cash_flow_ratios)

print(f"Average Price to Free Cash Flow: {average_pfcf_ratio}")

exit_multiple_discounted_cash_flow = ExitMultipleDiscountedCashFlow(
    ticker, 
    fcf_growth_rate, 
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
print(FinancialStatementRow.format_2d(exit_multiple_discounted_cash_flow_value_per_share))

print("")
print(f"NM Value per share {safety_margin*100}% margin")
print(FinancialStatementRow.format_2d(safety_exit_mutliple_discounted_cash_flow_value_per_share))

growth_rate_estimate = fcf_growth_rate 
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
print(FinancialStatementRow.format_2d(graham_valuation.value_per_share()))

print("")
print(f"Graham Value per share {safety_margin*100} margin")
print(FinancialStatementRow.format_2d(graham_valuation.value_per_share_after_margin(safety_margin)))

print("")
print("Revised Graham Value per share")
print(FinancialStatementRow.format_2d(graham_valuation.revised_value_per_share()))

print("")
print(f"Revised Graham Value per share {safety_margin*100}% margin")
print(FinancialStatementRow.format_2d(graham_valuation.revised_value_per_share_after_margin(safety_margin)))

# Extract the current price
# current_price = AlphaVantageAPI.getPriceForMonth(datetime.now())
current_price = price_for_month
market_cap = latest_shares_outstanding*current_price
market_cap_formatted = FinancialStatementRow.format_big_number(market_cap)
print(f"The current price of {ticker} is: ${current_price}")

columns = income_balance_sheet.columns.tolist()
newRow = {
    f"{columns[0]}": f"Current Price: ${current_price}",
    f"{columns[1]}": f"FCF Growth Rate: {fcf_growth_rate:.2f}%",
    f"{columns[2]}": f"FCF 5Y Growth Rate: {fcf_5y_growth_rate:.2f}%",
    f"{columns[3]}": f"Revenue Growth Rate: {revenue_growth_rate:.2f}%",
    f"{columns[4]}": f"Revenue 5Y Growth Rate: {revenue_5y_growth_rate:.2f}%",
    f"{columns[5]}": f"PDCF {safety_margin*100}%: {safety_discounted_cash_flow_value_per_share:.2f}",
    f"{columns[6]}": f"PDCF 2.0 {safety_margin*100}%: {safety_discounted_cash_flow_less_liabilities_value_per_share:.2f}",
    f"{columns[7]}": f"NM {safety_margin*100}%: {safety_exit_mutliple_discounted_cash_flow_value_per_share:.2f}",
    f"{columns[8]}": f"GV {safety_margin*100}%: {graham_valuation.value_per_share_after_margin(safety_margin):.2f}",
    f"{columns[9]}": f"RGV {safety_margin*100}%: {graham_valuation.revised_value_per_share_after_margin(safety_margin):.2f}",
    f"{columns[10]}": f"Market Cap: {market_cap_formatted}"
}
income_balance_sheet = pd.concat([income_balance_sheet, pd.DataFrame([newRow])], ignore_index=True)

path_to_annual_report = os.path.join(f"annual_reports/{ticker}_{period}_new_{until_year}.csv")
income_balance_sheet.to_csv(path_to_annual_report, index=False)

useDividendDiscountModel = "y" # input("Would you like to apply the DDM? (y/n)")

if useDividendDiscountModel.lower() == "y":

    last_5_year_dividend_growth_rates = list_of_dividend_growth_rates[-5:]
    # average_dividend_growth_rate = sum(last_5_year_dividend_growth_rates)/len(last_5_year_dividend_growth_rates)
    # print(list_of_dividends[-10:])

    average_dividend_growth_rate = FinancialStatement.get_average_growth_rate_from_values(last_5_year_dividend_growth_rates)
    print(f"Dividend Average Growth: {average_dividend_growth_rate}")

    # Calculate the weighted average cost of capital
    wacc = FinancialHelper.calculate_wacc(
        interest_expense_non_operating = IncomeStatement.financial_statement_rows.iloc[-1].interest_expense,
        total_debt = BalanceSheet.financial_statement_rows.iloc[-1].liabilities,
        income_tax_expense = IncomeStatement.financial_statement_rows.iloc[-1].income_tax_expense,
        income_before_tax = IncomeStatement.financial_statement_rows.iloc[-1].income_before_tax,
        beta = float(companyOverview['Beta'][None]),
        expected_market_return = 0.09,
        risk_free_rate = risk_free_rate,
        market_cap = market_cap
    )

    # print(f"The WACC for {ticker} is {wacc}")

    dividend_discount_model = DividendDiscountModel(
        ticker,
        average_dividend_growth_rate/100,
        wacc,
        list_of_dividends[-1]
    )

    # Output the results
    print(f"Average Dividend Growth Rates: {average_dividend_growth_rate:.2f}")
    print("The intrinsic value is")
    print(FinancialStatementRow.format_2d(dividend_discount_model.value()))

# Todo: Programmatically determine the projected growth rate of a company
# Todo: Programmatically find the AAA bond yield
# Todo: Create your own stock screener

# Ticket 1: I want to be sure about each one of my intrinsic value formulas:
    # Is there flawed logic? Compare against others.
    # Can improvements be made in terms of efficient or flexibility? For instance, calculating the WACC without asking user for the input.

# Ticket 2: I want to create 5 and 10year trends for some of the averages or growth rates.

# Ticket 3: I want to add markers to help determine the immediate investment score of a stock (this will be my own creation and modified over time).