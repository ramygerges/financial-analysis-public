"""
Read-only verification against the user's REAL database.

Opt-in: skipped unless VERIFY_REAL_DB=1, so a plain `pytest` run never touches
anything but the throwaway instance. Every query here is a SELECT - this module
must never contain INSERT/UPDATE/DELETE/DDL.

Two things it proves that synthetic fixtures can't:
1. app/db/tables.py matches the real live schema, column for column.
2. The rewritten consolidated-analysis engine reproduces the original
   implementation's output exactly on real companies, with all their real
   messiness (NULL columns, missing statement types for a fiscal date,
   negative operating income, tiny/huge share counts, non-USD currencies).
"""

import os

import pytest
import sqlalchemy as sa

from app.config import get_settings
from app.db.repositories import balance_sheets, cash_flow_statements, companies, financial_metrics, income_statements
from app.db.tables import metadata
from app.services.consolidated_analysis import StatementBundle, build_consolidated_rows, calculate_row
from tests.reference.legacy_consolidated import calculate_financial_metrics as legacy_calculate

pytestmark = pytest.mark.skipif(
    os.environ.get("VERIFY_REAL_DB") != "1",
    reason="Read-only real-database checks are opt-in: set VERIFY_REAL_DB=1",
)

SAMPLE_COMPANY_LIMIT = int(os.environ.get("VERIFY_REAL_DB_COMPANIES", "150"))


@pytest.fixture(scope="module")
def real_engine():
    settings = get_settings()
    engine = sa.create_engine(settings.database_url, pool_pre_ping=True)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def real_conn(real_engine):
    with real_engine.connect() as conn:
        yield conn


def test_declared_schema_matches_the_real_database(real_engine):
    inspector = sa.inspect(real_engine)
    db_tables = set(inspector.get_table_names())

    for table in metadata.tables.values():
        assert table.name in db_tables, f"{table.name} missing from the real database"
        real_columns = {col["name"] for col in inspector.get_columns(table.name)}
        declared_columns = {col.name for col in table.columns}
        assert declared_columns == real_columns, (
            f"{table.name} drift - only declared: {declared_columns - real_columns}, "
            f"only in database: {real_columns - declared_columns}"
        )


def _sample_company_ids(conn, limit: int) -> list[int]:
    """A spread of companies across the id range, not just the first N."""
    rows = conn.execute(
        sa.text(
            "SELECT DISTINCT company_id FROM income_statements "
            "WHERE period = 'annual' ORDER BY company_id"
        )
    ).scalars().all()
    if len(rows) <= limit:
        return list(rows)
    step = len(rows) // limit
    return [rows[i * step] for i in range(limit)]


@pytest.mark.parametrize("period", ["annual", "quarter"])
def test_rewritten_engine_matches_legacy_on_real_companies(real_conn, period):
    company_ids = _sample_company_ids(real_conn, SAMPLE_COMPANY_LIMIT)
    assert company_ids, "no companies found in the real database"

    compared_rows = 0
    for company_id in company_ids:
        income = income_statements.fetch_all_for_company_and_period(real_conn, company_id, period)
        balance = balance_sheets.fetch_all_for_company_and_period(real_conn, company_id, period)
        cash_flow = cash_flow_statements.fetch_all_for_company_and_period(real_conn, company_id, period)
        metrics = financial_metrics.fetch_all_for_company_and_period(real_conn, company_id, period)
        if not any([income, balance, cash_flow, metrics]):
            continue

        for multiplier in (None, 1.37):
            new_rows = build_consolidated_rows(income, balance, cash_flow, metrics, conversion_multiplier=multiplier)

            # Rebuild the same per-date bundles for the legacy function.
            by_date: dict = {}
            for statement in income:
                by_date.setdefault(statement.fiscal_date, {}).update(income_statement=statement)
            for statement in balance:
                by_date.setdefault(statement.fiscal_date, {}).update(balance_sheet=statement)
            for statement in cash_flow:
                by_date.setdefault(statement.fiscal_date, {}).update(cash_flow=statement)
            for statement in metrics:
                by_date.setdefault(statement.fiscal_date, {}).update(financial_metrics=statement)

            legacy_rows: list[dict] = []
            for fiscal_date in sorted(by_date):
                legacy_rows.append(legacy_calculate(by_date[fiscal_date], legacy_rows, multiplier))

            assert new_rows == legacy_rows, f"mismatch for company_id={company_id} period={period}"
            compared_rows += len(new_rows)

    assert compared_rows > 0, "no rows were actually compared"
    print(f"\ncompared {compared_rows} real {period} rows across {len(company_ids)} companies")


def test_repositories_read_real_companies(real_conn):
    all_tickers = companies.fetch_all_tickers(real_conn)
    assert len(all_tickers) > 0
    sample_ticker = sorted(all_tickers)[0]
    company = companies.fetch_from_ticker(real_conn, sample_ticker)
    assert company is not None
    assert company.ticker == sample_ticker
    assert companies.fetch_by_id(real_conn, company.id).ticker == sample_ticker
