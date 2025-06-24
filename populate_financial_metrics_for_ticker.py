from models.company import Company
from datetime import datetime
from dotenv import load_dotenv
from financial_statements_controller import FinancialStatementsController
import mysql.connector
import os

# Load the .env variables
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

        # Get the company from the ticker.
        company = Company.fetch_from_ticker(connection, ticker)

        FinancialStatementsController.create_financial_metrics_statements(
            connection,
            api_key,
            company,
            period
        )

finally:
    if connection.is_connected():
        connection.close()
        print("Database connection closed")
