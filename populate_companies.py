from dotenv import load_dotenv
from financial_modeling_prep_api import FinancialModelingPrepAPI
from financial_statements_controller import FinancialStatementsController
from models.company import Company
import mysql.connector
import os
import sys
import logging
from logging.handlers import RotatingFileHandler

# Load the .env variables
load_dotenv()

# Setup logging
def setup_logging():
    """Configure logging to both file and console"""
    log_dir = '.logs'
    os.makedirs(log_dir, exist_ok=True)

    log_format = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    date_format = '%Y-%m-%d %H:%M:%S'

    file_handler = RotatingFileHandler(
        os.path.join(log_dir, 'populate_companies.log'),
        maxBytes=10*1024*1024,  # 10MB
        backupCount=5
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(log_format, date_format))

    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(logging.Formatter(log_format, date_format))

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG)
    root_logger.handlers.clear()
    root_logger.addHandler(file_handler)
    root_logger.addHandler(console_handler)

    # Suppress verbose logging from third-party libraries
    logging.getLogger('urllib3').setLevel(logging.WARNING)
    logging.getLogger('urllib3.connectionpool').setLevel(logging.WARNING)
    logging.getLogger('requests').setLevel(logging.WARNING)
    logging.getLogger('requests.packages.urllib3').setLevel(logging.WARNING)

    return root_logger

logger = setup_logging()

# Get the key for the financial modeling prep API.
api_key = os.getenv('FINANCIAL_MODELING_PREP_API_KEY')

# Define a constant for the limit of the number of stocks to return from the stock screener endpoint.
STOCKS_TO_SCREEN_LIMIT = 0

# Get the list of stocks that we screened for.
stocks = FinancialModelingPrepAPI.screen_stocks(
    api_key=api_key
)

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

            try:
                # Create the company
                company = FinancialStatementsController.create_company(connection, ticker, api_key)
                if isinstance(company, Company):
                    logging.info(f"Successfully created company with ticker {ticker}")

                    # Create all financial statements
                    FinancialStatementsController.create_all_financial_statements(
                        connection,
                        api_key,
                        company,
                        'annual'
                    )
                    logging.info(f"Successfully populated annual financial statements for {ticker}")
                else:
                    logging.warning(f"Could not add company with ticker {ticker} - skipping")
                    continue

            except Exception as e:
                logging.error(f"Error processing {ticker}: {str(e)} - skipping")
                continue

    # If the connection was unsuccessful, let the user know.
    else:
        logging.error('A database connection could not be established.')

# Close the connection at the end.
finally:
    if connection.is_connected():
        connection.close()
        logging.info('Database connection closed')

logging.info('Done creating companies for stocks.')
