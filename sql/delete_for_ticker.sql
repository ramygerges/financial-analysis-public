SET @ticker:= 'LNF.TO';
SET @date:= "2024-12-31";
SET @period:= 'annual';
SELECT @company_id:=id FROM companies WHERE ticker = @ticker;

-- DELETE FROM balance_sheets
-- WHERE company_id = @company_id
--     AND fiscal_date >= @date
--     AND period = @period;
--
-- DELETE FROM cash_flow_statements
-- WHERE company_id = @company_id
--     AND fiscal_date >= @date
--     AND period = @period;

-- DELETE FROM financial_metrics
-- WHERE company_id = @company_id
--     AND fiscal_date >= @date
--     AND period = @period;

DELETE FROM income_statements
WHERE company_id = @company_id
    AND fiscal_date >= @date
    AND period = @period;