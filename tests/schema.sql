-- Hand-written DDL mirroring the live production schema, for the THROWAWAY
-- local test database only (see tests/conftest.py / scripts/devdb.sh). This is
-- the only place table-creation SQL is ever run in this project - app/db/tables.py
-- describes the same schema for query-building but is never used for DDL.
--
-- Column set matches the old app's dataclasses + sql/update.sql, plus
-- `companies.seen`, which the old app reads/writes throughout but which was
-- missing from that script (see app/db/tables.py docstring).

CREATE TABLE companies (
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

CREATE TABLE income_statements (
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

CREATE TABLE balance_sheets (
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

CREATE TABLE cash_flow_statements (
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

CREATE TABLE financial_metrics (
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

-- Portfolio: the only tables here not tied to `companies`. What you own is not
-- the same set as what you have ingested statements for, so `ticker` is a plain
-- column rather than a foreign key and nothing cascades.
CREATE TABLE portfolio_holdings (
    id INT AUTO_INCREMENT PRIMARY KEY,
    ticker VARCHAR(50) NOT NULL,
    purchase_date DATE NOT NULL,
    average_purchase_price DECIMAL(20,6) NOT NULL,
    shares DECIMAL(20,6) NOT NULL,
    purchase_usd_rate DECIMAL(20,10),
    created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX (ticker)
);

CREATE TABLE portfolio_quotes (
    ticker VARCHAR(50) PRIMARY KEY,
    name VARCHAR(255),
    currency VARCHAR(10),
    last_close DECIMAL(20,6),
    last_close_date DATE,
    usd_rate DECIMAL(20,10),
    next_dividend_date DATE,
    last_dividend_date DATE,
    dividend_ttm DECIMAL(20,6),
    dividend_ttm_payments INT NOT NULL DEFAULT 0,
    next_dividend_amount DECIMAL(20,6),
    fetched_at DATETIME NOT NULL,
    error VARCHAR(255)
);

-- The migration ledger (see app/db/migrations.py). Created here for the test
-- database; on a real database `financial-analysis migrate` creates it itself,
-- since a ledger cannot record the migration that would have created it.
CREATE TABLE schema_migrations (
    filename VARCHAR(255) PRIMARY KEY,
    applied_at DATETIME NOT NULL,
    checksum VARCHAR(64),
    baselined BOOLEAN NOT NULL DEFAULT 0
);

-- Every dividend a held ticker has paid, so each lot can be credited with only
-- the payments that went ex after it was bought (see migrations/004).
CREATE TABLE portfolio_dividends (
    ticker VARCHAR(50) NOT NULL,
    ex_date DATE NOT NULL,
    amount DECIMAL(20,6) NOT NULL,
    usd_rate DECIMAL(20,10),
    PRIMARY KEY (ticker, ex_date)
);

-- Sales recorded against a specific lot (see migrations/005). A lot is never
-- shortened in place; what remains is `shares` minus the sales here.
CREATE TABLE portfolio_sales (
    id INT AUTO_INCREMENT PRIMARY KEY,
    holding_id INT NOT NULL,
    sold_on DATE NOT NULL,
    shares DECIMAL(20,6) NOT NULL,
    price DECIMAL(20,6) NOT NULL,
    usd_rate DECIMAL(20,10),
    created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (holding_id) REFERENCES portfolio_holdings(id) ON DELETE CASCADE,
    INDEX (holding_id)
);

-- Business analyses, one per company (see migrations/007), each ending at a
-- verdict (migrations/011). Ahead of the framework tables, whose sections refer
-- to it.
CREATE TABLE analyses (
    id INT AUTO_INCREMENT PRIMARY KEY,
    ticker VARCHAR(50),
    company_name VARCHAR(255) NOT NULL,
    verdict VARCHAR(20),
    decided_at DATETIME,
    reason MEDIUMTEXT,
    thesis_eli5 MEDIUMTEXT,
    thesis MEDIUMTEXT,
    buy_below DECIMAL(20,6),
    created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (ticker)
);

-- The analysis framework: sections, the headings within each, and the questions
-- under each heading (see migrations/006). Created empty here; the migration
-- also fills in the starting framework, which tests insert for themselves. A
-- section with an analysis_id is that analysis's copy (migrations/007).
CREATE TABLE framework_sections (
    id INT AUTO_INCREMENT PRIMARY KEY,
    analysis_id INT,
    title VARCHAR(255) NOT NULL,
    description TEXT,
    position INT NOT NULL,
    created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (analysis_id) REFERENCES analyses(id) ON DELETE CASCADE
);

CREATE TABLE framework_headings (
    id INT AUTO_INCREMENT PRIMARY KEY,
    section_id INT NOT NULL,
    title VARCHAR(255) NOT NULL,
    position INT NOT NULL,
    created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (section_id) REFERENCES framework_sections(id) ON DELETE CASCADE,
    INDEX (section_id)
);

CREATE TABLE framework_questions (
    id INT AUTO_INCREMENT PRIMARY KEY,
    heading_id INT NOT NULL,
    text TEXT NOT NULL,
    prompt TEXT,
    answer MEDIUMTEXT,
    monitored_at DATETIME,
    position INT NOT NULL,
    created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (heading_id) REFERENCES framework_headings(id) ON DELETE CASCADE,
    INDEX (heading_id)
);

-- The order Consolidated Analysis shows its metrics in (see migrations/009).
CREATE TABLE consolidated_row_order (
    metric VARCHAR(100) PRIMARY KEY,
    position INT NOT NULL
);

-- Consolidated Analysis' rows hidden or shown against the default (see migrations/013).
CREATE TABLE consolidated_row_visibility (
    metric VARCHAR(100) PRIMARY KEY,
    hidden BOOLEAN NOT NULL
);

-- The Company Screener's column order, and its columns hidden or shown
-- against the default (see migrations/014).
CREATE TABLE screener_column_order (
    column_key VARCHAR(50) PRIMARY KEY,
    position INT NOT NULL
);

CREATE TABLE screener_column_visibility (
    column_key VARCHAR(50) PRIMARY KEY,
    hidden BOOLEAN NOT NULL
);
