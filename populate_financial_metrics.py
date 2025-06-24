from dotenv import load_dotenv
from financial_statements_controller import FinancialStatementsController
from models.company import Company
import mysql.connector
import os

# Load the .env variables
load_dotenv()

# Get the key for the financial modeling prep API.
api_key = os.getenv('FINANCIAL_MODELING_PREP_API_KEY')

period = input("Enter y for yearly, q for quarterly")
period = 'quarter' if period == 'q' else 'annual'

def float_or_none(value):
    # Attempt to convert the value to a float
    try:
        return float(value)
    # If conversion fails, return None
    except (ValueError, TypeError):
        return None

def int_or_none(value):
    # Attempt to convert the value to an int
    try:
        return int(value)
    # If conversion fails, return None
    except (ValueError, TypeError):
        return None

def filter_new_records(json_objects, existing_fiscal_dates):
    # Filter out that already exist in the database
    return [
        obj for obj in json_objects
        if obj['date'] not in existing_fiscal_dates
    ]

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

        companies = Company.fetch_all_with_columns(connection, ['id', 'ticker'])

        # For each company...
        for company in companies:

            FinancialStatementsController.create_financial_metrics_statements(
                connection,
                api_key,
                company.get('ticker'),
                period
            )

finally:
    if connection.is_connected():
        connection.close()
        print("Database connection closed")
