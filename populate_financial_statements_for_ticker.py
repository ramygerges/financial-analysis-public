from models.company import Company
from dotenv import load_dotenv
from financial_statements_controller import FinancialStatementsController
import mysql.connector
import os
import sys

load_dotenv()

# Get the key for the financial modeling prep API.
api_key = os.getenv('FINANCIAL_MODELING_PREP_API_KEY')

period = input("Enter y for yearly, q for quarterly")
period = 'quarter' if period == 'q' else 'annual'
ticker = input("Enter the ticker you want to populate data for: ")

try:

    # Try to establish a connection with the MySQL db.
    connection = mysql.connector.connect(
        host=os.getenv('DB_HOST'),
        user=os.getenv('DB_USER'),
        password=os.getenv('DB_PASSWORD'),
        database=os.getenv('DB_NAME')
    )

    # If a connection is established...
    if connection.is_connected():

        # Try to get the company from our existing records.
        company = Company.fetch_from_ticker(connection, ticker)

        # Create the company
        if not isinstance(company, Company):
            company = FinancialStatementsController.create_company(connection, ticker, api_key)

        if isinstance(company, Company):
            print(f"Successfully inserted company with ticker {ticker}")
        else:
            print(f"Could not find or create company with ticker {ticker}")
            sys.exit()
        FinancialStatementsController.create_balance_sheets(
            connection,
            api_key,
            ticker,
            period
        )
        FinancialStatementsController.create_cash_flow_statements(
            connection,
            api_key,
            ticker,
            period
        )
        FinancialStatementsController.create_financial_metrics_statements(
            connection,
            api_key,
            ticker,
            period
        )
        FinancialStatementsController.create_income_statements(
            connection,
            api_key,
            ticker,
            period
        )

finally:
    if connection.is_connected():
        connection.close()
        print("Database connection closed")
