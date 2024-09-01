import pandas as pd
import nasdaqdatalink
import os
import requests
from alpha_vantage.fundamentaldata import FundamentalData
import time
from datetime import datetime, timedelta
# dog.py
from perpetuity_discounted_cash_flow import PerpetuityDiscountedCashFlow

from dotenv import load_dotenv
load_dotenv()

# Get the API key
alphaVantageApiKey = os.environ.get("ALPHA_VANTAGE_API_KEY")

# Get the stock ticker to lookup
ticker = input("Enter ticker: ")
companyOverviewUrl = f'https://www.alphavantage.co/query?function=OVERVIEW&symbol={ticker}&apikey={alphaVantageApiKey}'
companyOverviewResponse = requests.get(companyOverviewUrl).json()

# Number of years we are looking back
num_rows = 10

print(f"The P/E Ratio for {ticker} is: {companyOverviewResponse['PERatio']}")
fd = FundamentalData(key=alphaVantageApiKey, output_format='pandas')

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
    'apikey': alphaVantageApiKey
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
returnOnCapital = prevAssetsLessLiabilities = prevFreeCashFlow = prevGrossProfit = prevTreasuryStock = None

# Get only the first "num_rows" rows of the financial statements, so that we only loop through what's necessary.
income_statement_head = income_statement_annual.head(num_rows)
balance_sheet_annual_head = balance_sheet_annual.head(num_rows)
cash_flow_annual_head = cash_flow_annual.head(num_rows)

list_of_fcf = []
list_of_fcf_growth_rate = []
list_of_pfcf_ratios = []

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
        prevFreeCashFlow = freeCashFlow
        prevCashAndCashEquivalents = int(balance_row['cashAndShortTermInvestments']) if balance_row['cashAndShortTermInvestments'] != "None" else 0
        
# Generate the list of future free cash flows
def generate_ffcf(last_fcf, average_fcf_growth_rate, years):

    # Initialize the list of future free cash flows
    list_of_ffcf = []

    # Generate the list of future free cash flows
    for i in range(1, years + 1):
        current_ffcf = last_fcf * (1 + (average_fcf_growth_rate/100))
        list_of_ffcf.append(current_ffcf)
        last_fcf = current_ffcf

    return list_of_ffcf

# Get the present value of a future projected value
def pv_of_fv(future_value, discount_rate, year):
    return future_value/((1+discount_rate)**year)

# Generate the list of present values of the future free cash flows
def generate_pv_ffcf(list_of_ffcf, discount_rate):

    # Initialize empty list of future free cash flows
    list_of_pv_ffcf = []

    # Iterate through the list of future free cash flows
    for i, ffcf in enumerate(list_of_ffcf, start=1):
        current_pv_ffcf = pv_of_fv(ffcf, discount_rate, i)
        list_of_pv_ffcf.append(current_pv_ffcf)

    return list_of_pv_ffcf

def nm_discounted_cash_flow(last_fcf, average_fcf_growth_rate, average_pfcf_ratio, years):

    # Get the list of the future free cash flows for the next X years
    list_of_ffcf = generate_ffcf(last_fcf, average_fcf_growth_rate, years)

    # Get the last future free cash flow value
    last_ffcf = list_of_ffcf[-1]

    # Calculate the terminal value of the future free cash flows
    terminal_value = last_ffcf * average_pfcf_ratio

    discount_rate = 0.15
    # Get the list of present value future free cash flows
    list_of_pv_ffcf = generate_pv_ffcf(list_of_ffcf, discount_rate)

    # Get the last present value of the future free cash flows
    last_pv_ffcf = list_of_pv_ffcf[-1]

    # Get the present terminal value
    pv_terminal_value = pv_of_fv(terminal_value, discount_rate, years+1)

    return sum(list_of_pv_ffcf) + pv_terminal_value

# 
def terminal_value(last_value, perpetual_growth_rate, discount_rate):
    return (last_value * (1 + perpetual_growth_rate))/(discount_rate - perpetual_growth_rate)

def discounted_cash_flow(last_fcf, average_fcf_growth_rate, years):

    # Get the list of the future free cash flows for the next X years
    list_of_ffcf = generate_ffcf(last_fcf, average_fcf_growth_rate, years)

    # Get the last future free cash flow value
    last_ffcf = list_of_ffcf[-1]

    # Calculate the terminal value of the future free cash flows
    perpetual_growth_rate = 0.025
    discount_rate = 0.1
    future_terminal_value = terminal_value(last_ffcf, perpetual_growth_rate, discount_rate)

    # Initialize empty list of future free cash flows
    list_of_pv_ffcf = generate_pv_ffcf(list_of_ffcf, discount_rate)

    # Get the present value of the future terminal value
    pv_terminal_value = pv_of_fv(future_terminal_value, discount_rate, years+1)

    return sum(list_of_pv_ffcf) + pv_terminal_value

# Get the average growth rate of free cash flows
average_fcf_growth_rate = (sum(list_of_fcf_growth_rate) / len(list_of_fcf_growth_rate))*0.7
useAverageGrowthRate = input(f"Would you rather use the average growth rate of {average_fcf_growth_rate} or a custom one?")

if useAverageGrowthRate != "Y":
    average_fcf_growth_rate = int(input("Enter the average growth rate to use:\n"))

print("Average Growth Rate")
print(average_fcf_growth_rate)

# Get the total discounted cash flow value over the next 10 years
years = 10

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

print("Perpetuity Discounted Cash Flow")
print(perpetuity_discounted_cash_flow.discounted_cash_flow_value())

print("Perpetuity Discounted Cash Flow Per Share")
print(perpetuity_discounted_cash_flow.discounted_cash_flow_value_per_share())


total_discounted_cash_flow_value = discounted_cash_flow(prevFreeCashFlow, average_fcf_growth_rate, years) + prevCashAndCashEquivalents - prevLiabilities

# Filter out the negative PE ratios
list_of_pfcf_ratios = [pe_ratio for pe_ratio in list_of_pfcf_ratios if pe_ratio >= 0 and pe_ratio < 1000]
print("Price to Free cash flow ratios")
print(list_of_pfcf_ratios)

# Get the average price to free cash 
average_pfcf_ratio = (sum(list_of_pfcf_ratios) / len(list_of_pfcf_ratios))
print("Average Price to Free cash flow ratio")
print(average_pfcf_ratio)

discounted_cash_flow_value_per_share = total_discounted_cash_flow_value/prevSharesOutstanding
print("Total DCF Value")
print(total_discounted_cash_flow_value)

print("Total DCF Value per share")
print(discounted_cash_flow_value_per_share)

safety_margin = 0.3
safety_discounted_cash_flow_value_per_share = discounted_cash_flow_value_per_share * (1 - safety_margin)
print("Total DCF Value per share after margin")
print(safety_discounted_cash_flow_value_per_share)

nm_discounted_cash_flow_value = nm_discounted_cash_flow(prevFreeCashFlow, average_fcf_growth_rate, average_pfcf_ratio, years) + prevCashAndCashEquivalents - prevLiabilities
nm_discounted_cash_flow_value_per_share = nm_discounted_cash_flow_value/prevSharesOutstanding
safety_nm_discounted_cash_flow_value_per_share = nm_discounted_cash_flow_value_per_share * (1 - safety_margin)

print("")
print("Total NM Value per share")
print(nm_discounted_cash_flow_value_per_share)

print("")
print("Total NM Value per share after margin")
print(safety_nm_discounted_cash_flow_value_per_share)

url = f'https://www.alphavantage.co/query?function=GLOBAL_QUOTE&symbol={ticker}&apikey={alphaVantageApiKey}'
response = requests.get(url)
data = response.json()

# Extract the current price
current_price = data['Global Quote']['05. price']
print(f"The current price of {ticker} is: ${current_price}")

income_balance_sheet.to_csv(f"{ticker}_annual.csv", index=False)
