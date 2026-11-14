"""
The Company Screener's Industry filter: a box that finds an industry from the
letters typed (static/js/industry-search.js), out of every industry a stored
company is filed under, with how many are - and the results kept to the one
picked. The matching itself runs in the browser; what is pinned here is what
the page hands it, and what the form sends.
"""

import json
import re

import httpx
import pytest
import sqlalchemy as sa

import app.db.engine as engine_module
from app.db.repositories.screener import ScreenerFilters, count, industries, search
from app.db.tables import companies as companies_table
from app.main import app as fastapi_app
from tests.test_screener import seed_company


def file_under(conn, company, industry):
    conn.execute(sa.update(companies_table).where(companies_table.c.id == company.id).values(industry=industry))
    conn.commit()


@pytest.fixture
def filed(conn):
    for ticker, industry in [
        ("SOFT1", "Software - Application"),
        ("SOFT2", "Software - Application"),
        ("AGRI", "Agricultural Inputs"),
        ("BANK", "banks - Regional"),
        ("CODE", "5031.KL"),
        ("NUMB", "201"),
        ("NONE", None),
        ("BLANK", ""),
    ]:
        file_under(conn, seed_company(conn, ticker), industry)
    return conn


def tickers(rows):
    return sorted(row["ticker"] for row in rows)


def test_industries_are_listed_by_name_with_codes_last(filed):
    assert industries(filed) == [
        ("Agricultural Inputs", 1),
        ("banks - Regional", 1),
        ("Software - Application", 2),
        ("201", 1),
        ("5031.KL", 1),
    ]


def test_the_results_keep_to_the_industry_picked(filed):
    filters = ScreenerFilters(exclude_seen=False, industry="Software - Application")
    assert tickers(search(filed, filters)) == ["SOFT1", "SOFT2"]
    assert count(filed, filters) == 2
    assert tickers(search(filed, ScreenerFilters(exclude_seen=False))) == sorted(
        ["SOFT1", "SOFT2", "AGRI", "BANK", "CODE", "NUMB", "NONE", "BLANK"]
    )


def test_the_industry_combines_with_the_other_filters(filed):
    filters = ScreenerFilters(exclude_seen=False, industry="Software - Application", stock_exchanges=["NYSE_FAKE"])
    assert search(filed, filters) == []


@pytest.fixture
def client(filed):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: filed
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


def industry_box(body: str) -> tuple[list[list], str, str]:
    """The industries the box searches, the one it starts on, and what the form would send."""
    found = re.search(r"x-data='industrySearch\((\[.*?\]), (\"[^\"]*\")\)'", body, re.S)
    sent = re.search(r'<input type="hidden" name="industry" value="([^"]*)"', body)
    return json.loads(found.group(1)), json.loads(found.group(2)), sent.group(1)


async def test_the_box_searches_every_industry_and_the_page_is_filtered(client):
    async with client as ac:
        body = (await ac.get("/screener", params={"searched": "true", "exclude_seen": "false", "industry": "Software - Application"})).text
    options, initial, sent = industry_box(body)
    assert options == [
        ["Agricultural Inputs", 1],
        ["banks - Regional", 1],
        ["Software - Application", 2],
        ["201", 1],
        ["5031.KL", 1],
    ]
    assert initial == sent == "Software - Application"
    assert 'id="industry" type="text" value="Software - Application"' in body
    assert "/static/js/industry-search.js" in body
    assert "<span class=\"font-semibold\">2</span> companies matched" in body
    assert ">SOFT1<" in body and ">SOFT2<" in body and ">AGRI<" not in body


async def test_no_industry_picked_is_any(client):
    async with client as ac:
        body = (await ac.get("/screener", params={"searched": "true", "exclude_seen": "false", "industry": ""})).text
    options, initial, sent = industry_box(body)
    assert initial == sent == ""
    assert 'placeholder="Any &mdash; type to search"' in body
    assert "<span class=\"font-semibold\">8</span> companies matched" in body


async def test_an_industry_no_company_has_stays_on_show(client):
    async with client as ac:
        body = (await ac.get("/screener", params={"searched": "true", "exclude_seen": "false", "industry": "Uranium"})).text
    options, initial, sent = industry_box(body)
    assert options[0] == ["Uranium", 0]
    assert initial == sent == "Uranium"
    assert "No companies match these filters." in body


async def test_the_csv_keeps_to_the_industry(client):
    async with client as ac:
        response = await ac.get("/screener.csv", params={"exclude_seen": "false", "industry": "Agricultural Inputs"})
    lines = response.text.strip().splitlines()
    assert len(lines) == 2 and lines[1].startswith("AGRI,")
