"""
View Metrics' statement tabs - Financial Metrics, Income Statement, Balance
Sheet and Cash Flow - show one period at a time: annual by default, quarterly
when asked. Before, every statement came back together, and a table put a
year's figures beside a quarter's with nothing but the column's date between
them.

The company here has two annual statements of each kind, for 2023 and 2024,
and three quarterly ones for March, June and September 2024 - months no annual
statement shares, so a column heading says which period it came from.
"""

import re
from datetime import date

import httpx
import pytest

import app.db.engine as engine_module
from app.db.repositories import balance_sheets, cash_flow_statements, companies, financial_metrics, income_statements
from app.main import app as fastapi_app
from tests.fixtures.sample_data import (
    make_balance_sheet,
    make_cash_flow_statement,
    make_company,
    make_financial_metrics,
    make_income_statement,
)

ANNUAL = (date(2023, 12, 31), date(2024, 12, 31))
QUARTERS = (date(2024, 3, 31), date(2024, 6, 30), date(2024, 9, 30))
TABS = ("Financial Metrics", "Income Statement", "Balance Sheet", "Cash Flow")


@pytest.fixture
def client(conn):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def company(conn):
    company = companies.insert(conn, make_company(ticker="TSTX"))
    for period, days in (("annual", ANNUAL), ("quarter", QUARTERS)):
        income_statements.bulk_insert_new(conn, [make_income_statement(company.id, day, period) for day in days])
        balance_sheets.bulk_insert_new(conn, [make_balance_sheet(company.id, day, period) for day in days])
        cash_flow_statements.bulk_insert_new(conn, [make_cash_flow_statement(company.id, day, period) for day in days])
        financial_metrics.bulk_insert_new(conn, [make_financial_metrics(company.id, day, period) for day in days])
    return company


def columns(body: str) -> list[str]:
    """Every statement table's date columns, in order, all four tables together."""
    return re.findall(r'<th scope="col" class="whitespace-nowrap px-4 py-2\.5 text-right[^"]*">(\w{3} \d{4})</th>', body)


def counts(body: str) -> dict[str, int]:
    """The number each statement tab carries."""
    return {
        label: int(count)
        for label, count in re.findall(r"(Financial Metrics|Income Statement|Balance Sheet|Cash Flow) <span[^>]*>\((\d+)\)</span>", body)
    }


async def page(client, company, **params):
    async with client as ac:
        response = await ac.get(f"/metrics/{company.id}", params=params)
    assert response.status_code == 200
    return response.text


class TestOnePeriodAtATime:
    async def test_annual_by_default_newest_first(self, client, company):
        body = await page(client, company)
        assert columns(body) == ["Dec 2024", "Dec 2023"] * 4
        assert counts(body) == dict.fromkeys(TABS, 2)

    async def test_quarterly_when_asked(self, client, company):
        body = await page(client, company, period="quarter")
        assert columns(body) == ["Sep 2024", "Jun 2024", "Mar 2024"] * 4
        assert counts(body) == dict.fromkeys(TABS, 3)

    async def test_anything_else_is_annual(self, client, company):
        assert columns(await page(client, company, period="monthly")) == ["Dec 2024", "Dec 2023"] * 4

    async def test_a_period_with_nothing_stored_says_which(self, client, conn):
        bare = companies.insert(conn, make_company(ticker="BARE"))
        income_statements.bulk_insert_new(conn, [make_income_statement(bare.id, ANNUAL[0])])
        body = await page(client, bare, period="quarter")
        assert "No quarterly income statements stored yet." in body
        assert "No quarterly cash flow statements stored yet." in body


class TestTheSwitch:
    async def test_it_offers_both_and_marks_the_one_on_show(self, client, company):
        body = await page(client, company, period="quarter")
        links = re.findall(r'<a href="\?period=(\w+)" :href="`\?period=\w+#\$\{tab\}`"( aria-current="true")?', body)
        assert links == [("annual", ""), ("quarter", ' aria-current="true"')]

    async def test_it_keeps_the_open_tab_and_shows_only_on_the_statement_tabs(self, client, company):
        """The tab is in the hash: each link takes it along, so switching lands back on the same table."""
        body = await page(client, company)
        assert """x-show="['metrics', 'income', 'balance', 'cashflow'].includes(tab)" x-cloak aria-label="Period\"""" in body

    async def test_trends_stay_annual_whichever_is_on_show(self, client, company):
        async with client as ac:
            trends = (await ac.get(f"/metrics/{company.id}/trends.json")).json()
        assert trends["labels"] == ["2023-12-31", "2024-12-31"]
