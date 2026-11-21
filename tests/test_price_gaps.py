"""
The limit prices on Consolidated Analysis, and the DCF values on View Metrics'
Valuation tab, against the market's price: "20% undervalued" under each.

The company here is set up the way Pop Mart is - statements in CNY, shares
quoted in HKD - because that is the case a wrong answer hides in: compare the
two unconverted and every percentage is off by the exchange rate, with nothing
on the page to say so. With the fixtures' figures the three limit prices are
CNY 18.00, 21.00 and 22.50 in both years - the last seven times operating
income, plus 15M of net cash, over the shares.

The latest year, 2024, is measured against today's price: at HKD 16.00 and 0.9
CNY to the HKD, CNY 14.40 - 20%, 31% and 36% below the limit prices. 2023 is
measured against its own year-end close: HKD 12.00 on Friday 29 December, at
that day's 0.95 rather than today's 0.9, is CNY 11.40 - 37%, 46% and 49% below.

Yahoo is served from dicts (see `serve`): conftest.py keeps the real one off
the network, and these put prices and rates in its place.
"""

import html
import json
import re
from datetime import date

import httpx
import pytest

import app.db.engine as engine_module
from app.db.repositories import balance_sheets, cash_flow_statements, companies, financial_metrics, income_statements
from app.main import app as fastapi_app
from app.services import market_prices
from app.services.dcf_valuation import DCFInputs, value
from app.services.market_prices import YEAR_END_WINDOW
from app.services.price_gap import close_on_or_before, describe, gap
from app.services.yahoo_client import PriceHistory
from tests.fixtures.sample_data import (
    make_balance_sheet,
    make_cash_flow_statement,
    make_company,
    make_financial_metrics,
    make_income_statement,
)

YEARS = (date(2023, 12, 31), date(2024, 12, 31))
TODAY = date(2026, 9, 21)
LAST_2023_CLOSE = date(2023, 12, 29)

# Two quarters of Pop Mart's: their limit prices are annualized, CNY 72.00,
# 84.00 and 77.54, and the September quarter is measured against its own close.
QUARTERS = (date(2024, 9, 30), date(2024, 12, 31))
LAST_Q3_CLOSE = date(2024, 9, 30)

# Pop Mart's prices, served whole: today's, and 2023's year-end close.
POP_MART_PRICES = {"9992.HK": (16.0, "HKD")}
POP_MART_YEAR_ENDS = {"9992.HK": {LAST_2023_CLOSE: 12.0}}
POP_MART_RATES = {("HKD", "CNY"): {LAST_2023_CLOSE: 0.95, TODAY: 0.9}}


@pytest.fixture
def client(conn):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


def seed(conn, ticker, *, trades_in, reports_in, years=YEARS, period="annual", shares=None, **cash_flow):
    """
    A company quoted in `trades_in` whose statements are in `reports_in` - with
    `shares`, {fiscal date: diluted share count} in place of the fixtures' 10M.
    """
    company = companies.fetch_from_ticker(conn, ticker) or companies.insert(
        conn, make_company(ticker=ticker, currency=trades_in, stock_exchange_short_name="HKSE_FAKE")
    )
    income_statements.bulk_insert_new(
        conn,
        [
            make_income_statement(
                company.id, day, period, currency=reports_in, **({"weighted_average_shs_out_dil": shares[day]} if shares else {})
            )
            for day in years
        ],
    )
    balance_sheets.bulk_insert_new(conn, [make_balance_sheet(company.id, day, period, currency=reports_in) for day in years])
    cash_flow_statements.bulk_insert_new(
        conn, [make_cash_flow_statement(company.id, day, period, currency=reports_in, **cash_flow) for day in years]
    )
    financial_metrics.bulk_insert_new(conn, [make_financial_metrics(company.id, day, period) for day in years])
    return company


@pytest.fixture
def pop_mart(conn):
    return seed(conn, "9992.HK", trades_in="HKD", reports_in="CNY")


def serve(monkeypatch, quotes=None, rates=None, year_ends=None):
    """
    Yahoo as dicts. `quotes` is {symbol: (today's price, currency)} and
    `year_ends` {symbol: {day: close}} for the closes before it; `rates` is
    {(from, to): rate} - one rate for every day, or {day: rate}. Returns what
    was asked for, so a test can check nothing was.
    """
    quotes, rates, year_ends = quotes or {}, rates or {}, year_ends or {}
    asked = []

    async def price_history(client, symbol):
        asked.append(symbol)
        if symbol not in quotes:
            return None
        price, currency = quotes[symbol]
        return PriceHistory(symbol=symbol, closes={**year_ends.get(symbol, {}), TODAY: price}, currency=currency)

    async def exchange_rate(client, from_currency, to_currency, on=None):
        asked.append(f"{from_currency}{to_currency}")
        if from_currency == to_currency:
            return 1.0
        rate = rates.get((from_currency, to_currency))
        if isinstance(rate, dict):
            found = close_on_or_before(rate, on, YEAR_END_WINDOW if on else None)
            return found[1] if found else None
        return rate

    monkeypatch.setattr(market_prices, "price_history", price_history)
    monkeypatch.setattr(market_prices, "exchange_rate", exchange_rate)
    return asked


def serve_pop_mart(monkeypatch):
    return serve(monkeypatch, POP_MART_PRICES, POP_MART_RATES, POP_MART_YEAR_ENDS)


def gaps_of(body: str) -> dict[str, str]:
    """{slot id -> the words in it} for every out-of-band percentage in a fragment."""
    return {
        slot: re.sub(r"<[^>]+>", "", words).strip()
        for slot, words in re.findall(r'<span id="(gap-\d-[\d-]+)" hx-swap-oob="true"[^>]*>(.*?)</span>\s*(?=<span id="gap-|$)', body, re.S)
    }


def shown(body: str) -> str:
    """The fragment less the workings each slot carries for its hover - what the page says without one."""
    return re.sub(r" data-gap-workings='[^']*'", "", body)


def workings_of(body: str) -> dict[str, dict | None]:
    """{slot id -> the workings its percentage carries, or None} for every slot in a fragment."""
    return {
        slot: json.loads(found) if found else None
        for slot, found in re.findall(r'<span id="(gap-\d-[\d-]+)" hx-swap-oob="true"[^>]*?(?: data-gap-workings=\'([^\']*)\')?>', body)
    }


def market_cap_of(body: str) -> tuple[str, str | None]:
    """(what the market cap slot beside the price box says, its hover) in a fragment."""
    found = re.search(r'<span id="market-cap" hx-swap-oob="true"([^>]*)>((?:[^<]*<span[^>]*>[^<]*</span>)?)</span>', body)
    assert found, "no market cap slot in the response"
    hover = re.search(r' title="([^"]*)"', found.group(1))
    return re.sub(r"<[^>]+>", "", found.group(2)).strip(), html.unescape(hover.group(1)) if hover else None


def latest_price_event(body: str) -> dict:
    found = re.search(r"\$dispatch\(\"latest-price\", (\{.*?\})\)'", body)
    assert found, "no latest-price event in the response"
    import json

    return json.loads(html.unescape(found.group(1)))


# ------------------------------------------------------------ the page itself


class TestThePage:
    async def page(self, client, **params):
        async with client as ac:
            return await ac.get("/consolidated-analysis", params={"ticker": "9992.HK", **params})

    async def test_every_limit_price_has_a_slot_for_its_percentage_and_nothing_else_does(self, client, pop_mart, monkeypatch):
        asked = serve(monkeypatch)
        body = (await self.page(client)).text
        slots = re.findall(r'<span id="(gap-\d-[\d-]+)" class="block h-4 text-xs"></span>', body)
        assert sorted(slots) == sorted(f"gap-{i}-{day}" for i in range(3) for day in ("2023-12-31", "2024-12-31"))
        # The table never waits on Yahoo: the price comes in its own request.
        assert asked == []

    async def test_the_price_box_asks_for_the_percentages_with_the_tables_dates(self, client, pop_mart, monkeypatch):
        serve(monkeypatch)
        body = (await self.page(client, from_date="2024-12-31")).text
        assert 'hx-get="http://test/consolidated-analysis/price-gaps"' in body
        assert "latestPrice(" in body and "/static/js/latest-price.js" in body
        assert '<input type="hidden" name="ticker" value="9992.HK">' in body
        assert '<input type="hidden" name="from_date" value="2024-12-31">' in body
        # Only the dates on show have slots.
        assert 'id="gap-0-2024-12-31"' in body and 'id="gap-0-2023-12-31"' not in body

    async def test_a_cells_figure_is_its_data_value_so_its_percentage_is_not_compared(self, client, pop_mart, monkeypatch):
        """The click-to-compare reads `data-value`; the cell's text also holds the percentage."""
        serve(monkeypatch)
        body = (await self.page(client)).text
        assert re.search(r'<td data-value="18\.00" @click="select\(\'Limit Price FCF DAxCapex\', \'2024-12-31\', \$el\.dataset\.value\)"', body)

    async def test_it_says_the_latest_year_meets_todays_price_and_the_rest_their_own_year_end(self, client, pop_mart, monkeypatch):
        serve(monkeypatch)
        body = (await self.page(client)).text
        assert "Today&rsquo;s price is measured against the latest year&rsquo;s limit prices, 2024-12-31." in body
        assert "measured against what the stock closed at on that year end" in body

    async def test_with_the_latest_year_filtered_out_it_says_where_todays_price_went(self, client, pop_mart, monkeypatch):
        serve(monkeypatch)
        body = (await self.page(client, to_date="2023-12-31")).text
        assert "Today&rsquo;s price goes with the latest year, 2024-12-31, outside these dates." in body

    async def test_the_price_box_starts_in_the_limit_prices_currency_and_can_switch(self, client, pop_mart, monkeypatch):
        serve(monkeypatch)
        body = (await self.page(client)).text
        assert """latestPrice("HKD", "CNY")""" in body
        assert re.search(r'<input type="hidden" name="price_currency" value="CNY" :value="currency">', body)
        buttons = re.findall(r'<button type="button" @click="show\(\'(\w+)\'\)".*?title="([^"]*)".*?>(\w+)</button>', body, re.S)
        assert buttons == [
            ("statements", "The currency the limit prices are in", "CNY"),
            ("quoted", "The currency the stock trades in", "HKD"),
        ]

    async def test_one_currency_needs_no_switch(self, client, conn, monkeypatch):
        serve(monkeypatch)
        seed(conn, "TSTX", trades_in="USD", reports_in="USD")
        async with client as ac:
            body = (await ac.get("/consolidated-analysis", params={"ticker": "TSTX"})).text
        assert 'show(\'statements\')' not in body
        assert re.search(r'<input type="hidden" name="price_currency" value="USD" :value="currency">', body)

    async def test_quarterly_figures_are_compared_too_and_the_page_says_they_are_annualized(self, client, conn, monkeypatch):
        serve(monkeypatch)
        seed(conn, "9992.HK", trades_in="HKD", reports_in="CNY", years=QUARTERS, period="quarter")
        body = (await self.page(client, period="quarter")).text
        assert 'hx-get="http://test/consolidated-analysis/price-gaps"' in body
        assert '<input type="hidden" name="period" value="quarter">' in body
        slots = re.findall(r'<span id="(gap-\d-[\d-]+)" class="block h-4 text-xs"></span>', body)
        assert sorted(slots) == sorted(f"gap-{i}-{day}" for i in range(3) for day in ("2024-09-30", "2024-12-31"))
        assert "Today&rsquo;s price is measured against the latest period&rsquo;s limit prices, 2024-12-31." in body
        assert "Annualized: a quarter&rsquo;s cash flow and operating income &times;&nbsp;4, a half year&rsquo;s &times;&nbsp;2" in body
        # And over Financials, which of its rows are.
        assert "Each period&rsquo;s own figures, but for the returns on capital: annualized" in body

    async def test_yearly_figures_say_nothing_of_annualizing(self, client, pop_mart, monkeypatch):
        serve(monkeypatch)
        assert "annualized" not in (await self.page(client)).text

    async def test_beside_the_box_is_a_slot_for_its_market_cap_not_yahoos_date(self, client, pop_mart, monkeypatch):
        serve(monkeypatch)
        body = (await self.page(client)).text
        assert '<span id="market-cap" class="text-xs text-slate-500 dark:text-slate-400"></span>' in body
        assert "`Yahoo's latest, ${latest && latest.date}`" not in body
        # Still said while it is on its way, or when there is none.
        assert "Fetching Yahoo&rsquo;s latest price&hellip;" in body
        assert "Yahoo has no price for this stock &mdash; type one in." in body


# ------------------------------------------------------------- the percentages


class TestThePercentages:
    async def fragment(self, client, **params):
        async with client as ac:
            response = await ac.get("/consolidated-analysis/price-gaps", params={"ticker": "9992.HK", **params})
        assert response.status_code == 200
        return response.text

    def year(self, gaps, day):
        return [gaps[f"gap-{i}-{day}"] for i in range(3)]

    async def test_the_latest_year_is_measured_against_todays_price_in_the_statements_currency(self, client, pop_mart, monkeypatch):
        serve_pop_mart(monkeypatch)
        body = await self.fragment(client)
        assert self.year(gaps_of(body), "2024-12-31") == ["20% undervalued", "31% undervalued", "36% undervalued"]
        # Nothing beside the box says what the price comes to in CNY: its own switch shows that.
        assert "= CNY" not in body and "the currency the limit prices are in" not in body

    async def test_an_earlier_year_is_measured_against_its_own_year_end_close_at_that_days_rate(self, client, pop_mart, monkeypatch):
        """HKD 12.00 at 0.95 is CNY 11.40. At today's rate it would be 40%, 49% and 52%; at today's price, 20%, 31% and 36%."""
        serve_pop_mart(monkeypatch)
        body = await self.fragment(client)
        assert self.year(gaps_of(body), "2023-12-31") == ["37% undervalued", "46% undervalued", "49% undervalued"]
        # Hovering names the close, and what it came to in the statements' currency.
        assert 'title="The 29 Dec 2023 close, HKD 12.00 or CNY 11.40, is 37% below this limit price"' in body

    async def test_a_quarters_annualized_limit_prices_are_measured_like_a_years(self, client, conn, monkeypatch):
        """
        CNY 72.00, 84.00 and 85.50: today's HKD 16.00 at 0.9 is CNY 14.40, and the
        September quarter's close, HKD 12.00 at 0.95, CNY 11.40. Unannualized they
        would be 20% undervalued at best, and the rest overvalued.
        """
        seed(conn, "9992.HK", trades_in="HKD", reports_in="CNY", years=QUARTERS, period="quarter")
        serve(monkeypatch, POP_MART_PRICES, {("HKD", "CNY"): {LAST_Q3_CLOSE: 0.95, TODAY: 0.9}}, {"9992.HK": {LAST_Q3_CLOSE: 12.0}})
        body = await self.fragment(client, period="quarter")
        gaps = gaps_of(body)
        assert self.year(gaps, "2024-12-31") == ["80% undervalued", "83% undervalued", "83% undervalued"]
        assert self.year(gaps, "2024-09-30") == ["84% undervalued", "86% undervalued", "87% undervalued"]
        earlier = workings_of(body)["gap-0-2024-09-30"]
        assert earlier["heading"] == "Against the quarter-end close"
        assert earlier["steps"][-1]["note"] == "(72.00 − 11.40) ÷ 72.00"

    async def test_without_a_period_the_percentages_are_the_years(self, client, conn, monkeypatch):
        """A page loaded before the box sent its period asks for these: annual, as it always did."""
        seed(conn, "9992.HK", trades_in="HKD", reports_in="CNY")
        seed(conn, "9992.HK", trades_in="HKD", reports_in="CNY", years=QUARTERS, period="quarter")
        serve_pop_mart(monkeypatch)
        gaps = gaps_of(await self.fragment(client))
        assert self.year(gaps, "2024-12-31") == ["20% undervalued", "31% undervalued", "36% undervalued"]
        assert "gap-0-2024-09-30" not in gaps

    async def test_the_price_box_is_told_yahoos_price_as_it_would_be_typed_in_both_currencies(self, client, pop_mart, monkeypatch):
        serve(monkeypatch, {"9992.HK": (155.10000610351562, "HKD")}, {("HKD", "CNY"): 0.9})
        assert latest_price_event(await self.fragment(client)) == {
            "price": "155.1",
            "currency": "HKD",
            "date": "21 Sep 2026",
            "statements": "CNY",
            "statements_price": "139.59",
            "rate": 0.9,
        }

    async def test_a_typed_price_moves_the_latest_year_and_nothing_else(self, client, pop_mart, monkeypatch):
        serve_pop_mart(monkeypatch)
        gaps = gaps_of(await self.fragment(client, price="24"))
        # CNY 21.60 against 18.00, 21.00 and 22.50.
        assert self.year(gaps, "2024-12-31") == ["20% overvalued", "3% overvalued", "4% undervalued"]
        assert self.year(gaps, "2023-12-31") == ["37% undervalued", "46% undervalued", "49% undervalued"]

    async def test_the_latest_year_is_the_companys_even_when_the_dates_shown_stop_earlier(self, client, pop_mart, monkeypatch):
        """With 2024 filtered out, 2023 is still an earlier year: its own close, not today's price."""
        serve_pop_mart(monkeypatch)
        gaps = gaps_of(await self.fragment(client, to_date="2023-12-31"))
        assert sorted(gaps) == [f"gap-{i}-2023-12-31" for i in range(3)]
        assert self.year(gaps, "2023-12-31") == ["37% undervalued", "46% undervalued", "49% undervalued"]

    async def test_an_earlier_year_with_no_close_near_its_year_end_has_none_and_nothing_is_said(self, client, pop_mart, monkeypatch):
        """A stock that listed in 2024 closed nowhere near 31 December 2023."""
        serve(monkeypatch, POP_MART_PRICES, POP_MART_RATES)
        body = await self.fragment(client)
        assert self.year(gaps_of(body), "2023-12-31") == ["", "", ""]
        assert self.year(gaps_of(body), "2024-12-31") == ["20% undervalued", "31% undervalued", "36% undervalued"]
        assert "no close near" not in shown(body)
        # Only the hover says why.
        assert workings_of(body)["gap-0-2023-12-31"]["missing"] == "Yahoo has no close near this year end to measure it against."

    async def test_overvalued_is_red_and_undervalued_green(self, client, pop_mart, monkeypatch):
        serve(monkeypatch, {"9992.HK": (16.0, "HKD")}, {("HKD", "CNY"): 0.9})
        async with client as ac:
            cheap = (await ac.get("/consolidated-analysis/price-gaps", params={"ticker": "9992.HK"})).text
            dear = (await ac.get("/consolidated-analysis/price-gaps", params={"ticker": "9992.HK", "price": "24"})).text
        assert 'text-emerald-600' in cheap and 'text-rose-600' not in cheap
        assert 'text-rose-600' in dear
        assert 'title="Today&#39;s price is 20% below this limit price"' in cheap
        assert 'title="Your price is 20% above this limit price"' in dear

    async def test_without_a_rate_nothing_is_compared_and_the_line_says_why(self, client, pop_mart, monkeypatch):
        serve(monkeypatch, POP_MART_PRICES, year_ends=POP_MART_YEAR_ENDS)
        body = await self.fragment(client)
        assert set(gaps_of(body).values()) == {""}
        assert "Yahoo has no HKD to CNY rate, so the limit prices in CNY can&rsquo;t be compared with it." in body

    async def test_without_any_price_every_slot_is_emptied(self, client, pop_mart, monkeypatch):
        serve(monkeypatch)
        body = await self.fragment(client)
        assert len(gaps_of(body)) == 6 and set(gaps_of(body).values()) == {""}
        assert latest_price_event(body)["price"] is None
        # Nothing to say about year ends for a stock Yahoo does not price at all -
        # but the hover says why there is no percentage.
        assert "no close near" not in shown(body)
        assert workings_of(body)["gap-0-2024-12-31"]["missing"] == "Yahoo has no price for this stock. Type one in above the table."

    async def test_a_price_that_is_not_a_price_is_refused_and_the_earlier_years_stand(self, client, pop_mart, monkeypatch):
        serve_pop_mart(monkeypatch)
        body = await self.fragment(client, price="0")
        assert self.year(gaps_of(body), "2024-12-31") == ["", "", ""]
        assert self.year(gaps_of(body), "2023-12-31") == ["37% undervalued", "46% undervalued", "49% undervalued"]
        assert "A price has to be more than zero." in body

    async def test_only_the_dates_on_show_are_filled(self, client, pop_mart, monkeypatch):
        serve_pop_mart(monkeypatch)
        gaps = gaps_of(await self.fragment(client, from_date="2024-01-01"))
        assert sorted(gaps) == [f"gap-{i}-2024-12-31" for i in range(3)]

    async def test_a_negative_limit_price_has_no_percentage(self, client, conn, monkeypatch):
        """Eight years of negative free cash flow is no price at all - not a bargain of hundreds of percent."""
        serve_pop_mart(monkeypatch)
        seed(conn, "9992.HK", trades_in="HKD", reports_in="CNY", operating_cash_flow=-50_000_000)
        gaps = gaps_of(await self.fragment(client))
        assert gaps["gap-0-2024-12-31"] == gaps["gap-0-2023-12-31"] == ""
        assert gaps["gap-1-2024-12-31"] == "31% undervalued"

    async def test_a_london_price_in_pence_is_compared_in_pounds(self, client, conn, monkeypatch):
        """GBp 2,000 is GBP 20.00 - against an 18.00 limit, 11% overvalued rather than a hundredfold wrong."""
        asked = serve(monkeypatch, {"ADM.L": (2000.0, "GBp")}, year_ends={"ADM.L": {LAST_2023_CLOSE: 1500.0}})
        seed(conn, "ADM.L", trades_in="GBp", reports_in="GBP")
        async with client as ac:
            body = (await ac.get("/consolidated-analysis/price-gaps", params={"ticker": "ADM.L"})).text
        gaps = gaps_of(body)
        assert gaps["gap-0-2024-12-31"] == "11% overvalued"
        # GBp 1,500 at the 2023 year end is GBP 15.00: 17% below the 18.00 limit.
        assert gaps["gap-0-2023-12-31"] == "17% undervalued"
        assert "= GBP" not in body
        assert asked == ["ADM.L"]

    async def test_statements_in_the_trading_currency_need_no_conversion_line(self, client, conn, monkeypatch):
        serve(monkeypatch, {"TSTX": (15.0, "USD")})
        seed(conn, "TSTX", trades_in="USD", reports_in="USD")
        async with client as ac:
            body = (await ac.get("/consolidated-analysis/price-gaps", params={"ticker": "TSTX"})).text
        assert gaps_of(body)["gap-0-2024-12-31"] == "17% undervalued"
        assert "the currency the limit prices are in" not in body

    async def test_shown_in_the_statements_currency_nothing_is_said_of_the_price_as_traded(self, client, pop_mart, monkeypatch):
        serve_pop_mart(monkeypatch)
        body = await self.fragment(client, price_currency="CNY")
        assert "as traded" not in body
        assert "the currency the limit prices are in" not in body

    async def test_a_price_typed_in_the_statements_currency_is_measured_as_that(self, client, pop_mart, monkeypatch):
        """CNY 21.60 is HKD 24.00 at 0.9: the same percentages as typing 24 in HKD."""
        serve_pop_mart(monkeypatch)
        body = await self.fragment(client, price="21.6", price_currency="CNY")
        assert self.year(gaps_of(body), "2024-12-31") == ["20% overvalued", "3% overvalued", "4% undervalued"]
        assert 'title="Your price is 20% above this limit price"' in body
        assert "as traded" not in body

    async def test_yahoos_price_shown_in_the_statements_currency_and_sent_back_is_still_yahoos(self, client, pop_mart, monkeypatch):
        serve_pop_mart(monkeypatch)
        body = await self.fragment(client, price="14.4", price_currency="CNY")
        assert 'title="Today&#39;s price is 20% below this limit price"' in body

    async def test_any_other_currency_is_taken_to_be_the_one_the_stock_trades_in(self, client, pop_mart, monkeypatch):
        serve_pop_mart(monkeypatch)
        gaps = gaps_of(await self.fragment(client, price="24", price_currency="EUR"))
        assert self.year(gaps, "2024-12-31") == ["20% overvalued", "3% overvalued", "4% undervalued"]

    async def test_without_a_rate_a_price_in_the_statements_currency_is_refused(self, client, pop_mart, monkeypatch):
        serve(monkeypatch, POP_MART_PRICES, year_ends=POP_MART_YEAR_ENDS)
        body = await self.fragment(client, price="21.6", price_currency="CNY")
        assert "Yahoo has no HKD to CNY rate, so a price in CNY can&#39;t be used." in body
        assert set(gaps_of(body).values()) == {""}

    async def test_without_a_rate_the_line_falls_back_to_the_trading_currency(self, client, pop_mart, monkeypatch):
        serve(monkeypatch, POP_MART_PRICES, year_ends=POP_MART_YEAR_ENDS)
        body = await self.fragment(client, price_currency="CNY")
        assert "as traded" not in body
        assert "Yahoo has no HKD to CNY rate, so the limit prices in CNY can&rsquo;t be compared with it." in body
        assert latest_price_event(body)["statements"] is None

    async def test_a_lever_style_shaped_price_in_dollars(self, client, conn, monkeypatch):
        """Reports in USD, trades in HKD: the box shows USD 0.17 for HKD 1.33, and nothing beside it the HKD."""
        serve(monkeypatch, {"1346.HK": (1.33, "HKD")}, {("HKD", "USD"): 0.1275})
        seed(conn, "1346.HK", trades_in="HKD", reports_in="USD")
        async with client as ac:
            body = (await ac.get("/consolidated-analysis/price-gaps", params={"ticker": "1346.HK", "price_currency": "USD"})).text
        event = latest_price_event(body)
        # Rounded as a price is shown: four significant figures under a dollar.
        assert (event["statements"], event["statements_price"], event["rate"]) == ("USD", "0.1696", 0.1275)
        assert "as traded" not in body

    async def test_yahoos_price_as_the_box_shows_it_in_dollars_is_still_yahoos(self, client, conn, monkeypatch):
        """USD 0.1696 is HKD 1.3302 back again - rounding, not a price of its own."""
        serve(monkeypatch, {"1346.HK": (1.33, "HKD")}, {("HKD", "USD"): 0.1275})
        seed(conn, "1346.HK", trades_in="HKD", reports_in="USD")
        async with client as ac:
            body = (await ac.get(
                "/consolidated-analysis/price-gaps", params={"ticker": "1346.HK", "price": "0.1696", "price_currency": "USD"}
            )).text
        assert "Today&#39;s price is" in body and "Your price is" not in body

    async def test_a_london_price_typed_in_pounds(self, client, conn, monkeypatch):
        """GBP 20.00 is GBp 2,000 - no rate needed, just the hundred pence to the pound."""
        serve(monkeypatch, {"ADM.L": (1800.0, "GBp")})
        seed(conn, "ADM.L", trades_in="GBp", reports_in="GBP")
        async with client as ac:
            body = (await ac.get("/consolidated-analysis/price-gaps", params={"ticker": "ADM.L", "price": "20", "price_currency": "GBP"})).text
        assert gaps_of(body)["gap-0-2024-12-31"] == "11% overvalued"
        assert "as traded" not in body
        assert (latest_price_event(body)["statements_price"], latest_price_event(body)["rate"]) == ("18", 0.01)

    # ------------------------------------------------ the market cap beside the box

    async def test_the_market_cap_is_todays_price_times_the_latest_diluted_shares_in_the_statements_currency(
        self, client, pop_mart, monkeypatch
    ):
        """HKD 16.00 at 0.9 is CNY 14.40; times the fixtures' 10M diluted shares, CNY 144M."""
        serve_pop_mart(monkeypatch)
        words, hover = market_cap_of(await self.fragment(client, price_currency="CNY"))
        assert words == "Market cap CNY 144.00M"
        assert hover == "Today's price × 10.00M shares, the diluted weighted average for 2024-12-31"

    async def test_shown_in_the_trading_currency_the_market_cap_is_in_it_too(self, client, pop_mart, monkeypatch):
        serve_pop_mart(monkeypatch)
        assert market_cap_of(await self.fragment(client, price_currency="HKD"))[0] == "Market cap HKD 160.00M"

    async def test_a_typed_price_makes_its_own_market_cap(self, client, pop_mart, monkeypatch):
        serve_pop_mart(monkeypatch)
        async with client as ac:
            in_hkd, in_cny = [
                (await ac.get("/consolidated-analysis/price-gaps", params={"ticker": "9992.HK", **params})).text
                for params in ({"price": "24", "price_currency": "HKD"}, {"price": "21.6", "price_currency": "CNY"})
            ]
        words, hover = market_cap_of(in_hkd)
        assert words == "Market cap HKD 240.00M"
        assert hover.startswith("Your price × 10.00M shares")
        # Typed in the statements' currency, it stays in it.
        assert market_cap_of(in_cny)[0] == "Market cap CNY 216.00M"

    async def test_the_shares_are_the_latest_periods_whichever_dates_are_on_show(self, client, conn, monkeypatch):
        """2024's 12M shares at CNY 14.40, though only 2023 - with 8M - is on show."""
        serve_pop_mart(monkeypatch)
        seed(conn, "9992.HK", trades_in="HKD", reports_in="CNY", shares={YEARS[0]: 8_000_000, YEARS[1]: 12_000_000})
        words, hover = market_cap_of(await self.fragment(client, price_currency="CNY", to_date="2023-12-31"))
        assert words == "Market cap CNY 172.80M"
        assert hover.endswith("the diluted weighted average for 2024-12-31")

    async def test_a_london_market_cap_is_in_pounds_not_pence(self, client, conn, monkeypatch):
        """GBp 2,000 is GBP 20.00 a share: GBP 200M, not 20 billion pence."""
        serve(monkeypatch, {"ADM.L": (2000.0, "GBp")})
        seed(conn, "ADM.L", trades_in="GBp", reports_in="GBP")
        async with client as ac:
            for currency in ("GBp", "GBP"):
                body = (await ac.get("/consolidated-analysis/price-gaps", params={"ticker": "ADM.L", "price_currency": currency})).text
                assert market_cap_of(body)[0] == "Market cap GBP 200.00M"

    async def test_without_a_rate_the_market_cap_falls_back_to_the_trading_currency(self, client, pop_mart, monkeypatch):
        serve(monkeypatch, POP_MART_PRICES, year_ends=POP_MART_YEAR_ENDS)
        assert market_cap_of(await self.fragment(client, price_currency="CNY"))[0] == "Market cap HKD 160.00M"

    async def test_without_a_price_the_slot_is_emptied(self, client, pop_mart, monkeypatch):
        serve(monkeypatch)
        assert market_cap_of(await self.fragment(client)) == ("", None)

    async def test_a_price_that_is_not_a_price_has_no_market_cap(self, client, pop_mart, monkeypatch):
        serve_pop_mart(monkeypatch)
        assert market_cap_of(await self.fragment(client, price="0")) == ("", None)

    async def test_without_a_share_count_the_slot_is_emptied(self, client, conn, monkeypatch):
        serve(monkeypatch, {"NOSH": (15.0, "USD")})
        seed(conn, "NOSH", trades_in="USD", reports_in="USD", shares={day: 0 for day in YEARS})
        async with client as ac:
            body = (await ac.get("/consolidated-analysis/price-gaps", params={"ticker": "NOSH"})).text
        assert market_cap_of(body) == ("", None)

    async def test_an_unknown_ticker_answers_with_nothing(self, client, monkeypatch):
        serve(monkeypatch)
        async with client as ac:
            response = await ac.get("/consolidated-analysis/price-gaps", params={"ticker": "NOPE"})
        assert (response.status_code, response.text) == (200, "")


# ---------------------------------------------------------------- the workings


def limit_workings_of(body: str) -> dict[tuple[str, str], dict]:
    """{(metric, fiscal date) -> the workings its cell carries} for every limit price on the page."""
    found = {}
    for raw in re.findall(r"data-limit-workings='([^']*)'", body):
        workings = json.loads(raw)
        found[(workings["metric"], workings["date"])] = workings
    return found


class TestTheWorkings:
    """How each limit price, and its percentage, was reached - opened by resting the pointer on its cell."""

    async def page(self, client, **params):
        async with client as ac:
            return (await ac.get("/consolidated-analysis", params={"ticker": "9992.HK", **params})).text

    async def test_every_limit_price_cell_carries_how_it_was_worked_out(self, client, pop_mart, monkeypatch):
        serve(monkeypatch)
        body = await self.page(client)
        workings = limit_workings_of(body)
        assert set(workings) == {(column, day) for column in ("Limit Price FCF DAxCapex", "Limit Price OI MCAP", "Limit Price OI EV")
                                 for day in ("2023-12-31", "2024-12-31")}
        # Seven times operating income, plus the net cash on the table's own rows, over the shares.
        assert [step["value"] for step in workings[("Limit Price OI EV", "2024-12-31")]["steps"]] == [
            "30.00M", "7×", "210.00M", "40.00M", "0", "25.00M", "225.00M", "10.00M", "CNY 22.50",
        ]
        # The same cells' figures are still what click-to-compare reads.
        assert re.search(r'<td data-value="22\.50" @click="select\(\'Limit Price OI EV\', \'2024-12-31\', \$el\.dataset\.value\)" data-limit-workings=', body)

    async def test_only_the_tables_own_limit_cells_have_workings(self, client, pop_mart, monkeypatch):
        """Not the other rows, and not the greyed copies under Hidden rows."""
        serve(monkeypatch)
        body = await self.page(client)
        assert body.count("data-limit-workings=") == 6

    async def test_the_figure_is_underlined_to_say_there_is_more_and_the_popover_is_on_the_page(self, client, pop_mart, monkeypatch):
        serve(monkeypatch)
        body = await self.page(client)
        assert '<span data-figure class="underline decoration-slate-300 decoration-dotted underline-offset-4 dark:decoration-slate-500">18.00</span>' in body
        assert 'x-data="limitWorkings()"' in body and "/static/js/limit-workings.js" in body

    async def test_a_limit_price_that_could_not_be_worked_out_says_why(self, client, conn, monkeypatch):
        """A DART filer's cash flow statement has no D&A: N/A, not underlined, and the hover says what it lacked."""
        serve(monkeypatch)
        seed(conn, "9992.HK", trades_in="HKD", reports_in="CNY", depreciation_and_amortization=None)
        body = await self.page(client)
        fcf = limit_workings_of(body)[("Limit Price FCF DAxCapex", "2024-12-31")]
        assert (fcf["steps"], fcf["missing"]) == ([], "Not worked out: this date has no D&A.")
        assert ">N/A</span>" not in body

    async def test_with_a_multiplier_it_says_what_the_percentage_is_measured_on(self, client, pop_mart, monkeypatch):
        serve(monkeypatch)
        body = await self.page(client, conversion_multiplier="2")
        fcf = limit_workings_of(body)[("Limit Price FCF DAxCapex", "2024-12-31")]
        assert fcf["steps"][-1]["value"] == "36.00"
        assert "as reported, CNY 18.00." in fcf["footnote"]

    async def test_a_quarters_workings_say_it_was_annualized_and_why(self, client, conn, monkeypatch):
        serve(monkeypatch)
        seed(conn, "9992.HK", trades_in="HKD", reports_in="CNY", years=QUARTERS, period="quarter")
        body = await self.page(client, period="quarter")
        fcf = limit_workings_of(body)[("Limit Price FCF DAxCapex", "2024-12-31")]
        assert {
            "op": "×", "label": "Quarters a year", "value": "4", "note": "Three months after the report before it, 30 Sep 2024"
        } in fcf["steps"]
        assert fcf["steps"][-1] == {"op": "=", "label": "Limit price", "value": "CNY 72.00", "note": ""}

    async def test_each_percentage_carries_its_own_workings(self, client, pop_mart, monkeypatch):
        serve_pop_mart(monkeypatch)
        async with client as ac:
            body = (await ac.get("/consolidated-analysis/price-gaps", params={"ticker": "9992.HK"})).text
        workings = workings_of(body)
        today = workings["gap-0-2024-12-31"]
        assert (today["heading"], today["verdict"], today["undervalued"]) == ("Against today's price", "20% undervalued", True)
        assert [step["value"] for step in today["steps"]] == ["HKD 16.00", "0.9", "CNY 14.40", "20.0%"]
        close = workings["gap-2-2023-12-31"]
        assert close["heading"] == "Against the year-end close"
        assert [step["value"] for step in close["steps"]] == ["HKD 12.00", "0.95", "CNY 11.40", "49.3%"]
        assert close["verdict"] == gaps_of(body)["gap-2-2023-12-31"] == "49% undervalued"

    async def test_a_typed_price_is_shown_as_yours(self, client, pop_mart, monkeypatch):
        serve_pop_mart(monkeypatch)
        async with client as ac:
            body = (await ac.get("/consolidated-analysis/price-gaps", params={"ticker": "9992.HK", "price": "24"})).text
        mine = workings_of(body)["gap-0-2024-12-31"]
        assert (mine["heading"], mine["steps"][0]["label"], mine["verdict"]) == ("Against your price", "Your price", "20% overvalued")

    async def test_a_price_typed_in_the_statements_currency_is_shown_as_typed(self, client, pop_mart, monkeypatch):
        serve_pop_mart(monkeypatch)
        async with client as ac:
            body = (await ac.get(
                "/consolidated-analysis/price-gaps", params={"ticker": "9992.HK", "price": "21.6", "price_currency": "CNY"}
            )).text
        mine = workings_of(body)["gap-0-2024-12-31"]
        assert [step["value"] for step in mine["steps"]] == ["CNY 21.60", "20.0%"]

    async def test_a_negative_limit_price_says_it_is_not_a_price(self, client, conn, monkeypatch):
        serve_pop_mart(monkeypatch)
        seed(conn, "9992.HK", trades_in="HKD", reports_in="CNY", operating_cash_flow=-50_000_000)
        async with client as ac:
            body = (await ac.get("/consolidated-analysis/price-gaps", params={"ticker": "9992.HK"})).text
        assert workings_of(body)["gap-0-2024-12-31"]["missing"] == "A limit price of zero or less is no price to measure against."


# --------------------------------------------------------- View Metrics' DCF


class TestTheValuation:
    async def valuation(self, client, company, **params):
        async with client as ac:
            response = await ac.get(f"/metrics/{company.id}/valuation", params=params)
        assert response.status_code == 200
        return response.text

    def expected(self, price_in_cny):
        """Both values per share for the fixtures' latest year, at the form's default assumptions, and their gaps."""
        result = value(
            DCFInputs(
                latest_annual_free_cash_flow=22_000_000,
                growth_rate=5.0,
                discount_rate=0.10,
                years_projected=10,
                shares_outstanding=10_000_000,
                cash_and_cash_equivalents=40_000_000,
                total_debt=25_000_000,
            )
        )
        return [
            gap(result.value_per_share, price_in_cny),
            gap(result.value_per_share_excluding_debt, price_in_cny),
        ]

    def labels(self, body):
        return re.findall(r"(\d[\d,]*% (?:under|over)valued)", body)

    async def test_both_values_per_share_are_compared_with_yahoos_price_in_their_currency(self, client, pop_mart, monkeypatch):
        serve(monkeypatch, {"9992.HK": (16.0, "HKD")}, {("HKD", "CNY"): 0.9})
        body = await self.valuation(client, pop_mart)
        net, gross = self.expected(14.4)
        assert self.labels(body) == [
            f"{abs(net):.0f}% {'undervalued' if net >= 0 else 'overvalued'}",
            f"{abs(gross):.0f}% {'undervalued' if gross >= 0 else 'overvalued'}",
        ]
        assert "= CNY 14.40 at 0.9 CNY per HKD, the currency the values are in." in body

    async def test_the_values_say_which_currency_they_are_in(self, client, pop_mart, monkeypatch):
        serve(monkeypatch, {"9992.HK": (16.0, "HKD")}, {("HKD", "CNY"): 0.9})
        body = await self.valuation(client, pop_mart)
        assert body.count('<span class="ml-1.5 text-sm font-normal text-slate-400">CNY</span>') == 2

    async def test_a_typed_price_is_compared_instead(self, client, pop_mart, monkeypatch):
        serve(monkeypatch, {"9992.HK": (16.0, "HKD")}, {("HKD", "CNY"): 0.9})
        body = await self.valuation(client, pop_mart, price="100", growth_rate="", discount_rate="", years_projected="")
        net, _ = self.expected(90.0)
        assert self.labels(body)[0] == f"{abs(net):.0f}% {'undervalued' if net >= 0 else 'overvalued'}"

    async def test_without_a_price_the_values_stand_alone(self, client, pop_mart, monkeypatch):
        serve(monkeypatch)
        body = await self.valuation(client, pop_mart)
        assert self.labels(body) == []
        assert "Equity value" in body
        assert latest_price_event(body)["price"] is None

    async def test_the_price_box_hears_yahoos_price_even_when_there_is_no_dcf(self, client, conn, monkeypatch):
        """Otherwise the box would say it is fetching a price forever."""
        serve(monkeypatch, {"TSTX": (15.0, "USD")})
        company = companies.insert(conn, make_company(ticker="TSTX"))
        body = await self.valuation(client, company)
        assert "a DCF can&#39;t be built" in body or "a DCF can't be built" in body
        assert latest_price_event(body) == {
            "price": "15", "currency": "USD", "date": "21 Sep 2026", "statements": None, "statements_price": None, "rate": None,
        }

    async def test_the_tab_has_the_price_box_and_waits_to_be_opened(self, client, pop_mart, monkeypatch):
        asked = serve(monkeypatch)
        async with client as ac:
            body = (await ac.get(f"/metrics/{pop_mart.id}")).text
        assert 'id="price" name="price"' in body and "latestPrice(" in body
        assert 'hx-trigger="intersect once, change, input changed delay:400ms"' in body
        assert asked == []
        # Here the box still says whose price it is, and from when.
        assert "`Yahoo's latest, ${latest && latest.date}`" in body

    # ------------------------------------- the box's price in the values' currency

    async def page(self, client, company, **params):
        async with client as ac:
            response = await ac.get(f"/metrics/{company.id}", params=params)
        assert response.status_code == 200
        return response.text

    def described(self, price_in_cny):
        return [describe(percent) for percent in self.expected(price_in_cny)]

    async def test_the_price_box_starts_in_the_values_currency_and_can_switch(self, client, pop_mart, monkeypatch):
        serve(monkeypatch)
        body = await self.page(client, pop_mart)
        assert """latestPrice("HKD", "CNY")""" in body
        assert re.search(r'<input type="hidden" name="price_currency" value="CNY" :value="currency">', body)
        buttons = re.findall(r'<button type="button" @click="show\(\'(\w+)\'\)".*?title="([^"]*)".*?>(\w+)</button>', body, re.S)
        assert buttons == [
            ("statements", "The currency the values are in", "CNY"),
            ("quoted", "The currency the stock trades in", "HKD"),
        ]

    async def test_the_values_currency_is_the_annual_statements_whichever_period_is_on_show(self, client, conn, monkeypatch):
        """The DCF is built from annual figures: quarters reported in another currency do not move the box."""
        serve(monkeypatch)
        lever_style = seed(conn, "1346.HK", trades_in="HKD", reports_in="USD")
        seed(conn, "1346.HK", trades_in="HKD", reports_in="HKD", years=(date(2025, 6, 30),), period="quarter")
        assert """latestPrice("HKD", "USD")""" in await self.page(client, lever_style, period="quarter")

    async def test_one_currency_needs_no_switch(self, client, conn, monkeypatch):
        serve(monkeypatch)
        body = await self.page(client, seed(conn, "TSTX", trades_in="USD", reports_in="USD"))
        assert "show('statements')" not in body
        assert re.search(r'<input type="hidden" name="price_currency" value="USD" :value="currency">', body)
        # The label names the one currency instead.
        assert """x-text="currency ? `(${currency})` : ''">(USD)</span>""" in body

    async def test_shown_in_the_values_currency_the_line_gives_the_price_as_traded(self, client, pop_mart, monkeypatch):
        serve(monkeypatch, {"9992.HK": (16.0, "HKD")}, {("HKD", "CNY"): 0.9})
        body = await self.valuation(client, pop_mart, price_currency="CNY")
        assert "= HKD 16.00 as traded, at 0.9 CNY per HKD." in body
        assert "the currency the values are in" not in body
        # Compared just the same: HKD 16.00 is CNY 14.40 whichever the box shows.
        assert self.labels(body) == self.described(14.4)

    async def test_a_price_typed_in_the_values_currency_is_measured_as_that(self, client, pop_mart, monkeypatch):
        """CNY 90 is HKD 100 at 0.9: the same percentages as typing 100 in HKD."""
        serve(monkeypatch, {"9992.HK": (16.0, "HKD")}, {("HKD", "CNY"): 0.9})
        async with client as ac:
            url = f"/metrics/{pop_mart.id}/valuation"
            in_cny = (await ac.get(url, params={"price": "90", "price_currency": "CNY"})).text
            in_hkd = (await ac.get(url, params={"price": "100", "price_currency": "HKD"})).text
        assert self.labels(in_cny) == self.labels(in_hkd) == self.described(90.0)
        assert "= HKD 100.00 as traded, at 0.9 CNY per HKD." in in_cny

    async def test_the_price_box_is_told_yahoos_price_in_both_currencies(self, client, pop_mart, monkeypatch):
        serve(monkeypatch, {"9992.HK": (155.10000610351562, "HKD")}, {("HKD", "CNY"): 0.9})
        assert latest_price_event(await self.valuation(client, pop_mart)) == {
            "price": "155.1",
            "currency": "HKD",
            "date": "21 Sep 2026",
            "statements": "CNY",
            "statements_price": "139.59",
            "rate": 0.9,
        }

    async def test_a_lever_style_shaped_price_in_dollars(self, client, conn, monkeypatch):
        """Reports in USD, trades in HKD: the box shows USD 0.1696 for HKD 1.33, and the line under the values the HKD."""
        serve(monkeypatch, {"1346.HK": (1.33, "HKD")}, {("HKD", "USD"): 0.1275})
        body = await self.valuation(client, seed(conn, "1346.HK", trades_in="HKD", reports_in="USD"), price_currency="USD")
        assert latest_price_event(body)["statements_price"] == "0.1696"
        assert "= HKD 1.33 as traded, at 0.1275 USD per HKD." in body

    async def test_with_no_dcf_the_box_can_still_show_the_values_currency(self, client, conn, monkeypatch):
        """No free cash flow to value, but the box shows its price in USD all the same, so it needs Yahoo's in USD."""
        serve(monkeypatch, {"1346.HK": (1.33, "HKD")}, {("HKD", "USD"): 0.1275})
        lever_style = seed(conn, "1346.HK", trades_in="HKD", reports_in="USD", free_cash_flow=None)
        body = await self.valuation(client, lever_style, price_currency="USD")
        assert "a DCF can&#39;t be built" in body
        assert latest_price_event(body) == {
            "price": "1.33", "currency": "HKD", "date": "21 Sep 2026", "statements": "USD", "statements_price": "0.1696", "rate": 0.1275,
        }

    async def test_without_a_rate_a_price_in_the_values_currency_is_refused(self, client, pop_mart, monkeypatch):
        serve(monkeypatch, {"9992.HK": (16.0, "HKD")})
        body = await self.valuation(client, pop_mart, price="90", price_currency="CNY")
        assert "Yahoo has no HKD to CNY rate, so a price in CNY can&#39;t be used." in body
        assert self.labels(body) == []
        # Nor can the box show one: without a rate it goes back to the currency the stock trades in.
        assert latest_price_event(body)["statements"] is None
