USE financial_analysis;

SET @date:= "2009-12-31";
SET @period:= 'quarter';
SET @period:= 'annual';
SET @ticker:= '1346.HK';
SELECT
	c.ticker,
    c.id,
    c.currency,
    i.fiscal_date,
    fm.pe_ratio as 'PE',
    fm.market_cap/i.weighted_average_shs_out_dil AS 'Price',
    (8*(cf.operating_cash_flow - (ABS(cf.depreciation_and_amortization) + ABS(cf.capital_expenditure))/2))/i.weighted_average_shs_out_dil AS 'Limit Price FCF DAxCapex',
    (fm.market_cap/i.weighted_average_shs_out_dil)*(7/((fm.enterprise_value)/i.operating_income)) AS 'Limit Price OI',
    fm.market_cap/(cf.operating_cash_flow - ABS(cf.capital_expenditure)) AS 'MCAP/FCF <= 8',
    (fm.enterprise_value)/i.operating_income AS 'EV/OI <= 7',
    format_large_number(fm.market_cap) AS 'Mark Cap',
    format_large_number(fm.enterprise_value) AS 'Enterprise Value',
    format_large_number(i.revenue) as 'REVENUE',
    format_large_number(i.operating_expenses) as 'operating_expenses',
    i.gross_profit_ratio,
    i.operating_income_ratio,
    (i.revenue - LAG(i.revenue) OVER (ORDER BY i.fiscal_date)) / LAG(i.revenue) OVER (ORDER BY i.fiscal_date) * 100 AS rev_growth_rate,
    fm.return_on_equity*100 AS 'ROE',
    fm.return_on_tangible_assets*100 AS 'ROA',
    format_as_percentage(i.operating_income /(bs.total_assets - bs.total_current_liabilities)) AS 'ROCE',
    format_as_percentage(i.operating_income /(bs.total_assets - bs.goodwill - bs.total_current_liabilities)) AS 'ROCE no gw',
    format_as_percentage((cf.operating_cash_flow - (ABS(cf.depreciation_and_amortization) + ABS(cf.capital_expenditure))/2)/(bs.total_assets - bs.total_current_liabilities)) as 'FCFROCE D&A & capex',
    format_large_number(i.operating_income) as 'Operating Income',
    format_large_number(i.net_income) as 'Net Income',
    format_large_number(cf.operating_cash_flow - ABS(cf.depreciation_and_amortization)) as 'Ramy FCF D&A',
    format_large_number(cf.operating_cash_flow - ABS(cf.capital_expenditure)) as 'Ramy FCF Capex',
    format_large_number(bs.goodwill) 'Goodwill',
    format_large_number(cf.capital_expenditure) as 'Capex',
    format_large_number(cf.depreciation_and_amortization) as 'D&A',
    format_large_number(bs.retained_earnings) as 'Retained Earnings',
    format_large_number(bs.total_assets - bs.total_current_liabilities) AS 'Cap Empl',
    format_large_number(bs.total_assets) as 'Total Assets',
    format_large_number(bs.total_current_liabilities) as 'Current liab',
    format_large_number(bs.long_term_debt) as 'Long Term Debt',
    format_large_number(bs.total_liabilities) as 'Total Liab',
    (i.operating_income - LAG(i.operating_income) OVER (ORDER BY i.fiscal_date)) / LAG(i.operating_income) OVER (ORDER BY i.fiscal_date) * 100 AS 'Oper Inc. growth rate',
    format_large_number(i.operating_expenses) as 'Operating Exp',
    format_large_number(cf.dividends_paid) as 'Dividend Paid',
    format_large_number(cf.operating_cash_flow) as 'Operating Cash Flow',
    fm.book_value_per_share,
    fm.tangible_book_value_per_share,
    format_large_number(bs.cash_and_short_term_investments) as 'Cash & Invest',
    (bs.cash_and_short_term_investments - bs.total_liabilities)/i.weighted_average_shs_out_dil as 'Net cash per share',
    fm.free_cash_flow_yield as 'FCF Yield',
    format_large_number(i.weighted_average_shs_out_dil) as 'Shares Outstanding',
    fm.debt_to_equity as 'DE Ratio',
    fm.interest_coverage,
    format_large_number(i.interest_expense) as 'Interest Expense',
    bs.total_liabilities/bs.total_equity,
    bs.wacc as 'wacc'
FROM companies AS c
INNER JOIN income_statements AS i ON i.company_id = c.id
INNER JOIN cash_flow_statements AS cf ON cf.company_id = c.id AND i.fiscal_date = cf.fiscal_date
INNER JOIN balance_sheets AS bs ON bs.company_id = c.id AND i.fiscal_date = bs.fiscal_date
INNER JOIN financial_metrics AS fm ON fm.company_id = c.id AND i.fiscal_date = fm.fiscal_date
WHERE c.ticker = @ticker
AND i.fiscal_date >= @date -- AND i.fiscal_date < "2018-01-01"
AND i.period = @period
AND fm.period = @period
AND bs.period = @period
AND cf.period = @period;
