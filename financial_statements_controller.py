from models.balance_sheet import BalanceSheet
from models.cash_flow_statement import CashFlowStatement
from models.company import Company
from datetime import datetime
from models.financial_metrics import FinancialMetrics
from financial_modeling_prep_api import FinancialModelingPrepAPI
from models.income_statement import IncomeStatement
import logging
from mysql.connector.connection import MySQLConnection
import pandas as pd
from typing import Optional

# Get logger for this module
logger = logging.getLogger(__name__)

class FinancialStatementsController():

    # Create a company record for the supplied ticker.
    @classmethod
    def create_company(
        cls,
        connection: MySQLConnection,
        ticker: str,
        api_key: str
    )->Optional['Company']:

        company = None

        # Using the ticker, get the company's profile from the financial modeling prep's API.
        company_profile = FinancialModelingPrepAPI.get_company_profile(api_key=api_key, ticker=ticker)

        # If the company profile was found...
        if company_profile is not None:

            # Handle exchange field - use exchangeShortName as fallback if exchange is None
            exchange = company_profile.get('exchange')
            if not exchange or len(str(exchange).strip()) == 0:
                # Fallback to exchangeShortName if exchange is missing
                exchange = company_profile.get('exchangeShortName', '')

            # Confirm that all the required fields are present.
            required_fields_valid = True
            for required_field in Company.FMP_REQUIRED_FIELDS:
                field_value = company_profile.get(required_field)
                # Special handling for 'exchange' field - use fallback value
                if required_field == 'exchange':
                    field_value = exchange

                if field_value is None or len(str(field_value).strip()) == 0:
                    logging.warning(f'The required field "{required_field}" is either missing or not valid for the company:')
                    logging.debug(f"Company profile: {company_profile}")
                    required_fields_valid = False
                    break

            # If the required fields are set and valid...
            if required_fields_valid:

                # Insert the company record into the DB.
                company = Company(
                    name = company_profile['companyName'],
                    ticker = company_profile['symbol'],
                    market_cap = company_profile['mktCap'] if 'mktCap' in company_profile and isinstance(company_profile['mktCap'], int) and company_profile['mktCap'] > 0 else None,
                    currency = company_profile['currency'] if 'currency' in company_profile and isinstance(company_profile['currency'], str) and len(company_profile['currency']) > 0 else None,
                    industry = company_profile['industry'] if 'industry' in company_profile and isinstance(company_profile['industry'], str) and len(company_profile['industry']) > 0 else None,
                    description = company_profile['description'] if 'description' in company_profile and isinstance(company_profile['description'], str) and len(company_profile['description']) > 0 else None,
                    stock_exchange = exchange,
                    stock_exchange_short_name = company_profile['exchangeShortName'],
                    full_time_employees = int(company_profile['fullTimeEmployees']) if 'fullTimeEmployees' in company_profile and company_profile['fullTimeEmployees'] is not None and company_profile['fullTimeEmployees'].isdigit() and int(company_profile['fullTimeEmployees']) > 0 else None
                )
                company.insert_into_db(connection)
                logging.info(f"Created new company: {company.ticker}")

        # Return the created company.
        return company

    # Create all the missing balance sheets records made available from the financial modeling prep API.
    @classmethod
    def create_balance_sheets(
        cls,
        connection: MySQLConnection,
        api_key: str,
        company: Company,
        period: str
    ):

        # Request the pre-existing balance sheets.
        fmp_balance_sheets = FinancialModelingPrepAPI.get_balance_sheets(api_key=api_key, ticker=company.ticker, period=period )
        fmp_balance_sheets = sorted(fmp_balance_sheets, key=lambda x: x['date'])

        # Get the dates of the balance sheets that already exist.
        company_existing_fiscal_dates = BalanceSheet.fetch_fiscal_dates_for_company_and_period(
            connection=connection,
            company_id=company.id,
            period=period
        )

        fmp_new_balance_sheets = cls.filter_new_records(fmp_balance_sheets, company_existing_fiscal_dates)
        if len(fmp_new_balance_sheets) <= 0:
            logging.info(f"No new {period} balance sheets to create for ticker '{company.ticker}'.")
            return None

        # For each of the fmp_balance_sheet records...
        for fmp_balance_sheet in fmp_new_balance_sheets:

            # Create a balance sheet object from the fmp balance sheet object.
            balance_sheet = cls.create_balance_sheet(
                api_key,
                company,
                period,
                fmp_balance_sheet
            )
            if isinstance(balance_sheet, BalanceSheet):
                balance_sheet.insert_into_db(connection)
                logging.info(f"Created balance sheet for ticker {company.ticker} and fiscal date {fmp_balance_sheet.get('date')}")

    # Create a balance sheet object from the supplied financial modeling prep balance sheet object, and other parameters.
    @classmethod
    def create_balance_sheet(
        cls,
        api_key: str,
        company: Company,
        period: str,
        fmp_balance_sheet: object
        )->Optional['BalanceSheet']:

        # Confirm that all the required fields are present.
        required_fields_valid = True
        for required_field in BalanceSheet.FMP_REQUIRED_FIELDS:
            if required_field not in fmp_balance_sheet or fmp_balance_sheet[required_field] is None:
                logging.warning(f'The required field "{required_field}" is either missing or not valid for the balance sheet:')
                logging.debug(f"Balance sheet data: {fmp_balance_sheet}")
                required_fields_valid = False

        if not required_fields_valid:
            return None

        # Get the year of the fmp income statement.
        fmp_balance_sheet_datetime = datetime.strptime(fmp_balance_sheet.get('date'), '%Y-%m-%d')
        wacc = cls.get_wacc(api_key, company.ticker, fmp_balance_sheet_datetime.year)

        # Create a balance sheet.
        return BalanceSheet(
            company_id=company.id,
            currency=fmp_balance_sheet.get('reportedCurrency') or 'USD',
            period=period,
            fiscal_date=fmp_balance_sheet_datetime.date(),
            total_current_assets=int(fmp_balance_sheet.get('totalCurrentAssets')),
            property_plant_equipment_net=int(fmp_balance_sheet.get('propertyPlantEquipmentNet')),
            total_non_current_assets=int(fmp_balance_sheet.get('totalNonCurrentAssets')),
            total_assets=int(fmp_balance_sheet.get('totalAssets')),
            total_current_liabilities=int(fmp_balance_sheet.get('totalCurrentLiabilities')),
            total_liabilities=int(fmp_balance_sheet.get('totalLiabilities')),
            common_stock=int(fmp_balance_sheet.get('commonStock')),
            total_stockholders_equity=int(fmp_balance_sheet.get('totalStockholdersEquity')),
            # all above fields are required
            wacc=wacc,
            cash_and_cash_equivalents=cls.int_or_none(fmp_balance_sheet.get('cashAndCashEquivalents')),
            short_term_investments=cls.int_or_none(fmp_balance_sheet.get('shortTermInvestments')),
            cash_and_short_term_investments=cls.int_or_none(fmp_balance_sheet.get('cashAndShortTermInvestments')),
            net_receivables=cls.int_or_none(fmp_balance_sheet.get('netReceivables')),
            inventory=cls.int_or_none(fmp_balance_sheet.get('inventory')),
            other_current_assets=cls.int_or_none(fmp_balance_sheet.get('otherCurrentAssets')),
            goodwill=cls.int_or_none(fmp_balance_sheet.get('goodwill')),
            intangible_assets=cls.int_or_none(fmp_balance_sheet.get('intangibleAssets')),
            goodwill_and_intangible_assets=cls.int_or_none(fmp_balance_sheet.get('goodwillAndIntangibleAssets')),
            long_term_investments=cls.int_or_none(fmp_balance_sheet.get('longTermInvestments')),
            tax_assets=cls.int_or_none(fmp_balance_sheet.get('taxAssets')),
            other_non_current_assets=cls.int_or_none(fmp_balance_sheet.get('otherNonCurrentAssets')),
            other_assets=cls.int_or_none(fmp_balance_sheet.get('otherAssets')),
            account_payables=cls.int_or_none(fmp_balance_sheet.get('accountPayables')),
            short_term_debt=cls.int_or_none(fmp_balance_sheet.get('shortTermDebt')),
            tax_payables=cls.int_or_none(fmp_balance_sheet.get('taxPayables')),
            deferred_revenue=cls.int_or_none(fmp_balance_sheet.get('deferredRevenue')),
            other_current_liabilities=cls.int_or_none(fmp_balance_sheet.get('otherCurrentLiabilities')),
            long_term_debt=cls.int_or_none(fmp_balance_sheet.get('longTermDebt')),
            deferred_revenue_non_current=cls.int_or_none(fmp_balance_sheet.get('deferredRevenueNonCurrent')),
            deferred_tax_liabilities_non_current=cls.int_or_none(fmp_balance_sheet.get('deferredTaxLiabilitiesNonCurrent')),
            other_non_current_liabilities=cls.int_or_none(fmp_balance_sheet.get('otherNonCurrentLiabilities')),
            total_non_current_liabilities=cls.int_or_none(fmp_balance_sheet.get('totalNonCurrentLiabilities')),
            other_liabilities=cls.int_or_none(fmp_balance_sheet.get('otherLiabilities')),
            capital_lease_obligations=cls.int_or_none(fmp_balance_sheet.get('capitalLeaseObligations')),
            preferred_stock=cls.int_or_none(fmp_balance_sheet.get('preferredStock')),
            retained_earnings=cls.int_or_none(fmp_balance_sheet.get('retainedEarnings')),
            accumulated_other_comprehensive_income_loss=cls.int_or_none(fmp_balance_sheet.get('accumulatedOtherComprehensiveIncomeLoss')),
            othertotal_stockholders_equity=cls.int_or_none(fmp_balance_sheet.get('othertotalStockholdersEquity')),
            total_equity=cls.int_or_none(fmp_balance_sheet.get('totalEquity')),
            total_liabilities_and_stockholders_equity=cls.int_or_none(fmp_balance_sheet.get('totalLiabilitiesAndStockholdersEquity')),
            minority_interest=cls.int_or_none(fmp_balance_sheet.get('minorityInterest')),
            total_liabilities_and_total_equity=cls.int_or_none(fmp_balance_sheet.get('totalLiabilitiesAndTotalEquity')),
            total_investments=cls.int_or_none(fmp_balance_sheet.get('totalInvestments')),
            total_debt=cls.int_or_none(fmp_balance_sheet.get('totalDebt')),
            net_debt=cls.int_or_none(fmp_balance_sheet.get('netDebt'))
        )

    # Create all the missing cash flow statement records made available from the financial modeling prep API.
    @classmethod
    def create_cash_flow_statements(
        cls,
        connection: MySQLConnection,
        api_key: str,
        company: Company,
        period: str
    ):
        # Get the cash flow statements.
        fmp_cash_flow_statements = FinancialModelingPrepAPI.get_cash_flow_statements(api_key=api_key, ticker=company.ticker, period=period )
        fmp_cash_flow_statements = sorted(fmp_cash_flow_statements, key=lambda x: x['date'])

        # Get the fiscal dates that already exists for the income statements period.
        company_existing_fiscal_dates = CashFlowStatement.fetch_fiscal_dates_for_company_and_period(
            connection=connection,
            company_id=company.id,
            period=period
        )

        # Get only the fmp cash flow statements that do not exist in our records.
        fmp_new_cash_flow_statements = cls.filter_new_records(fmp_cash_flow_statements, company_existing_fiscal_dates)

        if len(fmp_new_cash_flow_statements) <= 0:
            logging.info(f"No new {period} cash flow statements to create for ticker '{company.ticker}'.")
            return None

        # For each of the fmp_cash_flow_statements records...
        for fmp_cash_flow_statement in fmp_new_cash_flow_statements:

            cash_flow_statement = cls.create_cash_flow_statement(
                period,
                company.id,
                fmp_cash_flow_statement
            )

            if isinstance(cash_flow_statement, CashFlowStatement):
                cash_flow_statement.insert_into_db(connection)
                logging.info(f"Created cash flow statement for ticker {company.ticker} and fiscal date {fmp_cash_flow_statement.get('date')}")

    # Create a cash flow statement record for the provided company, from the financial modeling prep cash flow statement object.
    @classmethod
    def create_cash_flow_statement(
        cls,
        period: str,
        company_id: int,
        fmp_cash_flow_statement: object
    )->Optional['CashFlowStatement']:

        # Confirm that all the required fields are present.
        required_fields_valid = True
        for required_field in CashFlowStatement.FMP_REQUIRED_FIELDS:
            if required_field not in fmp_cash_flow_statement or fmp_cash_flow_statement[required_field] is None:
                logging.warning(f'The required field "{required_field}" is either missing or not valid for the cash flow statement:')
                logging.debug(f"Cash flow statement data: {fmp_cash_flow_statement}")
                required_fields_valid = False

        if not required_fields_valid:
            return None

        # Get the year of the fmp income statement.
        fmp_cash_flow_statement_datetime = datetime.strptime(fmp_cash_flow_statement.get('date'), '%Y-%m-%d')

        # Create an cash_flow_statements model object.
        return CashFlowStatement(
            company_id=company_id,
            currency=fmp_cash_flow_statement.get('reportedCurrency') or 'USD',
            period=period ,
            fiscal_date=fmp_cash_flow_statement_datetime.date(),
            net_income=cls.int_or_none(fmp_cash_flow_statement.get('netIncome')),
            operating_cash_flow=cls.int_or_none(fmp_cash_flow_statement.get('operatingCashFlow')),
            capital_expenditure=cls.int_or_none(fmp_cash_flow_statement.get('capitalExpenditure')),
            free_cash_flow=cls.int_or_none(fmp_cash_flow_statement.get('freeCashFlow')),
            # all above fields are required
            depreciation_and_amortization=int(fmp_cash_flow_statement.get('depreciationAndAmortization')),
            deferred_income_tax=cls.int_or_none(fmp_cash_flow_statement.get('deferredIncomeTax')),
            stock_based_compensation=cls.int_or_none(fmp_cash_flow_statement.get('stockBasedCompensation')),
            change_in_working_capital=cls.int_or_none(fmp_cash_flow_statement.get('changeInWorkingCapital')),
            accounts_receivables=cls.int_or_none(fmp_cash_flow_statement.get('accountsReceivables')),
            inventory=cls.int_or_none(fmp_cash_flow_statement.get('inventory')),
            accounts_payables=cls.int_or_none(fmp_cash_flow_statement.get('accountsPayables')),
            other_working_capital=cls.int_or_none(fmp_cash_flow_statement.get('otherWorkingCapital')),
            other_non_cash_items=cls.int_or_none(fmp_cash_flow_statement.get('otherNonCashItems')),
            net_cash_provided_by_operating_activities=cls.int_or_none(fmp_cash_flow_statement.get('netCashProvidedByOperatingActivities')),
            investments_in_property_plant_and_equipment=cls.int_or_none(fmp_cash_flow_statement.get('investmentsInPropertyPlantAndEquipment')),
            acquisitions_net=cls.int_or_none(fmp_cash_flow_statement.get('acquisitionsNet')),
            purchases_of_investments=cls.int_or_none(fmp_cash_flow_statement.get('purchasesOfInvestments')),
            sales_maturities_of_investments=cls.int_or_none(fmp_cash_flow_statement.get('salesMaturitiesOfInvestments')),
            other_investing_activites=cls.int_or_none(fmp_cash_flow_statement.get('otherInvestingActivites')),
            net_cash_used_for_investing_activites=cls.int_or_none(fmp_cash_flow_statement.get('netCashUsedForInvestingActivites')),
            debt_repayment=cls.int_or_none(fmp_cash_flow_statement.get('debtRepayment')),
            common_stock_issued=cls.int_or_none(fmp_cash_flow_statement.get('commonStockIssued')),
            common_stock_repurchased=cls.int_or_none(fmp_cash_flow_statement.get('commonStockRepurchased')),
            dividends_paid=cls.int_or_none(fmp_cash_flow_statement.get('dividendsPaid')),
            other_financing_activites=cls.int_or_none(fmp_cash_flow_statement.get('otherFinancingActivites')),
            net_cash_used_provided_by_financing_activities=cls.int_or_none(fmp_cash_flow_statement.get('netCashUsedProvidedByFinancingActivities')),
            effect_of_forex_changes_on_cash=cls.int_or_none(fmp_cash_flow_statement.get('effectOfForexChangesOnCash')),
            net_change_in_cash=cls.int_or_none(fmp_cash_flow_statement.get('netChangeInCash')),
            cash_at_end_of_period=cls.int_or_none(fmp_cash_flow_statement.get('cashAtEndOfPeriod')),
            cash_at_beginning_of_period=cls.int_or_none(fmp_cash_flow_statement.get('cashAtBeginningOfPeriod')),
        )

    # Create all the missing financial metric statement records made available from the financial modeling prep API.
    @classmethod
    def create_financial_metrics_statements(
        cls,
        connection: MySQLConnection,
        api_key: str,
        company: Company,
        period: str
    ):
        # Get the financial metrics statements.
        fmp_financial_metrics = FinancialModelingPrepAPI.get_key_metrics(api_key=api_key, ticker=company.ticker, period=period )
        fmp_financial_metrics = sorted(fmp_financial_metrics, key=lambda x: x['date'])

        # Get the fiscal dates that already exists for the income statements period.
        company_existing_fiscal_dates = FinancialMetrics.fetch_fiscal_dates_for_company_and_period(
            connection=connection,
            company_id=company.id,
            period=period
        )

        # Get only the fmp financial metrics statements that do not exist in our records.
        fmp_new_financial_metrics_statements = cls.filter_new_records(fmp_financial_metrics, company_existing_fiscal_dates)

        if len(fmp_new_financial_metrics_statements) <= 0:
            logging.info(f"No new {period} financial metrics statements to create for ticker '{company.ticker}'.")
            return None

        # For each of the fmp_financial_metrics records...
        for fmp_financial_metrics_statement in fmp_new_financial_metrics_statements:

            # Create a financial metrics record for the fmp object.
            financial_metrics = cls.create_financial_metrics_statement(
                period,
                company.id,
                fmp_financial_metrics_statement
            )

            if isinstance(financial_metrics, FinancialMetrics):
                financial_metrics.insert_into_db(connection)
                logging.info(f"Created financial metrics for ticker {company.ticker} and fiscal date {fmp_financial_metrics_statement.get('date')}")

    # Create a financial metrics statement for the company using the financial modeling prep's financial metric statement object.
    @classmethod
    def create_financial_metrics_statement(
        cls,
        period: str,
        company_id: int,
        fmp_financial_metric_statement: object
    )->FinancialMetrics:

        # Get the financial metric statement datetime object.
        fmp_financial_metrics_datetime = datetime.strptime(fmp_financial_metric_statement.get('date'), '%Y-%m-%d')

        # Create a financial metric model object.
        return FinancialMetrics(
            company_id=company_id,
            period=period,
            fiscal_date=fmp_financial_metrics_datetime.date(),
            revenue_per_share=cls.float_or_none(fmp_financial_metric_statement.get('revenuePerShare')),
            net_income_per_share=cls.float_or_none(fmp_financial_metric_statement.get('netIncomePerShare')),
            operating_cash_flow_per_share=cls.float_or_none(fmp_financial_metric_statement.get('operatingCashFlowPerShare')),
            free_cash_flow_per_share=cls.float_or_none(fmp_financial_metric_statement.get('freeCashFlowPerShare')),
            cash_per_share=cls.float_or_none(fmp_financial_metric_statement.get('cashPerShare')),
            book_value_per_share=cls.float_or_none(fmp_financial_metric_statement.get('bookValuePerShare')),
            tangible_book_value_per_share=cls.float_or_none(fmp_financial_metric_statement.get('tangibleBookValuePerShare')),
            shareholders_equity_per_share=cls.float_or_none(fmp_financial_metric_statement.get('shareholdersEquityPerShare')),
            interest_debt_per_share=cls.float_or_none(fmp_financial_metric_statement.get('interestDebtPerShare')),
            market_cap=cls.int_or_none(fmp_financial_metric_statement.get('marketCap')),
            enterprise_value=cls.int_or_none(fmp_financial_metric_statement.get('enterpriseValue')),
            pe_ratio=cls.float_or_none(fmp_financial_metric_statement.get('peRatio')),
            price_to_sales_ratio=cls.float_or_none(fmp_financial_metric_statement.get('priceToSalesRatio')),
            pocfratio=cls.float_or_none(fmp_financial_metric_statement.get('pocfratio')),
            pfcf_ratio=cls.float_or_none(fmp_financial_metric_statement.get('pfcfRatio')),
            pb_ratio=cls.float_or_none(fmp_financial_metric_statement.get('pbRatio')),
            ptb_ratio=cls.float_or_none(fmp_financial_metric_statement.get('ptbRatio')),
            ev_to_sales=cls.float_or_none(fmp_financial_metric_statement.get('evToSales')),
            enterprise_value_over_ebitda=cls.float_or_none(fmp_financial_metric_statement.get('enterpriseValueOverEbitda')),
            ev_to_operating_cash_flow=cls.float_or_none(fmp_financial_metric_statement.get('evToOperatingCashFlow')),
            ev_to_free_cash_flow=cls.float_or_none(fmp_financial_metric_statement.get('evToFreeCashFlow')),
            earnings_yield=cls.float_or_none(fmp_financial_metric_statement.get('earningsYield')),
            free_cash_flow_yield=cls.float_or_none(fmp_financial_metric_statement.get('freeCashFlowYield')),
            debt_to_equity=cls.float_or_none(fmp_financial_metric_statement.get('debtToEquity')),
            debt_to_assets=cls.float_or_none(fmp_financial_metric_statement.get('debtToAssets')),
            net_debt_to_ebitda=cls.float_or_none(fmp_financial_metric_statement.get('netDebtToEbitda')),
            current_ratio=cls.float_or_none(fmp_financial_metric_statement.get('currentRatio')),
            interest_coverage=cls.float_or_none(fmp_financial_metric_statement.get('interestCoverage')),
            income_quality=cls.float_or_none(fmp_financial_metric_statement.get('incomeQuality')),
            dividend_yield=cls.float_or_none(fmp_financial_metric_statement.get('dividendYield')),
            payout_ratio=cls.float_or_none(fmp_financial_metric_statement.get('payoutRatio')),
            sales_general_and_administrative_to_revenue=cls.float_or_none(fmp_financial_metric_statement.get('salesGeneralAndAdministrativeToRevenue')),
            research_and_ddevelopement_to_revenue=cls.float_or_none(fmp_financial_metric_statement.get('researchAndDdevelopementToRevenue')),
            intangibles_to_total_assets=cls.float_or_none(fmp_financial_metric_statement.get('intangiblesToTotalAssets')),
            capex_to_operating_cash_flow=cls.float_or_none(fmp_financial_metric_statement.get('capexToOperatingCashFlow')),
            capex_to_revenue=cls.float_or_none(fmp_financial_metric_statement.get('capexToRevenue')),
            capex_to_depreciation=cls.float_or_none(fmp_financial_metric_statement.get('capexToDepreciation')),
            stock_based_compensation_to_revenue=cls.float_or_none(fmp_financial_metric_statement.get('stockBasedCompensationToRevenue')),
            graham_number=cls.float_or_none(fmp_financial_metric_statement.get('grahamNumber')),
            return_on_invested_capital=cls.float_or_none(fmp_financial_metric_statement.get('roic')),
            return_on_tangible_assets=cls.float_or_none(fmp_financial_metric_statement.get('returnOnTangibleAssets')),
            return_on_equity=cls.float_or_none(fmp_financial_metric_statement.get('roe')),
            graham_net_net=cls.float_or_none(fmp_financial_metric_statement.get('grahamNetNet')),
            working_capital=cls.int_or_none(fmp_financial_metric_statement.get('workingCapital')),
            tangible_asset_value=cls.int_or_none(fmp_financial_metric_statement.get('tangibleAssetValue')),
            net_current_asset_value=cls.int_or_none(fmp_financial_metric_statement.get('netCurrentAssetValue')),
            invested_capital=cls.int_or_none(fmp_financial_metric_statement.get('investedCapital')),
            average_receivables=cls.int_or_none(fmp_financial_metric_statement.get('averageReceivables')),
            average_payables=cls.int_or_none(fmp_financial_metric_statement.get('averagePayables')),
            average_inventory=cls.int_or_none(fmp_financial_metric_statement.get('averageInventory')),
            days_sales_outstanding=cls.float_or_none(fmp_financial_metric_statement.get('daysSalesOutstanding')),
            days_payables_outstanding=cls.float_or_none(fmp_financial_metric_statement.get('daysPayablesOutstanding')),
            days_of_inventory_on_hand=cls.float_or_none(fmp_financial_metric_statement.get('daysOfInventoryOnHand')),
            receivables_turnover=cls.int_or_none(fmp_financial_metric_statement.get('receivablesTurnover')),
            payables_turnover=cls.int_or_none(fmp_financial_metric_statement.get('payablesTurnover')),
            inventory_turnover=cls.int_or_none(fmp_financial_metric_statement.get('inventoryTurnover')),
            capex_per_share=cls.float_or_none(fmp_financial_metric_statement.get('capexPerShare')),
        )

    # Create all the missing income statement records made available from the financial modeling prep API.
    @classmethod
    def create_income_statements(
        cls,
        connection: MySQLConnection,
        api_key: str,
        company: Company,
        period: str
    ):
        # Get the financial modeling prep income statements that are missing from our records.
        fmp_income_statements = FinancialModelingPrepAPI.get_income_statements(api_key=api_key, ticker=company.ticker, period=period)
        fmp_income_statements = sorted(fmp_income_statements, key=lambda x: x['date'])
        company_existing_fiscal_dates = IncomeStatement.fetch_fiscal_dates_for_company_and_period(
            connection=connection,
            company_id=company.id,
            period=period
        )
        fmp_new_income_statements = cls.filter_new_records(fmp_income_statements, company_existing_fiscal_dates)

        if len(fmp_new_income_statements) <= 0:
            logging.info(f"No new {period} income statements to create for ticker '{company.ticker}'.")
            return None

        # For each of the fmp_income_statement records...
        for fmp_income_statement in fmp_new_income_statements:
            income_statement = cls.create_income_statement(
                period,
                company.id,
                fmp_income_statement
            )
            if isinstance(income_statement, IncomeStatement):
                income_statement.insert_into_db(connection)
                logging.info(f"Created income statement for ticker {company.ticker} and fiscal date {fmp_income_statement.get('date')}")

    # Create an income statement for the company using the financial modeling prep's income statement object.
    @classmethod
    def create_income_statement(
        cls,
        period: str,
        company_id: int,
        fmp_income_statement: object
    )->Optional['IncomeStatement']:

        # Confirm that all the required fields are present.
        required_fields_valid = True
        for required_field in IncomeStatement.FMP_REQUIRED_FIELDS:
            if required_field not in fmp_income_statement or fmp_income_statement[required_field] is None:
                logging.warning(f'The required field "{required_field}" is either missing or not valid for the income statement:')
                logging.debug(f"Income statement data: {fmp_income_statement}")
                required_fields_valid = False

        if not required_fields_valid:
            return None

        # Get the year of the fmp income statement.
        fmp_income_statement_datetime = datetime.strptime(fmp_income_statement.get('date'), '%Y-%m-%d')

        return IncomeStatement(
            company_id=company_id,
            currency=fmp_income_statement.get('reportedCurrency') or 'USD',
            period=period,
            fiscal_date=fmp_income_statement_datetime.date(),
            revenue=int(fmp_income_statement.get('revenue')),
            cost_of_revenue=int(fmp_income_statement.get('costOfRevenue')),
            gross_profit=int(fmp_income_statement.get('grossProfit')),
            gross_profit_ratio=cls.float_or_none(fmp_income_statement.get('grossProfitRatio')),
            research_and_development_expenses=cls.int_or_none(fmp_income_statement.get('researchAndDevelopmentExpenses')),
            general_and_administrative_expenses=cls.int_or_none(fmp_income_statement.get('generalAndAdministrativeExpenses')),
            selling_and_marketing_expenses=cls.int_or_none(fmp_income_statement.get('sellingAndMarketingExpenses')),
            selling_general_and_administrative_expenses=cls.int_or_none(fmp_income_statement.get('sellingGeneralAndAdministrativeExpenses')),
            other_expenses=cls.int_or_none(fmp_income_statement.get('otherExpenses')),
            operating_expenses=cls.int_or_none(fmp_income_statement.get('operatingExpenses')),
            cost_and_expenses=cls.int_or_none(fmp_income_statement.get('costAndExpenses')),
            interest_income=cls.int_or_none(fmp_income_statement.get('interestIncome')),
            interest_expense=cls.int_or_none(fmp_income_statement.get('interestExpense')),
            depreciation_and_amortization=cls.int_or_none(fmp_income_statement.get('depreciationAndAmortization')),
            ebitda=cls.int_or_none(fmp_income_statement.get('ebitda')),
            ebitda_ratio=cls.float_or_none(fmp_income_statement.get('ebitdaratio')),
            operating_income=cls.int_or_none(fmp_income_statement.get('operatingIncome')),
            operating_income_ratio=cls.float_or_none(fmp_income_statement.get('operatingIncomeRatio')),
            total_other_income_expenses_net=cls.int_or_none(fmp_income_statement.get('totalOtherIncomeExpensesNet')),
            income_before_tax=cls.int_or_none(fmp_income_statement.get('incomeBeforeTax')),
            income_before_tax_ratio=cls.float_or_none(fmp_income_statement.get('incomeBeforeTaxRatio')),
            income_tax_expense=cls.int_or_none(fmp_income_statement.get('incomeTaxExpense')),
            net_income=cls.int_or_none(fmp_income_statement.get('netIncome')),
            net_income_ratio=cls.float_or_none(fmp_income_statement.get('netIncomeRatio')),
            eps_diluted=cls.float_or_none(fmp_income_statement.get('epsdiluted')),
            weighted_average_shs_out_dil=int(fmp_income_statement.get('weightedAverageShsOutDil'))
        )

    # Create all of the financial statements for the company with the provided ticker.
    @classmethod
    def create_all_financial_statements(
        cls,
        connection: MySQLConnection,
        api_key: str,
        company: Company,
        period: str
    ):
        cls.create_balance_sheets(
            connection,
            api_key,
            company,
            period
        )
        cls.create_cash_flow_statements(
            connection,
            api_key,
            company,
            period
        )
        cls.create_financial_metrics_statements(
            connection,
            api_key,
            company,
            period
        )
        cls.create_income_statements(
            connection,
            api_key,
            company,
            period
        )

    # Gets the WACC for the company with the given @ticker during a @year.
    @staticmethod
    def get_wacc(api_key: str, ticker: str, year: int)->Optional[float]:

        dcf = FinancialModelingPrepAPI.get_advanced_dcf(api_key=api_key, ticker=ticker)
        if len(dcf) <= 0:
            return None

        # Get the dcf object for the company, and order it by the year.
        wacc = None
        dcf = pd.DataFrame(dcf)
        dcf = dcf.sort_values(by='year', ascending=True)
        dcf['year'] = dcf['year'].astype(int)
        dcf.set_index('year', inplace=True)

        # Get the WACC for the year.
        if year in dcf.index:
            wacc = dcf.loc[year]['wacc']
            wacc = FinancialStatementsController.float_or_none(wacc)

        return wacc

    @staticmethod
    def filter_new_records(json_objects, existing_fiscal_dates):
        # Filter out that already exist in the database
        return [
            obj for obj in json_objects
            if obj['date'] not in existing_fiscal_dates
        ]

    @staticmethod
    def int_or_none(value):
        # Attempt to convert the value to an int
        try:
            return int(value)
        # If conversion fails, return None
        except (ValueError, TypeError):
            return None

    @staticmethod
    def float_or_none(value):
        # Attempt to convert the value to a float
        try:
            return float(value)
        # If conversion fails, return None
        except (ValueError, TypeError):
            return None
