# Packages that come with python
import pandas as pd
import os
import requests
import time
from datetime import datetime, timedelta
import re
import sys

# Installed packages
from alpha_vantage.fundamentaldata import FundamentalData
from alpha_vantage.foreignexchange import ForeignExchange
from dotenv import load_dotenv

# Import the valuation models
from alpha_vantage_api import AlphaVantageAPI
from dividend_discount_model import DividendDiscountModel
from exit_multiple_discounted_cash_flow import ExitMultipleDiscountedCashFlow
from graham_valuation import GrahamValuation
from perpetuity_discounted_cash_flow import PerpetuityDiscountedCashFlow
from financial_helper import FinancialHelper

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
IncomeStatement = IncomeStatement.createFromAlphaVantage(ticker, exchange_rate, income_statement_annual)

# Create the annual balance sheet
BalanceSheet = BalanceSheet.createFromAlphaVantage(ticker, exchange_rate, balance_sheet_annual)

# Create the annual cash flow statement
CashFlowStatement = CashFlowStatement.createFromAlphaVantage(ticker, exchange_rate, cash_flow_annual)

# Get the 
free_cash_flow_growth_rates = CashFlowStatement.list_of_free_cash_flow_growth_rates
price_to_free_cash_flow_ratios = []
list_of_dividends = []
list_of_dividend_growth_rates = []

# Initiate the complete financial statement
income_balance_sheet = pd.DataFrame()

for IncomeStatementRow, BalanceSheetRow, CashFlowStatementRow in zip(IncomeStatement.income_statement_rows, BalanceSheet.balance_sheet_rows, CashFlowStatement.cash_flow_statement_rows):

    # Get the price for the month of the fiscal end of year date.
    price_for_month = AlphaVantageAPI.getPriceForMonth(IncomeStatementRow.fiscal_date_ending)

    newRow = {
        'Fiscal Date': IncomeStatementRow.fiscal_date_ending,
        'Revenue': IncomeStatementRow.get_revenue_formatted(),
        'Revenue Growth %': IncomeStatementRow.get_revenue_yoy_growth(),
        'Gross Profit': IncomeStatementRow.get_gross_profit_formatted(),
        'Gross Profit Growth %': IncomeStatementRow.get_gross_profit_yoy_growth(),
        'Gross Profit Margin': IncomeStatementRow.get_gross_profit_margin(),
        'Operating Income': IncomeStatementRow.get_operating_income_formatted(),
        'Net Income': IncomeStatementRow.get_net_income_formatted(),
        'Net Income Growth %': IncomeStatementRow.get_net_income_yoy_growth(),
        'Net Profit Margin': IncomeStatementRow.get_net_income_margin(),
        'ROC (should grow)': IncomeStatementRow.get_return_on_capital(BalanceSheetRow.get_invested_capital()),
        'Earnings Per Share': IncomeStatementRow.get_earnings_per_share(BalanceSheetRow.common_stock_shares_outstanding),
        'Capital Expenditures': CashFlowStatementRow.get_capital_expenditures_formatted(),
        'Capital Expenditures Growth %': CashFlowStatementRow.get_capital_expenditures_yoy_growth(),
        'Operating Cash Flow': CashFlowStatementRow.get_operating_cash_flow_formatted(),
        'Operating Cash Flow Growth %': CashFlowStatementRow.get_operating_cash_flow_yoy_growth(),
        'Free Cash Flow': CashFlowStatementRow.get_free_cash_flow_formatted(),
        'Free Cash Flow Growth %': CashFlowStatementRow.get_free_cash_flow_yoy_growth(),
        'Assets to Liabilities': BalanceSheetRow.get_assets_less_intangibles_to_liabilities(),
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
        'Debt-to-equity (<1)': BalanceSheetRow.get_debt_to_equity(),
        'PE': IncomeStatementRow.get_price_to_earnings_formatted(price_for_month, BalanceSheetRow.common_stock_shares_outstanding),
        'Price': f"{price_for_month:.2f}",
        'Price To BookPerShare (<1 means buy)': BalanceSheetRow.get_price_to_book_per_share_formatted(price_for_month),
    }

    # Add the new row of consolidated financial statement information to the list.
    income_balance_sheet = pd.concat([income_balance_sheet, pd.DataFrame([newRow])], ignore_index=True)

    # Get the price to free cash flow ratio
    free_cash_flow_per_share = CashFlowStatementRow.free_cash_flow/BalanceSheetRow.common_stock_shares_outstanding
    price_to_free_cash_flow_ratios.append(price_for_month/free_cash_flow_per_share)

# Loop through the list of objects, by their dates.

# Convert fiscalDateEnding to datetime format in the income statement
income_statement_annual['fiscalDateEnding'] = pd.to_datetime(income_statement_annual['fiscalDateEnding'])

# Convert fiscalDateEnding to datetime format
balance_sheet_annual['fiscalDateEnding'] = pd.to_datetime(balance_sheet_annual['fiscalDateEnding'])

# Format the cash flow statement numbers as integers
cash_flow_annual['fiscalDateEnding'] = pd.to_datetime(cash_flow_annual['fiscalDateEnding'])
cash_flow_annual['operatingCashflow'] = cash_flow_annual['operatingCashflow'].astype(float)

# Sort the formatted financial statements in descending order of their date to get the most recent first
income_statement_annual = income_statement_annual.sort_values(by='fiscalDateEnding', ascending=False)
balance_sheet_annual = balance_sheet_annual.sort_values(by='fiscalDateEnding', ascending=False)
cash_flow_annual = cash_flow_annual.sort_values(by='fiscalDateEnding', ascending=False)

# URL for the API endpoint
url = f'https://www.alphavantage.co/query'

# Parameters for the API request
params = {
    'function': 'TIME_SERIES_DAILY',
    'symbol': ticker,
    'outputsize': 'full',  # Retrieves full-length time series
    'apikey': alpha_vantage_api_key
}

# Make the API request
response = requests.get(url, params=params)

# Convert the response to JSON
data = response.json()

# Extract the time series data
time_series = data['Time Series (Daily)']

# Initialize all the "previous" values that will be used in the loop below as None values.
prevRevenue = prevNetIncome = prevWorkingCapital = prevAssetsLessIntangibleAssets = prevCurrentLiabilities = None
prevLiabilities = prevLongTermDebt = prevCurrentAssets = prevCurrentRatio = prevWorkingCapital = None
debtToEquity = prevSharesOutstanding = None
returnOnCapital = prevAssetsLessLiabilities = prevOperatingCashFlow = prevFreeCashFlow = prevGrossProfit = prevTreasuryStock = None
prevCapitalExpenditures = prevDividend = prevCashAndCashEquivalents = None

# Number of years we are looking back
num_rows = 7

# Get only the first "num_rows" rows of the financial statements, so that we only loop through what's necessary.
income_statement_head = income_statement_annual.head(num_rows)
balance_sheet_annual_head = balance_sheet_annual.head(num_rows)
cash_flow_annual_head = cash_flow_annual.head(num_rows)

list_of_dividends = []
list_of_dividend_growth_rates = []

# Loop through all the financial statements simultaneously
for (i, income_row), (j, balance_row), (k, cash_row) in zip(reversed(list(income_statement_head.iterrows())), reversed(list(balance_sheet_annual_head.iterrows())), reversed(list(cash_flow_annual_head.iterrows()))):

    # If all the dates of the current iteration of the financial statements are the same...
    if income_row['fiscalDateEnding'] == balance_row['fiscalDateEnding'] == cash_row['fiscalDateEnding']:

        close_price = None
        dateForPrice = balance_row['fiscalDateEnding']
        dateBeforePrice = balance_row['fiscalDateEnding'] - timedelta(days=5)
        dateAfterPrice =  balance_row['fiscalDateEnding'] + timedelta(days=10)
        specific_day_data = None
        if dateForPrice.strftime("%Y-%m-%d") in time_series:
            specific_day_data = time_series[dateForPrice.strftime("%Y-%m-%d")]
        elif dateBeforePrice.strftime("%Y-%m-%d") in time_series:
            specific_day_data = time_series[dateBeforePrice.strftime("%Y-%m-%d")]
        elif dateAfterPrice.strftime("%Y-%m-%d") in time_series:
            specific_day_data = time_series[dateAfterPrice.strftime("%Y-%m-%d")]

        if specific_day_data:
            close_price = specific_day_data['4. close']

        dividendPayoutCommonStock = int(cash_row['dividendPayoutCommonStock']) if cash_row['dividendPayoutCommonStock'] != "None" else 0
        # Calculate Free Cash Flow (FCF)
        netIncome = float(income_row['netIncome']) if income_row['netIncome'] != "None" else 0
        operatingIncome = float(income_row['operatingIncome']) if income_row['operatingIncome'] != "None" else 0
        grossProfit = float(income_row['grossProfit']) if income_row['grossProfit'] != "None" else 0
        totalAssets = float(balance_row['totalAssets']) if balance_row['totalAssets'] != "None" else 0
        commonStockSharesOutstanding = int(balance_row['commonStockSharesOutstanding']) if balance_row['commonStockSharesOutstanding'] != "None" else 1
        capitalExpenditures = float(cash_row['capitalExpenditures'])*exchange_rate if cash_row['capitalExpenditures'] != "None" else 0
        freeCashFlow = (cash_row['operatingCashflow']*exchange_rate) - capitalExpenditures
        freeCashFlowPerShare = freeCashFlow/commonStockSharesOutstanding
        totalLiabilities = float(balance_row['totalLiabilities'])*exchange_rate if balance_row['totalLiabilities'] != "None" else 1
        totalCurrentAssets = float(balance_row['totalCurrentAssets'])*exchange_rate if balance_row['totalCurrentAssets'] != "None" else 0
        totalCurrentLiabilities = float(balance_row['totalCurrentLiabilities'])*exchange_rate if balance_row['totalCurrentLiabilities'] != "None" else 1
        workingCapital = totalCurrentAssets - totalCurrentLiabilities
        treasuryStock = float(balance_row['treasuryStock']) if balance_row['treasuryStock'] != "None" else 0
        assetsLessIntangibleAssets = (totalAssets*exchange_rate) - (float(balance_row['intangibleAssets'])*exchange_rate) if balance_row['intangibleAssets'] != "None" else totalAssets
        totalAssetsToTotalLiabilities = float(assetsLessIntangibleAssets/totalLiabilities)
        currentRatio = float(totalCurrentAssets/totalCurrentLiabilities)
        totalShareholderEquity = float(balance_row['totalShareholderEquity'])*exchange_rate if balance_row['totalShareholderEquity'] != "None" else 0
        bookValuePerShare = totalShareholderEquity/commonStockSharesOutstanding
        assetsLessLiabilities = assetsLessIntangibleAssets - totalLiabilities
        totalRevenue = float(income_row['totalRevenue'])*exchange_rate if income_row['totalRevenue'] != "None" else 0
        grossProfitMargin = (grossProfit*exchange_rate)/totalRevenue
        netProfitMargin = (netIncome*exchange_rate)/totalRevenue
        earningsPerShare = (netIncome*exchange_rate)/commonStockSharesOutstanding
        
        # Calculate Invested Capital
        investedCapital = totalLiabilities + totalShareholderEquity

        # Calculate the Return on Capital (ROC)
        returnOnCapital = float((netIncome*exchange_rate) / investedCapital)

        # Must be less than one
        debtToEquity = totalLiabilities/totalShareholderEquity

        newRow = {
            'Fiscal Date': income_row['fiscalDateEnding'],
            'Revenue': FinancialHelper.format_big_number(totalRevenue),
            'Revenue Growth %': FinancialHelper.formatted_growth_percentage(prevRevenue, totalRevenue) if prevRevenue is not None else "N/A",
            'Gross Profit': FinancialHelper.format_big_number(grossProfit*exchange_rate),
            'Gross Profit Growth %': FinancialHelper.formatted_growth_percentage(prevGrossProfit, grossProfit*exchange_rate) if prevGrossProfit is not None else "N/A",
            'Gross Profit Margin': f"{grossProfitMargin:.2f}",
            'Net Income': FinancialHelper.format_big_number(netIncome*exchange_rate),
            'Net Income Growth %': FinancialHelper.formatted_growth_percentage(prevNetIncome, netIncome*exchange_rate) if prevNetIncome is not None else "N/A",
            'Net Profit Margin': f"{netProfitMargin:.2f}",
            'Operating Income': FinancialHelper.format_big_number(operatingIncome*exchange_rate),
            'Operating Cash Flow': FinancialHelper.format_big_number(cash_row['operatingCashflow']*exchange_rate),
            'Operating Cash Flow Growth %': FinancialHelper.formatted_growth_percentage(prevOperatingCashFlow, cash_row['operatingCashflow']*exchange_rate) if prevOperatingCashFlow is not None else "N/A",
            'Capital Expenditures': FinancialHelper.format_big_number(capitalExpenditures),
            'Capital Expenditures Growth %': FinancialHelper.formatted_growth_percentage(prevCapitalExpenditures, capitalExpenditures) if prevCapitalExpenditures is not None else "N/A",
            'Free Cash Flow': FinancialHelper.format_big_number(freeCashFlow),
            'Free Cash Flow Growth %': FinancialHelper.formatted_growth_percentage(prevFreeCashFlow, freeCashFlow) if prevFreeCashFlow is not None else "N/A",
            'Assets to Liabilities': f"{totalAssetsToTotalLiabilities:.2f}",
            'Liabilities': FinancialHelper.format_big_number(totalLiabilities),
            'Liabilities Growth %': FinancialHelper.formatted_growth_percentage(prevLiabilities, totalLiabilities) if prevLiabilities is not None else "N/A",
            'Current Assets': FinancialHelper.format_big_number(totalCurrentAssets),
            'Current Assets Growth %': FinancialHelper.formatted_growth_percentage(prevCurrentAssets, totalCurrentAssets) if prevCurrentAssets is not None else "N/A",
            'Current Liabilities': FinancialHelper.format_big_number(totalCurrentLiabilities),
            'Current Liabilities Growth': FinancialHelper.format_big_number(totalCurrentLiabilities - prevCurrentLiabilities) if prevCurrentLiabilities is not None else "N/A",
            'Current Ratio': f"{currentRatio:.2f}",
            'Long Term Assets': FinancialHelper.format_big_number(assetsLessIntangibleAssets),
            'Long Term Debt': FinancialHelper.format_big_number(float(balance_row['longTermDebt'])*exchange_rate) if balance_row['longTermDebt']!="None" else "N/A",
            'Assets Less Liabilities': FinancialHelper.format_big_number(assetsLessLiabilities),
            'Assets Less Liabilities Growth': FinancialHelper.format_big_number(assetsLessLiabilities - prevAssetsLessLiabilities) if prevAssetsLessLiabilities is not None else "N/A",
            'Working Capital': FinancialHelper.format_big_number(workingCapital),
            'Working Capital Growth %': FinancialHelper.formatted_growth_percentage(prevWorkingCapital, workingCapital) if prevWorkingCapital is not None else "N/A",
            'Shares Outstanding': FinancialHelper.format_big_number(commonStockSharesOutstanding),
            'Shares Outstanding Growth': FinancialHelper.format_big_number(commonStockSharesOutstanding - prevSharesOutstanding) if prevSharesOutstanding is not None else "N/A",
            'Treasury Stock': FinancialHelper.format_big_number(treasuryStock),
            'Price': f"{float(close_price):.2f}" if close_price is not None else "N/A",
            'Price To BookPerShare': f"{float(close_price)/bookValuePerShare:.2f}" if close_price is not None else "N/A",
            'Book Per Share': f"{bookValuePerShare:.2f}",
            'Earnings Per Share': f"{earningsPerShare:.2f}",
            'PE': f"{float(close_price)/earningsPerShare:.2f}" if close_price is not None else "N/A",
            'Debt-to-equity (<1)': f"{debtToEquity:.2f}",
            'ROC (should grow)': f"{returnOnCapital:.2f}"
        }

        income_balance_sheet = pd.concat([income_balance_sheet, pd.DataFrame([newRow])], ignore_index=True)

        dividend = float(dividendPayoutCommonStock)/commonStockSharesOutstanding
        list_of_dividends.append(dividend)
        if prevDividend is not None: 
            list_of_dividend_growth_rates.append(FinancialHelper.calculate_growth_percentage(prevDividend, dividend))

        # prevRevenue = totalRevenue
        # prevNetIncome = netIncome*exchange_rate
        # prevLiabilities = totalLiabilities
        # prevCurrentAssets = totalCurrentAssets
        # prevCurrentLiabilities = totalCurrentLiabilities
        # prevWorkingCapital = workingCapital
        # prevSharesOutstanding = commonStockSharesOutstanding
        # prevTreasuryStock = balance_row['treasuryStock']
        # prevGrossProfit = grossProfit*exchange_rate
        # prevAssetsLessLiabilities = assetsLessLiabilities
        # prevOperatingCashFlow = cash_row['operatingCashflow']*exchange_rate
        # prevFreeCashFlow = freeCashFlow
        # prevCashAndCashEquivalents = float(balance_row['cashAndCashEquivalentsAtCarryingValue'])*exchange_rate if balance_row['cashAndCashEquivalentsAtCarryingValue'] != "None" else 0
        # prevCapitalExpenditures = capitalExpenditures
        # prevDividend = dividend


# Get the average growth rate of free cash flows
average_fcf_growth_rate = (sum(free_cash_flow_growth_rates) / len(free_cash_flow_growth_rates)) if len(free_cash_flow_growth_rates) > 0 else 5.0
useAverageGrowthRate = input(f"Would you rather use the average growth rate of {average_fcf_growth_rate} or a custom one?")

# If the user entered a positive integer, use that, otherwise, prompt the user for an integer
if useAverageGrowthRate.lower() != "y":
    average_fcf_growth_rate = float(input("Enter the average growth rate to use:\n")) if re.match(r'^-?\d+(?:\.\d+)$', useAverageGrowthRate) is None else float(useAverageGrowthRate)

print("Average Growth Rate")
print(f"{average_fcf_growth_rate:.2f}")

# Get the total discounted cash flow value over the next 10 years
years = 7

# Create the perpetuity discounted cash flow class
perpetuity_discounted_cash_flow = PerpetuityDiscountedCashFlow(
    ticker, 
    average_fcf_growth_rate, 
    prevFreeCashFlow,
    years,
    prevSharesOutstanding,
    0.1, # discount_rate
    prevCashAndCashEquivalents,
    prevLiabilities
)

# Calculated the perpetuity discounted cash flow value per share
perpetuity_discounted_cash_flow_value_per_share = perpetuity_discounted_cash_flow.discounted_cash_flow_value_per_share()
print("Perpetuity Discounted Cash Flow Per Share")
print(f"{perpetuity_discounted_cash_flow_value_per_share:.2f}")

# Calculate the perpetuity discounted cash flow value per share after a margin of safety has been applied
safety_margin = 0.3
safety_discounted_cash_flow_value_per_share = perpetuity_discounted_cash_flow_value_per_share * (1 - safety_margin)
print(f"Perpetuity Discounted Cash Flow Per Share after {safety_margin*100}% Margin")
print(f"{safety_discounted_cash_flow_value_per_share:.2f}")

# Get the average price to free cash 
average_pfcf_ratio = sum(price_to_free_cash_flow_ratios) / len(price_to_free_cash_flow_ratios)

print(f"Average Price to Free Cash Flow: {average_pfcf_ratio}")

exit_multiple_discounted_cash_flow = ExitMultipleDiscountedCashFlow(
    ticker, 
    average_fcf_growth_rate, 
    prevFreeCashFlow,
    years,
    prevSharesOutstanding,
    0.15, # discount_rate
    prevCashAndCashEquivalents,
    prevLiabilities,
    average_pfcf_ratio
)

exit_multiple_discounted_cash_flow_value_per_share = exit_multiple_discounted_cash_flow.discounted_cash_flow_value_per_share()
safety_exit_mutliple_discounted_cash_flow_value_per_share = exit_multiple_discounted_cash_flow_value_per_share * (1 - safety_margin)

print("")
print("NM Value per share")
print(f"{exit_multiple_discounted_cash_flow_value_per_share:.2f}")

print("")
print(f"NM Value per share {safety_margin*100}% margin")
print(f"{safety_exit_mutliple_discounted_cash_flow_value_per_share:.2f}")

# CB = 2.4
# CVX = 3.6
# ACN = 7.16
growth_rate_estimate = input(f"What is the growth rate estimate of {ticker}?")
graham_valuation = GrahamValuation(
    ticker,
    earningsPerShare,
    float(growth_rate_estimate),
    4.44,
    prevSharesOutstanding
)

print("")
print("Graham Value per share")
print(f"{graham_valuation.value_per_share():.2f}")

print("")
print(f"Graham Value per share {safety_margin*100} margin")
print(f"{graham_valuation.value_per_share_after_margin(safety_margin):.2f}")

print("")
print("Revised Graham Value per share")
print(f"{graham_valuation.revised_value_per_share():.2f}")

print("")
print(f"Revised Graham Value per share {safety_margin*100}% margin")
print(f"{graham_valuation.revised_value_per_share_after_margin(safety_margin):.2f}")

url = f'https://www.alphavantage.co/query?function=GLOBAL_QUOTE&symbol={ticker}&apikey={alpha_vantage_api_key}'
response = requests.get(url)
data = response.json()

# Extract the current price
current_price = data['Global Quote']['05. price']
print("commonStockSharesOutstanding")
commonStockSharesOutstanding = int(balance_sheet_annual_head.iloc[0]["commonStockSharesOutstanding"])
print(commonStockSharesOutstanding)
market_cap = commonStockSharesOutstanding*float(current_price)
market_cap = FinancialHelper.format_big_number(market_cap)
print(f"The current price of {ticker} is: ${current_price}")

newRow = {
    "Fiscal Date": f"Current Price: ${current_price}",
    "Revenue": f"PDCF {safety_margin*100}%: {safety_discounted_cash_flow_value_per_share:.2f}",
    "Revenue Growth %": f"NM {safety_margin*100}%: {safety_exit_mutliple_discounted_cash_flow_value_per_share:.2f}",
    "Gross Profit": f"GV {safety_margin*100}%: {graham_valuation.value_per_share_after_margin(safety_margin):.2f}",
    "Gross Profit Growth %": f"RGV {safety_margin*100}%: {graham_valuation.revised_value_per_share_after_margin(safety_margin):.2f}",
    "Gross Profit Margin": f"Average Growth Rate: {average_fcf_growth_rate:.2f}",
    "Net Income": f"Market Cap: {market_cap}"
}
income_balance_sheet = pd.concat([income_balance_sheet, pd.DataFrame([newRow])], ignore_index=True)

path_to_annual_report = os.path.join(f"annual_reports/{ticker}_annual.csv")
income_balance_sheet.to_csv(path_to_annual_report, index=False)

useDividendDiscountModel = input("Would you like to apply the DDM? (y/n)")

if useDividendDiscountModel.lower() == "y":

    last_5_year_dividend_growth_rates = list_of_dividend_growth_rates[-5:]
    average_dividend_growth_rate = sum(last_5_year_dividend_growth_rates)/len(last_5_year_dividend_growth_rates)
    print(list_of_dividends[-5:])
    print(f"Dividend Average Growth: {average_dividend_growth_rate}")

    wacc = input(f"What is the WACC of ${ticker}?")

    dividend_discount_model = DividendDiscountModel(
        ticker,
        average_dividend_growth_rate/100,
        float(wacc)/100,
        list_of_dividends[-1]
    )

    # Chubb WACC = 4.1
    # CVX   WACC = 7.5
    # OXY   WACC = 5.84
    # AXP   WACC = 10.43
    # ACN   WACC = 10.4
    # X     WACC = 9.7

    # Output the results
    print(f"Average Dividend Growth Rates: {average_dividend_growth_rate:.2f}")
    print("The intrinsic value is")
    print(f"{dividend_discount_model.value():.2f}")

# Todo: Programmatically determine the projected growth rate of a company
# Todo: Programmatically determine the WACC of a company
# Todo: Programmatically find the AAA bond yield
# Todo: Create your own stock screener