-- The complete schema, as one migration.
--
-- This replaces the incremental 001-003 that came before it (add data_source,
-- make depreciation nullable, add the portfolio tables). Their effects are all
-- folded in here; nothing is lost, but the step-by-step history is gone, which
-- is the trade a squash always makes.
--
-- IT IS SAFE TO RUN ON A DATABASE THAT ALREADY HAS SOME OF THIS. Every
-- statement is IF NOT EXISTS, so on an existing database it creates only what
-- is missing and leaves the rest untouched.
--
-- WHAT IT CANNOT DO, and the one thing to check afterwards: MySQL has no
-- `ADD COLUMN IF NOT EXISTS`, so this can create a missing TABLE but not a
-- missing COLUMN on a table that already exists. A database that never had the
-- old 001 has a `companies` table without `data_source`, and the CREATE below
-- will skip that table entirely rather than fix it. `financial-analysis migrate`
-- re-checks the schema after applying and says so loudly if anything is still
-- missing; the dashboard's status card says the same thing. Add such a column
-- by hand - it is a one-line ALTER, and the check names it exactly.
--
-- IT RECORDS ITSELF. The last statement writes this file's own ledger row, so
-- applying it by hand -
--
--     mysql -h "$DB_HOST" -u "$DB_USER" -p "$DB_NAME" < migrations/001_initial_schema.sql
--
-- - leaves a correctly-recorded database with no further steps. The checksum is
-- NULL there because a file cannot contain its own hash; running it through
-- `financial-analysis migrate` instead fills the real value in.

CREATE TABLE IF NOT EXISTS schema_migrations (
    filename VARCHAR(255) PRIMARY KEY,
    applied_at DATETIME NOT NULL,
    checksum VARCHAR(64),
    baselined BOOLEAN NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS companies (
    id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    ticker VARCHAR(50) NOT NULL,
    market_cap BIGINT,
    currency VARCHAR(20) DEFAULT 'USD',
    industry VARCHAR(100),
    description TEXT,
    stock_exchange VARCHAR(255) NOT NULL,
    stock_exchange_short_name VARCHAR(50) NOT NULL,
    full_time_employees INT,
    seen BOOLEAN DEFAULT NULL,
    data_source VARCHAR(20) NOT NULL DEFAULT 'fmp',
    created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (ticker, stock_exchange_short_name)
);

CREATE TABLE IF NOT EXISTS income_statements (
    id INT AUTO_INCREMENT PRIMARY KEY,
    company_id INT NOT NULL,
    currency VARCHAR(10) NOT NULL DEFAULT 'USD',
    period VARCHAR(10) NOT NULL,
    fiscal_date DATE NOT NULL,
    revenue BIGINT NOT NULL,
    cost_of_revenue BIGINT NOT NULL,
    gross_profit BIGINT NOT NULL,
    gross_profit_ratio DECIMAL(20, 2) NOT NULL,
    research_and_development_expenses BIGINT,
    general_and_administrative_expenses BIGINT,
    selling_and_marketing_expenses BIGINT,
    selling_general_and_administrative_expenses BIGINT,
    other_expenses BIGINT,
    operating_expenses BIGINT NOT NULL,
    cost_and_expenses BIGINT,
    interest_income BIGINT,
    interest_expense BIGINT,
    depreciation_and_amortization BIGINT,
    ebitda BIGINT,
    ebitda_ratio DECIMAL(20, 2),
    operating_income BIGINT NOT NULL,
    operating_income_ratio DECIMAL(20, 2),
    total_other_income_expenses_net BIGINT,
    income_before_tax BIGINT,
    income_before_tax_ratio DECIMAL(20, 2),
    income_tax_expense BIGINT,
    net_income BIGINT NOT NULL,
    net_income_ratio DECIMAL(20, 2),
    owners_earnings BIGINT,
    growth_capex BIGINT,
    maintenance_capex BIGINT,
    owners_earnings_per_share DECIMAL(20, 2),
    eps_diluted DECIMAL(20, 2) NOT NULL,
    weighted_average_shs_out_dil BIGINT NOT NULL,
    created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (company_id) REFERENCES companies(id) ON DELETE CASCADE,
    UNIQUE (company_id, fiscal_date, period)
);

CREATE TABLE IF NOT EXISTS balance_sheets (
    id INT AUTO_INCREMENT PRIMARY KEY,
    company_id INT NOT NULL,
    currency VARCHAR(10) NOT NULL DEFAULT 'USD',
    period VARCHAR(10) NOT NULL,
    fiscal_date DATE NOT NULL,
    cash_and_cash_equivalents BIGINT,
    short_term_investments BIGINT,
    cash_and_short_term_investments BIGINT,
    net_receivables BIGINT,
    inventory BIGINT,
    other_current_assets BIGINT,
    total_current_assets BIGINT NOT NULL,
    property_plant_equipment_net BIGINT NOT NULL,
    goodwill BIGINT,
    intangible_assets BIGINT,
    goodwill_and_intangible_assets BIGINT,
    long_term_investments BIGINT,
    tax_assets BIGINT,
    other_non_current_assets BIGINT,
    total_non_current_assets BIGINT NOT NULL,
    other_assets BIGINT,
    total_assets BIGINT NOT NULL,
    account_payables BIGINT,
    short_term_debt BIGINT,
    tax_payables BIGINT,
    deferred_revenue BIGINT,
    other_current_liabilities BIGINT,
    total_current_liabilities BIGINT NOT NULL,
    long_term_debt BIGINT,
    deferred_revenue_non_current BIGINT,
    deferred_tax_liabilities_non_current BIGINT,
    other_non_current_liabilities BIGINT,
    total_non_current_liabilities BIGINT,
    other_liabilities BIGINT,
    capital_lease_obligations BIGINT,
    total_liabilities BIGINT NOT NULL,
    preferred_stock BIGINT,
    common_stock BIGINT NOT NULL,
    retained_earnings BIGINT,
    accumulated_other_comprehensive_income_loss BIGINT,
    othertotal_stockholders_equity BIGINT,
    total_stockholders_equity BIGINT NOT NULL,
    total_equity BIGINT,
    total_liabilities_and_stockholders_equity BIGINT,
    minority_interest BIGINT,
    total_liabilities_and_total_equity BIGINT,
    total_investments BIGINT,
    total_debt BIGINT,
    net_debt BIGINT,
    wacc DECIMAL(20, 2),
    created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (company_id) REFERENCES companies(id) ON DELETE CASCADE,
    UNIQUE (company_id, fiscal_date, period)
);

CREATE TABLE IF NOT EXISTS cash_flow_statements (
    id INT AUTO_INCREMENT PRIMARY KEY,
    company_id INT NOT NULL,
    currency VARCHAR(10) NOT NULL DEFAULT 'USD',
    period VARCHAR(10) NOT NULL,
    fiscal_date DATE NOT NULL,
    net_income BIGINT NOT NULL,
    depreciation_and_amortization BIGINT,
    deferred_income_tax BIGINT,
    stock_based_compensation BIGINT,
    change_in_working_capital BIGINT,
    accounts_receivables BIGINT,
    inventory BIGINT,
    accounts_payables BIGINT,
    other_working_capital BIGINT,
    other_non_cash_items BIGINT,
    net_cash_provided_by_operating_activities BIGINT,
    investments_in_property_plant_and_equipment BIGINT,
    acquisitions_net BIGINT,
    purchases_of_investments BIGINT,
    sales_maturities_of_investments BIGINT,
    other_investing_activites BIGINT,
    net_cash_used_for_investing_activites BIGINT,
    debt_repayment BIGINT,
    common_stock_issued BIGINT,
    common_stock_repurchased BIGINT,
    dividends_paid BIGINT,
    other_financing_activites BIGINT,
    net_cash_used_provided_by_financing_activities BIGINT,
    effect_of_forex_changes_on_cash BIGINT,
    net_change_in_cash BIGINT,
    cash_at_end_of_period BIGINT,
    cash_at_beginning_of_period BIGINT,
    operating_cash_flow BIGINT,
    capital_expenditure BIGINT,
    free_cash_flow BIGINT,
    created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (company_id) REFERENCES companies(id) ON DELETE CASCADE,
    UNIQUE (company_id, fiscal_date, period)
);

CREATE TABLE IF NOT EXISTS financial_metrics (
    id INT AUTO_INCREMENT PRIMARY KEY,
    company_id INT NOT NULL,
    period VARCHAR(10) NOT NULL,
    fiscal_date DATE NOT NULL,
    revenue_per_share DECIMAL(20, 2),
    net_income_per_share DECIMAL(20, 2),
    operating_cash_flow_per_share DECIMAL(20, 2),
    free_cash_flow_per_share DECIMAL(20, 2),
    cash_per_share DECIMAL(20, 2),
    book_value_per_share DECIMAL(20, 2),
    tangible_book_value_per_share DECIMAL(20, 2),
    shareholders_equity_per_share DECIMAL(20, 2),
    interest_debt_per_share DECIMAL(20, 2),
    market_cap BIGINT,
    enterprise_value BIGINT,
    pe_ratio DECIMAL(20, 2),
    price_to_sales_ratio DECIMAL(20, 2),
    pocfratio DECIMAL(20, 2),
    pfcf_ratio DECIMAL(20, 2),
    pb_ratio DECIMAL(20, 2),
    ptb_ratio DECIMAL(20, 2),
    ev_to_sales DECIMAL(20, 2),
    enterprise_value_over_ebitda DECIMAL(20, 2),
    ev_to_operating_cash_flow DECIMAL(20, 2),
    ev_to_free_cash_flow DECIMAL(20, 2),
    earnings_yield DECIMAL(20, 2),
    free_cash_flow_yield DECIMAL(20, 2),
    debt_to_equity DECIMAL(20, 2),
    debt_to_assets DECIMAL(20, 2),
    net_debt_to_ebitda DECIMAL(20, 2),
    current_ratio DECIMAL(20, 2),
    interest_coverage DECIMAL(20, 2),
    income_quality DECIMAL(20, 2),
    dividend_yield DECIMAL(20, 2),
    payout_ratio DECIMAL(20, 2),
    sales_general_and_administrative_to_revenue DECIMAL(20, 2),
    research_and_ddevelopement_to_revenue DECIMAL(20, 2),
    intangibles_to_total_assets DECIMAL(20, 2),
    capex_to_operating_cash_flow DECIMAL(20, 2),
    capex_to_revenue DECIMAL(20, 2),
    capex_to_depreciation DECIMAL(20, 2),
    stock_based_compensation_to_revenue DECIMAL(20, 2),
    graham_number DECIMAL(20, 2),
    return_on_capital_employed DECIMAL(20, 2),
    return_on_invested_capital DECIMAL(20, 2),
    return_on_tangible_assets DECIMAL(20, 2),
    return_on_equity DECIMAL(20, 2),
    graham_net_net DECIMAL(20, 2),
    working_capital BIGINT,
    tangible_asset_value BIGINT,
    net_current_asset_value BIGINT,
    invested_capital BIGINT,
    average_receivables BIGINT,
    average_payables BIGINT,
    average_inventory BIGINT,
    days_sales_outstanding DECIMAL(20, 2),
    days_payables_outstanding DECIMAL(20, 2),
    days_of_inventory_on_hand DECIMAL(20, 2),
    receivables_turnover BIGINT,
    payables_turnover BIGINT,
    inventory_turnover BIGINT,
    capex_per_share DECIMAL(20, 2),
    created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (company_id) REFERENCES companies(id) ON DELETE CASCADE,
    UNIQUE (company_id, fiscal_date, period)
);

CREATE TABLE IF NOT EXISTS portfolio_holdings (
    id INT AUTO_INCREMENT PRIMARY KEY,
    ticker VARCHAR(50) NOT NULL,
    purchase_date DATE NOT NULL,
    average_purchase_price DECIMAL(20,6) NOT NULL,
    shares DECIMAL(20,6) NOT NULL,
    created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX (ticker)
);

CREATE TABLE IF NOT EXISTS portfolio_quotes (
    ticker VARCHAR(50) PRIMARY KEY,
    name VARCHAR(255),
    currency VARCHAR(10),
    last_close DECIMAL(20,6),
    last_close_date DATE,
    usd_rate DECIMAL(20,10),
    next_dividend_date DATE,
    last_dividend_date DATE,
    fetched_at DATETIME NOT NULL,
    error VARCHAR(255)
);

-- Records this migration as applied. INSERT IGNORE so re-running the file is a
-- no-op rather than a duplicate-key error, and so it does not clobber a real
-- checksum written by an earlier run through the CLI.
INSERT IGNORE INTO schema_migrations (filename, applied_at, checksum, baselined)
VALUES ('001_initial_schema.sql', NOW(), NULL, 0);
