from datetime import date

from app.db.repositories import balance_sheets, cash_flow_statements, companies, financial_metrics, income_statements
from tests.fixtures.sample_data import (
    make_balance_sheet,
    make_cash_flow_statement,
    make_company,
    make_financial_metrics,
    make_income_statement,
)


def test_insert_and_fetch_company_by_ticker_and_id(conn):
    inserted = companies.insert(conn, make_company(ticker="ABCD"))
    assert inserted.id is not None

    by_ticker = companies.fetch_from_ticker(conn, "ABCD")
    by_id = companies.fetch_by_id(conn, inserted.id)

    assert by_ticker.id == inserted.id
    assert by_id.ticker == "ABCD"
    assert by_id.name == inserted.name


def test_fetch_from_ticker_returns_none_when_missing(conn):
    assert companies.fetch_from_ticker(conn, "NOPE") is None


def test_fetch_all_tickers(conn):
    companies.insert(conn, make_company(ticker="AAAA", stock_exchange_short_name="EX1"))
    companies.insert(conn, make_company(ticker="BBBB", stock_exchange_short_name="EX2"))
    assert companies.fetch_all_tickers(conn) == {"AAAA", "BBBB"}


def test_set_seen(conn):
    company = companies.insert(conn, make_company(ticker="SEEN", seen=False))
    companies.set_seen(conn, company.id, True)
    assert companies.fetch_by_id(conn, company.id).seen is True


def test_statement_bulk_insert_and_fetch_round_trip(conn):
    company = companies.insert(conn, make_company(ticker="STMT"))

    dates = [date(2021, 12, 31), date(2022, 12, 31), date(2023, 12, 31)]
    income_statements.bulk_insert_new(conn, [make_income_statement(company.id, d) for d in dates])
    balance_sheets.bulk_insert_new(conn, [make_balance_sheet(company.id, d) for d in dates])
    cash_flow_statements.bulk_insert_new(conn, [make_cash_flow_statement(company.id, d) for d in dates])
    financial_metrics.bulk_insert_new(conn, [make_financial_metrics(company.id, d) for d in dates])

    fetched = income_statements.fetch_all_for_company_and_period(conn, company.id, "annual")
    assert [s.fiscal_date for s in fetched] == dates  # ascending order
    assert fetched[0].revenue == 100_000_000

    fetched_desc = balance_sheets.fetch_all_for_company(conn, company.id)
    assert [s.fiscal_date for s in fetched_desc] == list(reversed(dates))  # descending order

    existing = income_statements.fetch_existing_fiscal_dates(conn, company.id, "annual")
    assert existing == {"2021-12-31", "2022-12-31", "2023-12-31"}

    # WACC (DECIMAL column) should come back as a plain float, not Decimal.
    assert isinstance(balance_sheets.fetch_all_for_company(conn, company.id)[0].wacc, float)


def test_bulk_insert_of_empty_list_is_a_noop(conn):
    company = companies.insert(conn, make_company(ticker="EMPTY"))
    assert income_statements.bulk_insert_new(conn, []) == 0
    assert income_statements.fetch_all_for_company(conn, company.id) == []


def test_delete_for_company_period_range(conn):
    company = companies.insert(conn, make_company(ticker="DELR"))
    dates = [date(2020, 12, 31), date(2021, 12, 31), date(2022, 12, 31)]
    income_statements.bulk_insert_new(conn, [make_income_statement(company.id, d) for d in dates])

    deleted = income_statements.delete_for_company_period_range(
        conn, company.id, "annual", from_date=date(2021, 1, 1), to_date=date(2021, 12, 31)
    )
    assert deleted == 1

    remaining = {s.fiscal_date for s in income_statements.fetch_all_for_company(conn, company.id)}
    assert remaining == {date(2020, 12, 31), date(2022, 12, 31)}


def test_period_isolation(conn):
    company = companies.insert(conn, make_company(ticker="PRDX"))
    income_statements.bulk_insert_new(
        conn, [make_income_statement(company.id, date(2023, 12, 31), period="annual")]
    )
    income_statements.bulk_insert_new(
        conn, [make_income_statement(company.id, date(2023, 9, 30), period="quarter")]
    )

    assert len(income_statements.fetch_all_for_company_and_period(conn, company.id, "annual")) == 1
    assert len(income_statements.fetch_all_for_company_and_period(conn, company.id, "quarter")) == 1
    assert len(income_statements.fetch_all_for_company(conn, company.id)) == 2


def test_deleting_company_cascades_to_statements(conn, test_engine):
    import sqlalchemy as sa

    company = companies.insert(conn, make_company(ticker="CASC"))
    income_statements.bulk_insert_new(
        conn, [make_income_statement(company.id, date(2023, 12, 31))]
    )
    conn.execute(sa.text("DELETE FROM companies WHERE id = :id"), {"id": company.id})
    conn.commit()

    assert income_statements.fetch_all_for_company(conn, company.id) == []
