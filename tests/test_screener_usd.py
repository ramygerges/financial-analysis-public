"""
The Company Screener's market cap is in US dollars, so it sorts and filters
companies that report in different currencies on one scale.

A stored market cap is in the currency the company reports in, and is the one
on its fiscal date - so it is converted at that currency's rate on that date
(app/services/usd_rates.py). The rates go into the query from outside; these
tests hand them in directly, or serve them through market_prices.exchange_rate,
which no test lets reach Yahoo (see conftest's `_no_market_prices`).
"""

import csv
import io
from datetime import date

import httpx
import pytest

import app.db.engine as engine_module
from app.db.repositories import balance_sheets, companies, financial_metrics, income_statements, screener
from app.db.repositories.screener import ScreenerFilters, count, search, statement_currency_dates
from app.main import app as fastapi_app
from app.services import market_prices, usd_rates
from tests.fixtures.sample_data import make_balance_sheet, make_company, make_financial_metrics, make_income_statement

DEC_2024 = date(2024, 12, 31)
MAR_2025 = date(2025, 3, 31)

# Dollars per unit, as Yahoo might have them on those days.
RATES = {
    ("JPY", DEC_2024): 0.0064,
    ("JPY", MAR_2025): 0.0067,
    ("TWD", DEC_2024): 0.0305,
}


def seed(conn, ticker, *, currency="USD", market_cap, fiscal_date=DEC_2024, older=None):
    """A company whose latest annual statements are in `currency`, with that market cap."""
    company = companies.insert(conn, make_company(ticker=ticker, name=f"{ticker} Corp"))
    dates = [fiscal_date] + ([older] if older else [])
    income_statements.bulk_insert_new(conn, [make_income_statement(company.id, d, currency=currency) for d in dates])
    balance_sheets.bulk_insert_new(conn, [make_balance_sheet(company.id, d, currency=currency) for d in dates])
    financial_metrics.bulk_insert_new(
        conn, [make_financial_metrics(company.id, d, market_cap=market_cap if d == fiscal_date else 1) for d in dates]
    )
    return company


@pytest.fixture
def mixed(conn):
    # In its own currency Toyota-sized JPY dwarfs everything; in dollars it does not.
    seed(conn, "USBIG", market_cap=500_000_000_000)  # $500B
    seed(conn, "USSMALL", market_cap=50_000_000_000)  # $50B
    seed(conn, "JPCO", currency="JPY", market_cap=30_000_000_000_000, fiscal_date=MAR_2025, older=DEC_2024)  # $201B
    seed(conn, "TWCO", currency="TWD", market_cap=27_000_000_000_000)  # $823.5B
    seed(conn, "XXCO", currency="XXX", market_cap=999_000_000_000_000)  # no rate at all
    return conn


def tickers(rows):
    return [row["ticker"] for row in rows]


def test_the_rates_wanted_are_each_latest_rows_currency_and_date(mixed):
    # JPCO's older December row is not its latest, so no rate is asked for it.
    assert statement_currency_dates(mixed, "annual") == [("JPY", MAR_2025), ("TWD", DEC_2024), ("XXX", DEC_2024)]


def test_market_cap_is_converted_at_the_rate_on_the_fiscal_date(mixed):
    rows = {row["ticker"]: row for row in search(mixed, ScreenerFilters(exclude_seen=False), usd_rates=RATES)}
    assert rows["USBIG"]["market_cap_usd"] == pytest.approx(500_000_000_000)
    # March's rate, the latest row's own - not December's.
    assert rows["JPCO"]["market_cap_usd"] == pytest.approx(30_000_000_000_000 * 0.0067)
    assert rows["JPCO"]["usd_rate"] == pytest.approx(0.0067)
    assert rows["JPCO"]["statement_currency"] == "JPY"
    assert rows["TWCO"]["market_cap_usd"] == pytest.approx(27_000_000_000_000 * 0.0305)
    # The reporting-currency figure is still there, unconverted.
    assert rows["JPCO"]["market_cap"] == 30_000_000_000_000


def test_sorting_by_market_cap_goes_by_dollars(mixed):
    desc = search(mixed, ScreenerFilters(exclude_seen=False, sort_by="market_cap", sort_order="desc"), usd_rates=RATES)
    assert tickers(desc) == ["TWCO", "USBIG", "JPCO", "USSMALL", "XXCO"]
    asc = search(mixed, ScreenerFilters(exclude_seen=False, sort_by="market_cap", sort_order="asc"), usd_rates=RATES)
    # No dollar figure sorts last either way, as a missing market cap always has.
    assert tickers(asc) == ["USSMALL", "JPCO", "USBIG", "TWCO", "XXCO"]


def test_the_market_cap_range_is_in_dollars(mixed):
    filters = ScreenerFilters(exclude_seen=False, market_cap_min=100_000_000_000, market_cap_max=600_000_000_000)
    assert sorted(tickers(search(mixed, filters, usd_rates=RATES))) == ["JPCO", "USBIG"]
    assert count(mixed, filters, usd_rates=RATES) == 2


def test_without_rates_only_dollar_reporters_have_a_dollar_market_cap(mixed):
    rows = {row["ticker"]: row for row in search(mixed, ScreenerFilters(exclude_seen=False))}
    assert rows["USBIG"]["market_cap_usd"] == pytest.approx(500_000_000_000)
    assert rows["JPCO"]["market_cap_usd"] is None
    assert tickers(search(mixed, ScreenerFilters(exclude_seen=False, market_cap_min=1))) == ["USBIG", "USSMALL"]


def test_the_deep_value_screens_stay_in_the_reporting_currency(mixed):
    # Cash of 40M against a 1M market cap, both in yen: below cash, whatever a dollar buys.
    company = seed(mixed, "JPCASH", currency="JPY", market_cap=1_000_000)
    rows = search(mixed, ScreenerFilters(exclude_seen=False, market_cap_less_than_cash="true"), usd_rates=RATES)
    assert company.ticker in tickers(rows)


# ---------------------------------------------------------------- the rates


async def test_rates_are_looked_up_per_currency_and_day(monkeypatch):
    asked = []

    async def rate(client, from_currency, to_currency, on=None):
        asked.append((from_currency, to_currency, on))
        if from_currency == "XXX":
            return None
        if from_currency == "KRW":
            raise httpx.ConnectError("unreachable")
        return {"JPY": 0.0064, "EUR": 1.04}[from_currency]

    monkeypatch.setattr(market_prices, "exchange_rate", rate)
    pairs = [("JPY", DEC_2024), ("EUR", DEC_2024), ("USD", DEC_2024), ("XXX", MAR_2025), ("KRW", MAR_2025), ("JPY", DEC_2024)]
    rates = await usd_rates.usd_rates(client=None, pairs=pairs)

    assert rates == {
        ("JPY", DEC_2024): 0.0064,
        ("EUR", DEC_2024): 1.04,
        ("XXX", MAR_2025): None,
        ("KRW", MAR_2025): None,
    }
    # Dollars need no rate, and each currency and day is asked for once, into USD.
    assert sorted(asked) == [
        ("EUR", "USD", DEC_2024),
        ("JPY", "USD", DEC_2024),
        ("KRW", "USD", MAR_2025),
        ("XXX", "USD", MAR_2025),
    ]


# ---------------------------------------------------------------- the page


@pytest.fixture
def client(conn, monkeypatch):
    async def rate(client, from_currency, to_currency, on=None):
        return RATES.get((from_currency, on))

    monkeypatch.setattr(market_prices, "exchange_rate", rate)
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


SEARCH = {"searched": "true", "exclude_seen": "false", "sort_by": "market_cap", "sort_order": "desc"}


async def test_the_page_lists_market_caps_in_dollars(mixed, client):
    async with client as ac:
        response = await ac.get("/screener", params=SEARCH)
    assert response.status_code == 200
    body = response.text
    assert "Market cap (USD)" in body
    # Biggest in dollars first, and the yen giant no longer at the top.
    assert [t for t in ("TWCO", "USBIG", "JPCO", "USSMALL", "XXCO") if t in body] == ["TWCO", "USBIG", "JPCO", "USSMALL", "XXCO"]
    assert body.index(">TWCO<") < body.index(">USBIG<") < body.index(">JPCO<")
    assert "823,500,000,000" in body
    # Hovering says what it was converted from, and at what rate.
    assert "JPY 30,000,000,000,000 at 1 USD = 149.25 JPY, the rate on 2025-03-31" in body
    assert "No XXX to USD rate for 2024-12-31" in body


async def test_the_csv_carries_both_market_caps(mixed, client):
    async with client as ac:
        response = await ac.get("/screener.csv", params=SEARCH)
    assert response.status_code == 200
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert [row["ticker"] for row in rows] == ["TWCO", "USBIG", "JPCO", "USSMALL", "XXCO"]
    jp = next(row for row in rows if row["ticker"] == "JPCO")
    assert jp["statement_currency"] == "JPY"
    assert jp["market_cap"] == "30000000000000"
    assert float(jp["market_cap_usd"]) == pytest.approx(201_000_000_000)
