-- Financial metrics
SELECT
	c.ticker,
    i.fiscal_date,
    i.currency AS 'curr',
    format_large_number(i.revenue) as 'Revenue',
    format_large_number(i.gross_profit) as 'Gross Profit',
    format_large_number(i.operating_income) as 'Operating Income',
    format_large_number(i.owners_earnings) as 'Owners Earnings',
    format_large_number(i.growth_capex) as 'Growth Capex',
    format_large_number(i.maintenance_capex) as 'Maintenance Capex',
    format_large_number(cf.capital_expenditure) as 'Capex',
    format_large_number(i.net_income) as 'Net Income',
    format_large_number(cf.operating_cash_flow) as 'Operating Cash Flow',
    format_large_number(cf.free_cash_flow) as 'Free Cash Flow',
    format_large_number(cf.depreciation_and_amortization) as 'D & A',
    format_large_number(cf.change_in_working_capital) as 'Changes in Working Capital',
    format_large_number(i.weighted_average_shs_out_dil) as 'Shares Outstanding',
    format_large_number(cf.common_stock_issued) as 'Common Stock Issued',
    format_large_number(cf.common_stock_repurchased) as 'Common Stock Repurchased',
    format_large_number(cf.dividends_paid) as 'Dividend Paid'
FROM companies AS c
INNER JOIN income_statements AS i ON i.company_id = c.id
INNER JOIN cash_flow_statements AS cf ON cf.company_id = c.id AND i.fiscal_date = cf.fiscal_date
INNER JOIN balance_sheets AS bs ON bs.company_id = c.id AND i.fiscal_date = bs.fiscal_date
WHERE c.ticker = 'MC.PA';

-- Per share metrics
SELECT
	c.ticker AS 'stock',
    i.fiscal_date As 'date',
    i.currency AS 'curr',
    i.operating_income_ratio as 'Operating Income Ratio',
    i.net_income_ratio as 'Net Income Ratio',
    i.owners_earnings_per_share as 'Owners Earnings Per Share',
    i.eps_diluted as 'EPS',
    fm.operating_cash_flow_per_share as 'OCF Per share',
    fm.free_cash_flow_per_share as 'FCF Per share',
    fm.roic as 'ROIC',
    fm.return_on_tangible_assets as 'ROA',
    fm.roe as 'ROE',
    fm.cash_per_share as 'Cash Per share',
    fm.book_value_per_share as 'Book Per share',
    fm.shareholders_equity_per_share as 'Equity Per share',
    fm.tangible_book_value_per_share as 'TBook Per share',
    fm.pe_ratio as 'PE',
    fm.pfcf_ratio as 'PFCF',
    fm.pb_ratio as 'PB Ratio',
    fm.free_cash_flow_yield as 'FCF Yield',
    fm.debt_to_equity as 'DE Ratio',
    fm.interest_coverage as 'Interest Coverage'
FROM companies AS c
INNER JOIN income_statements AS i ON i.company_id = c.id
INNER JOIN financial_metrics AS fm ON fm.company_id = c.id AND i.fiscal_date = fm.fiscal_date
WHERE c.ticker = 'MC.PA';
