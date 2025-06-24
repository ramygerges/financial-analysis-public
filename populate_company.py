from dotenv import load_dotenv
from models.company import Company
import mysql.connector
import os
from financial_statements_controller import FinancialStatementsController

# Load the .env variables
load_dotenv()

# Get the key for the financial modeling prep API.
api_key = os.getenv('FINANCIAL_MODELING_PREP_API_KEY')
ticker = input("Enter the ticker of the company to add")

try:

    # Try to establish a connection.
    connection = mysql.connector.connect(
        host=os.getenv('DB_HOST'),
        user=os.getenv('DB_USER'),
        password=os.getenv('DB_PASSWORD'),
        database=os.getenv('DB_NAME')
    )

    # If a connection was successful.
    if connection.is_connected():

        # Create the company
        company = FinancialStatementsController.create_company(connection, ticker, api_key)
        if isinstance(company, Company):
            print(f"Successfully inserted company with ticker {ticker}")
        else:
            print(f"Could not add company with ticker {ticker}")

    # If the connection was unsuccessful, let the user know.
    else:
        print('A database connection could not be established.')

# Close the connection at the end.
finally:
    if connection.is_connected():
        connection.close()
        print('Database connection closed')
