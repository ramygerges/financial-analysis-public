"""
VERBATIM copy of the original app.py's `safe_multiply` and
`calculate_financial_metrics` (as of commit 725b34b, the tip of `main`),
extracted with only its imports adjusted so it can run standalone.

This is a REFERENCE IMPLEMENTATION used solely by
tests/test_consolidated_analysis.py to prove the rewritten engine in
app/services/consolidated_analysis.py produces byte-identical output. It is
not imported by the application and must not be edited to "fix" anything - if
it disagrees with the new implementation, the new implementation is what's
wrong.
"""

import logging
from decimal import Decimal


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
