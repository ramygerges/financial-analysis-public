"""
Test fixtures. Connect exclusively to the throwaway local MySQL instance under
`.devdb/` (see scripts/devdb.sh) - NEVER to the real database.

This matters concretely here: the real `financial_analysis` database lives on
the same machine, on MySQL's default port, and the fixtures below truncate
tables between tests. The throwaway instance is deliberately isolated by port
(3307, not 3306) and database name (`financial_analysis_test`), and
`_assert_throwaway_target` below hard-fails if either of those is ever pointed
somewhere else. The app's own .env is not consulted by the test suite at all.
"""

import os

import pytest
import sqlalchemy as sa

TEST_DB_HOST = os.environ.get("TEST_DB_HOST", "127.0.0.1")
TEST_DB_PORT = int(os.environ.get("TEST_DB_PORT", "3307"))
TEST_DB_USER = os.environ.get("TEST_DB_USER", "fadev")
TEST_DB_PASSWORD = os.environ.get("TEST_DB_PASSWORD", "fadev_local_only")
TEST_DB_NAME = os.environ.get("TEST_DB_NAME", "financial_analysis_test")

TEST_DATABASE_URL = (
    f"mysql+pymysql://{TEST_DB_USER}:{TEST_DB_PASSWORD}"
    f"@{TEST_DB_HOST}:{TEST_DB_PORT}/{TEST_DB_NAME}?charset=utf8mb4"
)

# The only (port, database) pair these destructive fixtures may ever target.
THROWAWAY_PORT = 3307
THROWAWAY_DB_NAME = "financial_analysis_test"


def _assert_throwaway_target() -> None:
    if TEST_DB_PORT != THROWAWAY_PORT or TEST_DB_NAME != THROWAWAY_DB_NAME:
        pytest.exit(
            "Refusing to run: the test suite truncates tables and may only target the "
            f"throwaway instance (port {THROWAWAY_PORT}, database '{THROWAWAY_DB_NAME}'). "
            f"Got port {TEST_DB_PORT}, database '{TEST_DB_NAME}'.",
            returncode=1,
        )


@pytest.fixture(scope="session")
def test_engine():
    _assert_throwaway_target()
    engine = sa.create_engine(TEST_DATABASE_URL, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            conn.execute(sa.text("SELECT 1"))
    except Exception as exc:  # pragma: no cover - environment/setup guard
        pytest.exit(
            "Cannot reach the throwaway test MySQL instance at "
            f"{TEST_DB_HOST}:{TEST_DB_PORT} ({exc}). Start it with "
            "`./scripts/devdb.sh start` - see README.md."
        )
    yield engine
    engine.dispose()


@pytest.fixture(autouse=True)
def _clean_database(request):
    """
    Every test starts from an empty database. Deleting `companies` cascades
    (ON DELETE CASCADE) to the 4 statement tables, so one statement clears
    those. The portfolio tables hang off no company - a portfolio holds what you
    own, not what you have ingested - so nothing cascades to them and they have
    to be cleared by name, or one test's holdings become the next test's opening
    balance. `portfolio_dividends` is keyed on the TICKER rather than a holding,
    so it does not even cascade from `portfolio_holdings` the way sales do: left
    out of this list, a dividend history outlives not just the test that wrote
    it but the whole run. Skipped for tests that never touch the database
    (e.g. pure-function unit tests) to avoid an unnecessary connection - note
    this fixture deliberately does NOT take `test_engine` as a parameter, since
    that would itself add it to `request.fixturenames` below and defeat the
    check for every test.
    """
    needs_db = "test_engine" in request.fixturenames or "conn" in request.fixturenames
    if not needs_db:
        yield
        return
    engine = request.getfixturevalue("test_engine")
    with engine.connect() as conn:
        # `schema_migrations` is cleared too: the test database gets its schema
        # from tests/schema.sql fully-formed, never by running migrations, so an
        # empty ledger is its true state - and it is what the baseline tests in
        # test_migrations.py need to start from.
        for table in (
            "companies",
            "portfolio_holdings",  # cascades to portfolio_sales
            "portfolio_quotes",
            "portfolio_dividends",
            "framework_sections",  # cascades to headings, and they to questions
            "analyses",
            "consolidated_row_order",
            "consolidated_row_visibility",
            "screener_column_order",
            "screener_column_visibility",
            "schema_migrations",
        ):
            conn.execute(sa.text(f"DELETE FROM {table}"))
        conn.commit()
    yield


@pytest.fixture
def conn(test_engine):
    with test_engine.connect() as connection:
        yield connection


@pytest.fixture(autouse=True)
def _no_market_prices(monkeypatch):
    """
    Consolidated Analysis and View Metrics compare their values with the
    market's prices, which they ask Yahoo for (app/services/market_prices.py).
    No test reaches the network: by default Yahoo has no price history for
    anything and no exchange rate, and a test that wants them serves its own by
    patching the same two functions. Tests of those two functions call them
    through a reference taken at import, which this does not replace.
    """
    from app.services import market_prices

    async def no_history(client, symbol):
        return None

    async def no_rate(client, from_currency, to_currency, on=None):
        return 1.0 if from_currency and from_currency == to_currency else None

    monkeypatch.setattr(market_prices, "price_history", no_history)
    monkeypatch.setattr(market_prices, "exchange_rate", no_rate)
