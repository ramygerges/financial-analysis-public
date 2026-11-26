"""
Compare Stocks.

Every figure on the page is one division - the last close over the first - so
what can go wrong is not the arithmetic but WHICH two closes, and what happens
to a ticker the window does not fit. Each of these produces a believable number
when it is wrong:

- THE BASE CLOSE is the last one on or before the start date. Year to date is
  measured from the previous year's final session; taking the first close of
  the new year instead silently drops the year's first day.
- A TICKER THAT STARTS LATE is measured from its first close and flagged - not
  dropped, and not drawn flat at zero for months it did not trade.
- CALENDARS DIFFER. A holiday in one market is not a gap, and never a zero, in
  that ticker's line.
- COLOUR FOLLOWS THE TICKER, never its rank, which changes with the window.
"""

import html
import json
import re
from datetime import date, datetime, timedelta

import httpx
import pytest

from app.db import engine as engine_module
from app.db.repositories import companies
from app.db.repositories import portfolio as portfolio_repo
from app.main import app as fastapi_app
from app.models import PortfolioHolding, PortfolioQuote
from app.routers import compare_stocks as page
from app.services import portfolio_refresh, stock_comparison
from app.services.benchmark import MAX_CHART_POINTS, downsample
from app.services.yahoo_client import PriceHistory, YahooClient, YahooError
from tests.fixtures.sample_data import make_company

# Forty consecutive days. The arithmetic does not care which days a market was
# open - the axis is whatever the histories contain - and a real calendar here
# would only make the expected figures harder to check by hand.
START = date(2024, 1, 1)
DAYS = [START + timedelta(days=i) for i in range(40)]
LAST = DAYS[-1]


def series(values, days=DAYS) -> dict[date, float]:
    return dict(zip(days, values))


def history(symbol, closes, name=None, currency="USD") -> PriceHistory:
    return PriceHistory(symbol=symbol, closes=closes, name=name, currency=currency)


RISING = series([100.0 + i for i in range(40)])    # 100 -> 139: +39%
FALLING = series([100.0 - i for i in range(40)])   # 100 -> 61:  -39%


def run(*histories, start=DAYS[0], end=LAST):
    return stock_comparison.compare(list(histories), start, end)


def only(result, symbol):
    return next(p for p in result.performances if p.symbol == symbol)


class TestTheFigure:
    def test_it_is_the_last_close_over_the_first(self):
        result = run(history("AAA", RISING))
        assert only(result, "AAA").percent == pytest.approx(39.0)

    def test_a_window_inside_the_history_uses_its_own_two_closes(self):
        result = run(history("AAA", RISING), start=DAYS[10], end=DAYS[20])
        assert only(result, "AAA").percent == pytest.approx((120 / 110 - 1) * 100)

    def test_the_end_is_the_last_close_on_or_before_it(self):
        gappy = {day: close for day, close in RISING.items() if day != DAYS[30]}
        performance = only(run(history("AAA", gappy), end=DAYS[30]), "AAA")
        assert performance.last_day == DAYS[29]
        assert performance.percent == pytest.approx(29.0)

    def test_each_ticker_is_measured_on_its_own_closes(self):
        result = run(history("UP", RISING), history("DOWN", FALLING))
        assert only(result, "UP").percent == pytest.approx(39.0)
        assert only(result, "DOWN").percent == pytest.approx(-39.0)

    def test_the_last_point_on_the_chart_is_the_figure(self):
        result = run(history("AAA", RISING))
        assert result.series["AAA"][-1] == pytest.approx(only(result, "AAA").percent)


class TestTheStartingClose:
    def test_a_start_with_no_close_measures_from_the_close_before_it(self):
        """A start date on a weekend means the Friday before, not the Monday after."""
        closed = {day: close for day, close in RISING.items() if day not in (DAYS[5], DAYS[6])}
        performance = only(run(history("AAA", closed), start=DAYS[6]), "AAA")
        assert performance.base_day == DAYS[4]
        assert not performance.starts_late
        assert performance.percent == pytest.approx((139 / 104 - 1) * 100)

    def test_year_to_date_is_measured_from_the_previous_years_final_close(self):
        """
        1 January is a holiday everywhere. Measuring from the first session of
        the new year would drop that session's move from a figure that is
        supposed to cover the whole year.
        """
        closes = {
            date(2025, 12, 30): 90.0,
            date(2025, 12, 31): 100.0,
            date(2026, 1, 2): 110.0,
            date(2026, 1, 5): 121.0,
        }
        result = stock_comparison.compare([history("AAA", closes)], date(2026, 1, 1), date(2026, 1, 5))
        performance = only(result, "AAA")
        assert performance.base_day == date(2025, 12, 31)
        assert performance.percent == pytest.approx(21.0)

    def test_every_line_that_reaches_the_start_leaves_zero_together(self):
        result = run(history("UP", RISING), history("DOWN", FALLING), start=DAYS[10])
        assert result.days[0] == DAYS[10]
        assert result.series["UP"][0] == 0.0
        assert result.series["DOWN"][0] == 0.0

    def test_the_start_is_on_the_axis_even_when_nothing_traded_that_day(self):
        closed = {day: close for day, close in RISING.items() if day != DAYS[5]}
        result = run(history("AAA", closed), start=DAYS[5])
        assert result.days[0] == DAYS[5]
        assert result.series["AAA"][0] == 0.0


class TestLateStarts:
    LATE = series([50.0 + i for i in range(20)], DAYS[20:])   # listed on day 20: 50 -> 69

    def test_a_ticker_listed_after_the_start_is_measured_from_its_first_close(self):
        performance = only(run(history("OLD", RISING), history("NEW", self.LATE)), "NEW")
        assert performance.starts_late
        assert performance.base_day == DAYS[20]
        assert performance.percent == pytest.approx(38.0)

    def test_it_is_not_drawn_before_it_existed_and_starts_from_zero(self):
        """
        Empty, not flat: a zero for the months before listing would be a return
        the security never had.
        """
        result = run(history("OLD", RISING), history("NEW", self.LATE))
        line = result.series["NEW"]
        begins = result.days.index(DAYS[20])
        assert all(value is None for value in line[:begins])
        assert line[begins] == 0.0

    def test_a_ticker_that_reaches_back_is_not_flagged(self):
        result = run(history("OLD", RISING), history("NEW", self.LATE))
        assert not only(result, "OLD").starts_late

    def test_when_none_reach_back_the_window_opens_on_the_earliest_close(self):
        early = series([10.0 + i for i in range(30)], DAYS[10:])
        result = run(history("EARLY", early), history("NEW", self.LATE))
        assert result.start == DAYS[10]
        assert result.start_moved
        assert result.requested_start == DAYS[0]
        assert not only(result, "EARLY").starts_late
        assert only(result, "NEW").starts_late

    def test_the_window_is_not_moved_when_anything_reaches_back(self):
        result = run(history("OLD", RISING), history("NEW", self.LATE))
        assert result.start == DAYS[0]
        assert not result.start_moved

    def test_thinning_keeps_the_day_a_late_line_begins(self):
        """
        With thousands of days the chart is sampled, and a sample that skipped
        the listing day would start the line wherever the next sample fell -
        not at zero. The first close is exactly the point that must survive.
        """
        window = [START + timedelta(days=i) for i in range(3000)]
        # A listing day the sampling would skip, or this proves nothing.
        sampled = set(downsample(list(range(len(window)))))
        listed = next(i for i in range(1000, 2000) if i not in sampled)
        late = {day: 100.0 + i for i, day in enumerate(window[listed:])}
        result = stock_comparison.compare(
            [history("OLD", {day: 100.0 for day in window}), history("NEW", late)], window[0], window[-1]
        )
        assert window[listed] in result.days
        line = result.series["NEW"]
        assert line[result.days.index(window[listed])] == 0.0
        assert next(value for value in line if value is not None) == 0.0


class TestWhatCannotBePlaced:
    def test_a_ticker_with_no_close_inside_the_window_is_missing_not_flat(self):
        """It stopped trading before the window opened. A flat line would say it held its value."""
        gone = series([100.0] * 10, DAYS[:10])
        result = run(history("AAA", RISING), history("GONE", gone), start=DAYS[20])
        assert result.missing == ("GONE",)
        assert [p.symbol for p in result.performances] == ["AAA"]
        assert "GONE" not in result.series

    def test_a_close_of_zero_is_a_hole_not_a_price(self):
        """As the base it would divide by zero."""
        holed = {**RISING, DAYS[0]: 0.0}
        performance = only(run(history("AAA", holed)), "AAA")
        assert performance.base_day == DAYS[1]
        assert performance.percent == pytest.approx((139 / 101 - 1) * 100)

    def test_nothing_placed_is_an_empty_comparison_not_an_error(self):
        result = run(history("GONE", series([100.0] * 5, DAYS[:5])), start=DAYS[20])
        assert result.performances == ()
        assert result.missing == ("GONE",)
        assert result.days == ()


class TestCalendars:
    def test_the_axis_is_every_day_any_ticker_traded(self):
        evens = {day: close for i, (day, close) in enumerate(RISING.items()) if i % 2 == 0}
        odds = {day: close for i, (day, close) in enumerate(FALLING.items()) if i % 2 == 1}
        result = run(history("EVEN", evens), history("ODD", odds), start=DAYS[1])
        assert list(result.days) == DAYS[1:]

    def test_a_holiday_in_one_market_is_carried_forward_not_zeroed(self):
        """The closing price is still the price until the next session."""
        shut = {day: close for day, close in FALLING.items() if day != DAYS[5]}
        result = run(history("OPEN", RISING), history("SHUT", shut))
        on_holiday = result.days.index(DAYS[5])
        assert result.series["SHUT"][on_holiday] == result.series["SHUT"][on_holiday - 1]
        assert None not in result.series["SHUT"]


class TestOrder:
    def test_the_order_asked_for_is_kept_and_ranked_is_best_first(self):
        """
        The chart's colours follow the first; the list beside it reads the
        second. Sorting the first would repaint every line when the window moved.
        """
        result = run(history("DOWN", FALLING), history("UP", RISING))
        assert [p.symbol for p in result.performances] == ["DOWN", "UP"]
        assert [p.symbol for p in result.ranked] == ["UP", "DOWN"]


class TestThinning:
    def test_the_chart_is_thinned_but_the_figure_is_not(self):
        window = [START + timedelta(days=i) for i in range(3000)]
        doubling = {day: 100.0 + i * 100 / 2999 for i, day in enumerate(window)}
        result = stock_comparison.compare([history("AAA", doubling)], window[0], window[-1])
        assert len(result.days) <= MAX_CHART_POINTS + 1
        assert result.days[0] == window[0] and result.days[-1] == window[-1]
        assert only(result, "AAA").percent == pytest.approx(100.0)


# ----------------------------------------------------------------- the window


class TestWindows:
    def test_named_windows_are_calendar_years_back_from_today(self):
        assert page.preset_starts(date(2026, 9, 18)) == {
            "ytd": date(2026, 1, 1),
            "1y": date(2025, 9, 18),
            "2y": date(2024, 9, 18),
            "5y": date(2021, 9, 18),
        }

    def test_29_february_falls_back_to_the_28th(self):
        assert page.years_before(date(2024, 2, 29), 1) == date(2023, 2, 28)
        assert page.years_before(date(2024, 2, 29), 4) == date(2020, 2, 29)


class TestTickerParsing:
    def test_symbols_are_upper_cased_and_deduplicated_in_order(self):
        assert page.parse_tickers("aapl, MSFT,aapl 7203.t") == (["AAPL", "MSFT", "7203.T"], [])

    def test_the_punctuation_yahoo_uses_is_allowed(self):
        symbols, rejected = page.parse_tickers("BRK-B,^GSPC,EURUSD=X,M&M.NS,005930.KS")
        assert symbols == ["BRK-B", "^GSPC", "EURUSD=X", "M&M.NS", "005930.KS"]
        assert rejected == []

    def test_anything_else_is_set_aside_before_it_reaches_a_url(self):
        """The symbol becomes part of Yahoo's URL path."""
        symbols, rejected = page.parse_tickers("AAPL,../chart,<b>,AA/PL,ABCDEFGHIJKLMNOPQRSTU")
        assert symbols == ["AAPL"]
        assert rejected == ["../CHART", "<B>", "AA/PL", "ABCDEFGHIJKLMNOPQRSTU"]


# ------------------------------------------------------------ the Yahoo side


class TestPriceHistory:
    @staticmethod
    async def fetched(meta):
        client = YahooClient()
        try:
            async def fake_chart(symbol, events=None):
                return {
                    "meta": meta,
                    # 14:30 UTC on 2, 3 and 4 January 2024 - a US open.
                    "timestamp": [1704205800, 1704292200, 1704378600],
                    "indicators": {"quote": [{"close": [185.64, None, 181.91]}]},
                }

            client._chart = fake_chart
            return await client.price_history("aapl")
        finally:
            await client.aclose()

    async def test_the_label_comes_from_the_same_response_as_the_closes(self):
        result = await self.fetched({"longName": "Apple Inc.", "shortName": "APPLE INC", "currency": "USD"})
        assert result.symbol == "AAPL"
        assert result.name == "Apple Inc."
        assert result.currency == "USD"
        assert result.closes == {date(2024, 1, 2): 185.64, date(2024, 1, 4): 181.91}

    async def test_the_short_name_stands_in_for_a_missing_long_one(self):
        result = await self.fetched({"shortName": "APPLE INC", "currency": "USD"})
        assert result.name == "APPLE INC"


class TestPriceHistoryCache:
    @pytest.fixture(autouse=True)
    def empty_cache(self):
        portfolio_refresh.clear_history_cache()
        yield
        portfolio_refresh.clear_history_cache()

    async def test_a_history_is_fetched_once_and_reused(self):
        """Changing the window must recompute from memory, not refetch."""
        calls = []

        class FakeYahoo:
            async def price_history(self, symbol):
                calls.append(symbol)
                return history(symbol, RISING)

        fake = FakeYahoo()
        await portfolio_refresh.fetch_price_history(fake, "aapl")
        await portfolio_refresh.fetch_price_history(fake, "AAPL")
        assert calls == ["AAPL"]

    async def test_a_symbol_yahoo_will_not_serve_is_none_and_asked_again_next_time(self):
        """
        None rather than raising, so one typo leaves the other tickers drawn -
        and not remembered, so a Yahoo hiccup is not a six-hour blank.
        """
        calls = []

        class FakeYahoo:
            async def price_history(self, symbol):
                calls.append(symbol)
                raise YahooError("404")

        fake = FakeYahoo()
        assert await portfolio_refresh.fetch_price_history(fake, "NOPE") is None
        assert await portfolio_refresh.fetch_price_history(fake, "NOPE") is None
        assert calls == ["NOPE", "NOPE"]


# ------------------------------------------------------------------ the page


LIBRARY = {
    "AAA": history("AAA", RISING, name="Alpha & Sons"),
    "BBB": history("BBB", FALLING, name="Beta Corp", currency="JPY"),
    "NEW": history("NEW", series([50.0 + i for i in range(20)], DAYS[20:]), name="Newly Listed"),
}

WINDOW = f"period=custom&start={DAYS[0].isoformat()}&end={LAST.isoformat()}"


@pytest.fixture
def client(conn):
    # The page reads the database for its hint; the result never does.
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def served(monkeypatch):
    """
    Serve price histories from LIBRARY, so the page runs without a network call.
    Patches the fetch layer rather than the HTTP client - what is under test here
    is the page, and the fetch has its own tests above. Returns the symbols asked
    for, so a test can check nothing was.
    """
    asked: list[str] = []

    async def fake_histories(client, symbols):
        asked.extend(symbols)
        return {symbol.upper(): LIBRARY.get(symbol.upper()) for symbol in symbols}

    monkeypatch.setattr(portfolio_refresh, "fetch_price_histories", fake_histories)
    return asked


def chart_of(body: str) -> dict:
    found = re.search(r"data-comparison='([^']*)'", body)
    assert found, "no chart in the fragment"
    return json.loads(html.unescape(found.group(1)))


def picker_of(body: str) -> dict:
    found = re.search(r"x-data='stockComparison\(\"[^\"]*\", (.*?)\)'", body)
    assert found, "no picker on the page"
    return json.loads(html.unescape(found.group(1)))


class TestPage:
    async def test_it_renders_the_picker_and_leaves_the_work_to_htmx(self, client, served):
        """A cold cache is a Yahoo request per ticker; the page must not wait on it."""
        async with client as ac:
            response = await ac.get("/compare-stocks?tickers=AAA")
        assert response.status_code == 200
        assert 'hx-trigger="load, submit"' in response.text
        assert "/compare-stocks/result" in response.text
        assert served == []

    async def test_it_is_in_the_navigation(self, client):
        async with client as ac:
            response = await ac.get("/compare-stocks")
        assert re.search(r'href="[^"]*/compare-stocks"[^>]*>\s*<svg', response.text)

    async def test_the_address_fills_the_picker(self, client):
        """The other half of HX-Replace-Url: a reload rebuilds the same comparison."""
        async with client as ac:
            response = await ac.get("/compare-stocks?tickers=aaa,bbb&period=ytd")
        picker = picker_of(response.text)
        assert picker["tickers"] == ["AAA", "BBB"]
        assert picker["period"] == "ytd"
        assert 'name="tickers" value="AAA,BBB"' in response.text

    async def test_a_custom_range_in_the_address_fills_the_dates(self, client):
        async with client as ac:
            response = await ac.get("/compare-stocks?tickers=AAA&period=custom&start=2024-01-01&end=2024-02-09")
        picker = picker_of(response.text)
        assert (picker["start"], picker["end"]) == ("2024-01-01", "2024-02-09")

    async def test_a_future_date_in_the_address_is_pulled_back_before_it_can_block_the_form(self, client):
        """
        The date fields carry max=today. A value past it fails the form's own
        validation, and htmx drops the first request without a word.
        """
        async with client as ac:
            response = await ac.get("/compare-stocks?tickers=AAA&period=custom&start=2024-01-01&end=2999-01-01")
        assert picker_of(response.text)["end"] == date.today().isoformat()

    async def test_the_address_is_held_to_five(self, client):
        async with client as ac:
            response = await ac.get("/compare-stocks?tickers=A,B,C,D,E,F,G")
        assert picker_of(response.text)["tickers"] == ["A", "B", "C", "D", "E"]


def hold(conn, ticker, name=None):
    """A lot of `ticker`, and the quote a refresh would store for it when `name` is given."""
    portfolio_repo.insert_holding(conn, PortfolioHolding(
        ticker=ticker, purchase_date=date(2024, 1, 2), average_purchase_price=100.0, shares=10.0,
    ))
    if name:
        portfolio_repo.upsert_quote(conn, PortfolioQuote(ticker=ticker, fetched_at=datetime.now(), name=name))


class TestSuggestions:
    """
    What the picker offers as you type: stored companies and the portfolio's
    holdings. The demo stores only made-up companies, so without the holdings
    typing AAPL - which the portfolio holds - would offer nothing.
    """

    async def search(self, client, q):
        async with client as ac:
            response = await ac.get("/fragments/stock-search", params={"q": q})
        assert response.status_code == 200
        return response.json()["results"]

    async def test_a_holding_is_offered_though_no_statements_are_stored(self, client, conn):
        hold(conn, "AAPL", "Apple Inc.")
        assert await self.search(client, "aap") == [{"ticker": "AAPL", "name": "Apple Inc.", "held": True}]

    async def test_a_holding_is_found_by_its_name_once_a_refresh_has_named_it(self, client, conn):
        hold(conn, "NESN.SW", "Nestle S.A.")
        assert [r["ticker"] for r in await self.search(client, "nestl")] == ["NESN.SW"]

    async def test_a_holding_not_yet_refreshed_is_offered_by_its_ticker(self, client, conn):
        hold(conn, "AAPL")
        assert await self.search(client, "AAPL") == [{"ticker": "AAPL", "name": None, "held": True}]

    async def test_a_stored_company_that_is_also_held_is_offered_once_and_says_so(self, client, conn):
        companies.insert(conn, make_company(ticker="AAPL", name="Apple Inc."))
        hold(conn, "AAPL", "Apple Inc.")
        hold(conn, "AAPL", "Apple Inc.")  # a second lot
        assert await self.search(client, "AAPL") == [{"ticker": "AAPL", "name": "Apple Inc.", "held": True}]

    async def test_holdings_and_companies_share_one_ranking(self, client, conn):
        """A ticker that starts with what was typed first, whichever list it came from."""
        companies.insert(conn, make_company(ticker="CAAP", name="Corporacion America"))
        companies.insert(conn, make_company(ticker="AAON", name="AAON Inc."))
        hold(conn, "AAPL", "Apple Inc.")
        assert [r["ticker"] for r in await self.search(client, "AA")] == ["AAON", "AAPL", "CAAP"]

    async def test_a_company_that_is_not_held_says_so(self, client, conn):
        companies.insert(conn, make_company(ticker="CBLT", name="Cobalt Cloud Systems"))
        assert await self.search(client, "CBLT") == [{"ticker": "CBLT", "name": "Cobalt Cloud Systems", "held": False}]

    async def test_nothing_typed_offers_nothing(self, client, conn):
        hold(conn, "AAPL", "Apple Inc.")
        assert await self.search(client, "") == []


class TestHint:
    """The field's placeholder names stored companies, so what it suggests typing turns up."""

    async def test_it_names_the_largest_company_of_each_kind_of_ticker(self, client, conn):
        for ticker, cap in (("TSAE", 41), ("NGFR", 1), ("5540.T", 624), ("2839.HK", 8)):
            companies.insert(conn, make_company(ticker=ticker, market_cap=cap * 10**9))
        async with client as ac:
            response = await ac.get("/compare-stocks")
        assert picker_of(response.text)["hint"] == "Add a ticker, e.g. TSAE or 5540.T"
        assert 'placeholder="Add a ticker, e.g. TSAE or 5540.T"' in response.text

    async def test_one_kind_alone_is_named_alone(self, client, conn):
        companies.insert(conn, make_company(ticker="CBLT"))
        async with client as ac:
            response = await ac.get("/compare-stocks")
        assert picker_of(response.text)["hint"] == "Add a ticker, e.g. CBLT"

    async def test_with_no_companies_it_names_none(self, client, conn):
        hold(conn, "AAPL", "Apple Inc.")  # held, but the hint is for stored companies
        async with client as ac:
            response = await ac.get("/compare-stocks")
        assert picker_of(response.text)["hint"] == "Add a ticker"
        assert "AAPL" not in response.text


class TestResult:
    async def test_no_tickers_asks_for_one_without_fetching(self, client, served):
        async with client as ac:
            response = await ac.get("/compare-stocks/result?period=1y")
        assert "Add a ticker above" in response.text
        assert served == []

    async def test_each_figure_is_shown_best_first(self, client, served):
        async with client as ac:
            response = await ac.get(f"/compare-stocks/result?tickers=BBB,AAA&{WINDOW}")
        body = response.text
        assert response.status_code == 200
        assert "+39.00%" in body
        assert "-39.00%" in body
        assert body.index("+39.00%") < body.index("-39.00%")
        assert "Alpha &amp; Sons" in body

    async def test_each_price_is_shown_in_its_own_currency(self, client, served):
        async with client as ac:
            response = await ac.get(f"/compare-stocks/result?tickers=AAA,BBB&{WINDOW}")
        assert re.search(r"100\.00\s*&rarr;\s*61\.00 JPY", response.text)

    async def test_colour_follows_the_order_asked_for_not_the_ranking(self, client, served):
        """BBB is asked for first and finishes last: it keeps slot 0 regardless."""
        async with client as ac:
            response = await ac.get(f"/compare-stocks/result?tickers=BBB,AAA&{WINDOW}")
        chart = chart_of(response.text)
        assert [(s["symbol"], s["slot"]) for s in chart["series"]] == [("BBB", 0), ("AAA", 1)]
        assert chart["labels"][0] == DAYS[0].isoformat()
        assert chart["series"][1]["values"][-1] == pytest.approx(39.0)

    async def test_an_unknown_symbol_is_named_with_what_to_check(self, client, served):
        async with client as ac:
            response = await ac.get(f"/compare-stocks/result?tickers=AAA,NOPE&{WINDOW}")
        body = response.text
        assert "NOPE" in body
        assert "Yahoo has no prices for this symbol" in body
        assert "exchange suffix" in body
        assert [s["symbol"] for s in chart_of(body)["series"]] == ["AAA"]

    async def test_only_unknown_symbols_draw_nothing_but_still_say_why(self, client, served):
        async with client as ac:
            response = await ac.get(f"/compare-stocks/result?tickers=NOPE&{WINDOW}")
        assert "Nothing to draw" in response.text
        assert "Yahoo has no prices for this symbol" in response.text
        assert "data-comparison" not in response.text

    async def test_the_picker_is_told_which_chips_have_no_line(self, client, served, monkeypatch):
        """The chips live outside the fragment; a colour with no line to match is greyed out."""
        monkeypatch.setitem(LIBRARY, "GONE", history("GONE", series([100.0] * 10, DAYS[:10])))
        window = f"period=custom&start={DAYS[25]}&end={LAST}"
        async with client as ac:
            response = await ac.get(f"/compare-stocks/result?tickers=AAA,NOPE,GONE&{window}")
        assert json.loads(response.headers["HX-Trigger"]) == {"compare-drawn": {"absent": ["NOPE", "GONE"]}}

    async def test_a_late_ticker_is_flagged(self, client, served):
        async with client as ac:
            response = await ac.get(f"/compare-stocks/result?tickers=AAA,NEW&{WINDOW}")
        assert "measured from its first close" in response.text

    async def test_a_start_before_any_price_is_moved_and_explained(self, client, served):
        async with client as ac:
            response = await ac.get(
                f"/compare-stocks/result?tickers=NEW&period=custom&start={DAYS[0]}&end={LAST}"
            )
        assert "NEW has no price before 21 Jan 2024" in response.text
        assert "rather than on 1 Jan 2024" in response.text

    async def test_the_address_bar_is_replaced_with_a_url_that_rebuilds_it(self, client, served):
        async with client as ac:
            response = await ac.get(f"/compare-stocks/result?tickers=aaa,^gspc&{WINDOW}")
        assert response.headers["HX-Replace-Url"] == (
            f"/compare-stocks?tickers=AAA,^GSPC&period=custom&start={DAYS[0]}&end={LAST}"
        )

    async def test_a_named_window_leaves_the_dates_out_of_the_address(self, client, served):
        async with client as ac:
            response = await ac.get(f"/compare-stocks/result?tickers=AAA&period=ytd&start={DAYS[0]}")
        assert response.headers["HX-Replace-Url"] == "/compare-stocks?tickers=AAA&period=ytd"

    async def test_an_unrecognised_window_falls_back_to_a_year(self, client, served):
        async with client as ac:
            response = await ac.get("/compare-stocks/result?tickers=AAA&period=forever")
        assert response.headers["HX-Replace-Url"] == "/compare-stocks?tickers=AAA&period=1y"


class TestResultRefusals:
    async def test_a_range_that_ends_before_it_starts_is_refused(self, client, served):
        async with client as ac:
            response = await ac.get(f"/compare-stocks/result?tickers=AAA&period=custom&start={LAST}&end={DAYS[0]}")
        assert "has to be before the end date" in response.text
        assert served == []

    async def test_a_custom_range_needs_a_start(self, client, served):
        async with client as ac:
            response = await ac.get("/compare-stocks/result?tickers=AAA&period=custom&end=2024-02-01")
        assert "Pick a start date" in response.text
        assert served == []

    async def test_an_end_date_in_the_future_is_pulled_back_to_today(self, client, served):
        async with client as ac:
            response = await ac.get(f"/compare-stocks/result?tickers=AAA&period=custom&start={DAYS[0]}&end=2999-01-01")
        assert "runs to today" in response.text

    async def test_what_is_not_a_symbol_is_left_out_and_named(self, client, served):
        async with client as ac:
            response = await ac.get(f"/compare-stocks/result?tickers=AAA,<b>&{WINDOW}")
        assert "&lt;B&gt; is not a ticker symbol and was left out" in response.text
        assert served == ["AAA"]

    async def test_more_than_five_are_cut_to_the_first_five(self, client, served):
        async with client as ac:
            response = await ac.get(f"/compare-stocks/result?tickers=A,B,C,D,E,F&{WINDOW}")
        assert "the first 5 are shown" in response.text
        assert sorted(served) == ["A", "B", "C", "D", "E"]
