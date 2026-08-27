-- Records which provider a company's data came from.
--
-- FMP cannot serve every market: its KOSDAQ coverage is 448 of roughly 1,700
-- listings, so tickers like 054950.KQ take their statements from DART and have
-- their financial_metrics computed by app/services/derived_metrics.py rather
-- than reported by the provider. Without this column a computed metric is
-- indistinguishable from a published one when the two disagree, which makes any
-- discrepancy impossible to debug and re-ingestion impossible to scope.
--
-- Existing rows all predate multi-provider support, so 'fmp' is correct for
-- every one of them and the DEFAULT backfills them in place.

ALTER TABLE companies
    ADD COLUMN data_source VARCHAR(20) NOT NULL DEFAULT 'fmp' AFTER seen;
