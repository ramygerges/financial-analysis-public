# Packages that come with python
import pandas as pd
import os
import requests
import time
from datetime import datetime, timedelta
import re

# Installed packages
from alpha_vantage.fundamentaldata import FundamentalData
from dotenv import load_dotenv

# Local packages
from perpetuity_discounted_cash_flow import PerpetuityDiscountedCashFlow
from exit_multiple_discounted_cash_flow import ExitMultipleDiscountedCashFlow
from graham_valuation import GrahamValuation
from dividend_discount_model import DividendDiscountModel

# Load the .env variables
load_dotenv()

# Get the API key
alpha_vantage_api_key = os.environ.get("ALPHA_VANTAGE_API_KEY")

# Get the stock ticker to lookup
ticker = input("Enter ticker: ")
companyOverviewUrl = f'https://www.alphavantage.co/query?function=OVERVIEW&symbol={ticker}&apikey={alpha_vantage_api_key}'
companyOverviewResponse = requests.get(companyOverviewUrl).json()

# Number of years we are looking back
num_rows = 10

print(f"The P/E Ratio for {ticker} is: {companyOverviewResponse['PERatio']}")
fd = FundamentalData(key=alpha_vantage_api_key, output_format='pandas')

# Retrieve the annual financial statements
income_statement_annual = fd.get_income_statement_annual(ticker)
balance_sheet_annual = fd.get_balance_sheet_annual(ticker)
cash_flow_annual = fd.get_cash_flow_annual(ticker)

# Convert fiscalDateEnding to datetime format in the income statement
income_statement_annual[0]['fiscalDateEnding'] = pd.to_datetime(income_statement_annual[0]['fiscalDateEnding'])

# Format the income statements numbers as integers
income_statement_annual[0]['totalRevenue'] = income_statement_annual[0]['totalRevenue'].astype(int)
income_statement_annual[0]['netIncome'] = income_statement_annual[0]['netIncome'].astype(int)
income_statement_annual[0]['operatingIncome'] = income_statement_annual[0]['operatingIncome'].astype(int)
income_statement_annual[0]['grossProfit'] = income_statement_annual[0]['grossProfit'].astype(int)

# Convert fiscalDateEnding to datetime format
balance_sheet_annual[0]['fiscalDateEnding'] = pd.to_datetime(balance_sheet_annual[0]['fiscalDateEnding'])

# Format the balance sheet numbers as integers
balance_sheet_annual[0]['totalAssets'] = balance_sheet_annual[0]['totalAssets'].astype(int)
balance_sheet_annual[0]['commonStockSharesOutstanding'] = balance_sheet_annual[0]['commonStockSharesOutstanding'].astype(int)
balance_sheet_annual[0]['totalShareholderEquity'] = balance_sheet_annual[0]['totalShareholderEquity'].astype(int)

# Format the cash flow statement numbers as integers
cash_flow_annual[0]['fiscalDateEnding'] = pd.to_datetime(cash_flow_annual[0]['fiscalDateEnding'])
cash_flow_annual[0]['operatingCashflow'] = cash_flow_annual[0]['operatingCashflow'].astype(int)
cash_flow_annual[0]['dividendPayoutCommonStock'] = cash_flow_annual[0]['dividendPayoutCommonStock'].astype(int)

# Sort the formatted financial statements in descending order of their date to get the most recent first
income_statement_annual = income_statement_annual[0].sort_values(by='fiscalDateEnding', ascending=False)
balance_sheet_annual = balance_sheet_annual[0].sort_values(by='fiscalDateEnding', ascending=False)
cash_flow_annual = cash_flow_annual[0].sort_values(by='fiscalDateEnding', ascending=False)

# Initiate the complete financial statement
income_balance_sheet = pd.DataFrame()

def format_big_number(numeric_str):
    num = float(numeric_str)
    
    # Check if the number is in billions
    if abs(num) >= 1_000_000_000:
        formatted = f"{num / 1_000_000_000:.2f}B"
    # Check if the number is in millions
    elif abs(num) >= 1_000_000:
        formatted = f"{num / 1_000_000:.2f}M"
    # Handle smaller numbers
    else:
        formatted = f"{num:.2f}"

    return formatted

def calculate_growth_percentage(old_value, new_value):
    if old_value == 0:
        return 0
    growth_percentage = ((new_value - old_value) / old_value) * 100
    return growth_percentage

def formatted_growth_percentage(old_value, new_value):
    return f"{calculate_growth_percentage(old_value, new_value):.2f}%"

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
debtToEquity = prevNetProfitMargin = prevGrossProfitMargin = prevOperatingProfit = prevSharesOutstanding = None
returnOnCapital = prevAssetsLessLiabilities = prevOperatingCashFlow = prevFreeCashFlow = prevGrossProfit = prevTreasuryStock = None
prevCapitalExpenditures = prevDividend = None

# Get only the first "num_rows" rows of the financial statements, so that we only loop through what's necessary.
income_statement_head = income_statement_annual.head(num_rows)
balance_sheet_annual_head = balance_sheet_annual.head(num_rows)
cash_flow_annual_head = cash_flow_annual.head(num_rows)

list_of_fcf = []
list_of_fcf_growth_rate = []
list_of_pfcf_ratios = []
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
        if dateForPrice.strftime("%Y-%m-%d") in time_series:
            specific_day_data = time_series[dateForPrice.strftime("%Y-%m-%d")]
        elif dateBeforePrice.strftime("%Y-%m-%d") in time_series:
            specific_day_data = time_series[dateBeforePrice.strftime("%Y-%m-%d")]
        elif dateAfterPrice.strftime("%Y-%m-%d") in time_series:
            specific_day_data = time_series[dateAfterPrice.strftime("%Y-%m-%d")]

        if specific_day_data:
            close_price = specific_day_data['4. close']

        # Calculate Free Cash Flow (FCF)
        capitalExpenditures = int(cash_row['capitalExpenditures']) if cash_row['capitalExpenditures'] != "None" else 0
        freeCashFlow = cash_row['operatingCashflow'] - capitalExpenditures
        freeCashFlowPerShare = freeCashFlow/balance_row['commonStockSharesOutstanding']
        totalLiabilities = int(balance_row['totalLiabilities']) if balance_row['totalLiabilities'] != "None" else 1
        totalCurrentAssets = int(balance_row['totalCurrentAssets']) if balance_row['totalCurrentAssets'] != "None" else 0
        totalCurrentLiabilities = int(balance_row['totalCurrentLiabilities']) if balance_row['totalCurrentLiabilities'] != "None" else 1
        workingCapital = totalCurrentAssets - totalCurrentLiabilities
        treasuryStock = float(balance_row['treasuryStock']) if balance_row['treasuryStock'] != "None" else 0
        assetsLessIntangibleAssets = balance_row['totalAssets'] - int(balance_row['intangibleAssets']) if balance_row['intangibleAssets'] != "None" else balance_row['totalAssets']
        totalAssetsToTotalLiabilities = float(assetsLessIntangibleAssets/totalLiabilities)
        currentRatio = float(totalCurrentAssets/totalCurrentLiabilities)
        bookValuePerShare = balance_row['totalShareholderEquity']/balance_row['commonStockSharesOutstanding']
        assetsLessLiabilities = assetsLessIntangibleAssets - totalLiabilities
        grossProfitMargin = income_row['grossProfit']/income_row['totalRevenue']
        netProfitMargin = income_row['netIncome']/income_row['totalRevenue']
        earningsPerShare = income_row['netIncome']/balance_row['commonStockSharesOutstanding']
        
        # Calculate Invested Capital
        investedCapital = totalLiabilities + balance_row['totalShareholderEquity']

        # Calculate the Return on Capital (ROC)
        returnOnCapital = float(income_row['netIncome'] / investedCapital)

        # Must be less than one
        debtToEquity = totalLiabilities/balance_row['totalShareholderEquity']

        newRow = {
            'Fiscal Date': income_row['fiscalDateEnding'],
            'Revenue': format_big_number(income_row['totalRevenue']),
            'Revenue Growth %': formatted_growth_percentage(prevRevenue, income_row['totalRevenue']) if prevRevenue is not None else "N/A",
            'Gross Profit': format_big_number(income_row['grossProfit']),
            'Gross Profit Growth %': formatted_growth_percentage(prevGrossProfit, income_row['grossProfit']) if prevGrossProfit is not None else "N/A",
            'Gross Profit Margin': f"{grossProfitMargin:.2f}",
            'Net Income': format_big_number(income_row['netIncome']),
            'Net Income Growth %': formatted_growth_percentage(prevNetIncome, income_row['netIncome']) if prevNetIncome is not None else "N/A",
            'Net Profit Margin': f"{netProfitMargin:.2f}",
            'Operating Income': format_big_number(income_row['operatingIncome']),
            'Operating Cash Flow': format_big_number(cash_row['operatingCashflow']),
            'Operating Cash Flow Growth %': formatted_growth_percentage(prevOperatingCashFlow, cash_row['operatingCashflow']) if prevOperatingCashFlow is not None else "N/A",
            'Capital Expenditures': format_big_number(capitalExpenditures),
            'Capital Expenditures Growth %': formatted_growth_percentage(prevCapitalExpenditures, capitalExpenditures) if prevCapitalExpenditures is not None else "N/A",
            'Free Cash Flow': format_big_number(freeCashFlow),
            'Free Cash Flow Growth %': formatted_growth_percentage(prevFreeCashFlow, freeCashFlow) if prevFreeCashFlow is not None else "N/A",
            'Assets to Liabilities': f"{totalAssetsToTotalLiabilities:.2f}",
            'Liabilities': format_big_number(totalLiabilities),
            'Liabilities Growth %': formatted_growth_percentage(prevLiabilities, totalLiabilities) if prevLiabilities is not None else "N/A",
            'Current Assets': format_big_number(totalCurrentAssets),
            'Current Assets Growth %': formatted_growth_percentage(prevCurrentAssets, totalCurrentAssets) if prevCurrentAssets is not None else "N/A",
            'Current Liabilities': format_big_number(totalCurrentLiabilities),
            'Current Liabilities Growth': format_big_number(totalCurrentLiabilities - prevCurrentLiabilities) if prevCurrentLiabilities is not None else "N/A",
            'Current Ratio': f"{currentRatio:.2f}",
            'Long Term Assets': format_big_number(assetsLessIntangibleAssets),
            'Long Term Debt': format_big_number(balance_row['longTermDebt']) if balance_row['longTermDebt']!="None" else "N/A",
            'Assets Less Liabilities': format_big_number(assetsLessLiabilities),
            'Assets Less Liabilities Growth': format_big_number(assetsLessLiabilities - prevAssetsLessLiabilities) if prevAssetsLessLiabilities is not None else "N/A",
            'Working Capital': format_big_number(workingCapital),
            'Working Capital Growth %': formatted_growth_percentage(prevWorkingCapital, workingCapital) if prevWorkingCapital is not None else "N/A",
            'Shares Outstanding': format_big_number(balance_row['commonStockSharesOutstanding']),
            'Shares Outstanding Growth': format_big_number(balance_row['commonStockSharesOutstanding'] - prevSharesOutstanding) if prevSharesOutstanding is not None else "N/A",
            'Treasury Stock': format_big_number(treasuryStock),
            'Price': f"{float(close_price):.2f}" if close_price is not None else "N/A",
            'Price To BookPerShare': f"{float(close_price)/bookValuePerShare:.2f}" if close_price is not None else "N/A",
            'Book Per Share': f"{bookValuePerShare:.2f}",
            'Earnings Per Share': f"{earningsPerShare:.2f}",
            'PE': f"{float(close_price)/earningsPerShare:.2f}" if close_price is not None else "N/A",
            'Debt-to-equity (<1)': f"{debtToEquity:.2f}",
            'ROC (should grow)': f"{returnOnCapital:.2f}"
        }

        income_balance_sheet = pd.concat([income_balance_sheet, pd.DataFrame([newRow])], ignore_index=True)

        # If the previous free cash flow is set...
        if prevFreeCashFlow is not None:

            # Calculate the growth percent and add it to the list
            growth_percentage = calculate_growth_percentage(prevFreeCashFlow, freeCashFlow)
            list_of_fcf_growth_rate.append(growth_percentage)

        # Add the pe ratio to the list of pe ratios
        if close_price is not None:
            list_of_pfcf_ratios.append(float(close_price)/freeCashFlowPerShare)

        dividend = float(cash_row['dividendPayoutCommonStock'])/balance_row['commonStockSharesOutstanding']
        list_of_dividends.append(dividend)
        if prevDividend is not None: 
            list_of_dividend_growth_rates.append(calculate_growth_percentage(prevDividend, dividend))

        prevRevenue = income_row['totalRevenue']
        prevNetIncome = income_row['netIncome']
        prevLiabilities = totalLiabilities
        prevCurrentAssets = totalCurrentAssets
        prevCurrentLiabilities = totalCurrentLiabilities
        prevWorkingCapital = workingCapital
        prevSharesOutstanding = balance_row['commonStockSharesOutstanding']
        prevTreasuryStock = balance_row['treasuryStock']
        prevGrossProfit = income_row['grossProfit']
        prevGrossProfitMargin = grossProfitMargin
        prevAssetsLessLiabilities = assetsLessLiabilities
        prevOperatingCashFlow = cash_row['operatingCashflow']
        prevFreeCashFlow = freeCashFlow
        prevCashAndCashEquivalents = int(balance_row['cashAndCashEquivalentsAtCarryingValue']) if balance_row['cashAndCashEquivalentsAtCarryingValue'] != "None" else 0
        prevCapitalExpenditures = capitalExpenditures
        prevDividend = dividend

# Get the average growth rate of free cash flows
average_fcf_growth_rate = (sum(list_of_fcf_growth_rate) / len(list_of_fcf_growth_rate))*0.7
useAverageGrowthRate = input(f"Would you rather use the average growth rate of {average_fcf_growth_rate} or a custom one?")

# If the user entered a positive integer, use that, otherwise, prompt the user for an integer
if useAverageGrowthRate != "Y":
    average_fcf_growth_rate = float(input("Enter the average growth rate to use:\n")) if re.match(r'^-?\d+(?:\.\d+)$', useAverageGrowthRate) is None else float(useAverageGrowthRate)

print("Average Growth Rate")
print(average_fcf_growth_rate)

# Get the total discounted cash flow value over the next 10 years
years = 9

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
print(perpetuity_discounted_cash_flow_value_per_share)

# Calculate the perpetuity discounted cash flow value per share after a margin of safety has been applied
safety_margin = 0.3
safety_discounted_cash_flow_value_per_share = perpetuity_discounted_cash_flow_value_per_share * (1 - safety_margin)
print("Perpetuity Discounted Cash Flow Per Share after Margin")
print(safety_discounted_cash_flow_value_per_share)

# Get the average price to free cash 
average_pfcf_ratio = (sum(list_of_pfcf_ratios) / len(list_of_pfcf_ratios))
print("Average Price to Free cash flow ratio")
print(average_pfcf_ratio)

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
print("Total NM Value per share")
print(exit_multiple_discounted_cash_flow_value_per_share)

print("")
print("Total NM Value per share after margin")
print(safety_exit_mutliple_discounted_cash_flow_value_per_share)

print("")
print("EPS")
print(earningsPerShare)

# CB = 2.4
# CVX = 3.6
graham_valuation = GrahamValuation(
    ticker,
    earningsPerShare,
    3.6,
    4.44,
    prevSharesOutstanding
)

# return (11.473879995962209 * (8.5 + (2 * 3.6)) * 4.4) / 4.44 

print("")
print("Graham Value per share")
print(graham_valuation.value_per_share())

print("")
print("Graham Value per share after margin")
print(graham_valuation.value_per_share_after_margin(0.3))

print("")
print("Revised Graham Value per share")
print(graham_valuation.revised_value_per_share())

print("")
print("Revised Graham Value per share after margin")
print(graham_valuation.revised_value_per_share_after_margin(0.3))

url = f'https://www.alphavantage.co/query?function=GLOBAL_QUOTE&symbol={ticker}&apikey={alpha_vantage_api_key}'
response = requests.get(url)
data = response.json()

# Extract the current price
current_price = data['Global Quote']['05. price']
print(f"The current price of {ticker} is: ${current_price}")

income_balance_sheet.to_csv(f"{ticker}_annual.csv", index=False)

useDividendDiscountModel = input("Would you like to apply the DDM? (y/n)")

if useDividendDiscountModel.lower() == "y":

    last_5_year_dividend_growth_rates = list_of_dividend_growth_rates[-5:]
    average_dividend_growth_rate = sum(last_5_year_dividend_growth_rates)/len(last_5_year_dividend_growth_rates)

    dividend_discount_model = DividendDiscountModel(
        ticker,
        average_dividend_growth_rate/100,
        7.5/100,
        list_of_dividends[-1]
    )

    # Chubb WACC = 4.1
    # CVX   WACC = 7.5
    # OXY   WACC = 5.84
    # AXP   WACC = 10.43

    # Output the results
    print("Dividends for the last 5 years:", list_of_dividends[-5:])
    print("Dividend Growth for the last 5 years:", last_5_year_dividend_growth_rates)
    print(f"Average Dividend Growth Rates: {average_dividend_growth_rate:.2f}")
    print("The intrinsic value is")
    print(dividend_discount_model.value())