-- Dividend AMOUNTS, not just dates.
--
-- `dividend_ttm` is the per-share total actually paid over the trailing 365
-- days, in the security's own currency. TRAILING, not forward, because nobody
-- publishes a forward schedule: companies declare one dividend at a time, and
-- the provider carries history plus at most one already-declared future
-- payment. The trailing year is the standard estimate of the next one, and it
-- is what a trailing dividend yield has always been built from.
--
-- A 365-day window works whatever the payment frequency - four quarterly
-- payments or one annual one - without the app needing to know which a company
-- does. `dividend_ttm_payments` records how many made up the sum, which is what
-- lets the table say so rather than presenting a bare number.
--
-- NULL `dividend_ttm` means no dividend history at all (it does not pay). 0.00
-- means it has paid before but not in the last year - a different thing, and
-- worth being able to tell apart.

ALTER TABLE portfolio_quotes
    ADD COLUMN dividend_ttm DECIMAL(20,6) NULL AFTER last_dividend_date,
    ADD COLUMN dividend_ttm_payments INT NOT NULL DEFAULT 0 AFTER dividend_ttm,
    ADD COLUMN next_dividend_amount DECIMAL(20,6) NULL AFTER dividend_ttm_payments;
