from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session
from flask_wtf import FlaskForm
from wtforms import StringField, SelectField, SubmitField
from wtforms.validators import DataRequired
import mysql.connector
import os
import sys
import io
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
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'dev-secret-key-change-in-production')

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

class CompanySelectForm(FlaskForm):
    ticker = StringField('Ticker Symbol', validators=[DataRequired()])
    submit = SubmitField('View Metrics')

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
