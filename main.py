# Packages that come with python
from datetime import datetime, timedelta
import os
import pandas as pd
import matplotlib.pyplot as plt

# Installed packages
from dotenv import load_dotenv

# Import the valuation models
from dividend_discount_model import DividendDiscountModel
from exit_multiple_discounted_cash_flow import ExitMultipleDiscountedCashFlow
from financial_modeling_prep_api import FinancialModelingPrepAPI
from financial_statement_row import FinancialStatementRow
from financial_statement import FinancialStatement
from graham_valuation import GrahamValuation
from stock_prices import StockPrices
from perpetuity_discounted_cash_flow import PerpetuityDiscountedCashFlow

# Import the financial statement packages
from balance_sheet import BalanceSheet
from cash_flow_statement import CashFlowStatement
from income_statement import IncomeStatement

# Load the .env variables
load_dotenv()

# Get the stock ticker to lookup
ticker = input("Enter ticker: ")

# Get the periods for 
period = input("Enter y for yearly, q for quarterly")
period = 'quarter' if period == 'q' else 'annual'

# Connect to the financial modeling prep API.
FinancialModelingPrepAPI = FinancialModelingPrepAPI(ticker, os.environ.get("FINANCIAL_MODELING_PREP_API_KEY"))

# Get the financial statements from the API.
balance_sheet_periodic = FinancialModelingPrepAPI.getBalanceSheet(period)
cash_flow_periodic = FinancialModelingPrepAPI.getCashFlowStatement(period)
income_statement_periodic = FinancialModelingPrepAPI.getIncomeStatement(period)

from_year = 2015
until_year = 2024

# Create the financial statements
IncomeStatement = IncomeStatement.createFromFMP(ticker, income_statement_periodic.sort_values(by='date', ascending=True), from_year=from_year, until_year=until_year)
BalanceSheet = BalanceSheet.createFromFMP(ticker, balance_sheet_periodic.sort_values(by='date', ascending=True), from_year=from_year, until_year=until_year)
CashFlowStatement = CashFlowStatement.createFromFMP(ticker, cash_flow_periodic.sort_values(by='date', ascending=True), from_year=from_year, until_year=until_year)

# Get the stock prices, and sort them ascendingly by the date column.
# Get the first date for stock prices that is needed.
first_date = IncomeStatement.financial_statement_rows.iloc[0].fiscal_date_ending
StockPrices = StockPrices.createFromTickerAndDate(ticker, first_date, FinancialModelingPrepAPI)

# Get the financial ratios, and sort them ascendingly by the date column.
FinancialRatios = FinancialModelingPrepAPI.getFinancialRatios(period)
FinancialRatios = FinancialRatios.sort_values(by='date', ascending=True)
FinancialRatios['fiscalDateEnding'] = pd.to_datetime(FinancialRatios['date'])
FinancialRatios.set_index('fiscalDateEnding', inplace=True)

# Initialize the variables that will be needed to perform some financial calculations during the financial statement objects's iteration
price_to_free_cash_flow_ratios = []
list_of_dividends_per_share = []

DiscountedCashFlow = FinancialModelingPrepAPI.getAdvancedDCF()
DiscountedCashFlow = DiscountedCashFlow.sort_values(by='year', ascending=True)
DiscountedCashFlow['year'] = DiscountedCashFlow['year'].astype(int)
DiscountedCashFlow.set_index('year', inplace=True)

# Initiate the complete financial statement
consolidated_financial_statements = pd.DataFrame()
consolidated_financial_statements_graphs = pd.DataFrame()

wacc = 0

# Iterate over the years of financial statement data.
for IncomeStatementRow, BalanceSheetRow, CashFlowStatementRow in zip(IncomeStatement.financial_statement_rows, BalanceSheet.financial_statement_rows, CashFlowStatement.financial_statement_rows):

    # Get the price for the month of the fiscal end of year date.
    current_fiscal_date = IncomeStatementRow.fiscal_date_ending
    current_fiscal_date_year = IncomeStatementRow.fiscal_date_ending.year

    if current_fiscal_date_year in DiscountedCashFlow.index:
        # Get the WACC for the current fiscal date's year.
        wacc = DiscountedCashFlow.loc[current_fiscal_date_year]['wacc']

    # Get the current price as the price on the date closest to the current fiscal date.
    current_price = StockPrices.getClosePriceOnDate(current_fiscal_date)

    # Add the current year's price to free cash flow ratio to the list.
    free_cash_flow_per_share = CashFlowStatementRow.free_cash_flow/IncomeStatementRow.diluted_shares_outstanding
    free_cash_flow_yield = free_cash_flow_per_share/current_price

    # Get the price to free cash flow ratio, and append it to the list.
    price_to_free_cash_flow_ratio = FinancialRatios.loc[current_fiscal_date]['priceToFreeCashFlowsRatio']
    price_to_free_cash_flow_ratios.append(price_to_free_cash_flow_ratio)

    # Calculate the dividends per share and store it in the list of dividends.
    dividend_per_share = CashFlowStatementRow.get_dividend_per_share(IncomeStatementRow.diluted_shares_outstanding)

    # If there is a previous per share
    if dividend_per_share is not None:
        list_of_dividends_per_share.append(dividend_per_share)

    market_cap = (IncomeStatementRow.diluted_shares_outstanding * current_price)

    newRow = {
        'Fiscal Date': current_fiscal_date.date(),
        'Revenue': IncomeStatementRow.get_revenue_formatted(),
        'Revenue Growth %': IncomeStatementRow.get_revenue_yoy_growth(),
        'Cost of Rev': IncomeStatementRow.get_cost_of_revenue_formatted(),
        'COGS': IncomeStatementRow.get_cost_of_goods_and_services_sold_formatted(),
        'Inventory Turnover Ratio > 4': FinancialStatementRow.format_2d(FinancialRatios.loc[current_fiscal_date]['inventoryTurnover']),
        'Gross Profit': IncomeStatementRow.get_gross_profit_formatted(),
        'Gross Profit Margin': FinancialStatementRow.format_2d(FinancialRatios.loc[current_fiscal_date]['grossProfitMargin']),
        'Operating Expense': IncomeStatementRow.get_operating_expenses_formatted(),
        'Operating Income': IncomeStatementRow.get_operating_income_formatted(),
        'Operating Profit Margin': FinancialStatementRow.format_2d(FinancialRatios.loc[current_fiscal_date]['operatingProfitMargin']),
        'Interest Expense': IncomeStatementRow.get_interest_expense_formatted(),
        'Interest Coverage Ratio > 5': FinancialStatementRow.format_2d(FinancialRatios.loc[current_fiscal_date]['interestCoverage']),
        'Interest Income': IncomeStatementRow.get_interest_income_formatted(),
        'Net Income': IncomeStatementRow.get_net_income_formatted(),
        'Net Income Growth %': IncomeStatementRow.get_net_income_yoy_growth(),
        'Net Profit Margin': FinancialStatementRow.format_2d(FinancialRatios.loc[current_fiscal_date]['netProfitMargin']),
        'Earnings Per Share': IncomeStatementRow.get_earnings_per_share_formatted(IncomeStatementRow.diluted_shares_outstanding),
        'Dividend Payout Ratio': FinancialStatementRow.format_decimal_as_percentage(abs(FinancialRatios.loc[current_fiscal_date]['dividendPayoutRatio'])),
        'Capital Expenditures': CashFlowStatementRow.get_capital_expenditures_formatted(),
        'Capital Expenditures Growth %': CashFlowStatementRow.get_capital_expenditures_yoy_growth(),
        'Operating Cash Flow': CashFlowStatementRow.get_operating_cash_flow_formatted(),
        'Operating Cash Flow Growth %': CashFlowStatementRow.get_operating_cash_flow_yoy_growth(),
        'Free Cash Flow': CashFlowStatementRow.get_free_cash_flow_formatted(),
        'Free Cash Flow Growth %': CashFlowStatementRow.get_free_cash_flow_yoy_growth(),
        'Free Cash Flow Yield': FinancialStatementRow.format_decimal_as_percentage(free_cash_flow_yield),
        'Free Cash Flow Per Share': FinancialStatementRow.format_2d(FinancialRatios.loc[current_fiscal_date]['freeCashFlowPerShare']),
        'ROA (should grow)': FinancialStatementRow.format_2d(FinancialRatios.loc[current_fiscal_date]['returnOnAssets']),
        'ROE (should grow) >= 0.08': FinancialStatementRow.format_2d(FinancialRatios.loc[current_fiscal_date]['returnOnEquity']),
        'ROCE (should grow)': FinancialStatementRow.format_2d(FinancialRatios.loc[current_fiscal_date]['returnOnCapitalEmployed']),
        'ROIC (should grow) >= 0.08': IncomeStatementRow.get_return_on_capital_formatted(BalanceSheetRow.get_invested_capital()),
        'WACC': FinancialStatementRow.format_2d(wacc),
        'Shares Outstanding': IncomeStatementRow.get_diluted_shares_outstanding_formatted(),
        'Free Cash Flow Margin': CashFlowStatementRow.get_free_cash_flow_margin_formatted(IncomeStatementRow.revenue),
        'Assets to Liabilities': BalanceSheetRow.get_assets_less_intangibles_to_liabilities_formatted(),
        'Liabilities': BalanceSheetRow.get_liabilities_formatted(),
        'Liabilities Growth %': BalanceSheetRow.get_liabilities_yoy_growth(),
        'Current Assets': BalanceSheetRow.get_current_assets_formatted(),
        'Current Assets Growth %': BalanceSheetRow.get_current_assets_yoy_growth(),
        'Current Liabilities': BalanceSheetRow.get_current_liabilities_formatted(),
        'Current Liabilities Growth %': BalanceSheetRow.get_current_liabilities_yoy_growth(),
        'Current Ratio': FinancialStatementRow.format_2d(FinancialRatios.loc[current_fiscal_date]['currentRatio']),
        'Long Term Assets (less intangibles)': BalanceSheetRow.get_assets_less_intangibles_formatted(),
        'Long Term Debt': BalanceSheetRow.get_long_term_debt_formatted(),
        'Assets Less Liabilities': BalanceSheetRow.get_assets_less_intangibles_and_liabilities_formatted(),
        'Working Capital': BalanceSheetRow.get_working_capital_formatted(),
        'Working Capital Growth %': BalanceSheetRow.get_working_capital_yoy_growth(),
        'Treasury Stock': BalanceSheetRow.get_treasury_stock_formatted(),
        'Book Per Share': BalanceSheetRow.get_book_per_share_formatted(IncomeStatementRow.diluted_shares_outstanding),
        'WB Debt-to-equity (<1)': FinancialStatementRow.format_2d(FinancialRatios.loc[current_fiscal_date]['debtEquityRatio']),
        'PFCF': FinancialStatementRow.format_2d(price_to_free_cash_flow_ratio),
        'PE': FinancialStatementRow.format_2d(FinancialRatios.loc[current_fiscal_date]['priceEarningsRatio']),
        'Price': current_price,
        'Price To BookPerShare (<1 means buy)': FinancialStatementRow.format_2d(FinancialRatios.loc[current_fiscal_date]['priceToBookRatio'])
    }

    newRowGraph = {
        'Fiscal Date': current_fiscal_date.date(),
        'Revenue': IncomeStatementRow.revenue,
        'Operating Income': IncomeStatementRow.operating_income,
        'Net Income': IncomeStatementRow.net_income,
        # 'Net Profit Margin': FinancialRatios.loc[current_fiscal_date]['netProfitMargin'],
        'Earnings Per Share': IncomeStatementRow.get_earnings_per_share(IncomeStatementRow.diluted_shares_outstanding),
        # 'Dividend Payout Ratio': abs(FinancialRatios.loc[current_fiscal_date]['dividendPayoutRatio']),
        # 'Capital Expenditures': CashFlowStatementRow.capital_expenditures,
        # 'Operating Cash Flow': CashFlowStatementRow.operating_cash_flow,
        'Free Cash Flow': CashFlowStatementRow.free_cash_flow
        # 'Free Cash Flow Yield': free_cash_flow_yield,
        # 'ROA': FinancialRatios.loc[current_fiscal_date]['returnOnAssets'],
        # 'ROE >= 0.08': FinancialRatios.loc[current_fiscal_date]['returnOnEquity'],
        # 'ROCE': FinancialRatios.loc[current_fiscal_date]['returnOnCapitalEmployed'],
        # 'ROIC >= 0.08': IncomeStatementRow.get_return_on_capital(BalanceSheetRow.get_invested_capital()),
        # 'Shares Outstanding': IncomeStatementRow.diluted_shares_outstanding,
        # 'Free Cash Flow Margin': CashFlowStatementRow.get_free_cash_flow_margin(IncomeStatementRow.revenue),
        # 'Price': current_price
    }
    # Add the new row of consolidated financial statement information to the list.
    consolidated_financial_statements = pd.concat([consolidated_financial_statements, pd.DataFrame([newRow])], ignore_index=True)
    consolidated_financial_statements_graphs = pd.concat([consolidated_financial_statements_graphs, pd.DataFrame([newRowGraph])], ignore_index=True)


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
    net_income_5y_growth_rate = IncomeStatement.get_property_5y_growth_rate("net_income")
    net_income_growth_rate = IncomeStatement.get_property_growth_rate("net_income")
    operating_cash_flow_growth_rate = CashFlowStatement.get_property_growth_rate("operating_cash_flow")
    operating_cash_flow_5y_growth_rate = CashFlowStatement.get_property_5y_growth_rate("operating_cash_flow")
    capital_expenditures_growth_rate = CashFlowStatement.get_property_growth_rate("capital_expenditures")
    capital_expenditures_5y_growth_rate = CashFlowStatement.get_property_5y_growth_rate("capital_expenditures")
    operating_expenses_growth_rate = IncomeStatement.get_property_growth_rate("operating_expenses")
    operating_expenses_5y_growth_rate = IncomeStatement.get_property_5y_growth_rate("operating_expenses")
except ValueError as e:
    print(str(e))

if fcf_growth_rate:
    user_message = f"Enter 'y' to use the growth rate of {fcf_growth_rate:.2f}, otherwise enter a custom one."
else:
    user_message = f"There were no free cash flows to calculate growth rates from. Please enter a growth rate to use:"

use_average_growth_rate = input(user_message)

# If the user entered a positive integer, use that, otherwise, prompt the user for an integer
if use_average_growth_rate.lower() != "y":
    dcf_fcf_growth_rate = float(use_average_growth_rate)

latest_free_cash_flow = CashFlowStatement.financial_statement_rows.iloc[-1].free_cash_flow
latest_shares_outstanding = IncomeStatement.financial_statement_rows.iloc[-1].diluted_shares_outstanding
latest_cash_and_cash_equivalents_at_carrying_value = BalanceSheet.financial_statement_rows.iloc[-1].cash_and_cash_equivalents_at_carrying_value
latest_liabilities = BalanceSheet.financial_statement_rows.iloc[-1].liabilities
latest_earnings_per_share = IncomeStatement.financial_statement_rows.iloc[-1].get_earnings_per_share(IncomeStatement.financial_statement_rows.iloc[-1].diluted_shares_outstanding)

# Get the total discounted cash flow value over the next 10 years
years = int(input("Enter years for the discounted cash flow valuations:"))

# discount_rate = float(input("Enter the discount rate for the discounted cash flow valuations:"))
discount_rate = 0.1

# Create the perpetuity discounted cash flow class
perpetuity_discounted_cash_flow = PerpetuityDiscountedCashFlow(
    ticker, 
    dcf_fcf_growth_rate, 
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
    dcf_fcf_growth_rate, 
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
market_cap_formatted = FinancialStatementRow.format_big_number(market_cap)
print(f"The current price of {ticker} is: ${current_price}")

near_today_date = pd.Timestamp((datetime.today()-timedelta(days=5)).date())
current_price = StockPrices.getClosePriceOnDate(near_today_date)

# Create subplots
column_count = len(consolidated_financial_statements_graphs.columns)
row_count = len(consolidated_financial_statements_graphs['Revenue'])
fig, axes = plt.subplots(column_count-1, 1, figsize=(8, (column_count-1) * 3))
# fig, axes = plt.subplots(len(df.columns) - 1, 1, figsize=(8, len(df.columns) * 2))
x_column = 'Fiscal Date'
print(axes)
for i, column in enumerate(consolidated_financial_statements_graphs.columns):
    if column != 'Fiscal Date':
        # consolidated_financial_statements_graphs[column].plot(ax=consolidated_financial_statements_graphs.loc['Fiscal Date'][i], title=column)
        consolidated_financial_statements_graphs.plot(x=x_column, y=column, ax=axes[i-1])
        axes[i-1].set_xlabel(x_column)
        axes[i-1].set_ylabel(column)

# Adjust layout
plt.tight_layout()
plt.show()

# consolidated_financial_statements_graphs.plot(x='Fiscal Date', y='Revenue', kind='bar')
# plt.show()

# consolidated_financial_statements_graphs.plot(x='Fiscal Date', y='Net Income', kind='bar')
# plt.show()

# consolidated_financial_statements_graphs.plot(x='Fiscal Date', y='Earnings Per Share', kind='bar')
# plt.show()

# consolidated_financial_statements_graphs.plot(x='Fiscal Date', y='Free Cash Flow', kind='bar')
# plt.show()

# consolidated_financial_statements_graphs.plot(x='Fiscal Date', y='Free Cash Flow Yield', kind='bar')
# plt.show()

# consolidated_financial_statements_graphs.plot(x='Fiscal Date', y='ROA', kind='bar')
# plt.show()

# consolidated_financial_statements_graphs.plot(x='Fiscal Date', y='ROE >= 0.08', kind='bar')
# plt.show()

# consolidated_financial_statements_graphs.plot(x='Fiscal Date', y='ROCE', kind='bar')
# plt.show()

# consolidated_financial_statements_graphs.plot(x='Fiscal Date', y='ROIC >= 0.08', kind='bar')
# plt.show()
columns = consolidated_financial_statements.columns.tolist()

overview_metrics = [
    f"Current Price: ${current_price}",
    f"Revenue Growth Rate: {revenue_growth_rate:.2f}%",
    f"Revenue 5Y Growth Rate: {revenue_5y_growth_rate:.2f}%",
    f"Net Income Growth Rate: {net_income_growth_rate:.2f}%",
    f"Net Income 5Y Growth Rate: {net_income_5y_growth_rate:.2f}%",
    f"Operating CF Growth Rate: {operating_cash_flow_growth_rate:.2f}%",
    f"Operating CF 5Y Growth Rate: {operating_cash_flow_5y_growth_rate:.2f}%",
    f"FCF Growth Rate: {fcf_growth_rate:.2f}%",
    f"FCF 5Y Growth Rate: {fcf_5y_growth_rate:.2f}%",
    f"CapEx Growth Rate: {capital_expenditures_growth_rate:.2f}%",
    f"CapEx 5Y Growth Rate: {capital_expenditures_5y_growth_rate:.2f}%",
    f"Operating Exp. Growth Rate: {operating_expenses_growth_rate:.2f}%",
    f"Operating Exp. 5Y Growth Rate: {operating_expenses_5y_growth_rate:.2f}%",
    f"PDCF {safety_margin*100}%: {safety_discounted_cash_flow_value_per_share:.2f}",
    f"PDCF 2.0 {safety_margin*100}%: {safety_discounted_cash_flow_less_liabilities_value_per_share:.2f}",
    f"NM {safety_margin*100}%: {safety_exit_mutliple_discounted_cash_flow_value_per_share:.2f}",
    f"GV {safety_margin*100}%: {graham_valuation.value_per_share_after_margin(safety_margin):.2f}",
    f"RGV {safety_margin*100}%: {graham_valuation.revised_value_per_share_after_margin(safety_margin):.2f}",
    f"Market Cap: {market_cap_formatted}"
]
overview_metric_row = {}
for i, metric in enumerate(overview_metrics):
    overview_metric_row[f"{columns[i]}"] = metric
consolidated_financial_statements = pd.concat([consolidated_financial_statements, pd.DataFrame([overview_metric_row])], ignore_index=True)

path_to_annual_report = os.path.join(f"annual_reports/{ticker}_{period}_FMP_{until_year}.csv")
consolidated_financial_statements.to_csv(path_to_annual_report, index=False)

useDividendDiscountModel = "y" # input("Would you like to apply the DDM? (y/n)")

if useDividendDiscountModel.lower() == "y":

    if len(list_of_dividends_per_share) > 0:

        average_dividend_growth_rate = FinancialStatement.get_average_growth_rate_from_values(list_of_dividends_per_share[-5:])
        use_divident_growth_rate = input(f"Enter 'y' to use the dividend growth rate of {average_dividend_growth_rate:.2f} (WACC {wacc}), otherwise enter a custom one.")

        # If the user entered a positive integer, use that, otherwise, prompt the user for an integer
        if use_divident_growth_rate.lower() != "y":
            average_dividend_growth_rate = float(use_divident_growth_rate)

        dividend_discount_model = DividendDiscountModel(
            ticker,
            average_dividend_growth_rate,
            wacc,
            list_of_dividends_per_share[-1]
        )

        print("The dividend discount model value is")
        print(FinancialStatementRow.format_2d(dividend_discount_model.value()))

    else:
        print("Dividend Discount Model unavailable because there were no dividends.")

# Todo: Create your own stock screener

# Ticket: Need to account for quarterly option and calculate TTM for current year and other assumed yearly metrics.

# Ticket: I want to be sure about each one of my intrinsic value formulas:
    # Dividend discount model needs to be revised and account for years and quarters.
    # Is there flawed logic? Compare against others.

# Ticket: I want to add markers to help determine the immediate investment score of a stock (this will be my own creation and modified over time).