from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session
from flask_wtf import FlaskForm
from wtforms import StringField, SelectField, SubmitField, DateField, IntegerField, DecimalField, BooleanField
from wtforms.validators import DataRequired, Optional
import mysql.connector
import os
import sys
import io
import numbers
import logging
from logging.handlers import RotatingFileHandler
from datetime import datetime
from decimal import Decimal
from dotenv import load_dotenv
from financial_statements_controller import FinancialStatementsController
from models.company import Company
from models.financial_metrics import FinancialMetrics
from models.balance_sheet import BalanceSheet
from models.income_statement import IncomeStatement
from models.cash_flow_statement import CashFlowStatement
from financial_modeling_prep_api import FinancialModelingPrepAPI
from exchange_rates import ExchangeRates

# Load environment variables
load_dotenv()

def setup_logging():
    """Configure logging to both file and console"""
    # Create logs directory if it doesn't exist
    log_dir = '.logs'
    os.makedirs(log_dir, exist_ok=True)

    # Configure logging format
    log_format = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    date_format = '%Y-%m-%d %H:%M:%S'

    # File handler with rotation (10MB max, keep 5 backup files)
    file_handler = RotatingFileHandler(
        os.path.join(log_dir, 'app.log'),
        maxBytes=10*1024*1024,  # 10MB
        backupCount=5
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(log_format, date_format))

    # Console handler (for development)
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(logging.Formatter(log_format, date_format))

    # Root logger configuration
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG)

    # Remove existing handlers to avoid duplicates
    root_logger.handlers.clear()

    root_logger.addHandler(file_handler)
    root_logger.addHandler(console_handler)

    # Suppress verbose logging from third-party libraries
    logging.getLogger('urllib3').setLevel(logging.WARNING)
    logging.getLogger('urllib3.connectionpool').setLevel(logging.WARNING)
    logging.getLogger('requests').setLevel(logging.WARNING)
    logging.getLogger('requests.packages.urllib3').setLevel(logging.WARNING)

    return root_logger

# Setup logging
logger = setup_logging()

app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('FLASK_SECRET_KEY', 'dev-secret-key-change-in-production')

# Custom Jinja2 filter for formatting numbers with commas
@app.template_filter('format_number')
def format_number_filter(value):
    """Format a number with comma separators"""
    if value is None:
        return 'N/A'
    try:
        return f"{value:,.0f}"
    except (ValueError, TypeError):
        return 'N/A'

# Custom logging class to capture print statements and log messages for web UI
class LogCapture:
    def __init__(self):
        self.logs = []
        self.original_stdout = sys.stdout
        self.string_buffer = io.StringIO()
        self.log_handler = None

    def start_capture(self):
        """Start capturing print statements and log messages"""
        self.logs = []
        self.string_buffer = io.StringIO()
        sys.stdout = self.string_buffer

        # Also capture logging output
        self.log_handler = logging.StreamHandler(self.string_buffer)
        self.log_handler.setLevel(logging.DEBUG)
        formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s', '%H:%M:%S')
        self.log_handler.setFormatter(formatter)
        logging.getLogger().addHandler(self.log_handler)

    def stop_capture(self):
        """Stop capturing and return the captured logs"""
        sys.stdout = self.original_stdout

        # Remove log handler
        if self.log_handler:
            logging.getLogger().removeHandler(self.log_handler)
            self.log_handler = None

        captured_output = self.string_buffer.getvalue()
        self.string_buffer.close()

        # Split the captured output into lines and add timestamps
        lines = captured_output.strip().split('\n') if captured_output.strip() else []
        timestamped_logs = []

        for line in lines:
            if line.strip():  # Only add non-empty lines
                # If line already has a timestamp, use it; otherwise add one
                if ' - ' in line and ':' in line.split(' - ')[0]:
                    timestamped_logs.append(line)
                else:
                    timestamp = datetime.now().strftime('%H:%M:%S')
                    timestamped_logs.append(f"[{timestamp}] {line}")

        return timestamped_logs

# Global log capture instance
log_capture = LogCapture()

def delete_financial_statements(connection, company_id, period, from_date=None, to_date=None):
    """
    Delete financial statements for a company and period within the specified date range.

    Args:
        connection: Database connection
        company_id: Company ID
        period: Period type ('annual' or 'quarter')
        from_date: Optional start date filter (datetime.date)
        to_date: Optional end date filter (datetime.date)

    Returns:
        dict: Summary of deleted records
    """
    try:
        deleted_counts = {
            'income_statements': 0,
            'balance_sheets': 0,
            'cash_flow_statements': 0,
            'financial_metrics': 0
        }

        # Build date filter conditions
        date_conditions = []
        if from_date:
            date_conditions.append(f"fiscal_date >= '{from_date}'")
        if to_date:
            date_conditions.append(f"fiscal_date <= '{to_date}'")

        date_filter = ""
        if date_conditions:
            date_filter = " AND " + " AND ".join(date_conditions)

        # Delete income statements
        cursor = connection.cursor()
        delete_income_sql = f"""
            DELETE FROM income_statements
            WHERE company_id = %s AND period = %s{date_filter}
        """
        cursor.execute(delete_income_sql, (company_id, period))
        deleted_counts['income_statements'] = cursor.rowcount
        logging.info(f"Deleted {cursor.rowcount} income statements")

        # Delete balance sheets
        delete_balance_sql = f"""
            DELETE FROM balance_sheets
            WHERE company_id = %s AND period = %s{date_filter}
        """
        cursor.execute(delete_balance_sql, (company_id, period))
        deleted_counts['balance_sheets'] = cursor.rowcount
        logging.info(f"Deleted {cursor.rowcount} balance sheets")

        # Delete cash flow statements
        delete_cash_flow_sql = f"""
            DELETE FROM cash_flow_statements
            WHERE company_id = %s AND period = %s{date_filter}
        """
        cursor.execute(delete_cash_flow_sql, (company_id, period))
        deleted_counts['cash_flow_statements'] = cursor.rowcount
        logging.info(f"Deleted {cursor.rowcount} cash flow statements")

        # Delete financial metrics
        delete_metrics_sql = f"""
            DELETE FROM financial_metrics
            WHERE company_id = %s AND period = %s{date_filter}
        """
        cursor.execute(delete_metrics_sql, (company_id, period))
        deleted_counts['financial_metrics'] = cursor.rowcount
        logging.info(f"Deleted {cursor.rowcount} financial metrics")

        connection.commit()
        cursor.close()

        return deleted_counts

    except Exception as e:
        logging.error(f"Error deleting financial statements: {e}")
        connection.rollback()
        raise e

def get_available_dates(connection, company_id, period):
    """
    Get all available fiscal dates for a company and period.
    Returns a list of date strings in YYYY-MM-DD format.
    """
    try:
        # Fetch all financial data for the company and period
        income_statements = IncomeStatement.fetch_all_for_company_and_period(connection, company_id, period)
        balance_sheets = BalanceSheet.fetch_all_for_company_and_period(connection, company_id, period)
        cash_flow_statements = CashFlowStatement.fetch_all_for_company_and_period(connection, company_id, period)
        financial_metrics = FinancialMetrics.fetch_all_for_company_and_period(connection, company_id, period)

        # Get all unique dates from all statement types
        all_dates = set()

        for is_data in income_statements:
            all_dates.add(is_data.fiscal_date)
        for bs_data in balance_sheets:
            all_dates.add(bs_data.fiscal_date)
        for cf_data in cash_flow_statements:
            all_dates.add(cf_data.fiscal_date)
        for fm_data in financial_metrics:
            all_dates.add(fm_data.fiscal_date)

        # Convert to sorted list of date strings
        date_choices = [('', 'None')]  # Default "None" option
        for date in sorted(all_dates, reverse=True):  # Most recent first
            date_str = date.strftime('%Y-%m-%d')
            date_choices.append((date_str, date_str))

        return date_choices

    except Exception as e:
        logging.error(f"Error getting available dates: {e}")
        return [('', 'None')]

def get_all_available_fiscal_dates(connection, period):
    """
    Get all unique fiscal dates across all companies for a given period.
    Returns a list of tuples (date_str, date_str) for use in SelectField choices.
    """
    try:
        cursor = connection.cursor()
        query = """
            SELECT DISTINCT fiscal_date
            FROM income_statements
            WHERE period = %s
            ORDER BY fiscal_date DESC
        """
        cursor.execute(query, (period,))
        results = cursor.fetchall()
        cursor.close()

        # Convert to list of tuples with "None" as default
        date_choices = [('', 'None')]
        for row in results:
            date = row[0]  # Get the first (and only) column
            # Handle different date formats
            if isinstance(date, datetime.date):
                date_str = date.strftime('%Y-%m-%d')
            elif isinstance(date, datetime.datetime):
                date_str = date.date().strftime('%Y-%m-%d')
            elif isinstance(date, str):
                # If it's already a string, use it as-is (should be YYYY-MM-DD format)
                date_str = date
            else:
                # Try to convert to string
                date_str = str(date)
            date_choices.append((date_str, date_str))

        logging.debug(f"Found {len(date_choices) - 1} fiscal dates for period {period}")
        return date_choices

    except Exception as e:
        logging.error(f"Error getting all available fiscal dates: {e}")
        import traceback
        logging.error(traceback.format_exc())
        return [('', 'None')]

# Columns that should NOT have the conversion multiplier applied
# These are ratios, percentages, or counts that are unitless or not monetary values
NON_MONETARY_COLUMNS = {
    'PE',  # Price-to-Earnings ratio (unitless)
    'Gross Profit Ratio',  # Percentage (unitless)
    'Operating Income Ratio',  # Percentage (unitless)
    'Revenue Growth Rate',  # Percentage (unitless)
    'ROE',  # Return on Equity (percentage, unitless)
    'ROA',  # Return on Assets (percentage, unitless)
    'Oper Inc. growth rate',  # Percentage (unitless)
    'FCF Yield',  # Percentage (unitless)
    'DE Ratio',  # Debt-to-Equity ratio (unitless)
    'Interest Coverage',  # Ratio (unitless)
    'WACC',  # Weighted Average Cost of Capital (percentage, unitless)
    'Shares Outstanding',  # Count, not a monetary value
    # Note: ROCE, FCFROCE, EV/OI, MCAP/FCF, and Liabilities to Equity are ratios
    # where both numerator and denominator are multiplied, which cancels out mathematically
}

def get_conversion_multiplier(currency: str) -> float:
    """
    Get the conversion multiplier to convert from the given currency to USD.
    Returns 1.0 if currency is USD or if conversion fails.
    """
    if not currency or currency.upper() == 'USD':
        return 1.0

    try:
        exchange_rates = ExchangeRates()
        multiplier = exchange_rates.getExchangeRate(currency, ExchangeRates.DEFAULT_WANTED_CURRENCY)
        return float(multiplier) if multiplier is not None else 1.0
    except Exception as e:
        logging.warning(f"Failed to get exchange rate for {currency}: {e}. Using 1.0 as multiplier.")
        return 1.0

def safe_multiply(value, multiplier):
    """
    Safely multiply a value by a multiplier, handling both Decimal and float types.
    Returns a float for consistency.
    """
    if value is None:
        return None
    # Convert both to float for consistent type handling
    value_float = float(value) if isinstance(value, (Decimal, int, float)) else value
    multiplier_float = float(multiplier) if isinstance(multiplier, Decimal) else multiplier
    return value_float * multiplier_float

def get_consolidated_financial_data(connection, company_id, period, from_date=None, to_date=None, conversion_multiplier=None):
    """
    Calculate consolidated financial data similar to the SQL query.
    Returns a list of dictionaries with calculated financial metrics.

    Args:
        connection: Database connection
        company_id: Company ID
        period: Period type ('annual' or 'quarter')
        from_date: Optional start date filter (datetime.date)
        to_date: Optional end date filter (datetime.date)
        conversion_multiplier: Optional conversion multiplier to apply to monetary values
    """
    try:
        # Fetch all financial data for the company and period
        income_statements = IncomeStatement.fetch_all_for_company_and_period(connection, company_id, period)
        balance_sheets = BalanceSheet.fetch_all_for_company_and_period(connection, company_id, period)
        cash_flow_statements = CashFlowStatement.fetch_all_for_company_and_period(connection, company_id, period)
        financial_metrics = FinancialMetrics.fetch_all_for_company_and_period(connection, company_id, period)

        # Sort all data by fiscal date
        income_statements.sort(key=lambda x: x.fiscal_date)
        balance_sheets.sort(key=lambda x: x.fiscal_date)
        cash_flow_statements.sort(key=lambda x: x.fiscal_date)
        financial_metrics.sort(key=lambda x: x.fiscal_date)

        # Create a dictionary to match data by fiscal date (include dates from any of the 4 sources)
        data_by_date = {}

        def ensure_date_entry(date):
            if date not in data_by_date:
                data_by_date[date] = {
                    'income_statement': None,
                    'balance_sheet': None,
                    'cash_flow': None,
                    'financial_metrics': None
                }

        for is_data in income_statements:
            date = is_data.fiscal_date
            ensure_date_entry(date)
            data_by_date[date]['income_statement'] = is_data

        for bs_data in balance_sheets:
            date = bs_data.fiscal_date
            ensure_date_entry(date)
            data_by_date[date]['balance_sheet'] = bs_data

        for cf_data in cash_flow_statements:
            date = cf_data.fiscal_date
            ensure_date_entry(date)
            data_by_date[date]['cash_flow'] = cf_data

        for fm_data in financial_metrics:
            date = fm_data.fiscal_date
            ensure_date_entry(date)
            data_by_date[date]['financial_metrics'] = fm_data

        # Calculate metrics for each date (show row even when some statements are missing; N/A for unavailable metrics)
        results = []
        temp_data = []
        for date, data in sorted(data_by_date.items()):
            # Apply date filtering if specified
            if from_date and date < from_date:
                continue
            if to_date and date > to_date:
                continue

            temp_data = data
            result = calculate_financial_metrics(data, results, conversion_multiplier)
            results.append(result)




        return results

    except Exception as e:
        logging.error(f"Error calculating consolidated financial data: {e}")
        logging.debug(f"Temp data: {temp_data}")
        return []

def calculate_financial_metrics(data, previous_results, conversion_multiplier=None):
    """
    Calculate all financial metrics for a given date.
    Any of income_statement, balance_sheet, cash_flow, financial_metrics may be None;
    metrics that cannot be computed due to missing data will show as N/A.

    Args:
        data: Dictionary containing income_statement, balance_sheet, cash_flow, financial_metrics
        previous_results: List of previous calculation results for growth rate calculations
        conversion_multiplier: Optional conversion multiplier. If None, no conversion is applied.
    """
    is_data = data.get('income_statement')
    bs_data = data.get('balance_sheet')
    cf_data = data.get('cash_flow')
    fm_data = data.get('financial_metrics')

    # At least one statement must be present (we only have dates that appear in at least one source)
    first_available = is_data or bs_data or cf_data or fm_data
    fiscal_date = first_available.fiscal_date

    # Use provided conversion multiplier, or default to 1.0 (no conversion)
    if conversion_multiplier is None:
        conversion_multiplier = 1.0
    else:
        # Convert to float if it's a Decimal
        conversion_multiplier = float(conversion_multiplier)

    # Helper function to format large numbers
    def format_large_number(value):
        if value is None:
            return "N/A"
        if not isinstance(value, (int, float)):
            return "N/A"
        if abs(value) >= 1e12:
            return f"{value/1e12:.2f}T"
        elif abs(value) >= 1e9:
            return f"{value/1e9:.2f}B"
        elif abs(value) >= 1e6:
            return f"{value/1e6:.2f}M"
        elif abs(value) >= 1e3:
            return f"{value/1e3:.2f}K"
        else:
            return f"{value:,.0f}"

    # Helper function to format percentages
    def format_percentage(value):
        if value is None:
            return "N/A"
        if not isinstance(value, (int, float)):
            return "N/A"
        return f"{value:.2f}%"

    # Helper function to format decimal values to 2 decimal places
    def format_decimal(value):
        if value is None:
            return "N/A"
        if not isinstance(value, (int, float)):
            return "N/A"
        return f"{value:.2f}"

    # Safe attribute access (handles None statement)
    def _v(stmt, attr, default=None):
        if stmt is None:
            return default
        val = getattr(stmt, attr, default)
        return val if val is not None else default

    def _cap_employed():
        """Capital employed (assets - current liabilities); None if missing or zero (avoid ROCE / FCFROCE divide-by-zero)."""
        ta = safe_multiply(_v(bs_data, 'total_assets'), conversion_multiplier)
        tcl = safe_multiply(_v(bs_data, 'total_current_liabilities'), conversion_multiplier)
        if ta is None or tcl is None:
            return None
        ce = ta - tcl
        return ce if ce != 0 else None

    # Calculate growth rates (require income statement)
    revenue_growth_rate = None
    operating_income_growth_rate = None

    if previous_results and is_data:
        prev_revenue_raw = previous_results[-1].get('_revenue_raw', 0)
        prev_operating_income_raw = previous_results[-1].get('_operating_income_raw', 0)

        logging.debug(f"Current revenue: {_v(is_data, 'revenue')} (type: {type(_v(is_data, 'revenue'))})")
        logging.debug(f"Previous revenue: {prev_revenue_raw} (type: {type(prev_revenue_raw)})")
        logging.debug(f"Current operating income: {_v(is_data, 'operating_income')} (type: {type(_v(is_data, 'operating_income'))})")
        logging.debug(f"Previous operating income: {prev_operating_income_raw} (type: {type(prev_operating_income_raw)})")

        if prev_revenue_raw and prev_revenue_raw != 0 and _v(is_data, 'revenue'):
            current_revenue = safe_multiply(_v(is_data, 'revenue'), conversion_multiplier)
            revenue_growth_rate = ((current_revenue - prev_revenue_raw) / prev_revenue_raw) * 100

        if prev_operating_income_raw and prev_operating_income_raw != 0 and _v(is_data, 'operating_income'):
            current_operating_income = safe_multiply(_v(is_data, 'operating_income'), conversion_multiplier)
            operating_income_growth_rate = ((current_operating_income - prev_operating_income_raw) / prev_operating_income_raw) * 100

    # FCF-related values (require cash flow statement)
    if cf_data and getattr(cf_data, 'operating_cash_flow', None) is not None:
        da_capex_avg = (abs(_v(cf_data, 'depreciation_and_amortization') or 0) + abs(_v(cf_data, 'capital_expenditure') or 0)) / 2
        fcf_da_capex = safe_multiply(getattr(cf_data, 'operating_cash_flow') - da_capex_avg, conversion_multiplier)
    else:
        da_capex_avg = None
        fcf_da_capex = None
    # Calculate all metrics with currency conversion (use _v for safe access; missing data yields N/A)
    result = {
        'Fiscal Date': fiscal_date.strftime('%Y-%m-%d'),
        '_revenue_raw': safe_multiply(_v(is_data, 'revenue'), conversion_multiplier),
        '_operating_income_raw': safe_multiply(_v(is_data, 'operating_income'), conversion_multiplier),
        'PE': _v(fm_data, 'pe_ratio') if _v(fm_data, 'pe_ratio') else "N/A",
        'Price': format_decimal(safe_multiply(_v(fm_data, 'market_cap'), conversion_multiplier) / _v(is_data, 'weighted_average_shs_out_dil') if _v(fm_data, 'market_cap') and _v(is_data, 'weighted_average_shs_out_dil') else None),
        'Limit Price FCF DAxCapex': format_decimal((8 * (safe_multiply(_v(cf_data, 'operating_cash_flow'), conversion_multiplier) - (abs(safe_multiply(_v(cf_data, 'depreciation_and_amortization') or 0, conversion_multiplier)) + abs(safe_multiply(_v(cf_data, 'capital_expenditure') or 0, conversion_multiplier))) / 2)) / _v(is_data, 'weighted_average_shs_out_dil') if _v(cf_data, 'operating_cash_flow') and _v(is_data, 'weighted_average_shs_out_dil') else None),
        'Limit Price OI MCAP': format_decimal((safe_multiply(_v(fm_data, 'market_cap'), conversion_multiplier) / _v(is_data, 'weighted_average_shs_out_dil')) * (7 / (safe_multiply(_v(fm_data, 'market_cap'), conversion_multiplier) / safe_multiply(_v(is_data, 'operating_income'), conversion_multiplier))) if _v(fm_data, 'market_cap') and _v(is_data, 'weighted_average_shs_out_dil') and _v(is_data, 'operating_income') and safe_multiply(_v(fm_data, 'market_cap'), conversion_multiplier) not in (None, 0) else None),
        'Limit Price OI EV': format_decimal((safe_multiply(_v(fm_data, 'market_cap'), conversion_multiplier) / _v(is_data, 'weighted_average_shs_out_dil')) * (7 / (safe_multiply(_v(fm_data, 'enterprise_value'), conversion_multiplier) / safe_multiply(_v(is_data, 'operating_income'), conversion_multiplier))) if _v(fm_data, 'market_cap') and _v(is_data, 'weighted_average_shs_out_dil') and _v(is_data, 'operating_income') and safe_multiply(_v(fm_data, 'enterprise_value'), conversion_multiplier) not in (None, 0) else None),
        'Limit Market Cap MC/OI': format_large_number(safe_multiply(_v(is_data, 'operating_income') * 7, conversion_multiplier) if _v(is_data, 'operating_income') else None),
        'Limit Market Cap EV/OI': format_large_number(safe_multiply(_v(fm_data, 'market_cap'), conversion_multiplier) * (7 / (safe_multiply(_v(fm_data, 'enterprise_value'), conversion_multiplier) / safe_multiply(_v(is_data, 'operating_income'), conversion_multiplier))) if _v(fm_data, 'market_cap') and _v(is_data, 'weighted_average_shs_out_dil') and _v(is_data, 'operating_income') and safe_multiply(_v(fm_data, 'enterprise_value'), conversion_multiplier) not in (None, 0) else None),
        'Limit Market Cap MC/FCF': format_large_number(safe_multiply(fcf_da_capex * 8, conversion_multiplier) if fcf_da_capex else None),
        'MCAP/FCF <= 8': format_decimal(safe_multiply(_v(fm_data, 'market_cap'), conversion_multiplier) / fcf_da_capex if _v(fm_data, 'market_cap') and fcf_da_capex else None),
        'EV/OI <= 7': format_decimal(safe_multiply(_v(fm_data, 'enterprise_value'), conversion_multiplier) / safe_multiply(_v(is_data, 'operating_income'), conversion_multiplier) if _v(fm_data, 'enterprise_value') and _v(is_data, 'operating_income') else None),
        'Market Cap': format_large_number(safe_multiply(_v(fm_data, 'market_cap'), conversion_multiplier)),
        'Enterprise Value': format_large_number(safe_multiply(_v(fm_data, 'enterprise_value'), conversion_multiplier)),
        'Revenue': format_large_number(safe_multiply(_v(is_data, 'revenue'), conversion_multiplier)),
        'Gross Profit Ratio': f"{_v(is_data, 'gross_profit_ratio') * 100:.2f}%" if _v(is_data, 'gross_profit_ratio') is not None else "N/A",
        'Operating Income Ratio': f"{_v(is_data, 'operating_income_ratio') * 100:.2f}%" if _v(is_data, 'operating_income_ratio') is not None else "N/A",
        'Revenue Growth Rate': f"{revenue_growth_rate:.2f}%" if revenue_growth_rate is not None else "N/A",
        'ROE': f"{_v(fm_data, 'return_on_equity') * 100:.2f}%" if _v(fm_data, 'return_on_equity') is not None else "N/A",
        'ROA': f"{_v(fm_data, 'return_on_tangible_assets') * 100:.2f}%" if _v(fm_data, 'return_on_tangible_assets') is not None else "N/A",
        'ROCE': format_percentage(safe_multiply(_v(is_data, 'operating_income'), conversion_multiplier) / _cap_employed() * 100) if _v(is_data, 'operating_income') is not None and _cap_employed() is not None else "N/A",
        'ROCE (ex cash)': format_percentage(safe_multiply(_v(is_data, 'operating_income'), conversion_multiplier) / ((safe_multiply(_v(bs_data, 'total_assets'), conversion_multiplier) - safe_multiply(_v(bs_data, 'cash_and_short_term_investments') or 0, conversion_multiplier)) - safe_multiply(_v(bs_data, 'total_current_liabilities'), conversion_multiplier)) * 100) if _v(is_data, 'operating_income') is not None and _v(bs_data, 'total_assets') is not None and _v(bs_data, 'total_current_liabilities') is not None and (safe_multiply(_v(bs_data, 'total_assets'), conversion_multiplier) - safe_multiply(_v(bs_data, 'cash_and_short_term_investments') or 0, conversion_multiplier) - safe_multiply(_v(bs_data, 'total_current_liabilities'), conversion_multiplier)) > 0 else "N/A",
        'FCFROCE D&A & capex': format_percentage((safe_multiply(_v(cf_data, 'operating_cash_flow'), conversion_multiplier) - (abs(safe_multiply(_v(cf_data, 'depreciation_and_amortization') or 0, conversion_multiplier)) + abs(safe_multiply(_v(cf_data, 'capital_expenditure') or 0, conversion_multiplier))) / 2) / _cap_employed() * 100) if _v(cf_data, 'operating_cash_flow') and _cap_employed() is not None else "N/A",
        'FCFROCE D&A & capex (ex cash)': format_percentage((safe_multiply(_v(cf_data, 'operating_cash_flow'), conversion_multiplier) - (abs(safe_multiply(_v(cf_data, 'depreciation_and_amortization') or 0, conversion_multiplier)) + abs(safe_multiply(_v(cf_data, 'capital_expenditure') or 0, conversion_multiplier))) / 2) / ((safe_multiply(_v(bs_data, 'total_assets'), conversion_multiplier) - safe_multiply(_v(bs_data, 'cash_and_short_term_investments') or 0, conversion_multiplier)) - safe_multiply(_v(bs_data, 'total_current_liabilities'), conversion_multiplier)) * 100) if _v(cf_data, 'operating_cash_flow') and _v(bs_data, 'total_assets') and _v(bs_data, 'total_current_liabilities') and ((safe_multiply(_v(bs_data, 'total_assets'), conversion_multiplier) - safe_multiply(_v(bs_data, 'cash_and_short_term_investments') or 0, conversion_multiplier) - safe_multiply(_v(bs_data, 'total_current_liabilities'), conversion_multiplier)) > 0) else "N/A",
        'Gross Profit': format_large_number(safe_multiply(_v(is_data, 'gross_profit'), conversion_multiplier)),
        'Operating Income': format_large_number(safe_multiply(_v(is_data, 'operating_income'), conversion_multiplier)),
        'Operating Expenses': format_large_number(safe_multiply(_v(is_data, 'operating_expenses'), conversion_multiplier)),
        'Oper Inc. growth rate': f"{operating_income_growth_rate:.2f}%" if operating_income_growth_rate is not None else "N/A",
        'Net Income': format_large_number(safe_multiply(_v(is_data, 'net_income'), conversion_multiplier)),
        'Ramy FCF D&A': format_large_number(safe_multiply(_v(cf_data, 'operating_cash_flow'), conversion_multiplier) - abs(safe_multiply(_v(cf_data, 'depreciation_and_amortization') or 0, conversion_multiplier))) if _v(cf_data, 'operating_cash_flow') is not None else "N/A",
        'Ramy FCF Capex': format_large_number(safe_multiply(_v(cf_data, 'operating_cash_flow'), conversion_multiplier) - abs(safe_multiply(_v(cf_data, 'capital_expenditure') or 0, conversion_multiplier))) if _v(cf_data, 'operating_cash_flow') is not None else "N/A",
        'Goodwill': format_large_number(safe_multiply(_v(bs_data, 'goodwill') or 0, conversion_multiplier)),
        'Capex': format_large_number(safe_multiply(_v(cf_data, 'capital_expenditure') or 0, conversion_multiplier)),
        'D&A': format_large_number(safe_multiply(_v(cf_data, 'depreciation_and_amortization') or 0, conversion_multiplier)),
        'Retained Earnings': format_large_number(safe_multiply(_v(bs_data, 'retained_earnings') or 0, conversion_multiplier)),
        'Cap Empl': format_large_number(safe_multiply(_v(bs_data, 'total_assets'), conversion_multiplier) - safe_multiply(_v(bs_data, 'total_current_liabilities'), conversion_multiplier)) if _v(bs_data, 'total_assets') is not None and _v(bs_data, 'total_current_liabilities') is not None else "N/A",
        'Working Capital': format_large_number(safe_multiply(_v(bs_data, 'total_current_assets') - _v(bs_data, 'total_current_liabilities') if _v(bs_data, 'total_current_assets') is not None and _v(bs_data, 'total_current_liabilities') is not None else None, conversion_multiplier)),
        'Total Assets': format_large_number(safe_multiply(_v(bs_data, 'total_assets'), conversion_multiplier)),
        'Current Assets': format_large_number(safe_multiply(_v(bs_data, 'total_current_assets'), conversion_multiplier)),
        'Cash & Invest': format_large_number(safe_multiply(_v(bs_data, 'cash_and_short_term_investments') or 0, conversion_multiplier)),
        'Cash & Equivalents': format_large_number(safe_multiply(_v(bs_data, 'cash_and_cash_equivalents') or 0, conversion_multiplier)),
        'Current Liab': format_large_number(safe_multiply(_v(bs_data, 'total_current_liabilities'), conversion_multiplier)),
        'Long Term Debt': format_large_number(safe_multiply(_v(bs_data, 'long_term_debt') or 0, conversion_multiplier)),
        'Total Liab': format_large_number(safe_multiply(_v(bs_data, 'total_liabilities'), conversion_multiplier)),
        'Dividend Paid': format_large_number(safe_multiply(_v(cf_data, 'dividends_paid') or 0, conversion_multiplier)),
        'Operating Cash Flow': format_large_number(safe_multiply(_v(cf_data, 'operating_cash_flow'), conversion_multiplier)),
        'Tangible Book Per Share': safe_multiply(_v(fm_data, 'tangible_book_value_per_share'), conversion_multiplier) if _v(fm_data, 'tangible_book_value_per_share') else "N/A",
        'Net Cash per Share': format_decimal((safe_multiply(_v(bs_data, 'cash_and_short_term_investments') or 0, conversion_multiplier) - safe_multiply(_v(bs_data, 'total_liabilities'), conversion_multiplier)) / _v(is_data, 'weighted_average_shs_out_dil') if _v(bs_data, 'cash_and_short_term_investments') and _v(bs_data, 'total_liabilities') and _v(is_data, 'weighted_average_shs_out_dil') else None),
        'FCF Yield': f"{_v(fm_data, 'free_cash_flow_yield') * 100:.2f}%" if _v(fm_data, 'free_cash_flow_yield') is not None else "N/A",
        'Shares Outstanding': format_large_number(_v(is_data, 'weighted_average_shs_out_dil')),
        'DE Ratio': _v(fm_data, 'debt_to_equity') if _v(fm_data, 'debt_to_equity') else "N/A",
        'Interest Coverage': _v(fm_data, 'interest_coverage') if _v(fm_data, 'interest_coverage') else "N/A",
        'Interest Expense': format_large_number(safe_multiply(_v(is_data, 'interest_expense') or 0, conversion_multiplier)),
        'Liabilities to Equity': format_decimal(safe_multiply(_v(bs_data, 'total_liabilities'), conversion_multiplier) / safe_multiply(_v(bs_data, 'total_equity'), conversion_multiplier) if _v(bs_data, 'total_liabilities') and _v(bs_data, 'total_equity') else None),
        'WACC': f"{_v(bs_data, 'wacc') * 100:.2f}%" if _v(bs_data, 'wacc') is not None else "N/A"
    }

    return result

# Database connection function
def get_db_connection():
    return mysql.connector.connect(
        host=os.getenv('DB_HOST'),
        user=os.getenv('DB_USER'),
        password=os.getenv('DB_PASSWORD'),
        database=os.getenv('DB_NAME')
    )

def filter_companies(connection, period, pe_ratio_min=None, pe_ratio_max=None, ev_oi_min=None, ev_oi_max=None,
                     stock_exchange_short_name=None, market_cap_min=None, market_cap_max=None,
                     roce_min=None, roce_max=None, net_profit_margin_min=None, net_profit_margin_max=None,
                     exclude_seen=False, fiscal_year_min=None, fiscal_year_max=None,
                     market_cap_less_than_cash=None, market_cap_less_than_net_cash=None,
                     tangible_book_greater_than_price=False,
                     operating_income_greater_than_market_cap=False,
                     market_cap_less_than_working_capital=False,
                     shares_dropping_cagr_5pct=False,
                     sort_by='ticker', sort_order='asc'):
    """
    Filter and sort companies based on financial metrics.

    Args:
        stock_exchange_short_name: Can be a single string or a list of strings for multiple exchanges

    Returns a list of dictionaries with company and financial data.
    """
    try:
        # Get latest fiscal date for each company
        # We'll use a subquery to get the most recent fiscal_date for each company
        base_query = """
        SELECT
            c.id as company_id,
            c.ticker,
            c.name,
            c.industry,
            c.seen,
            c.stock_exchange_short_name,
            i.fiscal_date,
            i.revenue,
            i.operating_income,
            i.net_income,
            i.weighted_average_shs_out_dil,
            bs.total_assets,
            bs.total_current_liabilities,
            fm.pe_ratio,
            fm.market_cap,
            fm.enterprise_value,
            CASE
                WHEN i.operating_income IS NOT NULL
                     AND bs.total_assets IS NOT NULL
                     AND bs.total_current_liabilities IS NOT NULL
                     AND (bs.total_assets - bs.total_current_liabilities) > 0
                THEN (i.operating_income / (bs.total_assets - bs.total_current_liabilities)) * 100
                ELSE NULL
            END as roce,
            CASE
                WHEN fm.enterprise_value IS NOT NULL
                     AND i.operating_income IS NOT NULL
                     AND i.operating_income > 0
                THEN fm.enterprise_value / i.operating_income
                ELSE NULL
            END as ev_oi,
            CASE
                WHEN i.net_income IS NOT NULL
                     AND i.revenue IS NOT NULL
                     AND i.revenue > 0
                THEN (i.net_income / i.revenue) * 100
                ELSE NULL
            END as net_profit_margin,
            CASE
                WHEN i.weighted_average_shs_out_dil IS NOT NULL
                     AND i.weighted_average_shs_out_dil > 0
                     AND i5.weighted_average_shs_out_dil IS NOT NULL
                     AND i5.weighted_average_shs_out_dil > 0
                     AND DATEDIFF(i.fiscal_date, i5.fiscal_date) >= 365 * 4.5
                     AND DATEDIFF(i.fiscal_date, i5.fiscal_date) <= 365 * 5.5
                THEN (POW(i.weighted_average_shs_out_dil / i5.weighted_average_shs_out_dil,
                          1.0 / (DATEDIFF(i.fiscal_date, i5.fiscal_date) / 365.0)) - 1.0) * 100
                ELSE NULL
            END as shares_buyback_cagr_5y
        FROM companies c
        INNER JOIN income_statements i ON i.company_id = c.id
        INNER JOIN balance_sheets bs ON bs.company_id = c.id
            AND bs.fiscal_date = i.fiscal_date
            AND bs.period = i.period
        INNER JOIN financial_metrics fm ON fm.company_id = c.id
            AND fm.fiscal_date = i.fiscal_date
            AND fm.period = i.period
        INNER JOIN (
            SELECT company_id, MAX(fiscal_date) as max_fiscal_date
            FROM income_statements
            WHERE period = %s
            GROUP BY company_id
        ) latest ON latest.company_id = c.id AND latest.max_fiscal_date = i.fiscal_date
        LEFT JOIN (
            SELECT i2.company_id, i2.fiscal_date, i2.weighted_average_shs_out_dil,
                   ROW_NUMBER() OVER (
                       PARTITION BY i2.company_id
                       ORDER BY ABS(DATEDIFF(i2.fiscal_date, DATE_SUB(max_dates.max_fiscal_date, INTERVAL 5 YEAR)))
                   ) as rn
            FROM income_statements i2
            INNER JOIN (
                SELECT company_id, MAX(fiscal_date) as max_fiscal_date
                FROM income_statements
                WHERE period = %s
                GROUP BY company_id
            ) max_dates ON max_dates.company_id = i2.company_id
            WHERE i2.period = %s
              AND i2.weighted_average_shs_out_dil IS NOT NULL
              AND DATEDIFF(max_dates.max_fiscal_date, i2.fiscal_date) >= 365 * 4.5
              AND DATEDIFF(max_dates.max_fiscal_date, i2.fiscal_date) <= 365 * 5.5
        ) i5 ON i5.company_id = c.id AND i5.rn = 1
        WHERE i.period = %s
        """

        # Initialize params with period for subquery and main WHERE clause
        # Base query needs 4 periods: latest subquery, i5 max_dates subquery, i5 main WHERE, main WHERE
        params = [period, period, period, period]

        # Build additional WHERE conditions
        where_conditions = []

        # Add filter conditions
        if pe_ratio_min is not None:
            where_conditions.append("fm.pe_ratio >= %s")
            params.append(float(pe_ratio_min))

        if pe_ratio_max is not None:
            where_conditions.append("fm.pe_ratio <= %s")
            params.append(float(pe_ratio_max))

        if ev_oi_min is not None:
            where_conditions.append("(fm.enterprise_value / NULLIF(i.operating_income, 0)) >= %s")
            params.append(float(ev_oi_min))

        if ev_oi_max is not None:
            where_conditions.append("(fm.enterprise_value / NULLIF(i.operating_income, 0)) <= %s")
            params.append(float(ev_oi_max))

        if stock_exchange_short_name:
            # Handle both single string and list of exchanges
            if isinstance(stock_exchange_short_name, str):
                exchanges = [stock_exchange_short_name]
            else:
                exchanges = stock_exchange_short_name

            if exchanges:
                # Create placeholders for IN clause
                placeholders = ','.join(['%s'] * len(exchanges))
                where_conditions.append(f"c.stock_exchange_short_name IN ({placeholders})")
                params.extend(exchanges)

        if market_cap_min is not None:
            where_conditions.append("fm.market_cap >= %s")
            params.append(int(market_cap_min))

        if market_cap_max is not None:
            where_conditions.append("fm.market_cap <= %s")
            params.append(int(market_cap_max))

        if roce_min is not None:
            where_conditions.append("((i.operating_income / NULLIF((bs.total_assets - bs.total_current_liabilities), 0)) * 100) >= %s")
            params.append(float(roce_min))

        if roce_max is not None:
            where_conditions.append("((i.operating_income / NULLIF((bs.total_assets - bs.total_current_liabilities), 0)) * 100) <= %s")
            params.append(float(roce_max))

        if net_profit_margin_min is not None:
            where_conditions.append("((i.net_income / NULLIF(i.revenue, 0)) * 100) >= %s")
            params.append(float(net_profit_margin_min))

        if net_profit_margin_max is not None:
            where_conditions.append("((i.net_income / NULLIF(i.revenue, 0)) * 100) <= %s")
            params.append(float(net_profit_margin_max))

        # Add exclude_seen filter
        if exclude_seen:
            where_conditions.append("(c.seen IS NULL OR c.seen = 0 OR c.seen = FALSE)")

        # Add fiscal year filters
        if fiscal_year_min is not None:
            where_conditions.append("YEAR(i.fiscal_date) >= %s")
            params.append(int(fiscal_year_min))
        if fiscal_year_max is not None:
            where_conditions.append("YEAR(i.fiscal_date) <= %s")
            params.append(int(fiscal_year_max))

        # Add market cap vs cash filters
        if market_cap_less_than_cash == 'true':
            where_conditions.append("fm.market_cap < bs.cash_and_short_term_investments")
            where_conditions.append("bs.cash_and_short_term_investments IS NOT NULL")
        elif market_cap_less_than_cash == 'false':
            where_conditions.append("(fm.market_cap >= bs.cash_and_short_term_investments OR bs.cash_and_short_term_investments IS NULL)")

        if market_cap_less_than_net_cash == 'true':
            where_conditions.append("fm.market_cap < (bs.cash_and_short_term_investments - COALESCE(bs.long_term_debt, 0))")
            where_conditions.append("bs.cash_and_short_term_investments IS NOT NULL")
        elif market_cap_less_than_net_cash == 'false':
            where_conditions.append("(fm.market_cap >= (bs.cash_and_short_term_investments - COALESCE(bs.long_term_debt, 0)) OR bs.cash_and_short_term_investments IS NULL)")

        # Add tangible book per share > price per share filter
        if tangible_book_greater_than_price:
            where_conditions.append("fm.tangible_book_value_per_share > (fm.market_cap / NULLIF(i.weighted_average_shs_out_dil, 0))")
            where_conditions.append("fm.tangible_book_value_per_share IS NOT NULL")
            where_conditions.append("fm.market_cap IS NOT NULL")
            where_conditions.append("i.weighted_average_shs_out_dil IS NOT NULL")
            where_conditions.append("i.weighted_average_shs_out_dil > 0")

        # Add operating income > market cap filter
        if operating_income_greater_than_market_cap:
            where_conditions.append("i.operating_income > fm.market_cap")
            where_conditions.append("i.operating_income IS NOT NULL")
            where_conditions.append("fm.market_cap IS NOT NULL")

        # Add market cap < working capital filter
        if market_cap_less_than_working_capital:
            where_conditions.append("fm.market_cap < (bs.total_current_assets - bs.total_current_liabilities)")
            where_conditions.append("fm.market_cap IS NOT NULL")
            where_conditions.append("bs.total_current_assets IS NOT NULL")
            where_conditions.append("bs.total_current_liabilities IS NOT NULL")
            where_conditions.append("(bs.total_current_assets - bs.total_current_liabilities) > 0")

        # Add shares dropping at 5% CAGR filter
        if shares_dropping_cagr_5pct:
            # Filter for companies where shares CAGR <= -0.05 (dropping at 5% or more)
            # This checks if there exists an income statement from 4.5-5.5 years ago
            # where the CAGR calculation shows a drop of 5% or more
            where_conditions.append("""
                EXISTS (
                    SELECT 1
                    FROM income_statements i3
                    WHERE i3.company_id = c.id
                      AND i3.period = %s
                      AND i3.weighted_average_shs_out_dil IS NOT NULL
                      AND i3.weighted_average_shs_out_dil > 0
                      AND i.weighted_average_shs_out_dil IS NOT NULL
                      AND i.weighted_average_shs_out_dil > 0
                      AND DATEDIFF(i.fiscal_date, i3.fiscal_date) >= 365 * 4.5
                      AND DATEDIFF(i.fiscal_date, i3.fiscal_date) <= 365 * 5.5
                      AND POW(i.weighted_average_shs_out_dil / i3.weighted_average_shs_out_dil,
                              1.0 / (DATEDIFF(i.fiscal_date, i3.fiscal_date) / 365.0)) - 1.0 <= -0.05
                )
            """)
            params.append(period)

        # Add WHERE conditions to query
        if where_conditions:
            where_clause = " AND " + " AND ".join(where_conditions)
            query = base_query + where_clause
        else:
            query = base_query

        # Add sorting
        sort_column_map = {
            'ticker': 'c.ticker',
            'pe_ratio': 'fm.pe_ratio',
            'ev_oi': 'ev_oi',
            'market_cap': 'fm.market_cap',
            'roce': 'roce',
            'net_profit_margin': 'net_profit_margin',
            'shares_buyback_cagr_5y': 'shares_buyback_cagr_5y',
            'revenue': 'i.revenue',
            'operating_income': 'i.operating_income'
        }

        sort_column = sort_column_map.get(sort_by, 'c.ticker')
        order_direction = 'ASC' if sort_order == 'asc' else 'DESC'

        # Handle NULL values in sorting - put them last (MySQL doesn't support NULLS LAST, so we use ISNULL)
        if sort_by in ['pe_ratio', 'ev_oi', 'roce', 'net_profit_margin', 'shares_buyback_cagr_5y']:
            query += f" ORDER BY ISNULL({sort_column}), {sort_column} {order_direction}"
        else:
            query += f" ORDER BY {sort_column} {order_direction}"

        cursor = connection.cursor(dictionary=True)
        cursor.execute(query, params)
        results = cursor.fetchall()
        cursor.close()

        return results

    except Exception as e:
        logging.error(f"Error filtering companies: {e}")
        return []

# Forms
class TickerForm(FlaskForm):
    ticker = StringField('Ticker Symbol', validators=[DataRequired()])
    period = SelectField('Period', choices=[('annual', 'Annual'), ('quarter', 'Quarterly')], default='annual')
    submit = SubmitField('Execute Command')

class DeleteFinancialStatementsForm(FlaskForm):
    ticker = StringField('Ticker Symbol', validators=[DataRequired()])
    period = SelectField('Period', choices=[('annual', 'Annual'), ('quarter', 'Quarterly')], default='annual')
    from_date = SelectField('From Fiscal Date', validators=[Optional()], coerce=str, choices=[('', 'None')])
    to_date = SelectField('To Fiscal Date', validators=[Optional()], coerce=str, choices=[('', 'None')])
    submit = SubmitField('Delete Financial Statements')

class CompanySelectForm(FlaskForm):
    ticker = StringField('Ticker Symbol', validators=[DataRequired()])
    submit = SubmitField('View Metrics')

class ConsolidatedAnalysisForm(FlaskForm):
    ticker = StringField('Ticker Symbol', validators=[DataRequired()])
    period = SelectField('Period', choices=[('annual', 'Annual'), ('quarter', 'Quarterly')], default='annual')
    from_date = SelectField('From Fiscal Date', validators=[Optional()], coerce=str, choices=[('', 'None')])
    to_date = SelectField('To Fiscal Date', validators=[Optional()], coerce=str, choices=[('', 'None')])
    conversion_multiplier = DecimalField('Conversion Multiplier', validators=[Optional()], places=6, description='Optional: Enter multiplier to convert currency to USD (e.g., 1.25 for EUR to USD). Leave empty to use original currency values.')
    submit = SubmitField('View Consolidated Analysis')

class PopulateCompaniesForm(FlaskForm):
    country = StringField('Country Code', validators=[Optional()], description='e.g., US, CA, UK')
    marketCapLowerLimit = IntegerField('Market Cap Lower Limit', validators=[Optional()], description='Minimum market capitalization')
    marketCapUpperLimit = IntegerField('Market Cap Upper Limit', validators=[Optional()], description='Maximum market capitalization')
    limit = IntegerField('Limit', validators=[Optional()], description='Maximum number of stocks to process')
    period = SelectField('Period', choices=[('annual', 'Annual'), ('quarter', 'Quarterly')], default='annual', validators=[DataRequired()])
    submit = SubmitField('Populate Companies')

class CompanyScreenerForm(FlaskForm):
    period = SelectField('Period', choices=[('annual', 'Annual'), ('quarter', 'Quarterly')], default='annual', validators=[DataRequired()])
    exclude_seen = SelectField('Exclude Seen Companies', choices=[('false', 'No'), ('true', 'Yes')], default='true', validators=[DataRequired()])
    fiscal_year_min = IntegerField('Minimum Fiscal Year', validators=[Optional()])
    fiscal_year_max = IntegerField('Maximum Fiscal Year', validators=[Optional()])
    market_cap_less_than_cash = SelectField('Market Cap < Cash', choices=[('', 'Any'), ('true', 'Yes'), ('false', 'No')], default='', validators=[Optional()])
    market_cap_less_than_net_cash = SelectField('Market Cap < Net Cash', choices=[('', 'Any'), ('true', 'Yes'), ('false', 'No')], default='', validators=[Optional()])
    tangible_book_greater_than_price = BooleanField('Tangible Book Per Share > Price Per Share', validators=[Optional()], default=False)
    operating_income_greater_than_market_cap = BooleanField('Operating Income > Market Cap', validators=[Optional()], default=False)
    market_cap_less_than_working_capital = BooleanField('Market Cap < Working Capital', validators=[Optional()], default=False)
    shares_dropping_cagr_5pct = BooleanField('Shares Dropping at 5% CAGR (5 years)', validators=[Optional()], default=False)
    pe_ratio_min = DecimalField('PE Ratio Min', validators=[Optional()], places=2)
    pe_ratio_max = DecimalField('PE Ratio Max', validators=[Optional()], places=2)
    ev_oi_min = DecimalField('EV/OI Min', validators=[Optional()], places=2)
    ev_oi_max = DecimalField('EV/OI Max', validators=[Optional()], places=2)
    stock_exchange_short_name = StringField('Stock Exchange', validators=[Optional()], description='e.g., NASDAQ, NYSE')
    market_cap_min = IntegerField('Market Cap Min', validators=[Optional()])
    market_cap_max = IntegerField('Market Cap Max', validators=[Optional()])
    roce_min = DecimalField('ROCE Min (%)', validators=[Optional()], places=2)
    roce_max = DecimalField('ROCE Max (%)', validators=[Optional()], places=2)
    net_profit_margin_min = DecimalField('Net Profit Margin Min (%)', validators=[Optional()], places=2)
    net_profit_margin_max = DecimalField('Net Profit Margin Max (%)', validators=[Optional()], places=2)
    sort_by = SelectField('Sort By', choices=[
        ('ticker', 'Ticker'),
        ('pe_ratio', 'PE Ratio'),
        ('ev_oi', 'EV/OI'),
        ('market_cap', 'Market Cap'),
        ('roce', 'ROCE'),
        ('net_profit_margin', 'Net Profit Margin'),
        ('shares_buyback_cagr_5y', '5Y Share buyback CAGR'),
        ('revenue', 'Revenue'),
        ('operating_income', 'Operating Income')
    ], default='ticker', validators=[DataRequired()])
    sort_order = SelectField('Sort Order', choices=[('asc', 'Ascending'), ('desc', 'Descending')], default='asc', validators=[DataRequired()])
    submit = SubmitField('Search Companies')

# Routes
@app.route('/')
def index():
    return render_template('index.html')

@app.route('/admin/commands', methods=['GET', 'POST'])
def admin_commands():
    form = TickerForm()
    message = None
    error = None

    if form.validate_on_submit():
        try:
            log_capture.start_capture()
            # import pdb; pdb.set_trace()  # Comment this out

            connection = get_db_connection()
            api_key = os.getenv('FINANCIAL_MODELING_PREP_API_KEY')
            # Get or create company
            company = Company.fetch_from_ticker(connection, form.ticker.data)
            if not isinstance(company, Company):

                company = FinancialStatementsController.create_company(connection, form.ticker.data, api_key)

                if not isinstance(company, Company):
                    error = f"Could not find or create company with ticker '{form.ticker.data}'"
                    connection.close()
                    # Stop capturing and get logs
                    logs = log_capture.stop_capture()
                    if logs:
                        session['recent_logs'] = logs
                    return render_template('admin_commands.html', form=form, error=error)
                message = f"Created new company: {form.ticker.data}"
            else:
                message = f"Found existing company: {form.ticker.data}"

            # Execute the populate command
            FinancialStatementsController.create_all_financial_statements(
                connection,
                api_key,
                company,
                form.period.data
            )

            message += f" - processed {form.period.data} financial statements."
            connection.close()

            # Stop capturing and get logs
            logs = log_capture.stop_capture()
            if logs:
                session['recent_logs'] = logs

        except Exception as e:
            error = f"Error executing command: {str(e)}"
            if 'connection' in locals():
                connection.close()

            # Stop capturing and get logs even if there's an error
            logs = log_capture.stop_capture()
            if logs:
                session['recent_logs'] = logs

    # Get recent logs from session
    recent_logs = session.get('recent_logs', [])

    return render_template('admin_commands.html', form=form, message=message, error=error, recent_logs=recent_logs)

@app.route('/admin/clear-logs', methods=['POST'])
def clear_logs():
    """Clear recent logs from session"""
    session.pop('recent_logs', None)
    return redirect(url_for('admin_commands'))

@app.route('/admin/delete-statements', methods=['GET', 'POST'])
def delete_statements():
    form = DeleteFinancialStatementsForm()
    message = None
    error = None

    # Store the selected date values before repopulating dropdowns
    selected_from_date = form.from_date.data
    selected_to_date = form.to_date.data

    # Always try to populate date dropdowns if we have a ticker
    if form.ticker.data:
        try:
            connection = get_db_connection()
            company = Company.fetch_from_ticker(connection, form.ticker.data.upper())
            if company:
                date_choices = get_available_dates(connection, company.id, form.period.data)
                form.from_date.choices = date_choices
                form.to_date.choices = date_choices

                # Restore the selected values after repopulating
                if selected_from_date:
                    form.from_date.data = selected_from_date
                if selected_to_date:
                    form.to_date.data = selected_to_date
            connection.close()
        except Exception as e:
            logging.error(f"Error populating date choices: {e}")

    if form.validate_on_submit():
        try:
            log_capture.start_capture()

            connection = get_db_connection()

            # Fetch company by ticker
            company = Company.fetch_from_ticker(connection, form.ticker.data.upper())

            if not company:
                error = f"Company not found with ticker '{form.ticker.data.upper()}'"
                connection.close()
                logs = log_capture.stop_capture()
                if logs:
                    session['recent_logs'] = logs
                return render_template('delete_statements.html', form=form, error=error)

            # Convert string dates to datetime.date objects for filtering
            from_date = None
            to_date = None

            if form.from_date.data and form.from_date.data != '':
                from_date = datetime.strptime(form.from_date.data, '%Y-%m-%d').date()
            if form.to_date.data and form.to_date.data != '':
                to_date = datetime.strptime(form.to_date.data, '%Y-%m-%d').date()

            # Execute the delete command
            deleted_counts = delete_financial_statements(
                connection,
                company.id,
                form.period.data,
                from_date,
                to_date
            )

            # Build success message
            total_deleted = sum(deleted_counts.values())
            if total_deleted > 0:
                message = f"Successfully deleted {total_deleted} financial statement records for {form.ticker.data.upper()}: "
                message += f"{deleted_counts['income_statements']} income statements, "
                message += f"{deleted_counts['balance_sheets']} balance sheets, "
                message += f"{deleted_counts['cash_flow_statements']} cash flow statements, "
                message += f"{deleted_counts['financial_metrics']} financial metrics"

                if from_date or to_date:
                    date_range = ""
                    if from_date and to_date:
                        date_range = f" from {from_date} to {to_date}"
                    elif from_date:
                        date_range = f" from {from_date}"
                    elif to_date:
                        date_range = f" until {to_date}"
                    message += f" (period: {form.period.data}{date_range})"
                else:
                    message += f" (period: {form.period.data})"
            else:
                message = f"No financial statements found to delete for {form.ticker.data.upper()} (period: {form.period.data})"

            connection.close()

            # Stop capturing and get logs
            logs = log_capture.stop_capture()
            if logs:
                session['recent_logs'] = logs

        except Exception as e:
            error = f"Error executing delete command: {str(e)}"
            if 'connection' in locals():
                connection.close()

            # Stop capturing and get logs even if there's an error
            logs = log_capture.stop_capture()
            if logs:
                session['recent_logs'] = logs

    # Get recent logs from session
    recent_logs = session.get('recent_logs', [])

    return render_template('delete_statements.html', form=form, message=message, error=error, recent_logs=recent_logs)

@app.route('/admin/consolidated-analysis', methods=['GET', 'POST'])
def consolidated_analysis():
    form = ConsolidatedAnalysisForm()
    analysis_data = None
    company = None
    error = None

    # Store the selected date values before repopulating dropdowns
    selected_from_date = form.from_date.data
    selected_to_date = form.to_date.data

    # Always try to populate date dropdowns if we have a ticker
    if form.ticker.data:
        try:
            connection = get_db_connection()
            company = Company.fetch_from_ticker(connection, form.ticker.data.upper())
            if company:
                date_choices = get_available_dates(connection, company.id, form.period.data)
                form.from_date.choices = date_choices
                form.to_date.choices = date_choices

                # Restore the selected values after repopulating
                if selected_from_date:
                    form.from_date.data = selected_from_date
                if selected_to_date:
                    form.to_date.data = selected_to_date
            connection.close()
        except Exception as e:
            logging.error(f"Error populating date choices: {e}")

    if form.validate_on_submit():
        try:
            connection = get_db_connection()

            # Fetch company by ticker
            company = Company.fetch_from_ticker(connection, form.ticker.data.upper())

            if company:
                # Convert string dates to datetime.date objects for filtering
                from_date = None
                to_date = None

                if form.from_date.data and form.from_date.data != '':
                    from_date = datetime.strptime(form.from_date.data, '%Y-%m-%d').date()
                if form.to_date.data and form.to_date.data != '':
                    to_date = datetime.strptime(form.to_date.data, '%Y-%m-%d').date()

                # Get conversion multiplier from form (if provided)
                conversion_multiplier = None
                if form.conversion_multiplier.data is not None and form.conversion_multiplier.data != '':
                    try:
                        conversion_multiplier = float(form.conversion_multiplier.data)
                        if conversion_multiplier <= 0:
                            error = "Conversion multiplier must be greater than 0"
                            conversion_multiplier = None
                    except (ValueError, TypeError):
                        error = "Invalid conversion multiplier value"
                        conversion_multiplier = None

                # Fetch all financial data for the company and period with date filtering
                analysis_data = get_consolidated_financial_data(
                    connection,
                    company.id,
                    form.period.data,
                    from_date,
                    to_date,
                    conversion_multiplier
                )
            else:
                error = f"Company not found with ticker '{form.ticker.data.upper()}'"

            connection.close()

        except Exception as e:
            error = f"Error: {str(e)}"
            if 'connection' in locals():
                connection.close()

    return render_template('consolidated_analysis.html',
                         form=form,
                         analysis_data=analysis_data,
                         company=company,
                         error=error)

@app.route('/admin/populate-companies', methods=['GET', 'POST'])
def populate_companies():
    form = PopulateCompaniesForm()
    message = None
    error = None
    summary = None

    if form.validate_on_submit():
        try:
            log_capture.start_capture()

            # Validate market cap limits
            if form.marketCapLowerLimit.data and form.marketCapUpperLimit.data:
                if form.marketCapLowerLimit.data >= form.marketCapUpperLimit.data:
                    error = "Market Cap Lower Limit must be less than Market Cap Upper Limit"
                    logs = log_capture.stop_capture()
                    if logs:
                        session['recent_logs'] = logs
                    return render_template('populate_companies.html', form=form, message=message, error=error, summary=summary, recent_logs=session.get('recent_logs', []))

            connection = get_db_connection()
            api_key = os.getenv('FINANCIAL_MODELING_PREP_API_KEY')

            # Prepare parameters for screen_stocks
            country = form.country.data if form.country.data else None
            marketCapLowerLimit = form.marketCapLowerLimit.data if form.marketCapLowerLimit.data else None
            marketCapUpperLimit = form.marketCapUpperLimit.data if form.marketCapUpperLimit.data else None
            limit = form.limit.data if form.limit.data else None

            # Call screen_stocks with the form parameters
            logging.info(f"Screening stocks with parameters: country={country}, marketCapLowerLimit={marketCapLowerLimit}, marketCapUpperLimit={marketCapUpperLimit}, limit={limit}")
            stocks = FinancialModelingPrepAPI.screen_stocks(
                api_key=api_key,
                country=country,
                marketCapLowerLimit=marketCapLowerLimit,
                marketCapUpperLimit=marketCapUpperLimit,
                limit=limit
            )

            logging.info(f"Found {len(stocks)} stocks from screener")

            if not stocks:
                error = "No stocks found matching the specified criteria"
                connection.close()
                logs = log_capture.stop_capture()
                if logs:
                    session['recent_logs'] = logs
                return render_template('populate_companies.html', form=form, message=message, error=error, summary=summary, recent_logs=session.get('recent_logs', []))

            # Fetch existing ticker symbols from the companies table
            existing_tickers = Company.fetch_all_tickers(connection)

            # Filter out existing stocks
            new_stocks = [item for item in stocks if item['symbol'] not in existing_tickers]
            logging.info(f"Found {len(new_stocks)} new stocks (excluding {len(stocks) - len(new_stocks)} existing)")

            # Initialize summary counters
            summary = {
                'total_screened': len(stocks),
                'new_stocks': len(new_stocks),
                'existing_stocks': len(stocks) - len(new_stocks),
                'processed': 0,
                'skipped_etf_fund': 0,
                'failed': 0,
                'errors': []
            }

            # Process each new stock
            for stock in new_stocks:
                # Skip ETFs and funds
                if stock.get('isEtf') or stock.get('isFund'):
                    summary['skipped_etf_fund'] += 1
                    continue

                ticker = stock.get('symbol')
                if not ticker:
                    continue

                try:
                    # Create the company
                    company = FinancialStatementsController.create_company(connection, ticker, api_key)
                    if isinstance(company, Company):
                        logging.info(f"Successfully created company with ticker {ticker}")

                        # Create all financial statements with the selected period
                        FinancialStatementsController.create_all_financial_statements(
                            connection,
                            api_key,
                            company,
                            form.period.data
                        )
                        logging.info(f"Successfully populated {form.period.data} financial statements for {ticker}")
                        summary['processed'] += 1
                    else:
                        error_msg = f"Could not create company with ticker {ticker}"
                        logging.warning(error_msg)
                        summary['failed'] += 1
                        summary['errors'].append(error_msg)

                except Exception as e:
                    error_msg = f"Error processing {ticker}: {str(e)}"
                    logging.error(error_msg)
                    summary['failed'] += 1
                    summary['errors'].append(error_msg)
                    # Continue with next stock instead of exiting

            connection.close()

            # Build success message
            if summary['processed'] > 0:
                message = f"Successfully processed {summary['processed']} companies"
                if summary['skipped_etf_fund'] > 0:
                    message += f", skipped {summary['skipped_etf_fund']} ETFs/funds"
                if summary['failed'] > 0:
                    message += f", {summary['failed']} failed"
                message += f" (Period: {form.period.data})"
            else:
                if summary['skipped_etf_fund'] > 0 and summary['new_stocks'] == summary['skipped_etf_fund']:
                    error = f"All {summary['new_stocks']} new stocks were ETFs or funds and were skipped"
                elif summary['failed'] > 0:
                    error = f"Failed to process all {summary['new_stocks']} new stocks"
                else:
                    error = "No new companies were processed"

            # Stop capturing and get logs
            logs = log_capture.stop_capture()
            if logs:
                session['recent_logs'] = logs

        except Exception as e:
            error = f"Error executing populate companies: {str(e)}"
            if 'connection' in locals():
                connection.close()

            # Stop capturing and get logs even if there's an error
            logs = log_capture.stop_capture()
            if logs:
                session['recent_logs'] = logs

    # Get recent logs from session
    recent_logs = session.get('recent_logs', [])

    return render_template('populate_companies.html',
                         form=form,
                         message=message,
                         error=error,
                         summary=summary,
                         recent_logs=recent_logs)

@app.route('/admin/company-screener', methods=['GET', 'POST'])
def company_screener():
    form = CompanyScreenerForm()
    companies = None
    error = None
    result_count = 0

    if form.validate_on_submit():
        try:
            connection = get_db_connection()

            # Get filter values from form
            pe_ratio_min = form.pe_ratio_min.data if form.pe_ratio_min.data is not None else None
            pe_ratio_max = form.pe_ratio_max.data if form.pe_ratio_max.data is not None else None
            ev_oi_min = form.ev_oi_min.data if form.ev_oi_min.data is not None else None
            ev_oi_max = form.ev_oi_max.data if form.ev_oi_max.data is not None else None
            # Parse stock exchange input - support multiple exchanges separated by comma or semicolon
            stock_exchange_short_name = None
            if form.stock_exchange_short_name.data:
                # Split by both comma and semicolon, strip whitespace, filter empty strings
                exchanges = [e.strip() for e in form.stock_exchange_short_name.data.replace(';', ',').split(',') if e.strip()]
                if exchanges:
                    stock_exchange_short_name = exchanges
            market_cap_min = form.market_cap_min.data if form.market_cap_min.data is not None else None
            market_cap_max = form.market_cap_max.data if form.market_cap_max.data is not None else None
            roce_min = form.roce_min.data if form.roce_min.data is not None else None
            roce_max = form.roce_max.data if form.roce_max.data is not None else None
            net_profit_margin_min = form.net_profit_margin_min.data if form.net_profit_margin_min.data is not None else None
            net_profit_margin_max = form.net_profit_margin_max.data if form.net_profit_margin_max.data is not None else None
            exclude_seen = form.exclude_seen.data == 'true' if hasattr(form, 'exclude_seen') and form.exclude_seen.data else True
            fiscal_year_min = form.fiscal_year_min.data if form.fiscal_year_min.data is not None else None
            fiscal_year_max = form.fiscal_year_max.data if form.fiscal_year_max.data is not None else None
            market_cap_less_than_cash = form.market_cap_less_than_cash.data if form.market_cap_less_than_cash.data else None
            market_cap_less_than_net_cash = form.market_cap_less_than_net_cash.data if form.market_cap_less_than_net_cash.data else None
            tangible_book_greater_than_price = form.tangible_book_greater_than_price.data if form.tangible_book_greater_than_price.data else False
            operating_income_greater_than_market_cap = form.operating_income_greater_than_market_cap.data if form.operating_income_greater_than_market_cap.data else False
            market_cap_less_than_working_capital = form.market_cap_less_than_working_capital.data if form.market_cap_less_than_working_capital.data else False
            shares_dropping_cagr_5pct = form.shares_dropping_cagr_5pct.data if form.shares_dropping_cagr_5pct.data else False

            # Validate min/max ranges
            if pe_ratio_min is not None and pe_ratio_max is not None and pe_ratio_min > pe_ratio_max:
                error = "PE Ratio Min must be less than or equal to PE Ratio Max"
            elif ev_oi_min is not None and ev_oi_max is not None and ev_oi_min > ev_oi_max:
                error = "EV/OI Min must be less than or equal to EV/OI Max"
            elif market_cap_min is not None and market_cap_max is not None and market_cap_min > market_cap_max:
                error = "Market Cap Min must be less than or equal to Market Cap Max"
            elif roce_min is not None and roce_max is not None and roce_min > roce_max:
                error = "ROCE Min must be less than or equal to ROCE Max"
            elif net_profit_margin_min is not None and net_profit_margin_max is not None and net_profit_margin_min > net_profit_margin_max:
                error = "Net Profit Margin Min must be less than or equal to Net Profit Margin Max"
            elif fiscal_year_min is not None and fiscal_year_max is not None and fiscal_year_min > fiscal_year_max:
                error = "Minimum Fiscal Year must be less than or equal to Maximum Fiscal Year"
            else:
                # Filter companies
                companies = filter_companies(
                    connection,
                    form.period.data,
                    pe_ratio_min=pe_ratio_min,
                    pe_ratio_max=pe_ratio_max,
                    ev_oi_min=ev_oi_min,
                    ev_oi_max=ev_oi_max,
                    stock_exchange_short_name=stock_exchange_short_name,
                    market_cap_min=market_cap_min,
                    market_cap_max=market_cap_max,
                    roce_min=roce_min,
                    roce_max=roce_max,
                    net_profit_margin_min=net_profit_margin_min,
                    net_profit_margin_max=net_profit_margin_max,
                    exclude_seen=exclude_seen,
                    fiscal_year_min=fiscal_year_min,
                    fiscal_year_max=fiscal_year_max,
                    market_cap_less_than_cash=market_cap_less_than_cash,
                    market_cap_less_than_net_cash=market_cap_less_than_net_cash,
                    tangible_book_greater_than_price=tangible_book_greater_than_price,
                    operating_income_greater_than_market_cap=operating_income_greater_than_market_cap,
                    market_cap_less_than_working_capital=market_cap_less_than_working_capital,
                    shares_dropping_cagr_5pct=shares_dropping_cagr_5pct,
                    sort_by=form.sort_by.data,
                    sort_order=form.sort_order.data
                )
                result_count = len(companies) if companies else 0

            connection.close()

        except Exception as e:
            error = f"Error filtering companies: {str(e)}"
            if 'connection' in locals():
                connection.close()

    return render_template('company_screener.html',
                         form=form,
                         companies=companies,
                         result_count=result_count,
                         error=error)

@app.route('/admin/mark-company-seen/<int:company_id>', methods=['POST'])
def mark_company_seen(company_id):
    """Mark a company as seen"""
    try:
        connection = get_db_connection()
        cursor = connection.cursor()

        # Update the seen column to 1
        update_query = "UPDATE companies SET seen = 1 WHERE id = %s"
        cursor.execute(update_query, (company_id,))
        connection.commit()

        cursor.close()
        connection.close()

        return jsonify({'success': True, 'message': 'Company marked as seen'})

    except Exception as e:
        if 'connection' in locals():
            connection.close()
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/admin/get-available-dates', methods=['POST'])
def get_available_dates_ajax():
    """AJAX endpoint to get available dates for a company and period"""
    try:
        ticker = request.form.get('ticker')
        period = request.form.get('period')

        if not ticker or not period:
            return jsonify({'error': 'Ticker and period are required'}), 400

        connection = get_db_connection()
        company = Company.fetch_from_ticker(connection, ticker.upper())

        if not company:
            return jsonify({'error': 'Company not found'}), 404

        date_choices = get_available_dates(connection, company.id, period)
        connection.close()

        return jsonify({'dates': date_choices})

    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/admin/metrics', methods=['GET', 'POST'])
def admin_metrics():
    form = CompanySelectForm()
    metrics_data = None
    company = None
    error = None

    if form.validate_on_submit():
        try:
            connection = get_db_connection()

            # Fetch company by ticker
            company = Company.fetch_from_ticker(connection, form.ticker.data.upper())

            if company:
                # Fetch financial metrics for the company
                metrics_data = FinancialMetrics.fetch_all_for_company(connection, company.id)
            else:
                error = f"Company not found with ticker '{form.ticker.data.upper()}'"

            connection.close()

        except Exception as e:
            error = f"Error: {str(e)}"
            if 'connection' in locals():
                connection.close()

    return render_template('admin_metrics.html', form=form, metrics_data=metrics_data, company=company, error=error)

@app.route('/admin/metrics/<int:company_id>')
def company_metrics_detail(company_id):
    try:
        connection = get_db_connection()

        # Get company info
        company = Company.fetch_by_id(connection, company_id)
        if not company:
            flash('Company not found', 'error')
            return redirect(url_for('admin_metrics'))

        # Get all financial data
        metrics = FinancialMetrics.fetch_all_for_company(connection, company_id)
        balance_sheets = BalanceSheet.fetch_all_for_company(connection, company_id)
        income_statements = IncomeStatement.fetch_all_for_company(connection, company_id)
        cash_flow_statements = CashFlowStatement.fetch_all_for_company(connection, company_id)

        connection.close()

        return render_template('company_metrics_detail.html',
                             company=company,
                             metrics=metrics,
                             balance_sheets=balance_sheets,
                             income_statements=income_statements,
                             cash_flow_statements=cash_flow_statements)

    except Exception as e:
        flash(f"Error: {str(e)}", 'error')
        return redirect(url_for('admin_metrics'))

if __name__ == '__main__':
    port = int(os.getenv('FLASK_PORT', 5001))
    app.run(debug=True, host='0.0.0.0', port=port)
