from dotenv import load_dotenv
from financial_modeling_prep_api import FinancialModelingPrepAPI
from financial_statements_controller import FinancialStatementsController
from models.company import Company
import mysql.connector
import os
import sys

# Load the .env variables
load_dotenv()

# Get the key for the financial modeling prep API.
api_key = os.getenv('FINANCIAL_MODELING_PREP_API_KEY')

# Define a constant for the limit of the number of stocks to return from the stock screener endpoint.
STOCKS_TO_SCREEN_LIMIT = 0

# Get the list of stocks that we screened for.
stocks = FinancialModelingPrepAPI.screen_stocks(api_key=api_key)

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

        # Fetch existing ticker symbols from the companies table.
        existing_tickers = Company.fetch_all_tickers(connection)

        # Filter out the list of existing stocks from the stocks we retrieved from the endpoint.
        new_stocks = [item for item in stocks if item['symbol'] not in existing_tickers]

        # Iterate over each of the new stocks.
        for stock in new_stocks:

            # If isEtf or isFund continue:
            if stock.get('isEtf') or stock.get('isFund'):
                continue

            # Get the stock's ticker.
            ticker = stock.get('symbol')

            # Create the company
            company = FinancialStatementsController.create_company(connection, ticker, api_key)
            if isinstance(company, Company):
                print(f"Successfully inserted company with ticker {ticker}")
            else:
                print(f"Could not add company with ticker {ticker}")
                sys.exit()

            # Try to get the company from our existing records.
            company = Company.fetch_from_ticker(connection, ticker)

            # Create the company
            if not isinstance(company, Company):
                company = FinancialStatementsController.create_company(connection, ticker, api_key)
                if isinstance(company, Company):
                    print(f"Successfully inserted company with ticker {ticker}")
                else:
                    print(f"Could not find or create company with ticker {ticker}. Exiting.")
                    sys.exit()
            else:
                print(f"Found company with ticker {ticker}")

            FinancialStatementsController.create_all_financial_statements(
                connection,
                api_key,
                company,
                'annual'
            )

    # If the connection was unsuccessful, let the user know.
    else:
        print('A database connection could not be established.')

# Close the connection at the end.
finally:
    if connection.is_connected():
        connection.close()
        print('Database connection closed')

print('Done creating companies for stocks.')
