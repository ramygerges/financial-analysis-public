"""
SQLAlchemy Core table definitions describing the existing MySQL schema.

These are DESCRIPTIVE ONLY - a typed vocabulary for building safe, parameterized
queries against a database that already exists. Nothing here is ever passed to
`create_all()`/`drop_all()`, against the real database or the throwaway one -
`tests/schema.sql` is the only thing that ever runs DDL, and only against the
disposable local instance. See tests/test_schema_drift.py, which keeps this file
and tests/schema.sql honest against each other.

Column set and constraints are transcribed from the live app's dataclasses and
`sql/update.sql`. One deliberate addition: `companies.seen` is not in that old
CREATE TABLE script, but the old app.py reads/writes it throughout (the screener's
"exclude seen" filter, the mark-as-seen toggle) - so it is real, just previously
undocumented. Included here as nullable to match how the old code treats it
(NULL/0/FALSE all mean "not seen").
"""

import sqlalchemy as sa
from sqlalchemy.dialects.mysql import MEDIUMTEXT

metadata = sa.MetaData()

companies = sa.Table(
    "companies",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("name", sa.String(255), nullable=False),
    sa.Column("ticker", sa.String(50), nullable=False),
    sa.Column("market_cap", sa.BigInteger),
    sa.Column("currency", sa.String(20), server_default="USD"),
    sa.Column("industry", sa.String(100)),
    sa.Column("description", sa.Text),
    sa.Column("stock_exchange", sa.String(255), nullable=False),
    sa.Column("stock_exchange_short_name", sa.String(50), nullable=False),
    sa.Column("full_time_employees", sa.Integer),
    sa.Column("seen", sa.Boolean),
    # Which provider this company's data came from. FMP can't serve every
    # market (its KOSDAQ coverage is 448 of ~1,700 listings), so statements
    # for some tickers are sourced from DART and their financial_metrics are
    # computed rather than reported. Without this column a derived metric is
    # indistinguishable from a published one when the two disagree.
    sa.Column("data_source", sa.String(20), nullable=False, server_default="fmp"),
    sa.Column("created", sa.TIMESTAMP, server_default=sa.text("CURRENT_TIMESTAMP")),
    sa.UniqueConstraint("ticker", "stock_exchange_short_name"),
)

income_statements = sa.Table(
    "income_statements",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("company_id", sa.Integer, sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
    sa.Column("currency", sa.String(10), nullable=False, server_default="USD"),
    sa.Column("period", sa.String(10), nullable=False),
    sa.Column("fiscal_date", sa.Date, nullable=False),
    sa.Column("revenue", sa.BigInteger, nullable=False),
    sa.Column("cost_of_revenue", sa.BigInteger, nullable=False),
    sa.Column("gross_profit", sa.BigInteger, nullable=False),
    sa.Column("gross_profit_ratio", sa.Numeric(20, 2), nullable=False),
    sa.Column("research_and_development_expenses", sa.BigInteger),
    sa.Column("general_and_administrative_expenses", sa.BigInteger),
    sa.Column("selling_and_marketing_expenses", sa.BigInteger),
    sa.Column("selling_general_and_administrative_expenses", sa.BigInteger),
    sa.Column("other_expenses", sa.BigInteger),
    sa.Column("operating_expenses", sa.BigInteger, nullable=False),
    sa.Column("cost_and_expenses", sa.BigInteger),
    sa.Column("interest_income", sa.BigInteger),
    sa.Column("interest_expense", sa.BigInteger),
    sa.Column("depreciation_and_amortization", sa.BigInteger),
    sa.Column("ebitda", sa.BigInteger),
    sa.Column("ebitda_ratio", sa.Numeric(20, 2)),
    sa.Column("operating_income", sa.BigInteger, nullable=False),
    sa.Column("operating_income_ratio", sa.Numeric(20, 2)),
    sa.Column("total_other_income_expenses_net", sa.BigInteger),
    sa.Column("income_before_tax", sa.BigInteger),
    sa.Column("income_before_tax_ratio", sa.Numeric(20, 2)),
    sa.Column("income_tax_expense", sa.BigInteger),
    sa.Column("net_income", sa.BigInteger, nullable=False),
    sa.Column("net_income_ratio", sa.Numeric(20, 2)),
    sa.Column("owners_earnings", sa.BigInteger),
    sa.Column("growth_capex", sa.BigInteger),
    sa.Column("maintenance_capex", sa.BigInteger),
    sa.Column("owners_earnings_per_share", sa.Numeric(20, 2)),
    sa.Column("eps_diluted", sa.Numeric(20, 2), nullable=False),
    sa.Column("weighted_average_shs_out_dil", sa.BigInteger, nullable=False),
    sa.Column("created", sa.TIMESTAMP, server_default=sa.text("CURRENT_TIMESTAMP")),
    sa.UniqueConstraint("company_id", "fiscal_date", "period"),
)

balance_sheets = sa.Table(
    "balance_sheets",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("company_id", sa.Integer, sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
    sa.Column("currency", sa.String(10), nullable=False, server_default="USD"),
    sa.Column("period", sa.String(10), nullable=False),
    sa.Column("fiscal_date", sa.Date, nullable=False),
    sa.Column("cash_and_cash_equivalents", sa.BigInteger),
    sa.Column("short_term_investments", sa.BigInteger),
    sa.Column("cash_and_short_term_investments", sa.BigInteger),
    sa.Column("net_receivables", sa.BigInteger),
    sa.Column("inventory", sa.BigInteger),
    sa.Column("other_current_assets", sa.BigInteger),
    sa.Column("total_current_assets", sa.BigInteger, nullable=False),
    sa.Column("property_plant_equipment_net", sa.BigInteger, nullable=False),
    sa.Column("goodwill", sa.BigInteger),
    sa.Column("intangible_assets", sa.BigInteger),
    sa.Column("goodwill_and_intangible_assets", sa.BigInteger),
    sa.Column("long_term_investments", sa.BigInteger),
    sa.Column("tax_assets", sa.BigInteger),
    sa.Column("other_non_current_assets", sa.BigInteger),
    sa.Column("total_non_current_assets", sa.BigInteger, nullable=False),
    sa.Column("other_assets", sa.BigInteger),
    sa.Column("total_assets", sa.BigInteger, nullable=False),
    sa.Column("account_payables", sa.BigInteger),
    sa.Column("short_term_debt", sa.BigInteger),
    sa.Column("tax_payables", sa.BigInteger),
    sa.Column("deferred_revenue", sa.BigInteger),
    sa.Column("other_current_liabilities", sa.BigInteger),
    sa.Column("total_current_liabilities", sa.BigInteger, nullable=False),
    sa.Column("long_term_debt", sa.BigInteger),
    sa.Column("deferred_revenue_non_current", sa.BigInteger),
    sa.Column("deferred_tax_liabilities_non_current", sa.BigInteger),
    sa.Column("other_non_current_liabilities", sa.BigInteger),
    sa.Column("total_non_current_liabilities", sa.BigInteger),
    sa.Column("other_liabilities", sa.BigInteger),
    sa.Column("capital_lease_obligations", sa.BigInteger),
    sa.Column("total_liabilities", sa.BigInteger, nullable=False),
    sa.Column("preferred_stock", sa.BigInteger),
    sa.Column("common_stock", sa.BigInteger, nullable=False),
    sa.Column("retained_earnings", sa.BigInteger),
    sa.Column("accumulated_other_comprehensive_income_loss", sa.BigInteger),
    sa.Column("othertotal_stockholders_equity", sa.BigInteger),
    sa.Column("total_stockholders_equity", sa.BigInteger, nullable=False),
    sa.Column("total_equity", sa.BigInteger),
    sa.Column("total_liabilities_and_stockholders_equity", sa.BigInteger),
    sa.Column("minority_interest", sa.BigInteger),
    sa.Column("total_liabilities_and_total_equity", sa.BigInteger),
    sa.Column("total_investments", sa.BigInteger),
    sa.Column("total_debt", sa.BigInteger),
    sa.Column("net_debt", sa.BigInteger),
    sa.Column("wacc", sa.Numeric(20, 2)),
    sa.Column("created", sa.TIMESTAMP, server_default=sa.text("CURRENT_TIMESTAMP")),
    sa.UniqueConstraint("company_id", "fiscal_date", "period"),
)

cash_flow_statements = sa.Table(
    "cash_flow_statements",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("company_id", sa.Integer, sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
    sa.Column("currency", sa.String(10), nullable=False, server_default="USD"),
    sa.Column("period", sa.String(10), nullable=False),
    sa.Column("fiscal_date", sa.Date, nullable=False),
    sa.Column("net_income", sa.BigInteger, nullable=False),
    # Nullable since DART: Korean filers report a single "adjustments" line in
    # the cash flow statement rather than itemising depreciation. It is recovered
    # from the filing's expenses-by-nature note instead (see `dart_notes`), but
    # only for annual periods, and only back to the first year that note exists -
    # so a DART row can still legitimately have none. FMP rows always carry one.
    sa.Column("depreciation_and_amortization", sa.BigInteger),
    sa.Column("deferred_income_tax", sa.BigInteger),
    sa.Column("stock_based_compensation", sa.BigInteger),
    sa.Column("change_in_working_capital", sa.BigInteger),
    sa.Column("accounts_receivables", sa.BigInteger),
    sa.Column("inventory", sa.BigInteger),
    sa.Column("accounts_payables", sa.BigInteger),
    sa.Column("other_working_capital", sa.BigInteger),
    sa.Column("other_non_cash_items", sa.BigInteger),
    sa.Column("net_cash_provided_by_operating_activities", sa.BigInteger),
    sa.Column("investments_in_property_plant_and_equipment", sa.BigInteger),
    sa.Column("acquisitions_net", sa.BigInteger),
    sa.Column("purchases_of_investments", sa.BigInteger),
    sa.Column("sales_maturities_of_investments", sa.BigInteger),
    sa.Column("other_investing_activites", sa.BigInteger),
    sa.Column("net_cash_used_for_investing_activites", sa.BigInteger),
    sa.Column("debt_repayment", sa.BigInteger),
    sa.Column("common_stock_issued", sa.BigInteger),
    sa.Column("common_stock_repurchased", sa.BigInteger),
    sa.Column("dividends_paid", sa.BigInteger),
    sa.Column("other_financing_activites", sa.BigInteger),
    sa.Column("net_cash_used_provided_by_financing_activities", sa.BigInteger),
    sa.Column("effect_of_forex_changes_on_cash", sa.BigInteger),
    sa.Column("net_change_in_cash", sa.BigInteger),
    sa.Column("cash_at_end_of_period", sa.BigInteger),
    sa.Column("cash_at_beginning_of_period", sa.BigInteger),
    sa.Column("operating_cash_flow", sa.BigInteger),
    sa.Column("capital_expenditure", sa.BigInteger),
    sa.Column("free_cash_flow", sa.BigInteger),
    sa.Column("created", sa.TIMESTAMP, server_default=sa.text("CURRENT_TIMESTAMP")),
    sa.UniqueConstraint("company_id", "fiscal_date", "period"),
)

financial_metrics = sa.Table(
    "financial_metrics",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("company_id", sa.Integer, sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
    sa.Column("period", sa.String(10), nullable=False),
    sa.Column("fiscal_date", sa.Date, nullable=False),
    sa.Column("revenue_per_share", sa.Numeric(20, 2)),
    sa.Column("net_income_per_share", sa.Numeric(20, 2)),
    sa.Column("operating_cash_flow_per_share", sa.Numeric(20, 2)),
    sa.Column("free_cash_flow_per_share", sa.Numeric(20, 2)),
    sa.Column("cash_per_share", sa.Numeric(20, 2)),
    sa.Column("book_value_per_share", sa.Numeric(20, 2)),
    sa.Column("tangible_book_value_per_share", sa.Numeric(20, 2)),
    sa.Column("shareholders_equity_per_share", sa.Numeric(20, 2)),
    sa.Column("interest_debt_per_share", sa.Numeric(20, 2)),
    sa.Column("market_cap", sa.BigInteger),
    sa.Column("enterprise_value", sa.BigInteger),
    sa.Column("pe_ratio", sa.Numeric(20, 2)),
    sa.Column("price_to_sales_ratio", sa.Numeric(20, 2)),
    sa.Column("pocfratio", sa.Numeric(20, 2)),
    sa.Column("pfcf_ratio", sa.Numeric(20, 2)),
    sa.Column("pb_ratio", sa.Numeric(20, 2)),
    sa.Column("ptb_ratio", sa.Numeric(20, 2)),
    sa.Column("ev_to_sales", sa.Numeric(20, 2)),
    sa.Column("enterprise_value_over_ebitda", sa.Numeric(20, 2)),
    sa.Column("ev_to_operating_cash_flow", sa.Numeric(20, 2)),
    sa.Column("ev_to_free_cash_flow", sa.Numeric(20, 2)),
    sa.Column("earnings_yield", sa.Numeric(20, 2)),
    sa.Column("free_cash_flow_yield", sa.Numeric(20, 2)),
    sa.Column("debt_to_equity", sa.Numeric(20, 2)),
    sa.Column("debt_to_assets", sa.Numeric(20, 2)),
    sa.Column("net_debt_to_ebitda", sa.Numeric(20, 2)),
    sa.Column("current_ratio", sa.Numeric(20, 2)),
    sa.Column("interest_coverage", sa.Numeric(20, 2)),
    sa.Column("income_quality", sa.Numeric(20, 2)),
    sa.Column("dividend_yield", sa.Numeric(20, 2)),
    sa.Column("payout_ratio", sa.Numeric(20, 2)),
    sa.Column("sales_general_and_administrative_to_revenue", sa.Numeric(20, 2)),
    sa.Column("research_and_ddevelopement_to_revenue", sa.Numeric(20, 2)),
    sa.Column("intangibles_to_total_assets", sa.Numeric(20, 2)),
    sa.Column("capex_to_operating_cash_flow", sa.Numeric(20, 2)),
    sa.Column("capex_to_revenue", sa.Numeric(20, 2)),
    sa.Column("capex_to_depreciation", sa.Numeric(20, 2)),
    sa.Column("stock_based_compensation_to_revenue", sa.Numeric(20, 2)),
    sa.Column("graham_number", sa.Numeric(20, 2)),
    sa.Column("return_on_capital_employed", sa.Numeric(20, 2)),
    sa.Column("return_on_invested_capital", sa.Numeric(20, 2)),
    sa.Column("return_on_tangible_assets", sa.Numeric(20, 2)),
    sa.Column("return_on_equity", sa.Numeric(20, 2)),
    sa.Column("graham_net_net", sa.Numeric(20, 2)),
    sa.Column("working_capital", sa.BigInteger),
    sa.Column("tangible_asset_value", sa.BigInteger),
    sa.Column("net_current_asset_value", sa.BigInteger),
    sa.Column("invested_capital", sa.BigInteger),
    sa.Column("average_receivables", sa.BigInteger),
    sa.Column("average_payables", sa.BigInteger),
    sa.Column("average_inventory", sa.BigInteger),
    sa.Column("days_sales_outstanding", sa.Numeric(20, 2)),
    sa.Column("days_payables_outstanding", sa.Numeric(20, 2)),
    sa.Column("days_of_inventory_on_hand", sa.Numeric(20, 2)),
    sa.Column("receivables_turnover", sa.BigInteger),
    sa.Column("payables_turnover", sa.BigInteger),
    sa.Column("inventory_turnover", sa.BigInteger),
    sa.Column("capex_per_share", sa.Numeric(20, 2)),
    sa.Column("created", sa.TIMESTAMP, server_default=sa.text("CURRENT_TIMESTAMP")),
    sa.UniqueConstraint("company_id", "fiscal_date", "period"),
)

# The two portfolio tables are the only ones here NOT tied to `companies`. A
# portfolio holds what you own, which is not the same set as what you have
# ingested statements for - you can own an ETF or a company you never screened -
# so `ticker` is the key rather than a foreign key, and nothing cascades.
portfolio_holdings = sa.Table(
    "portfolio_holdings",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("ticker", sa.String(50), nullable=False),
    sa.Column("purchase_date", sa.Date, nullable=False),
    # One row is one LOT, not one position: buying the same ticker twice at
    # different prices is two rows, and the table totals them. Merging them at
    # entry would throw away the purchase dates, which is half of what makes a
    # lot worth recording.
    #
    # DECIMAL, not BIGINT: unlike the statement tables (whose figures are whole
    # currency units), a share price has cents and a holding can be fractional.
    sa.Column("average_purchase_price", sa.Numeric(20, 6), nullable=False),
    sa.Column("shares", sa.Numeric(20, 6), nullable=False),
    # USD per 1 unit of the security's currency ON THE PURCHASE DATE. What makes
    # the USD gain the return a dollar-based investor actually earned rather
    # than the local gain restated in dollars: the cost basis converts at this
    # rate and the market value at today's, so a move in the currency itself
    # shows up in the gain instead of cancelling out.
    #
    # Per LOT, not per ticker - two lots of the same stock bought years apart
    # have different ones. A historical fact, so it is fetched once and kept;
    # NULL means not looked up yet, and the next refresh backfills it.
    sa.Column("purchase_usd_rate", sa.Numeric(20, 10)),
    sa.Column("created", sa.TIMESTAMP, server_default=sa.text("CURRENT_TIMESTAMP")),
)

# Market data cached per TICKER, not per holding - two lots of the same stock
# share one quote, and one refresh serves both.
portfolio_quotes = sa.Table(
    "portfolio_quotes",
    metadata,
    sa.Column("ticker", sa.String(50), primary_key=True),
    sa.Column("name", sa.String(255)),
    # The currency the security TRADES in, which is the one its purchase price
    # and last close are both quoted in.
    sa.Column("currency", sa.String(10)),
    sa.Column("last_close", sa.Numeric(20, 6)),
    sa.Column("last_close_date", sa.Date),
    # USD per 1 unit of `currency`, as of the refresh. Stored rather than
    # recomputed at render so a page load never depends on the network, and so
    # the displayed USD figure is reproducible from the row alone.
    sa.Column("usd_rate", sa.Numeric(20, 10)),
    # Yahoo's chart events carry EX-dividend dates; payment follows a few weeks
    # later. Both directions are kept: the next one is what you want if the
    # stock still pays, the last one is the only answer if it has stopped.
    sa.Column("next_dividend_date", sa.Date),
    sa.Column("last_dividend_date", sa.Date),
    # Per share, in the security's own currency, over the trailing 365 days.
    # TRAILING because no forward schedule is published anywhere - a company
    # declares one dividend at a time. NULL means it has never paid; 0 means it
    # has paid before but not in the last year.
    sa.Column("dividend_ttm", sa.Numeric(20, 6)),
    sa.Column("dividend_ttm_payments", sa.Integer, nullable=False, server_default=sa.text("0")),
    # The single already-declared future payment, when there is one.
    sa.Column("next_dividend_amount", sa.Numeric(20, 6)),
    # What "every 24 hours" is measured against. NOT NULL because a row only
    # exists once a refresh has written it.
    sa.Column("fetched_at", sa.DateTime, nullable=False),
    sa.Column("error", sa.String(255)),
)

# The migration ledger: which files in migrations/ have been applied to THIS
# database. It is the one table the application itself creates, and only ever
# from `financial-analysis migrate` - never from a request (see
# app/db/migrations.py). Declared here so the read-only status check can query
# it through the same typed vocabulary as everything else.
schema_migrations = sa.Table(
    "schema_migrations",
    metadata,
    # The filename, not an integer version: the files are the source of truth
    # and their names already sort correctly.
    sa.Column("filename", sa.String(255), primary_key=True),
    sa.Column("applied_at", sa.DateTime, nullable=False),
    # SHA-256 of the file as applied, so editing a migration after the fact is
    # visible in `migrate-status` instead of silently diverging.
    #
    # NULL means "recorded, but not verifiable": the initial-schema migration
    # writes its own ledger row (so applying it by hand with `mysql <` leaves a
    # correctly-recorded database), and a file cannot contain its own hash. The
    # CLI fills the real value in when it is the one applying it.
    sa.Column("checksum", sa.String(64)),
    # TRUE when the row was written by `--baseline` - recorded as applied
    # without being run, because the schema showed it had already been applied
    # before this ledger existed.
    sa.Column("baselined", sa.Boolean, nullable=False, server_default=sa.text("0")),
)


# Every dividend a held ticker has paid, one row per payment. Separate from
# `portfolio_quotes` because that table is one row per ticker and this is many;
# and needed at all because "what has this position paid ME" cannot be answered
# from a trailing total - it needs each payment's date, to credit only the lots
# that were already held when it went ex.
portfolio_dividends = sa.Table(
    "portfolio_dividends",
    metadata,
    sa.Column("ticker", sa.String(50), primary_key=True),
    # EX-date, which is the date that decides entitlement: you receive a payment
    # only if you owned the shares BEFORE this date.
    sa.Column("ex_date", sa.Date, primary_key=True),
    # Per share, in the security's own currency.
    sa.Column("amount", sa.Numeric(20, 6), nullable=False),
    # USD per unit of that currency ON the ex-date - the same reasoning as
    # `portfolio_holdings.purchase_usd_rate`. Income earned in 2023 was worth
    # 2023 dollars.
    sa.Column("usd_rate", sa.Numeric(20, 10)),
)


# Shares sold out of a specific lot. Keyed to `holding_id` rather than to a
# ticker because the BROKER decides which lot a sale came from, and re-deriving
# that with FIFO or average cost would disagree with its records.
#
# A lot is never shortened in place: `portfolio_holdings.shares` remains the
# number acquired, and what is still held is that minus these rows. Keeping the
# original count is what lets a dividend be credited against the shares held on
# ITS ex-date rather than whatever survives today.
portfolio_sales = sa.Table(
    "portfolio_sales",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column(
        "holding_id", sa.Integer, sa.ForeignKey("portfolio_holdings.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("sold_on", sa.Date, nullable=False),
    sa.Column("shares", sa.Numeric(20, 6), nullable=False),
    # Per share, in the security's own currency - the same units as the lot's
    # purchase price, so the two subtract directly.
    sa.Column("price", sa.Numeric(20, 6), nullable=False),
    # USD per unit of that currency ON the sale date. Proceeds convert at what
    # they were worth when received; the lot's cost at what it was worth when
    # paid. Same two-rate rule as everywhere else.
    sa.Column("usd_rate", sa.Numeric(20, 10)),
    sa.Column("created", sa.TIMESTAMP, server_default=sa.text("CURRENT_TIMESTAMP")),
)


# The analysis framework (see migrations/006): the sections every business is
# put through, the headings within each section, and the questions under each
# heading. Edited from the Analyses pages, so it lives here rather than in code.
#
# `position` orders siblings. A new row goes after the last, and a removed one
# leaves a gap the ordering does not notice. Reordering a section's headings
# renumbers them 1, 2, 3... (the migration's own comment predates that, and is
# left alone: editing an applied migration changes its recorded checksum).
# Removing a heading removes its questions; sections are not removed from the
# pages.
#
# The template and every business analysis share these tables (see
# migrations/007): a section with no `analysis_id` is the template's, and one
# with an `analysis_id` belongs to that analysis - a copy of the template taken
# when the analysis was started, and independent of it from then on.
framework_sections = sa.Table(
    "framework_sections",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("analysis_id", sa.Integer, sa.ForeignKey("analyses.id", ondelete="CASCADE")),
    sa.Column("title", sa.String(255), nullable=False),
    # Optional - NULL rather than an empty string when there is none.
    sa.Column("description", sa.Text),
    sa.Column("position", sa.Integer, nullable=False),
    sa.Column("created", sa.TIMESTAMP, server_default=sa.text("CURRENT_TIMESTAMP")),
)

framework_headings = sa.Table(
    "framework_headings",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column(
        "section_id", sa.Integer, sa.ForeignKey("framework_sections.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("title", sa.String(255), nullable=False),
    sa.Column("position", sa.Integer, nullable=False),
    sa.Column("created", sa.TIMESTAMP, server_default=sa.text("CURRENT_TIMESTAMP")),
)

framework_questions = sa.Table(
    "framework_questions",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column(
        "heading_id", sa.Integer, sa.ForeignKey("framework_headings.id", ondelete="CASCADE"),
        nullable=False,
    ),
    # A question or a task, as it is shown.
    sa.Column("text", sa.Text, nullable=False),
    # The question put the way an AI model should be asked it (see
    # migrations/008). Saved on the template and on an analysis alike, and
    # copied with the question when an analysis starts. NULL when there is none.
    sa.Column("prompt", sa.Text),
    # What was written in answer - only ever on an analysis's questions, since
    # the template's answer boxes are not saved. NULL when there is none yet.
    sa.Column("answer", MEDIUMTEXT),
    # When the question was marked to monitor (see migrations/010) - only ever
    # on an analysis's questions. NULL while it is not monitored.
    sa.Column("monitored_at", sa.DateTime),
    sa.Column("position", sa.Integer, nullable=False),
    sa.Column("created", sa.TIMESTAMP, server_default=sa.text("CURRENT_TIMESTAMP")),
)


# The order Consolidated Analysis shows its metrics in, as dragged (see
# migrations/009). Empty means the default order, the one the code lists.
consolidated_row_order = sa.Table(
    "consolidated_row_order",
    metadata,
    sa.Column("metric", sa.String(100), primary_key=True),
    sa.Column("position", sa.Integer, nullable=False),
)

# Consolidated Analysis' rows hidden or shown against the default (see migrations/013).
consolidated_row_visibility = sa.Table(
    "consolidated_row_visibility",
    metadata,
    sa.Column("metric", sa.String(100), primary_key=True),
    sa.Column("hidden", sa.Boolean, nullable=False),
)

# The Company Screener's columns in the order they were dragged into (see
# migrations/014). Empty means the default order, the one the code lists.
screener_column_order = sa.Table(
    "screener_column_order",
    metadata,
    sa.Column("column_key", sa.String(50), primary_key=True),
    sa.Column("position", sa.Integer, nullable=False),
)

# The Company Screener's columns hidden or shown against the default (see migrations/014).
screener_column_visibility = sa.Table(
    "screener_column_visibility",
    metadata,
    sa.Column("column_key", sa.String(50), primary_key=True),
    sa.Column("hidden", sa.Boolean, nullable=False),
)


# One business analysis per company (see migrations/007). The analysis itself
# is its copy of the framework, in the framework tables under this id.
analyses = sa.Table(
    "analyses",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    # NULL for a company that could not be found, which has only a name. The
    # unique key keeps one analysis per ticker; NULLs do not collide, and the
    # application keeps ticker-less analyses one per name.
    sa.Column("ticker", sa.String(50)),
    sa.Column("company_name", sa.String(255), nullable=False),
    # Where the company ended up once it had been put through the framework
    # (see migrations/011): one of app.models.VERDICTS, and NULL while nothing
    # has been decided.
    sa.Column("verdict", sa.String(20)),
    # When that verdict was last set. NULL with no verdict.
    sa.Column("decided_at", sa.DateTime),
    # Why it was rejected - the flags, or the parameters it failed. Markdown,
    # like an answer.
    sa.Column("reason", MEDIUMTEXT),
    # The case for owning it: explained like you are five, and in full (see
    # migrations/012). Both Markdown's source; the ELI5 thesis is what the
    # Analyses list shows.
    sa.Column("thesis_eli5", MEDIUMTEXT),
    sa.Column("thesis", MEDIUMTEXT),
    # The price worth paying, in the MAJOR unit of the currency the stock
    # trades in. Whether today's price is under it is worked out at render.
    sa.Column("buy_below", sa.Numeric(20, 6)),
    sa.Column("created", sa.TIMESTAMP, server_default=sa.text("CURRENT_TIMESTAMP")),
    sa.UniqueConstraint("ticker"),
)
