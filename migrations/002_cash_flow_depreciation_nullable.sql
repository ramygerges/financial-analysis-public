-- Allows a cash flow statement to be stored without depreciation & amortisation.
--
-- DART has no value to supply. Korean filers report a single 조정 ("adjustments")
-- line in the cash flow statement - for 054950.KQ FY2024 that is 8,901,463,545 KRW
-- covering depreciation and every other non-cash adjustment together - rather than
-- itemising depreciation. Verified as systemic rather than company-specific: the
-- same gap appears for 036540.KQ, which FMP does cover.
--
-- Keeping the column NOT NULL would make parse_cash_flow_statement skip every
-- DART cash flow statement, which in turn removes operating cash flow and free
-- cash flow, which removes the DCF valuation. FMP payloads always carry the
-- field, so no existing row is affected and no backfill is needed.

ALTER TABLE cash_flow_statements
    MODIFY COLUMN depreciation_and_amortization BIGINT NULL;
