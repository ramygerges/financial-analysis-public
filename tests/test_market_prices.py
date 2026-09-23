"""
A stock's prices - today's, and its closes on past fiscal year ends - and the
exchange rates into a company's reporting currency (app/services/market_prices.py),
fetched through the six-hour caches in portfolio_refresh.

Every Yahoo here is a fake. conftest.py keeps the real `price_history` and
`exchange_rate` off the network for every other test; these call them through
references taken at import, and put them back in place for `price_basis`,
which looks them up by name.
"""

from datetime import date

import httpx
import pytest

from app.services import market_prices, portfolio_refresh
from app.services.market_prices import exchange_rate as real_exchange_rate
from app.services.market_prices import price_basis
from app.services.market_prices import price_history as real_price_history
from app.services.yahoo_client import PriceHistory, YahooError

DAYS = [date(2026, 9, 17), date(2026, 9, 18), date(2026, 9, 21)]


class FakeYahoo:
    """Price histories by symbol, and FX series by pair; anything else is a 404. Remembers what it was asked."""

    def __init__(self, histories=None, pairs=None):
        self.histories = histories or {}
        self.pairs = pairs or {}
        self.asked: list[str] = []

    async def price_history(self, symbol):
        self.asked.append(symbol)
        if symbol not in self.histories:
            raise YahooError(f"404 for {symbol}")
        return self.histories[symbol]

    async def daily_closes(self, symbol):
        self.asked.append(symbol)
        if symbol not in self.pairs:
            raise YahooError(f"404 for {symbol}")
        return self.pairs[symbol]


def closes(*values):
    return dict(zip(DAYS, values))


POP_MART = PriceHistory(symbol="9992.HK", closes=closes(150.0, 152.5, 155.10000610351562), name="POP MART", currency="HKD")
ADMIRAL = PriceHistory(symbol="ADM.L", closes=closes(3790.0, 3801.0, 3836.0), name="Admiral", currency="GBp")


@pytest.fixture(autouse=True)
def empty_cache():
    portfolio_refresh.clear_history_cache()
    yield
    portfolio_refresh.clear_history_cache()


@pytest.fixture
def real_fetches(monkeypatch):
    """The real fetches back in place for `price_basis` - over a FakeYahoo, so still no network."""
    monkeypatch.setattr(market_prices, "price_history", real_price_history)
    monkeypatch.setattr(market_prices, "exchange_rate", real_exchange_rate)


class TestPriceHistory:
    async def test_it_is_every_close_with_the_currency_they_are_in(self):
        history = await real_price_history(FakeYahoo({"9992.HK": POP_MART}), "9992.HK")
        assert (history.currency, len(history.closes)) == ("HKD", 3)

    async def test_a_stock_yahoo_will_not_price_has_none(self):
        assert await real_price_history(FakeYahoo(), "NOPE") is None

    async def test_a_history_with_no_closes_has_none(self):
        empty = PriceHistory(symbol="HALT", closes={}, currency="USD")
        assert await real_price_history(FakeYahoo({"HALT": empty}), "HALT") is None


class TestExchangeRate:
    async def test_one_currency_is_one_to_one_and_asks_nothing(self):
        yahoo = FakeYahoo()
        assert await real_exchange_rate(yahoo, "HKD", "HKD") == 1.0
        assert yahoo.asked == []

    async def test_a_direct_pair_is_its_latest_close(self):
        yahoo = FakeYahoo(pairs={"HKDCNY=X": closes(0.85, 0.851, 0.8529)})
        assert await real_exchange_rate(yahoo, "HKD", "CNY") == 0.8529

    async def test_without_a_direct_pair_it_goes_through_the_dollar(self):
        yahoo = FakeYahoo(pairs={"HKDUSD=X": closes(0.128, 0.128, 0.128), "USDMOP=X": closes(8.0, 8.0, 8.0)})
        assert await real_exchange_rate(yahoo, "HKD", "MOP") == pytest.approx(1.024)
        assert yahoo.asked == ["HKDMOP=X", "HKDUSD=X", "USDMOP=X"]

    async def test_no_pair_either_way_is_no_rate(self):
        assert await real_exchange_rate(FakeYahoo(), "HKD", "MOP") is None

    async def test_a_missing_dollar_pair_is_not_tried_through_the_dollar(self):
        yahoo = FakeYahoo()
        assert await real_exchange_rate(yahoo, "HKD", "USD") is None
        assert yahoo.asked == ["HKDUSD=X"]

    @pytest.mark.parametrize("pair", [(None, "CNY"), ("HKD", None), ("", "CNY")])
    async def test_an_unknown_currency_has_no_rate(self, pair):
        assert await real_exchange_rate(FakeYahoo(), *pair) is None

    async def test_on_a_day_it_is_that_days_rate(self):
        yahoo = FakeYahoo(pairs={"HKDCNY=X": closes(0.85, 0.851, 0.8529)})
        assert await real_exchange_rate(yahoo, "HKD", "CNY", on=date(2026, 9, 18)) == 0.851

    async def test_on_a_weekend_it_is_the_last_rate_before_it(self):
        yahoo = FakeYahoo(pairs={"HKDCNY=X": closes(0.85, 0.851, 0.8529)})
        assert await real_exchange_rate(yahoo, "HKD", "CNY", on=date(2026, 9, 20)) == 0.851

    async def test_on_a_day_long_before_the_series_there_is_no_rate(self):
        yahoo = FakeYahoo(pairs={"HKDCNY=X": closes(0.85, 0.851, 0.8529)})
        assert await real_exchange_rate(yahoo, "HKD", "CNY", on=date(2009, 12, 31)) is None

    async def test_on_a_day_through_the_dollar_both_legs_are_that_days(self):
        yahoo = FakeYahoo(pairs={"HKDUSD=X": closes(0.1, 0.2, 0.3), "USDMOP=X": closes(8.0, 9.0, 10.0)})
        assert await real_exchange_rate(yahoo, "HKD", "MOP", on=date(2026, 9, 18)) == pytest.approx(1.8)


@pytest.mark.usefixtures("real_fetches")
class TestPriceBasis:
    async def basis(
        self, yahoo, symbol="9992.HK", typed=None, fallback="HKD", currencies=("CNY",), year_ends=(), typed_currency=None
    ):
        return await price_basis(
            yahoo,
            symbol,
            typed=typed,
            typed_currency=typed_currency,
            fallback_currency=fallback,
            value_currencies=currencies,
            year_ends=year_ends,
        )

    async def test_yahoos_latest_with_a_rate_into_the_values_currency(self):
        yahoo = FakeYahoo({"9992.HK": POP_MART}, {"HKDCNY=X": closes(0.85, 0.85, 0.8529)})
        basis = await self.basis(yahoo)
        assert (basis.price, basis.currency, basis.typed) == (155.10000610351562, "HKD", False)
        assert basis.latest_date == date(2026, 9, 21)
        assert basis.rates == {"CNY": 0.8529}
        assert basis.in_currency("CNY") == pytest.approx(155.1 * 0.8529)

    async def test_a_typed_price_replaces_yahoos_but_keeps_it_for_reference(self):
        yahoo = FakeYahoo({"9992.HK": POP_MART}, {"HKDCNY=X": closes(0.85, 0.85, 0.8529)})
        basis = await self.basis(yahoo, typed=140.0)
        assert (basis.price, basis.typed, basis.latest) == (140.0, True, 155.10000610351562)

    async def test_yahoos_price_rounded_in_the_box_and_sent_back_is_still_yahoos(self):
        yahoo = FakeYahoo({"9992.HK": POP_MART}, {"HKDCNY=X": closes(0.85, 0.85, 0.8529)})
        basis = await self.basis(yahoo, typed=155.1)
        assert (basis.price, basis.typed) == (155.10000610351562, False)

    @pytest.mark.parametrize("typed", [0.0, -3.0, float("nan"), float("inf")])
    async def test_a_typed_price_that_is_not_a_price_is_refused_with_a_reason(self, typed):
        basis = await self.basis(FakeYahoo({"9992.HK": POP_MART}), typed=typed)
        assert basis.price is None
        assert basis.notice == "A price has to be more than zero."
        assert basis.latest == 155.10000610351562

    async def test_with_no_price_from_yahoo_a_typed_one_is_taken_in_the_stored_currency(self):
        yahoo = FakeYahoo(pairs={"HKDCNY=X": closes(0.85, 0.85, 0.9)})
        basis = await self.basis(yahoo, symbol="NOPE.HK", typed=16.0)
        assert (basis.price, basis.currency, basis.latest) == (16.0, "HKD", None)
        assert basis.gap(18.0, "CNY") == pytest.approx(20)

    async def test_with_no_price_from_yahoo_and_none_typed_there_is_nothing_to_compare(self):
        yahoo = FakeYahoo()
        basis = await self.basis(yahoo, symbol="NOPE.HK")
        assert (basis.price, basis.notice) == (None, None)
        assert yahoo.asked == ["NOPE.HK"]

    async def test_a_price_in_pence_is_never_looked_up_as_a_rate(self):
        """Yahoo answers GBpGBP=X with a flat 1.0 - a hundredfold error - so it must never be asked."""
        yahoo = FakeYahoo({"ADM.L": ADMIRAL}, {"GBPUSD=X": closes(1.3, 1.3, 1.25)})
        basis = await self.basis(yahoo, symbol="ADM.L", fallback="GBp", currencies=("GBP", "USD"))
        assert basis.rates == {"USD": 1.25}
        # Exactly these: the price, and pounds into dollars. The cache upper-cases
        # symbols, so a GBpGBP=X lookup would show up here as GBPGBP=X.
        assert yahoo.asked == ["ADM.L", "GBPUSD=X"]
        assert basis.in_currency("GBP") == pytest.approx(38.36)
        assert basis.in_currency("USD") == pytest.approx(47.95)

    async def test_a_price_typed_in_the_statements_currency_is_brought_into_the_quoted_one(self):
        """CNY 132.28 at 0.8529 CNY per HKD is HKD 155.10: the box can show either."""
        yahoo = FakeYahoo({"9992.HK": POP_MART}, {"HKDCNY=X": closes(0.85, 0.85, 0.8)})
        basis = await self.basis(yahoo, typed=120.0, typed_currency="CNY")
        assert (basis.price, basis.currency, basis.typed) == (pytest.approx(150.0), "HKD", True)

    async def test_yahoos_price_as_the_box_shows_it_in_the_statements_currency_is_still_yahoos(self):
        """HKD 155.10 at 0.8 is CNY 124.08: the box shows that, and sends it back."""
        yahoo = FakeYahoo({"9992.HK": POP_MART}, {"HKDCNY=X": closes(0.85, 0.85, 0.8)})
        basis = await self.basis(yahoo, typed=124.08, typed_currency="CNY")
        assert (basis.price, basis.typed) == (155.10000610351562, False)

    async def test_a_cent_off_yahoos_in_the_statements_currency_is_a_price_of_its_own(self):
        yahoo = FakeYahoo({"9992.HK": POP_MART}, {"HKDCNY=X": closes(0.85, 0.85, 0.8)})
        basis = await self.basis(yahoo, typed=124.09, typed_currency="CNY")
        assert (basis.price, basis.typed) == (pytest.approx(155.1125), True)

    async def test_a_price_typed_in_pounds_is_pence_to_a_london_quote(self):
        basis = await self.basis(FakeYahoo({"ADM.L": ADMIRAL}), symbol="ADM.L", typed=40.0, typed_currency="GBP", currencies=("GBP",))
        assert (basis.price, basis.currency) == (pytest.approx(4000.0), "GBp")

    async def test_a_price_typed_in_a_currency_with_no_rate_is_refused_with_a_reason(self):
        basis = await self.basis(FakeYahoo({"9992.HK": POP_MART}), typed=120.0, typed_currency="CNY")
        assert basis.price is None
        assert basis.notice == "Yahoo has no HKD to CNY rate, so a price in CNY can't be used."

    async def test_a_price_typed_in_the_quoted_currency_needs_no_conversion(self):
        yahoo = FakeYahoo({"9992.HK": POP_MART}, {"HKDCNY=X": closes(0.85, 0.85, 0.8)})
        basis = await self.basis(yahoo, typed=140.0, typed_currency="HKD")
        assert (basis.price, basis.typed) == (140.0, True)

    async def test_values_in_the_prices_own_currency_need_no_rate(self):
        yahoo = FakeYahoo({"9992.HK": POP_MART})
        basis = await self.basis(yahoo, currencies=("HKD",))
        assert basis.rates == {}
        assert yahoo.asked == ["9992.HK"]


@pytest.mark.usefixtures("real_fetches")
class TestYearEndCloses:
    """What an earlier year's values are compared with: the close on that year end."""

    LISTED = PriceHistory(
        symbol="9992.HK",
        closes={date(2021, 12, 31): 40.0, date(2022, 12, 30): 20.0, date(2023, 12, 29): 12.0, date(2026, 9, 21): 155.1},
        currency="HKD",
    )
    RATES = {"HKDCNY=X": {date(2021, 12, 31): 0.8, date(2022, 12, 30): 0.89, date(2023, 12, 29): 0.95, date(2026, 9, 21): 0.85}}

    async def closes_for(self, *year_ends, history=LISTED, currencies=("CNY",)):
        yahoo = FakeYahoo({"9992.HK": history}, self.RATES)
        basis = await price_basis(
            yahoo, "9992.HK", typed=None, fallback_currency="HKD", value_currencies=currencies, year_ends=year_ends
        )
        return basis.closes

    async def test_a_year_end_on_a_weekend_takes_the_last_close_before_it(self):
        close = (await self.closes_for(date(2023, 12, 31)))[date(2023, 12, 31)]
        assert (close.day, close.price, close.currency) == (date(2023, 12, 29), 12.0, "HKD")

    async def test_it_is_converted_at_that_days_rate_not_todays(self):
        close = (await self.closes_for(date(2023, 12, 31)))[date(2023, 12, 31)]
        assert close.rates == {"CNY": 0.95}
        assert close.in_currency("CNY") == pytest.approx(11.4)

    async def test_every_year_end_asked_for_has_its_own(self):
        closes = await self.closes_for(date(2021, 12, 31), date(2022, 12, 31))
        assert [(close.day, close.in_currency("CNY")) for close in closes.values()] == [
            (date(2021, 12, 31), pytest.approx(32.0)),
            (date(2022, 12, 30), pytest.approx(17.8)),
        ]

    async def test_a_year_end_before_the_stock_listed_has_none(self):
        """Pop Mart listed in December 2020: 2019 had no close to measure against."""
        assert (await self.closes_for(date(2019, 12, 31)))[date(2019, 12, 31)] is None

    async def test_a_close_from_months_before_the_year_end_is_not_that_years(self):
        suspended = PriceHistory(symbol="9992.HK", closes={date(2023, 3, 1): 12.0}, currency="HKD")
        assert (await self.closes_for(date(2023, 12, 31), history=suspended))[date(2023, 12, 31)] is None

    async def test_a_stock_yahoo_will_not_price_has_no_closes(self):
        yahoo = FakeYahoo()
        basis = await price_basis(
            yahoo, "NOPE.HK", typed=None, fallback_currency="HKD", value_currencies=["CNY"], year_ends=[date(2023, 12, 31)]
        )
        assert basis.closes == {date(2023, 12, 31): None}

    async def test_a_typed_price_leaves_the_year_end_closes_alone(self):
        yahoo = FakeYahoo({"9992.HK": self.LISTED}, self.RATES)
        basis = await price_basis(
            yahoo, "9992.HK", typed=100.0, fallback_currency="HKD", value_currencies=["CNY"], year_ends=[date(2023, 12, 31)]
        )
        assert (basis.price, basis.closes[date(2023, 12, 31)].price) == (100.0, 12.0)


class TestFetchPriceBasis:
    async def test_yahoo_being_unreachable_is_a_notice_not_an_error_page(self, monkeypatch):
        async def unreachable(*args, **kwargs):
            raise httpx.ConnectError("offline")

        monkeypatch.setattr(market_prices, "price_basis", unreachable)
        basis = await market_prices.fetch_price_basis("9992.HK", typed=None, fallback_currency="HKD", value_currencies=["CNY"])
        assert (basis.price, basis.currency) == (None, "HKD")
        assert basis.notice == "Could not reach Yahoo for today's price. Try again in a moment."

    async def test_anything_else_going_wrong_is_not_hidden(self, monkeypatch):
        async def broken(*args, **kwargs):
            raise TypeError("a bug, not the network")

        monkeypatch.setattr(market_prices, "price_basis", broken)
        with pytest.raises(TypeError):
            await market_prices.fetch_price_basis("9992.HK", typed=None, fallback_currency="HKD", value_currencies=[])
