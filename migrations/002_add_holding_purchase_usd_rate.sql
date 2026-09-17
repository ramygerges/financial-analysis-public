-- The USD rate on the day a lot was bought.
--
-- Until now the USD gain was the LOCAL gain converted at today's rate, which
-- re-expresses the gain in dollars but does not measure what a dollar-based
-- investor made: cost and value converted at the same rate, so the currency's
-- own move cancelled out. Converting the cost basis at the rate on its PURCHASE
-- DATE instead folds that move in, which is the real return for someone whose
-- base currency is USD.
--
-- On the holding rather than on `portfolio_quotes`, because the rate that
-- matters is the one on THAT LOT's purchase date - two lots of the same ticker
-- bought years apart have different ones. It is a historical fact and never
-- changes, so it is fetched once and kept; NULL means "not looked up yet", and
-- the next refresh backfills it.

ALTER TABLE portfolio_holdings
    ADD COLUMN purchase_usd_rate DECIMAL(20,10) NULL AFTER shares;
