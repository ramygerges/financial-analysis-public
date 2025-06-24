USE financial_analysis;

SET @period:= 'annual';
SET @excludeIndustry1:= 'Oil %';
SET @excludeIndustry2:= 'Marine %';
SET @ROCE:= 0.07;
SET @FCFROCE:= 0.07;

-- Financial metrics
SELECT
	c.ticker,
    c.name,
    i.fiscal_date,
    i.currency AS 'curr',
    c.industry AS 'Industry',
    fm.market_cap/i.weighted_average_shs_out_dil AS 'Price',
    (8*(cf.operating_cash_flow - (ABS(cf.depreciation_and_amortization) + ABS(cf.capital_expenditure))/2))/i.weighted_average_shs_out_dil AS 'Limit Price FCF DAxCapex',
    (fm.market_cap/i.weighted_average_shs_out_dil)*(7/((fm.enterprise_value)/i.operating_income)) AS 'Limit Price OI',
    -- fm.pe_ratio,
    format_large_number(fm.market_cap) AS 'Mark Cap',
    format_large_number(i.revenue) as 'Revenue',
    format_as_percentage(i.operating_income /(bs.total_assets - bs.total_current_liabilities)) AS 'ROCE',
    format_as_percentage((cf.operating_cash_flow - ABS(cf.capital_expenditure))/(bs.total_assets - bs.total_current_liabilities + bs.short_term_debt)) as 'FCFROCE',
    i.operating_income_ratio as 'Operating Margin',
    format_large_number(i.operating_income) as 'Operating Income',
    format_large_number(cf.common_stock_repurchased) as 'Stock Repurchased',
    format_large_number(cf.dividends_paid) as 'Dividend Paid'
FROM financial_analysis.companies AS c
INNER JOIN financial_analysis.income_statements AS i ON i.company_id = c.id
INNER JOIN financial_analysis.cash_flow_statements AS cf ON cf.company_id = c.id AND i.fiscal_date = cf.fiscal_date
INNER JOIN financial_analysis.balance_sheets AS bs ON bs.company_id = c.id AND i.fiscal_date = bs.fiscal_date
INNER JOIN financial_analysis.financial_metrics AS fm ON fm.company_id = c.id AND i.fiscal_date = fm.fiscal_date
WHERE
    fm.pe_ratio < 30
    AND
    fm.pe_ratio > 0
    AND
    seen = FALSE
    AND
    cf.operating_cash_flow > 0
    AND
    (
        i.operating_income /(bs.total_assets - bs.total_current_liabilities) >= @ROCE
        OR
        (cf.operating_cash_flow - ABS(cf.capital_expenditure))/(bs.total_assets - bs.total_current_liabilities + bs.short_term_debt) >= @FCFROCE
	)
    AND
    (
        fm.debt_to_equity < 2 AND fm.debt_to_equity > 0
    )
    -- AND
--     (
-- 		(fm.market_cap + bs.total_debt - bs.cash_and_short_term_investments)/i.operating_income <= 12
--     )
    AND i.period = @period
	AND fm.period = @period
	AND bs.period = @period
	AND cf.period = @period
    AND c.industry <> 'GOLD'
	AND i.fiscal_date = (
    SELECT MAX(fiscal_date)
    FROM income_statements i2
    WHERE i.company_id = i2.company_id
)
ORDER BY fm.market_cap ASC
LIMIT 50, 10;
-- fm.market_cap ASC, i.revenue DESC
-- AND i.fiscal_date > "2007-01-01"
-- AND i.fiscal_date < "2025-01-01"


-- ACIC
