from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session
from flask_wtf import FlaskForm
from wtforms import StringField, SelectField, SubmitField, DateField
from wtforms.validators import DataRequired, Optional
import mysql.connector
import os
import sys
import io
import numbers
from datetime import datetime
from dotenv import load_dotenv
from financial_statements_controller import FinancialStatementsController
from models.company import Company
from models.financial_metrics import FinancialMetrics
from models.balance_sheet import BalanceSheet
from models.income_statement import IncomeStatement
from models.cash_flow_statement import CashFlowStatement

# Load environment variables
load_dotenv()

app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('FLASK_SECRET_KEY', 'dev-secret-key-change-in-production')

# Custom logging class to capture print statements
class LogCapture:
    def __init__(self):
        self.logs = []
        self.original_stdout = sys.stdout
        self.string_buffer = io.StringIO()

    def start_capture(self):
        """Start capturing print statements"""
        self.logs = []
        self.string_buffer = io.StringIO()
        sys.stdout = self.string_buffer

    def stop_capture(self):
        """Stop capturing and return the captured logs"""
        sys.stdout = self.original_stdout
        captured_output = self.string_buffer.getvalue()
        self.string_buffer.close()

        # Split the captured output into lines and add timestamps
        lines = captured_output.strip().split('\n') if captured_output.strip() else []
        timestamped_logs = []

        for line in lines:
            if line.strip():  # Only add non-empty lines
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
        print(f"Deleted {cursor.rowcount} income statements")

        # Delete balance sheets
        delete_balance_sql = f"""
            DELETE FROM balance_sheets
            WHERE company_id = %s AND period = %s{date_filter}
        """
        cursor.execute(delete_balance_sql, (company_id, period))
        deleted_counts['balance_sheets'] = cursor.rowcount
        print(f"Deleted {cursor.rowcount} balance sheets")

        # Delete cash flow statements
        delete_cash_flow_sql = f"""
            DELETE FROM cash_flow_statements
            WHERE company_id = %s AND period = %s{date_filter}
        """
        cursor.execute(delete_cash_flow_sql, (company_id, period))
        deleted_counts['cash_flow_statements'] = cursor.rowcount
        print(f"Deleted {cursor.rowcount} cash flow statements")

        # Delete financial metrics
        delete_metrics_sql = f"""
            DELETE FROM financial_metrics
            WHERE company_id = %s AND period = %s{date_filter}
        """
        cursor.execute(delete_metrics_sql, (company_id, period))
        deleted_counts['financial_metrics'] = cursor.rowcount
        print(f"Deleted {cursor.rowcount} financial metrics")

        connection.commit()
        cursor.close()

        return deleted_counts

    except Exception as e:
        print(f"Error deleting financial statements: {e}")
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
        print(f"Error getting available dates: {e}")
        return [('', 'None')]

def get_consolidated_financial_data(connection, company_id, period, from_date=None, to_date=None):
    """
    Calculate consolidated financial data similar to the SQL query.
    Returns a list of dictionaries with calculated financial metrics.

    Args:
        connection: Database connection
        company_id: Company ID
        period: Period type ('annual' or 'quarter')
        from_date: Optional start date filter (datetime.date)
        to_date: Optional end date filter (datetime.date)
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

        # Create a dictionary to match data by fiscal date
        data_by_date = {}

        # Combine all data by fiscal date
        for is_data in income_statements:
            date = is_data.fiscal_date
            data_by_date[date] = {
                'income_statement': is_data,
                'balance_sheet': None,
                'cash_flow': None,
                'financial_metrics': None
            }

        for bs_data in balance_sheets:
            date = bs_data.fiscal_date
            if date in data_by_date:
                data_by_date[date]['balance_sheet'] = bs_data

        for cf_data in cash_flow_statements:
            date = cf_data.fiscal_date
            if date in data_by_date:
                data_by_date[date]['cash_flow'] = cf_data

        for fm_data in financial_metrics:
            date = fm_data.fiscal_date
            if date in data_by_date:
                data_by_date[date]['financial_metrics'] = fm_data

        # Calculate metrics for each date
        results = []
        temp_data = []
        for date, data in sorted(data_by_date.items()):
            # Apply date filtering if specified
            if from_date and date < from_date:
                continue
            if to_date and date > to_date:
                continue

            temp_data = data

            if all(data.values()):
                # Only include dates with all data
                result = calculate_financial_metrics(data, results)
                results.append(result)




        return results

    except Exception as e:
        print(f"Error calculating consolidated financial data: {e}")
        print(temp_data)
        return []

def calculate_financial_metrics(data, previous_results):
    """
    Calculate all financial metrics for a given date.
    """
    is_data = data['income_statement']
    bs_data = data['balance_sheet']
    cf_data = data['cash_flow']
    fm_data = data['financial_metrics']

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

    # Calculate growth rates
    revenue_growth_rate = None
    operating_income_growth_rate = None

    if previous_results:
        # Get raw numeric values from previous results (not formatted strings)
        prev_revenue_raw = previous_results[-1].get('_revenue_raw', 0)
        prev_operating_income_raw = previous_results[-1].get('_operating_income_raw', 0)

        print(f"DEBUG: Current revenue: {is_data.revenue} (type: {type(is_data.revenue)})")
        print(f"DEBUG: Previous revenue: {prev_revenue_raw} (type: {type(prev_revenue_raw)})")
        print(f"DEBUG: Current operating income: {is_data.operating_income} (type: {type(is_data.operating_income)})")
        print(f"DEBUG: Previous operating income: {prev_operating_income_raw} (type: {type(prev_operating_income_raw)})")

        if prev_revenue_raw and prev_revenue_raw != 0 and is_data.revenue:
            revenue_growth_rate = ((is_data.revenue - prev_revenue_raw) / prev_revenue_raw) * 100

        if prev_operating_income_raw and prev_operating_income_raw != 0 and is_data.operating_income:
            operating_income_growth_rate = ((is_data.operating_income - prev_operating_income_raw) / prev_operating_income_raw) * 100

    # Calculate all metrics
    result = {
        'Fiscal Date': is_data.fiscal_date.strftime('%Y-%m-%d'),
        # Store raw values for growth calculations
        '_revenue_raw': is_data.revenue,
        '_operating_income_raw': is_data.operating_income,
        # Formatted values for display
        'PE': fm_data.pe_ratio if fm_data.pe_ratio else "N/A",
        'Price': format_decimal(fm_data.market_cap / is_data.weighted_average_shs_out_dil if fm_data.market_cap and is_data.weighted_average_shs_out_dil else None),
        'Limit Price FCF DAxCapex': format_decimal((8 * (cf_data.operating_cash_flow - (abs(cf_data.depreciation_and_amortization or 0) + abs(cf_data.capital_expenditure or 0)) / 2)) / is_data.weighted_average_shs_out_dil if cf_data.operating_cash_flow and is_data.weighted_average_shs_out_dil else None),
        'Limit Price OI MCAP': format_decimal((fm_data.market_cap / is_data.weighted_average_shs_out_dil) * (7 / (fm_data.market_cap / is_data.operating_income)) if fm_data.market_cap and is_data.weighted_average_shs_out_dil and is_data.operating_income else None),
        'Limit Price OI EV': format_decimal((fm_data.market_cap / is_data.weighted_average_shs_out_dil) * (7 / (fm_data.enterprise_value / is_data.operating_income)) if fm_data.market_cap and is_data.weighted_average_shs_out_dil and is_data.operating_income else None),
        'Limit Market Cap MC/OI': format_large_number((fm_data.market_cap) * (7 / (fm_data.market_cap / is_data.operating_income)) if fm_data.market_cap and is_data.weighted_average_shs_out_dil and is_data.operating_income else None),
        'Limit Market Cap EV/OI': format_large_number((fm_data.market_cap) * (7 / (fm_data.enterprise_value / is_data.operating_income)) if fm_data.market_cap and is_data.weighted_average_shs_out_dil and is_data.operating_income else None),
        'MCAP/FCF <= 8': format_decimal(fm_data.market_cap / (cf_data.operating_cash_flow - abs(cf_data.capital_expenditure or 0)) if fm_data.market_cap and cf_data.operating_cash_flow else None),
        'EV/OI <= 7': format_decimal(fm_data.enterprise_value / is_data.operating_income if fm_data.enterprise_value and is_data.operating_income else None),
        'Market Cap': format_large_number(fm_data.market_cap),
        'Enterprise Value': format_large_number(fm_data.enterprise_value),
        'Revenue': format_large_number(is_data.revenue),
        'Operating Expenses': format_large_number(is_data.operating_expenses),
        'Gross Profit Ratio': f"{is_data.gross_profit_ratio * 100:.2f}%" if is_data.gross_profit_ratio else "N/A",
        'Operating Income Ratio': f"{is_data.operating_income_ratio * 100:.2f}%" if is_data.operating_income_ratio else "N/A",
        'Revenue Growth Rate': f"{revenue_growth_rate:.2f}%" if revenue_growth_rate is not None else "N/A",
        'ROE': f"{fm_data.return_on_equity * 100:.2f}%" if fm_data.return_on_equity else "N/A",
        'ROA': f"{fm_data.return_on_tangible_assets * 100:.2f}%" if fm_data.return_on_tangible_assets else "N/A",
        'ROCE': format_percentage(is_data.operating_income / (bs_data.total_assets - bs_data.total_current_liabilities) * 100) if is_data.operating_income and bs_data.total_assets and bs_data.total_current_liabilities else "N/A",
        'FCFROCE D&A & capex': format_percentage((cf_data.operating_cash_flow - (abs(cf_data.depreciation_and_amortization or 0) + abs(cf_data.capital_expenditure or 0)) / 2) / (bs_data.total_assets - bs_data.total_current_liabilities) * 100) if cf_data.operating_cash_flow and bs_data.total_assets and bs_data.total_current_liabilities else "N/A",
        'Operating Income': format_large_number(is_data.operating_income),
        'Net Income': format_large_number(is_data.net_income),
        'Ramy FCF D&A': format_large_number(cf_data.operating_cash_flow - abs(cf_data.depreciation_and_amortization or 0)),
        'Ramy FCF Capex': format_large_number(cf_data.operating_cash_flow - abs(cf_data.capital_expenditure or 0)),
        'Goodwill': format_large_number(bs_data.goodwill),
        'Capex': format_large_number(cf_data.capital_expenditure),
        'D&A': format_large_number(cf_data.depreciation_and_amortization),
        'Retained Earnings': format_large_number(bs_data.retained_earnings),
        'Cap Empl': format_large_number(bs_data.total_assets - bs_data.total_current_liabilities),
        'Total Assets': format_large_number(bs_data.total_assets),
        'Current Assets': format_large_number(bs_data.total_current_assets),
        'Current Liab': format_large_number(bs_data.total_current_liabilities),
        'Long Term Debt': format_large_number(bs_data.long_term_debt),
        'Total Liab': format_large_number(bs_data.total_liabilities),
        'Oper Inc. growth rate': f"{operating_income_growth_rate:.2f}%" if operating_income_growth_rate is not None else "N/A",
        'Operating Exp': format_large_number(is_data.operating_expenses),
        'Dividend Paid': format_large_number(cf_data.dividends_paid),
        'Operating Cash Flow': format_large_number(cf_data.operating_cash_flow),
        'Tangible Book Per Share': fm_data.tangible_book_value_per_share if fm_data.tangible_book_value_per_share else "N/A",
        'Cash & Invest': format_large_number(bs_data.cash_and_short_term_investments),
        'Cash & Equivalents': format_large_number(bs_data.cash_and_cash_equivalents),
        'Net Cash per Share': format_decimal((bs_data.cash_and_short_term_investments - bs_data.total_liabilities) / is_data.weighted_average_shs_out_dil if bs_data.cash_and_short_term_investments and bs_data.total_liabilities and is_data.weighted_average_shs_out_dil else None),
        'FCF Yield': f"{fm_data.free_cash_flow_yield * 100:.2f}%" if fm_data.free_cash_flow_yield else "N/A",
        'Shares Outstanding': format_large_number(is_data.weighted_average_shs_out_dil),
        'DE Ratio': fm_data.debt_to_equity if fm_data.debt_to_equity else "N/A",
        'Interest Coverage': fm_data.interest_coverage if fm_data.interest_coverage else "N/A",
        'Interest Expense': format_large_number(is_data.interest_expense),
        'Liabilities to Equity': format_decimal(bs_data.total_liabilities / bs_data.total_equity if bs_data.total_liabilities and bs_data.total_equity else None),
        'WACC': f"{bs_data.wacc * 100:.2f}%" if bs_data.wacc else "N/A"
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
    submit = SubmitField('View Consolidated Analysis')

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
            print(f"Error populating date choices: {e}")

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
            print(f"Error populating date choices: {e}")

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

                # Fetch all financial data for the company and period with date filtering
                analysis_data = get_consolidated_financial_data(
                    connection,
                    company.id,
                    form.period.data,
                    from_date,
                    to_date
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
