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
num_rows = 9

print(f"The P/E Ratio for {ticker} is: {companyOverviewResponse['PERatio']}")
fd = FundamentalData(key=alpha_vantage_api_key, output_format='pandas')

# Retrieve the annual financial statements
income_statement_annual = fd.get_income_statement_annual(ticker)
balance_sheet_annual = fd.get_balance_sheet_annual(ticker)
cash_flow_annual = fd.get_cash_flow_annual(ticker)

exchange_rate = 1
if income_statement_annual[0]['reportedCurrency'].ne("USA").all():
    exchangeFromCurrency = income_statement_annual[0]['reportedCurrency'].iloc[0]
    exchangeRateUrl = f'https://www.alphavantage.co/query?function=CURRENCY_EXCHANGE_RATE&from_currency={exchangeFromCurrency}&to_currency=USD&apikey={alpha_vantage_api_key}'
    exchangeRateResponse = requests.get(exchangeRateUrl)
    exchangeRateData = exchangeRateResponse.json()
    exchange_rate = float(exchangeRateData['Realtime Currency Exchange Rate']['5. Exchange Rate'])

# Convert fiscalDateEnding to datetime format in the income statement
income_statement_annual[0]['fiscalDateEnding'] = pd.to_datetime(income_statement_annual[0]['fiscalDateEnding'])

# Convert fiscalDateEnding to datetime format
balance_sheet_annual[0]['fiscalDateEnding'] = pd.to_datetime(balance_sheet_annual[0]['fiscalDateEnding'])


# Format the cash flow statement numbers as integers
cash_flow_annual[0]['fiscalDateEnding'] = pd.to_datetime(cash_flow_annual[0]['fiscalDateEnding'])
cash_flow_annual[0]['operatingCashflow'] = cash_flow_annual[0]['operatingCashflow'].astype(float)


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
prevCapitalExpenditures = prevDividend = prevCashAndCashEquivalents = None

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
        specific_day_data = None
        if dateForPrice.strftime("%Y-%m-%d") in time_series:
            specific_day_data = time_series[dateForPrice.strftime("%Y-%m-%d")]
        elif dateBeforePrice.strftime("%Y-%m-%d") in time_series:
            specific_day_data = time_series[dateBeforePrice.strftime("%Y-%m-%d")]
        elif dateAfterPrice.strftime("%Y-%m-%d") in time_series:
            specific_day_data = time_series[dateAfterPrice.strftime("%Y-%m-%d")]

        if specific_day_data:
            close_price = specific_day_data['4. close']

        # Calculate Free Cash Flow (FCF)
        netIncome = float(income_row['netIncome']) if income_row['netIncome'] != "None" else 0
        operatingIncome = float(income_row['operatingIncome']) if income_row['operatingIncome'] != "None" else 0
        grossProfit = float(income_row['grossProfit']) if income_row['grossProfit'] != "None" else 0
        totalAssets = float(balance_row['totalAssets']) if balance_row['totalAssets'] != "None" else 0
        commonStockSharesOutstanding = int(balance_row['commonStockSharesOutstanding']) if balance_row['commonStockSharesOutstanding'] != "None" else 1
        capitalExpenditures = float(cash_row['capitalExpenditures'])*exchange_rate if cash_row['capitalExpenditures'] != "None" else 0
        dividendPayoutCommonStock = int(cash_row['dividendPayoutCommonStock']) if cash_row['dividendPayoutCommonStock'] != "None" else 0
        freeCashFlow = (cash_row['operatingCashflow']*exchange_rate) - capitalExpenditures
        freeCashFlowPerShare = freeCashFlow/commonStockSharesOutstanding
        totalLiabilities = float(balance_row['totalLiabilities'])*exchange_rate if balance_row['totalLiabilities'] != "None" else 1
        totalCurrentAssets = float(balance_row['totalCurrentAssets'])*exchange_rate if balance_row['totalCurrentAssets'] != "None" else 0
        totalCurrentLiabilities = float(balance_row['totalCurrentLiabilities'])*exchange_rate if balance_row['totalCurrentLiabilities'] != "None" else 1
        totalCurrentLiabilities = float(balance_row['totalCurrentLiabilities'])*exchange_rate if balance_row['totalCurrentLiabilities'] != "None" else 1
        workingCapital = totalCurrentAssets - totalCurrentLiabilities
        treasuryStock = float(balance_row['treasuryStock']) if balance_row['treasuryStock'] != "None" else 0
        assetsLessIntangibleAssets = (totalAssets*exchange_rate) - (float(balance_row['intangibleAssets'])*exchange_rate) if balance_row['intangibleAssets'] != "None" else totalAssets
        totalAssetsToTotalLiabilities = float(assetsLessIntangibleAssets/totalLiabilities)
        currentRatio = float(totalCurrentAssets/totalCurrentLiabilities)
        totalShareholderEquity = int(balance_row['totalShareholderEquity'])*exchange_rate if balance_row['totalShareholderEquity'] != "None" else 0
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
            'Revenue': format_big_number(totalRevenue*exchange_rate),
            'Revenue Growth %': formatted_growth_percentage(prevRevenue, totalRevenue*exchange_rate) if prevRevenue is not None else "N/A",
            'Gross Profit': format_big_number(grossProfit*exchange_rate),
            'Gross Profit Growth %': formatted_growth_percentage(prevGrossProfit, grossProfit*exchange_rate) if prevGrossProfit is not None else "N/A",
            'Gross Profit Margin': f"{grossProfitMargin:.2f}",
            'Net Income': format_big_number(netIncome*exchange_rate),
            'Net Income Growth %': formatted_growth_percentage(prevNetIncome, netIncome*exchange_rate) if prevNetIncome is not None else "N/A",
            'Net Profit Margin': f"{netProfitMargin:.2f}",
            'Operating Income': format_big_number(operatingIncome*exchange_rate),
            'Operating Cash Flow': format_big_number(cash_row['operatingCashflow']*exchange_rate),
            'Operating Cash Flow Growth %': formatted_growth_percentage(prevOperatingCashFlow, cash_row['operatingCashflow']*exchange_rate) if prevOperatingCashFlow is not None else "N/A",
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
            'Long Term Debt': format_big_number(float(balance_row['longTermDebt'])*exchange_rate) if balance_row['longTermDebt']!="None" else "N/A",
            'Assets Less Liabilities': format_big_number(assetsLessLiabilities),
            'Assets Less Liabilities Growth': format_big_number(assetsLessLiabilities - prevAssetsLessLiabilities) if prevAssetsLessLiabilities is not None else "N/A",
            'Working Capital': format_big_number(workingCapital),
            'Working Capital Growth %': formatted_growth_percentage(prevWorkingCapital, workingCapital) if prevWorkingCapital is not None else "N/A",
            'Shares Outstanding': format_big_number(commonStockSharesOutstanding),
            'Shares Outstanding Growth': format_big_number(commonStockSharesOutstanding - prevSharesOutstanding) if prevSharesOutstanding is not None else "N/A",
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

        dividend = float(dividendPayoutCommonStock)/commonStockSharesOutstanding
        list_of_dividends.append(dividend)
        if prevDividend is not None: 
            list_of_dividend_growth_rates.append(calculate_growth_percentage(prevDividend, dividend))

        prevRevenue = totalRevenue*exchange_rate
        prevNetIncome = netIncome*exchange_rate
        prevLiabilities = totalLiabilities
        prevCurrentAssets = totalCurrentAssets
        prevCurrentLiabilities = totalCurrentLiabilities
        prevWorkingCapital = workingCapital
        prevSharesOutstanding = commonStockSharesOutstanding
        prevTreasuryStock = balance_row['treasuryStock']
        prevGrossProfit = grossProfit*exchange_rate
        prevGrossProfitMargin = grossProfitMargin
        prevAssetsLessLiabilities = assetsLessLiabilities
        prevOperatingCashFlow = cash_row['operatingCashflow']*exchange_rate
        prevFreeCashFlow = freeCashFlow
        prevCashAndCashEquivalents = float(balance_row['cashAndCashEquivalentsAtCarryingValue'])*exchange_rate if balance_row['cashAndCashEquivalentsAtCarryingValue'] != "None" else 0
        prevCapitalExpenditures = capitalExpenditures
        prevDividend = dividend

# Get the average growth rate of free cash flows
average_fcf_growth_rate = (sum(list_of_fcf_growth_rate) / len(list_of_fcf_growth_rate))*0.7 if len(list_of_fcf_growth_rate) > 0 else 5.0
useAverageGrowthRate = input(f"Would you rather use the average growth rate of {average_fcf_growth_rate} or a custom one?")

# If the user entered a positive integer, use that, otherwise, prompt the user for an integer
if useAverageGrowthRate.lower() != "y":
    average_fcf_growth_rate = float(input("Enter the average growth rate to use:\n")) if re.match(r'^-?\d+(?:\.\d+)$', useAverageGrowthRate) is None else float(useAverageGrowthRate)

print("Average Growth Rate")
print(f"{average_fcf_growth_rate:.2f}")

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
print(f"{perpetuity_discounted_cash_flow_value_per_share:.2f}")

# Calculate the perpetuity discounted cash flow value per share after a margin of safety has been applied
safety_margin = 0.3
safety_discounted_cash_flow_value_per_share = perpetuity_discounted_cash_flow_value_per_share * (1 - safety_margin)
print(f"Perpetuity Discounted Cash Flow Per Share after {safety_margin*100}% Margin")
print(f"{safety_discounted_cash_flow_value_per_share:.2f}")

# Get the average price to free cash 
average_pfcf_ratio = (sum(list_of_pfcf_ratios) / len(list_of_pfcf_ratios))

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
print(f"The current price of {ticker} is: ${current_price}")

newRow = {
    "Fiscal Date": f"Current Price: ${current_price}",
    "Revenue": f"PDCF {safety_margin*100}%: {safety_discounted_cash_flow_value_per_share:.2f}",
    "Revenue Growth %": f"NM {safety_margin*100}%: {safety_exit_mutliple_discounted_cash_flow_value_per_share:.2f}",
    "Gross Profit": f"GV {safety_margin*100}%: {graham_valuation.value_per_share_after_margin(safety_margin):.2f}",
    "Gross Profit Growth %": f"RGV {safety_margin*100}%: {graham_valuation.revised_value_per_share_after_margin(safety_margin):.2f}",
    "Gross Profit Margin": f"Average Growth Rate: {average_fcf_growth_rate:.2f}"
}
income_balance_sheet = pd.concat([income_balance_sheet, pd.DataFrame([newRow])], ignore_index=True)

income_balance_sheet.to_csv(f"{ticker}_annual.csv", index=False)

useDividendDiscountModel = input("Would you like to apply the DDM? (y/n)")

if useDividendDiscountModel.lower() == "y":

    last_5_year_dividend_growth_rates = list_of_dividend_growth_rates[-5:]
    average_dividend_growth_rate = sum(last_5_year_dividend_growth_rates)/len(last_5_year_dividend_growth_rates)
    print(list_of_dividends[-5:])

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