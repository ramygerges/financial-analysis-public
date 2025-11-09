from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional, List
import pandas as pd
import logging
from mysql.connector import Error

logger = logging.getLogger(__name__)

@dataclass
class Company:
    """
    Represents a single instance of the companies table.
    """
    name: str
    ticker: str
    stock_exchange: str
    stock_exchange_short_name: str
    market_cap: Optional[int] = field(default=None)
    currency: Optional[str] = field(default=None)
    industry: Optional[str] = field(default=None)
    description: Optional[str] = field(default=None)
    full_time_employees: Optional[int] = field(default=None)
    created: Optional[datetime] = field(default_factory=datetime.now)
    id: Optional[int] = field(default=None)

    # The list of fields required by the financial modeling prep API in order to create a company record.
    FMP_REQUIRED_FIELDS = [
        'companyName',
        'symbol',
        'exchange',
        'exchangeShortName',
    ]

    def to_dict(self) -> dict:
        """
        Convert the Company instance to a dictionary.

        Returns:
        dict: Dictionary representation of the company.
        """
        return {
            'id': self.id,
            'name': self.name,
            'ticker': self.ticker,
            'market_cap': self.market_cap,
            'currency': self.currency,
            'industry': self.industry,
            'description': self.description,
            'stock_exchange': self.stock_exchange,
            'stock_exchange_short_name': self.stock_exchange_short_name,
            'full_time_employees': self.full_time_employees,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Company":
        """
        Create a Company instance from a dictionary.

        Parameters:
        data (dict): A dictionary with company data.

        Returns:
        Company: A new Company instance.
        """
        return cls(
            id=data.get('id'),
            name=data['name'],
            ticker=data['ticker'],
            market_cap=data['market_cap'],
            currency=data['currency'],
            industry=data['industry'],
            description=data['description'],
            stock_exchange=data['stock_exchange'],
            stock_exchange_short_name=data['stock_exchange_short_name'],
            full_time_employees=data['full_time_employees'],
        )

    @classmethod
    def from_series(cls, series: pd.Series) -> "Company":
        """
        Create a Company instance from a Pandas Series.

        Parameters:
        series (pd.Series): A Pandas Series containing company data.

        Returns:
        Company: A new Company instance.
        """
        return cls(
            id=series.get('id'),
            name=series['name'],
            ticker=series['ticker'],
            market_cap=series['market_cap'],
            currency=series['currency'],
            industry=series['industry'],
            description=series['description'],
            stock_exchange=series['stock_exchange'],
            stock_exchange_short_name=series['stock_exchange_short_name'],
            full_time_employees=series['full_time_employees'],
        )

    @classmethod
    def fetch_all_with_columns(cls, connection, columns: List[str])->List[dict]:
        """
        Fetch all records from the companies table with specific columns.

        Parameters:
        connection: The database connection object.
        columns (List[str]): List of columns to fetch.

        Returns:
        List[dict]: A list of dictionaries representing the records.
        """
        # Validate that all requested columns exist in the class
        valid_columns = set(cls.__annotations__.keys())
        for column in columns:
            if column not in valid_columns:
                raise ValueError(f'Column "{column}" does not exist in the Company class properties.')

        # Construct the SQL query
        column_list = ", ".join(columns)
        query = f"SELECT {column_list} FROM companies"

        try:
            cursor = connection.cursor(dictionary=True)  # Return rows as dictionaries
            cursor.execute(query)
            records = cursor.fetchall()
            return records
        except Error as e:
            logger.error(f"Error fetching records: {e}")
            return []
        finally:
            cursor.close()

    @staticmethod
    def fetch_all_tickers(connection):
        """
        Fetch all existing ticker symbols from the companies table.
        """
        try:
            cursor = connection.cursor()
            query = "SELECT ticker FROM companies"
            cursor.execute(query)
            records = cursor.fetchall()
            # Convert the list of tuples to a set of ticker symbols
            return set(record[0] for record in records)
        except Error as e:
            logger.error(f"Error: {e}")
            return set()
        finally:
            cursor.close()

    @classmethod
    def fetch_from_ticker(cls, connection, ticker: str)->"Company":
        """
        Fetch a company record from the database by its ticker symbol.

        Parameters:
        connection: The database connection object.
        ticker (str): The ticker symbol of the company.

        Returns:
        Optional[Company]: A Company instance if found, otherwise None.
        """
        query = "SELECT * FROM companies WHERE ticker = %s LIMIT 1"

        try:
            cursor = connection.cursor(dictionary=True)
            cursor.execute(query, (ticker,))
            record = cursor.fetchone()

            if record:
                return cls.from_dict(record)
            logger.debug(f"Company with ticker '{ticker}' not found.")
            return None

        except Error as e:
            logger.error(f"Error fetching company with ticker {ticker}: {e}")
            return None
        finally:
            cursor.close()

    @classmethod
    def fetch_by_id(cls, connection, company_id: int)->"Company":
        """
        Fetch a company record from the database by its ID.

        Parameters:
        connection: The database connection object.
        company_id (int): The ID of the company.

        Returns:
        Optional[Company]: A Company instance if found, otherwise None.
        """
        query = "SELECT * FROM companies WHERE id = %s LIMIT 1"

        try:
            cursor = connection.cursor(dictionary=True)
            cursor.execute(query, (company_id,))
            record = cursor.fetchone()

            if record:
                return cls.from_dict(record)
            return None

        except Error as e:
            logger.error(f"Error fetching company with ID {company_id}: {e}")
            return None
        finally:
            cursor.close()


    def insert_into_db(self, connection):
        """
        Insert the Company instance into the companies table.

        Parameters:
        connection (mysql.connector.connection_cext.CMySQLConnection): A MySQL connection object.
        """
        try:
            cursor = connection.cursor()

            # SQL Query to insert a new company
            insert_query = """
                INSERT INTO companies (name, ticker, market_cap, currency, industry, description, stock_exchange, stock_exchange_short_name, full_time_employees)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """
            values = (
                self.name,
                self.ticker,
                self.market_cap,
                self.currency,
                self.industry,
                self.description,
                self.stock_exchange,
                self.stock_exchange_short_name,
                self.full_time_employees
            )

            # Execute and commit the query
            cursor.execute(insert_query, values)
            connection.commit()

            # Optionally fetch the new ID if auto-increment is used
            self.id = cursor.lastrowid

        except Error as e:
            logger.error(f'Error: {e}')
            connection.rollback()
        finally:
            cursor.close()
