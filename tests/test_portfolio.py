"""
My Portfolio: the holdings table, its valuation, and the daily price refresh.

Three things here are worth pinning down, because each is a place where a wrong
answer looks plausible:

- CURRENCY. A gain in HKD converted to USD must be converted exactly once, at
  the stored rate, and the purchase price must never be converted at all. Both
  failure modes render a perfectly believable number.
- PARTIAL TOTALS. A holding whose quote failed must be excluded from the total
  AND counted as excluded. Silently summing the rest gives a total that is wrong
  by exactly the amount you cannot see.
- STALENESS. The 24-hour rule is the whole of the "refresh daily" mechanism (see
  app/services/portfolio_refresh.py), so its boundary is load-bearing.
"""

import re
from datetime import date, datetime, timedelta

import httpx
import pytest

import app.db.engine as engine_module
from app.db.repositories import portfolio as repo
from app.main import app as fastapi_app
from app.models import DividendPayment, LotSale, PortfolioHolding, PortfolioQuote
from app.services import portfolio
from app.services.portfolio_refresh import fetch_quote
from app.services.yahoo_client import MarketSnapshot, YahooError


@pytest.fixture
def client(conn):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


def make_holding(**overrides) -> PortfolioHolding:
    # `purchase_usd_rate=1.0` pairs with make_quote's USD default: a dollar
    # holding bought at a dollar rate. Foreign cases pass both explicitly, so
    # the two rates in play are always visible in the test that depends on them.
    defaults = dict(
        id=None,
        ticker="TSTX",
        purchase_date=date(2024, 1, 2),
        average_purchase_price=100.0,
        shares=10.0,
        purchase_usd_rate=1.0,
    )
    defaults.update(overrides)
    return PortfolioHolding(**defaults)


def make_quote(**overrides) -> PortfolioQuote:
    defaults = dict(
        ticker="TSTX",
        fetched_at=datetime.now(),
        name="Testonic Widgets Inc",
        currency="USD",
        last_close=120.0,
        last_close_date=date(2026, 9, 4),
        usd_rate=1.0,
    )
    defaults.update(overrides)
    return PortfolioQuote(**defaults)


class TestValuation:
    def test_gain_is_market_value_minus_cost(self):
        result = portfolio.value_holding(make_holding(), make_quote())
        assert result.cost_basis == 1000.0
        assert result.market_value == 1200.0
        assert result.gain == 200.0
        assert result.gain_percent_local == pytest.approx(20.0)

    def test_a_loss_is_negative_not_absolute(self):
        result = portfolio.value_holding(make_holding(), make_quote(last_close=80.0))
        assert result.gain == -200.0
        assert result.gain_percent_local == pytest.approx(-20.0)

    def test_an_unpriced_holding_has_an_unknown_gain_not_a_zero_one(self):
        """The difference the table shows as N/A rather than a flat 0.00."""
        result = portfolio.value_holding(make_holding(), None)
        assert result.cost_basis == 1000.0
        assert result.market_value is None
        assert result.gain is None and result.gain_percent_local is None and result.gain_usd is None
        assert not result.has_price

    def test_a_free_position_has_a_gain_but_no_percentage(self):
        """Zero cost basis is a real case (a gift, a spin-off) and must not divide by zero."""
        result = portfolio.value_holding(make_holding(average_purchase_price=0.0), make_quote())
        assert result.gain == 1200.0
        assert result.gain_percent_local is None and result.gain_percent_usd is None


class TestCurrencyConversion:
    """
    The purchase price stays in the currency it was paid in; only the gain is
    converted. Converting the price too would show a Hong Kong holding bought at
    HK$1.20 as having been bought at $0.15, which is simply not what happened.
    """

    def test_the_purchase_price_is_never_converted(self):
        holding = make_holding(ticker="1346.HK", average_purchase_price=1.20, shares=10_000)
        result = portfolio.value_holding(holding, make_quote(ticker="1346.HK", currency="HKD", last_close=1.50, usd_rate=0.128))
        assert result.holding.average_purchase_price == 1.20
        assert result.currency == "HKD"

    def test_local_figures_stay_in_the_local_currency(self):
        holding = make_holding(ticker="1346.HK", average_purchase_price=1.20, shares=10_000)
        result = portfolio.value_holding(holding, make_quote(ticker="1346.HK", currency="HKD", last_close=1.50, usd_rate=0.128))
        assert result.cost_basis == pytest.approx(12_000.0)
        assert result.market_value == pytest.approx(15_000.0)
        assert result.gain == pytest.approx(3_000.0)

    def test_the_cost_basis_converts_at_the_purchase_date_rate(self):
        """
        The rate on the day it was bought, not today's. This is what those
        shares actually cost in dollars.
        """
        holding = make_holding(ticker="1346.HK", average_purchase_price=1.20, shares=10_000,
                               purchase_usd_rate=0.1275)
        result = portfolio.value_holding(
            holding, make_quote(ticker="1346.HK", currency="HKD", last_close=1.50, usd_rate=0.128)
        )
        assert result.cost_basis_usd == pytest.approx(12_000.0 * 0.1275)

    def test_the_market_value_converts_at_todays_rate(self):
        """What they are worth in dollars now."""
        holding = make_holding(ticker="1346.HK", average_purchase_price=1.20, shares=10_000,
                               purchase_usd_rate=0.1275)
        result = portfolio.value_holding(
            holding, make_quote(ticker="1346.HK", currency="HKD", last_close=1.50, usd_rate=0.128)
        )
        assert result.market_value_usd == pytest.approx(15_000.0 * 0.128)

    def test_the_usd_gain_is_the_difference_between_those_two(self):
        holding = make_holding(ticker="1346.HK", average_purchase_price=1.20, shares=10_000,
                               purchase_usd_rate=0.1275)
        result = portfolio.value_holding(
            holding, make_quote(ticker="1346.HK", currency="HKD", last_close=1.50, usd_rate=0.128)
        )
        assert result.gain_usd == pytest.approx(15_000.0 * 0.128 - 12_000.0 * 0.1275)
        # NOT the old behaviour, which was the local gain at one rate.
        assert result.gain_usd != pytest.approx(3_000.0 * 0.128)

    def test_a_currency_move_alone_produces_a_usd_gain(self):
        """
        THE case this exists for. A stock flat in its own currency, whose
        currency rose 10%, made nothing locally and 10% in dollars - and both
        statements are true about the same holding.
        """
        holding = make_holding(ticker="7203.T", average_purchase_price=2_000.0, shares=100,
                               purchase_usd_rate=0.00700)
        flat = make_quote(ticker="7203.T", currency="JPY", last_close=2_000.0, usd_rate=0.00770)
        result = portfolio.value_holding(holding, flat)

        assert result.gain == 0.0
        assert result.gain_percent_local == pytest.approx(0.0)
        assert result.gain_percent_usd == pytest.approx(10.0)
        assert result.gain_usd == pytest.approx(140.0)
        assert result.currency_moved

    def test_a_currency_fall_can_turn_a_local_gain_into_a_usd_loss(self):
        """The direction that matters most, and the one a single rate hid."""
        holding = make_holding(ticker="7203.T", average_purchase_price=2_000.0, shares=100,
                               purchase_usd_rate=0.00900)
        result = portfolio.value_holding(
            holding, make_quote(ticker="7203.T", currency="JPY", last_close=2_100.0, usd_rate=0.00700)
        )
        assert result.gain_percent_local == pytest.approx(5.0)     # up 5% in yen
        assert result.gain_percent_usd < 0                          # down in dollars
        assert result.gain > 0 and result.gain_usd < 0

    def test_a_usd_holding_has_one_percentage_not_two(self):
        """No currency to move, so the two readings must agree exactly."""
        result = portfolio.value_holding(make_holding(), make_quote())
        assert result.gain_percent_local == pytest.approx(result.gain_percent_usd)
        assert not result.currency_moved

    def test_a_missing_current_rate_costs_only_the_usd_column(self):
        """The local numbers are still correct without a rate; only USD is unavailable."""
        result = portfolio.value_holding(make_holding(), make_quote(currency="KRW", usd_rate=None))
        assert result.gain == 200.0
        assert result.gain_usd is None and result.market_value_usd is None
        assert not result.has_usd

    def test_a_missing_purchase_rate_costs_the_usd_column_too(self):
        """
        A lot added before this rate was recorded, or one whose lookup failed.
        Guessing today's rate for the cost basis would silently report the old
        behaviour as if it were the new one, so it reports nothing instead.
        """
        holding = make_holding(ticker="1346.HK", purchase_usd_rate=None)
        result = portfolio.value_holding(holding, make_quote(currency="HKD", usd_rate=0.128))
        assert result.cost_basis_usd is None
        assert result.gain_usd is None and result.gain_percent_usd is None
        assert result.gain == 200.0 and result.gain_percent_local == pytest.approx(20.0)


class TestTotals:
    def test_totals_add_up_across_currencies_at_their_own_rates(self):
        """
        Each lot's cost converts at ITS purchase-date rate, so the portfolio
        total carries every currency move as well as every stock move.
        """
        usd = portfolio.value_holding(make_holding(ticker="AAPL"), make_quote(ticker="AAPL"))
        hkd = portfolio.value_holding(
            make_holding(ticker="1346.HK", average_purchase_price=1.0, shares=1_000, purchase_usd_rate=0.08),
            make_quote(ticker="1346.HK", currency="HKD", last_close=2.0, usd_rate=0.10),
        )
        totals = portfolio.total([usd, hkd])
        # 1000 USD cost + (1000 HKD * 0.08) = 1080; 1200 + (2000 * 0.10) = 1400.
        assert totals.cost_basis_usd == pytest.approx(1080.0)
        assert totals.market_value_usd == pytest.approx(1400.0)
        assert totals.gain_usd == pytest.approx(320.0)
        assert totals.gain_percent == pytest.approx(320.0 / 1080.0 * 100)

    def test_an_unpriced_holding_is_excluded_and_counted(self):
        priced = portfolio.value_holding(make_holding(ticker="AAPL"), make_quote(ticker="AAPL"))
        unpriced = portfolio.value_holding(make_holding(ticker="BROKEN"), None)
        totals = portfolio.total([priced, unpriced])

        assert totals.gain_usd == pytest.approx(200.0)  # only the priced one
        assert totals.priced_holdings == 1
        assert totals.total_holdings == 2
        assert not totals.is_complete

    def test_an_all_priced_portfolio_reports_complete(self):
        priced = portfolio.value_holding(make_holding(), make_quote())
        assert portfolio.total([priced]).is_complete

    def test_an_empty_portfolio_totals_to_zero_without_dividing_by_zero(self):
        totals = portfolio.total([])
        assert totals.gain_usd == 0 and totals.gain_percent is None and totals.is_complete
        assert totals.total_return_usd == 0 and totals.total_return_percent is None


class TestPortfolioTotalReturn:
    """
    The headline pair on the page is a TOTAL RETURN, not a price gain: it
    carries the dividends and the realised gain as well.

    The three parts stay separate on `PortfolioTotals` and are summed only by
    `total_return_usd`, which is what lets the card show the composition. That
    separation is the thing worth protecting - collapsing them into one field
    would still add up, and would make "up 12% on dividends alone" impossible to
    tell apart from "up 12% on price".
    """

    def test_dividends_are_part_of_the_total_return(self):
        holding = make_holding()  # 10 shares at 100
        payments = [DividendPayment("TSTX", date(2025, 6, 1), 3.0, 1.0)]
        totals = portfolio.total([portfolio.value_holding(holding, make_quote(), payments)])

        assert totals.dividends_usd == pytest.approx(30.0)   # 10 shares x 3.00
        assert totals.total_return_usd == pytest.approx(230.0)  # 200 price + 30 income
        assert totals.total_return_percent == pytest.approx(23.0)

    def test_the_unrealised_figure_stays_price_only(self):
        """
        The breakdown on the card only reconciles if the parts stay parts. If
        income leaked into `gain_usd` it would be counted twice in the total and
        the strip underneath would read 230 + 30 = 230.
        """
        payments = [DividendPayment("TSTX", date(2025, 6, 1), 3.0, 1.0)]
        totals = portfolio.total([portfolio.value_holding(make_holding(), make_quote(), payments)])

        assert totals.gain_usd == pytest.approx(200.0)
        assert totals.gain_usd + totals.dividends_usd == pytest.approx(totals.total_return_usd)

    def test_a_portfolio_flat_on_price_has_still_made_the_dividends_it_collected(self):
        """The case a price-only total gets outright wrong, not merely partial."""
        payments = [DividendPayment("TSTX", date(2025, 6, 1), 4.0, 1.0)]
        flat = portfolio.value_holding(make_holding(), make_quote(last_close=100.0), payments)
        totals = portfolio.total([flat])

        assert totals.gain_usd == 0.0
        assert totals.total_return_usd == pytest.approx(40.0)
        assert totals.total_return_percent == pytest.approx(4.0)

    def test_gain_realised_on_sold_shares_counts_too(self):
        sale = LotSale(holding_id=1, sold_on=date(2025, 6, 1), shares=4.0, price=150.0, usd_rate=1.0)
        lot = portfolio.value_holding(make_holding(id=1), make_quote(), [], [sale])
        totals = portfolio.total([lot])

        # 6 shares still held: 720 - 600 = 120 unrealised. 4 sold at +50 = 200.
        assert totals.gain_usd == pytest.approx(120.0)
        assert totals.realised_gain_usd == pytest.approx(200.0)
        assert totals.total_return_usd == pytest.approx(320.0)
        assert totals.sale_count == 1

    def test_the_percentage_is_measured_against_everything_invested(self):
        """
        Including the cost of shares already sold. Measuring against the
        remaining cost basis alone would divide a whole portfolio's return by
        whatever fraction of it happens to be left - selling well would show as
        a rising percentage on a portfolio that had not moved.
        """
        sale = LotSale(holding_id=1, sold_on=date(2025, 6, 1), shares=4.0, price=150.0, usd_rate=1.0)
        totals = portfolio.total([portfolio.value_holding(make_holding(id=1), make_quote(), [], [sale])])

        assert totals.cost_basis_usd == pytest.approx(600.0)   # what is still held
        assert totals.invested_usd == pytest.approx(1000.0)    # plus what was sold
        assert totals.total_return_percent == pytest.approx(32.0)  # 320 / 1000, not 320 / 600

    def test_income_from_shares_since_sold_is_still_income(self):
        """
        Paid before the sale, so it was received. A total that dropped it would
        credit the realised gain on those shares while disowning their
        dividends, which is not a defensible half of anything.
        """
        sale = LotSale(holding_id=1, sold_on=date(2025, 7, 1), shares=10.0, price=150.0, usd_rate=1.0)
        payments = [DividendPayment("TSTX", date(2025, 6, 1), 3.0, 1.0)]
        closed = portfolio.value_holding(make_holding(id=1), make_quote(), payments, [sale])
        totals = portfolio.total([closed])

        assert totals.cost_basis_usd == 0.0 and totals.market_value_usd == 0.0
        assert totals.dividends_usd == pytest.approx(30.0)
        assert totals.realised_gain_usd == pytest.approx(500.0)
        assert totals.total_return_usd == pytest.approx(530.0)

    def test_an_unconvertible_dividend_leaves_the_return_unknown_not_short(self):
        """
        A payment with no rate on its ex-date makes the income total unknown, so
        the total return is N/A rather than quietly missing that payment. What
        the shares are worth today does not depend on it, so those figures
        stand.
        """
        payments = [DividendPayment("TSTX", date(2025, 6, 1), 3.0, None)]
        totals = portfolio.total([portfolio.value_holding(make_holding(), make_quote(), payments)])

        assert totals.dividends_usd is None
        assert totals.total_return_usd is None and totals.total_return_percent is None
        assert totals.cost_basis_usd == pytest.approx(1000.0)
        assert totals.market_value_usd == pytest.approx(1200.0)
        assert totals.gain_usd == pytest.approx(200.0)

    def test_income_converts_at_each_payment_own_rate_across_currencies(self):
        """The portfolio total inherits the per-payment rate, not today's."""
        holding = make_holding(
            ticker="1346.HK", average_purchase_price=1.0, shares=10_000, purchase_usd_rate=0.08
        )
        quote = make_quote(ticker="1346.HK", currency="HKD", last_close=1.5, usd_rate=0.10)
        payments = [
            DividendPayment("1346.HK", date(2025, 6, 1), 0.05, 0.12),
            DividendPayment("1346.HK", date(2026, 6, 1), 0.05, 0.13),
        ]
        totals = portfolio.total([portfolio.value_holding(holding, quote, payments)])

        # 10,000 x 0.05 at 0.12, then again at 0.13 - not both at today's 0.10.
        assert totals.dividends_usd == pytest.approx(60.0 + 65.0)
        assert totals.total_return_usd == pytest.approx(700.0 + 125.0)

    def test_a_holding_that_never_priced_contributes_no_income_either(self):
        """
        The parts are summed over the same holdings as the cost and value, so
        the breakdown on the card always adds up to the total it sits under.
        """
        priced = portfolio.value_holding(
            make_holding(ticker="AAPL"), make_quote(ticker="AAPL"),
            [DividendPayment("AAPL", date(2025, 6, 1), 3.0, 1.0)],
        )
        unpriced = portfolio.value_holding(
            make_holding(ticker="BROKEN"), None,
            [DividendPayment("BROKEN", date(2025, 6, 1), 9.0, 1.0)],
        )
        totals = portfolio.total([priced, unpriced])

        assert totals.dividends_usd == pytest.approx(30.0)  # not 30 + 90
        assert totals.total_return_usd == pytest.approx(230.0)
        assert not totals.is_complete


class TestDividends:
    """
    A YEAR'S DIVIDENDS, MEASURED BACKWARDS. No source publishes a forward
    schedule - companies declare one dividend at a time - so the trailing 365
    days is the figure, and the column says so. The subtle part is the yield:
    it is against what you PAID, at the rate you paid it, not against today's
    price, so it answers "what am I earning on my money" rather than "what does
    the market yield".
    """

    def test_the_annual_dividend_is_per_share_times_shares(self):
        result = portfolio.value_holding(
            make_holding(shares=100.0), make_quote(dividend_ttm=1.06, dividend_ttm_payments=4)
        )
        assert result.annual_dividend == pytest.approx(106.0)
        assert result.dividend_payments == 4

    def test_the_yield_is_against_cost_not_todays_price(self):
        """
        A stock that has doubled has half the market yield it had at purchase,
        but your yield on cost is unchanged - that is the whole point of the
        column.
        """
        cheap = portfolio.value_holding(make_holding(), make_quote(last_close=120.0, dividend_ttm=5.0))
        dear = portfolio.value_holding(make_holding(), make_quote(last_close=999.0, dividend_ttm=5.0))
        # cost is 100 x 10 = 1000; dividends 5 x 10 = 50 -> 5%, whatever the price.
        assert cheap.dividend_yield_on_cost == pytest.approx(5.0)
        assert dear.dividend_yield_on_cost == pytest.approx(5.0)

    def test_a_foreign_dividend_converts_at_todays_rate_over_cost_at_the_purchase_rate(self):
        """
        The two rates again, and deliberately: the income is money you will
        receive now, the outlay is money you parted with then.
        """
        holding = make_holding(ticker="8152.T", average_purchase_price=5_000.0, shares=400,
                               purchase_usd_rate=0.00680)
        result = portfolio.value_holding(
            holding,
            make_quote(ticker="8152.T", currency="JPY", last_close=7_000.0, usd_rate=0.00650,
                       dividend_ttm=100.0, dividend_ttm_payments=1),
        )
        assert result.annual_dividend == pytest.approx(40_000.0)              # JPY
        assert result.annual_dividend_usd == pytest.approx(40_000.0 * 0.0065)
        assert result.dividend_yield_on_cost == pytest.approx(
            (40_000.0 * 0.0065) / (2_000_000.0 * 0.0068) * 100
        )

    def test_a_non_payer_reports_nothing_rather_than_zero(self):
        """
        None, not 0.00: a company that has never paid a dividend has no yield,
        and a zero would read as "pays, but nothing".
        """
        result = portfolio.value_holding(make_holding(), make_quote(dividend_ttm=None))
        assert result.annual_dividend_usd is None
        assert result.dividend_yield_on_cost is None
        assert not result.pays_dividends

    def test_a_lapsed_payer_reports_zero_rather_than_nothing(self):
        """
        The other side of that: has paid before, paid nothing this year. A real
        and different state - the dividend was cut.
        """
        result = portfolio.value_holding(make_holding(), make_quote(dividend_ttm=0.0, dividend_ttm_payments=0))
        assert result.pays_dividends
        assert result.annual_dividend_usd == 0.0
        assert result.dividend_yield_on_cost == 0.0

    def test_no_purchase_rate_means_no_yield(self):
        """Without a USD cost there is nothing to take a percentage of."""
        result = portfolio.value_holding(
            make_holding(purchase_usd_rate=None), make_quote(currency="HKD", dividend_ttm=1.0)
        )
        assert result.annual_dividend_usd is not None
        assert result.dividend_yield_on_cost is None


class TestDividendWindow:
    """
    The trailing-365-day window, at the source. Getting this wrong would put a
    plausible but wrong number in two columns.
    """

    @staticmethod
    def _snapshot(days_ago_and_amounts, future=()):
        from datetime import timedelta, timezone

        today = datetime.now(timezone.utc).date()
        events = {
            str(i): {"date": int(datetime.combine(today - timedelta(days=d), datetime.min.time(),
                                                  timezone.utc).timestamp()), "amount": a}
            for i, (d, a) in enumerate(days_ago_and_amounts)
        }
        events.update({
            f"f{i}": {"date": int(datetime.combine(today + timedelta(days=d), datetime.min.time(),
                                                   timezone.utc).timestamp()), "amount": a}
            for i, (d, a) in enumerate(future)
        })
        return events

    async def _build(self, events):
        from app.services.yahoo_client import YahooClient

        client = YahooClient()
        try:
            async def fake_chart(symbol, events_param=None, **kwargs):
                return {"meta": {"currency": "USD"}, "timestamp": [], "events": {"dividends": events},
                        "indicators": {"quote": [{"close": []}]}}

            client._chart = fake_chart
            return await client.market_snapshot("TEST")
        finally:
            await client.aclose()

    async def test_four_quarterly_payments_sum_to_a_year(self):
        snap = await self._build(self._snapshot([(30, 0.27), (120, 0.27), (210, 0.26), (300, 0.26)]))
        assert snap.dividend_ttm == pytest.approx(1.06)
        assert snap.dividend_ttm_payments == 4

    async def test_a_payment_older_than_a_year_is_excluded(self):
        snap = await self._build(self._snapshot([(30, 1.0), (400, 99.0)]))
        assert snap.dividend_ttm == pytest.approx(1.0)
        assert snap.dividend_ttm_payments == 1

    async def test_a_declared_future_payment_is_not_counted_as_trailing(self):
        """
        It has not been paid. It surfaces as `next_dividend_amount` instead, so
        the trailing total stays a statement about what actually happened.
        """
        snap = await self._build(self._snapshot([(30, 1.0)], future=[(10, 0.5)]))
        assert snap.dividend_ttm == pytest.approx(1.0)
        assert snap.next_dividend_amount == pytest.approx(0.5)

    async def test_no_history_at_all_is_none_not_zero(self):
        snap = await self._build({})
        assert snap.dividend_ttm is None

    async def test_history_but_nothing_this_year_is_zero(self):
        snap = await self._build(self._snapshot([(500, 2.0)]))
        assert snap.dividend_ttm == 0
        assert snap.dividend_ttm_payments == 0


class TestDividendDate:
    def test_an_upcoming_date_wins_over_a_past_one(self):
        result = portfolio.value_holding(
            make_holding(),
            make_quote(next_dividend_date=date(2026, 11, 1), last_dividend_date=date(2026, 8, 1)),
        )
        assert result.dividend_date == date(2026, 11, 1)
        assert result.dividend_is_upcoming

    def test_the_last_paid_date_is_shown_when_none_is_scheduled(self):
        result = portfolio.value_holding(make_holding(), make_quote(last_dividend_date=date(2026, 8, 1)))
        assert result.dividend_date == date(2026, 8, 1)
        assert not result.dividend_is_upcoming

    def test_a_non_payer_has_no_date_at_all(self):
        """Renders as N/A - the case the brief calls out explicitly."""
        assert portfolio.value_holding(make_holding(), make_quote()).dividend_date is None


class TestStaleness:
    def test_a_missing_quote_is_stale(self):
        assert portfolio.is_stale(None)

    def test_a_fresh_quote_is_not_stale(self):
        now = datetime(2026, 9, 7, 12, 0)
        assert not portfolio.is_stale(make_quote(fetched_at=now - timedelta(hours=23)), now=now)

    def test_a_quote_older_than_a_day_is_stale(self):
        now = datetime(2026, 9, 7, 12, 0)
        assert portfolio.is_stale(make_quote(fetched_at=now - timedelta(hours=24, minutes=1)), now=now)

    def test_exactly_24_hours_counts_as_stale(self):
        """The boundary: a close is a day old, so it is due."""
        now = datetime(2026, 9, 7, 12, 0)
        assert portfolio.is_stale(make_quote(fetched_at=now - timedelta(hours=24)), now=now)


class FakeYahoo:
    """Stands in for YahooClient with no network - the two calls a refresh makes."""

    def __init__(self, snapshot=None, rate=1.0, error=None):
        self._snapshot, self._rate, self._error = snapshot, rate, error
        self.fx_calls = []

    async def market_snapshot(self, symbol):
        if self._error:
            raise YahooError(self._error)
        return self._snapshot

    async def fx_rate(self, from_currency, to_currency, when):
        self.fx_calls.append((from_currency, to_currency, when))
        return self._rate


class TestQuoteFetching:
    async def test_a_snapshot_becomes_a_stored_quote(self):
        snapshot = MarketSnapshot(
            symbol="1346.HK", name="Lever Style", currency="HKD",
            close=1.5, close_date=date(2026, 9, 4), next_dividend_date=date(2026, 10, 1),
        )
        quote = await fetch_quote(FakeYahoo(snapshot, rate=0.128), "1346.HK", today=date(2026, 9, 7))

        assert quote.currency == "HKD" and quote.last_close == 1.5
        assert quote.usd_rate == 0.128
        assert quote.next_dividend_date == date(2026, 10, 1)
        assert quote.error is None

    async def test_a_failed_ticker_is_recorded_not_raised(self):
        """
        One delisted or mistyped ticker must not take the whole refresh down -
        the error lands on that row and the rest of the portfolio still prices.
        """
        quote = await fetch_quote(FakeYahoo(error="No price history"), "NOPE")
        assert quote.error and "No price history" in quote.error
        assert quote.last_close is None

    async def test_a_usd_security_still_asks_for_its_rate_and_gets_one(self):
        """`fx_rate` short-circuits a matching pair, so this costs no request."""
        snapshot = MarketSnapshot(symbol="AAPL", currency="USD", close=200.0, close_date=date(2026, 9, 4))
        client = FakeYahoo(snapshot, rate=1.0)
        quote = await fetch_quote(client, "AAPL", today=date(2026, 9, 7))
        assert quote.usd_rate == 1.0
        assert client.fx_calls == [("USD", "USD", date(2026, 9, 7))]

    async def test_a_symbol_with_no_close_is_flagged(self):
        snapshot = MarketSnapshot(symbol="HALTED", currency="USD", close=None)
        quote = await fetch_quote(FakeYahoo(snapshot), "HALTED")
        assert quote.error is not None


class TestRepository:
    def test_a_holding_round_trips(self, conn):
        stored = repo.insert_holding(conn, make_holding())
        assert stored.id is not None
        assert repo.fetch_all_holdings(conn) == [stored]

    def test_two_lots_of_one_ticker_are_two_rows(self, conn):
        """One row is a lot, not a position - the dates are the point."""
        repo.insert_holding(conn, make_holding(purchase_date=date(2024, 1, 2), average_purchase_price=100.0))
        repo.insert_holding(conn, make_holding(purchase_date=date(2025, 6, 1), average_purchase_price=150.0))

        holdings = repo.fetch_all_holdings(conn)
        assert len(holdings) == 2
        assert [h.purchase_date for h in holdings] == [date(2024, 1, 2), date(2025, 6, 1)]
        assert repo.held_tickers(conn) == ["TSTX"]

    def test_upserting_a_quote_replaces_rather_than_duplicates(self, conn):
        repo.upsert_quote(conn, make_quote(last_close=120.0))
        repo.upsert_quote(conn, make_quote(last_close=130.0))

        quotes = repo.fetch_quotes(conn)
        assert len(quotes) == 1
        assert quotes["TSTX"].last_close == 130.0

    def test_deleting_a_holding_leaves_the_others(self, conn):
        keep = repo.insert_holding(conn, make_holding(ticker="AAPL"))
        drop = repo.insert_holding(conn, make_holding(ticker="MSFT"))
        assert repo.delete_holding(conn, drop.id) == 1
        assert [h.ticker for h in repo.fetch_all_holdings(conn)] == ["AAPL"]

    def test_quotes_for_sold_out_positions_are_dropped(self, conn):
        """Otherwise a ticker you no longer own is refetched on every refresh forever."""
        holding = repo.insert_holding(conn, make_holding(ticker="AAPL"))
        repo.upsert_quote(conn, make_quote(ticker="AAPL"))
        repo.upsert_quote(conn, make_quote(ticker="SOLD"))

        assert repo.delete_orphaned_quotes(conn) == 1
        assert set(repo.fetch_quotes(conn)) == {"AAPL"}

        repo.delete_holding(conn, holding.id)
        repo.delete_orphaned_quotes(conn)
        assert repo.fetch_quotes(conn) == {}


class TestPage:
    async def test_an_empty_portfolio_says_so(self, client):
        async with client as ac:
            response = await ac.get("/portfolio")
        assert response.status_code == 200
        assert "No holdings yet" in response.text

    async def test_a_holding_and_its_figures_are_rendered(self, client, conn):
        repo.insert_holding(conn, make_holding(ticker="AAPL", average_purchase_price=100.0, shares=10.0))
        repo.upsert_quote(conn, make_quote(ticker="AAPL", last_close=120.0))

        async with client as ac:
            response = await ac.get("/portfolio")
        body = response.text
        assert "AAPL" in body
        assert "+200.00" in body  # the gain, in USD and in the local currency
        assert "+20.00%" in body

    async def test_a_stale_quote_arms_the_automatic_refresh(self, client, conn):
        """The 24-hour rule, as the page enforces it."""
        repo.insert_holding(conn, make_holding())
        repo.upsert_quote(conn, make_quote(fetched_at=datetime.now() - timedelta(days=3)))

        async with client as ac:
            response = await ac.get("/portfolio")
        assert 'hx-trigger="load"' in response.text
        assert "only_stale" in response.text

    async def test_a_fresh_quote_makes_no_requests_at_all(self, client, conn):
        repo.insert_holding(conn, make_holding())
        repo.upsert_quote(conn, make_quote(fetched_at=datetime.now()))

        async with client as ac:
            response = await ac.get("/portfolio")
        assert 'hx-trigger="load"' not in response.text

    async def test_the_partial_total_warning_appears_when_a_holding_cannot_price(self, client, conn):
        repo.insert_holding(conn, make_holding(ticker="AAPL"))
        repo.upsert_quote(conn, make_quote(ticker="AAPL"))
        repo.insert_holding(conn, make_holding(ticker="BROKEN"))

        async with client as ac:
            response = await ac.get("/portfolio")
        assert "Totals cover 1 of 2 holdings" in response.text

    async def test_the_headline_total_is_a_total_return_not_a_price_gain(self, client, conn):
        """
        The card is the only place the whole portfolio is summed, so a
        price-only figure there is the one number no other part of the page can
        correct. Sliced at the table because the same amounts appear again in
        the row below.
        """
        repo.insert_holding(conn, make_holding(ticker="AAPL", average_purchase_price=100.0, shares=10.0))
        repo.upsert_quote(conn, make_quote(ticker="AAPL", last_close=120.0))
        repo.replace_dividends(conn, "AAPL", [DividendPayment("AAPL", date(2025, 6, 1), 3.0, 1.0)])

        async with client as ac:
            response = await ac.get("/portfolio")
        card = response.text.split("<table")[0]

        assert "Total return (USD)" in card
        assert "+230.00" in card                  # 200 price + 30 income
        assert "+23.00%" in card
        # and the parts it is made of, so the figure can be checked
        assert "Unrealised" in card and "+200.00" in card
        assert "Dividends" in card and "+30.00" in card

    async def test_the_breakdown_leaves_realised_out_until_something_is_sold(self, client, conn):
        """A row of zeroes for someone who has never sold is noise."""
        repo.insert_holding(conn, make_holding(ticker="AAPL"))
        repo.upsert_quote(conn, make_quote(ticker="AAPL"))

        async with client as ac:
            response = await ac.get("/portfolio")
        assert "Realised" not in response.text.split("<table")[0]

    async def test_a_sale_puts_realised_gain_into_the_headline_total(self, client, conn):
        holding = repo.insert_holding(
            conn, make_holding(ticker="AAPL", average_purchase_price=100.0, shares=10.0)
        )
        repo.upsert_quote(conn, make_quote(ticker="AAPL", last_close=120.0))
        repo.insert_sale(
            conn,
            LotSale(holding_id=holding.id, sold_on=date(2026, 6, 1), shares=4.0, price=150.0, usd_rate=1.0),
        )

        async with client as ac:
            response = await ac.get("/portfolio")
        card = response.text.split("<table")[0]

        assert "Realised" in card and "+200.00" in card    # 4 x (150 - 100)
        assert "+320.00" in card                           # plus 120 still unrealised
        assert "on 1,000.00 invested" in card              # not on the 600 still held

    async def test_removing_a_holding_redirects_rather_than_re_posting(self, client, conn):
        holding = repo.insert_holding(conn, make_holding())
        async with client as ac:
            response = await ac.post(f"/portfolio/holdings/{holding.id}/delete")
        assert response.status_code == 303
        assert repo.fetch_all_holdings(conn) == []


class TestTableView:
    """
    Sort order, per-column currency and column visibility are all client state.
    What the server has to get right is emitting enough for the client to work
    with - both currencies in every money cell, and a sort key on every row -
    and mounting that state somewhere a refresh cannot wipe it.
    """

    @pytest.fixture
    def two_currencies(self, conn):
        repo.insert_holding(conn, make_holding(ticker="AAPL", average_purchase_price=100.0, shares=10.0))
        repo.upsert_quote(conn, make_quote(ticker="AAPL", last_close=120.0))
        repo.insert_holding(
            conn,
            make_holding(ticker="1346.HK", average_purchase_price=1.0, shares=1000.0,
                         purchase_date=date(2023, 5, 15), purchase_usd_rate=0.1275),
        )
        repo.upsert_quote(
            conn,
            make_quote(ticker="1346.HK", name="Lever Style", currency="HKD", last_close=1.5,
                       usd_rate=0.128, last_dividend_date=date(2026, 4, 14)),
        )
        return conn

    async def test_the_view_state_is_mounted_outside_the_swapped_fragment(self, client, two_currencies):
        """
        THE regression that would be silent. A price refresh replaces
        #portfolio-table wholesale; if `portfolioView` lived inside it, every
        refresh - including the automatic one on page load - would reset the
        columns you chose and the order you sorted by.
        """
        async with client as ac:
            page = (await ac.get("/portfolio")).text
            fragment = (await ac.post("/portfolio/refresh", data={"only_stale": "1"})).text

        assert "portfolioView(" in page
        assert page.index("portfolioView(") < page.index('id="portfolio-table"')
        assert "portfolioView(" not in fragment

    async def test_money_columns_carry_both_currencies(self, client, two_currencies):
        """
        Switching a column to local currency is a show/hide, not a re-fetch -
        so both figures have to be in the markup, both formatted by Jinja.
        """
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        assert "1,000.00" in body   # HKD cost basis
        assert "127.50" in body     # the same cost in USD, at the PURCHASE-date rate
        assert "ccy.cost === 'usd'" in body and "ccy.cost === 'local'" in body

    async def test_the_gain_percent_column_carries_no_currency_amount(self, client, two_currencies):
        """
        The percentage only - the amount lives in the Gain column. Since the
        two-rate change the percentage is currency-dependent too, so it follows
        that column's toggle rather than showing a bare number that could be
        either reading.
        """
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        marker = '<td x-show="cols[\'gain_pct\']"'
        cell = body.split(marker)[1].split("</td>")[0]
        assert "%" in cell
        # No currency AMOUNT - but it does follow the Gain column's currency,
        # because the two percentages are now different numbers.
        assert "ccy.gain === 'usd'" in cell and "ccy.gain === 'local'" in cell
        # The HKD lot's gain is 500.00 in local currency and 64.50 in USD;
        # neither amount belongs in this cell, only the percentages do. (The
        # currency code does appear, in the tooltip explaining the other
        # reading.)
        assert "500.00" not in cell and "64.50" not in cell

    @pytest.mark.parametrize(
        "attribute",
        ["data-purchased", "data-gain-percent", "data-gain-usd", "data-dividend", "data-weight"],
    )
    async def test_every_sortable_column_has_a_row_key(self, client, two_currencies, attribute):
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        assert attribute in body

    async def test_the_weight_column_shows_each_position_s_share_of_the_value(self, client, two_currencies):
        """
        AAPL is worth 1,200 USD; the HKD position is 1,000 shares at 1.5 HKD,
        which is 192 USD at 0.128. So 86/14 of a 1,392 portfolio - and rows are
        in the server's ticker order, which puts 1346.HK first.

        A percentage with no currency toggle: a share of a whole is not
        denominated in anything.
        """
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        cells = [chunk.split("</td>")[0] for chunk in body.split('<td x-show="cols[\'weight\']"')[1:]]
        assert len(cells) == 2
        assert "13.79%" in cells[0]   # 1346.HK: 192 of 1392
        assert "86.21%" in cells[1]   # AAPL: 1200 of 1392
        assert "ccy." not in cells[0] and "ccy." not in cells[1]

    async def test_an_unpriced_position_weighs_na_rather_than_zero_percent(self, client, conn):
        repo.insert_holding(conn, make_holding(ticker="BROKEN"))
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        cell = body.split('<td x-show="cols[\'weight\']"')[1].split("</td>")[0]
        assert "N/A" in cell and "%" not in cell
        assert 'data-weight=""' in body

    async def test_a_row_with_nothing_to_rank_gets_an_empty_key(self, client, conn):
        """Empty, not zero - `applySort` sinks these to the bottom either way."""
        repo.insert_holding(conn, make_holding(ticker="BROKEN"))
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        assert 'data-gain-usd=""' in body
        assert 'data-dividend=""' in body

    async def test_the_server_order_is_preserved_for_clearing_the_sort(self, client, two_currencies):
        """`data-order` is what "Clear sort" restores, with no round trip."""
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        assert 'data-order="0"' in body and 'data-order="1"' in body

    async def test_removing_is_an_icon_but_still_takes_two_clicks(self, client, two_currencies):
        """
        The word became an icon to save room, and the armed state is now the
        icon turning red rather than the icon becoming a word. The confirm step
        itself is the part that must NOT have gone with either change.
        """
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        assert "confirming = true" in body
        assert "$event.preventDefault()" in body
        # Nothing swaps in on the second click any more - only the colour moves.
        assert ">Confirm<" not in body

    async def test_the_armed_colour_is_not_reachable_by_hovering(self, client, two_currencies):
        """
        The whole signal is that red means armed. An idle button that also turns
        red under the cursor would make "armed" indistinguishable from "pointed
        at", so idle hover darkens to slate and rose belongs to `confirming`.
        """
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        idle = body.split(":class=\"confirming")[1].split(">")[0]
        assert "hover:text-rose" not in idle
        assert "text-rose-600" in idle and "hover:text-slate-500" in idle

    async def test_removing_says_what_it_will_do_without_relying_on_colour(self, client, two_currencies):
        """Colour is the cue, not the only cue - the name and title both change."""
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        # Per LOT now, not per position - a position is removed by removing its
        # lots, and the label says which one.
        assert "Remove 1346.HK lot bought 2023-05-15" in body
        assert "Confirm removing 1346.HK lot bought 2023-05-15" in body
        assert "Click again to remove this lot" in body

    async def test_every_toggleable_column_is_offered_in_the_picker(self, client, two_currencies):
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        for key in ["name", "purchased", "shares", "avg_price", "last_close", "cost",
                    "value", "gain", "gain_pct", "dividend", "div_pct", "div_usd"]:
            assert f"toggleColumn('{key}')" in body
            assert f"cols['{key}']" in body

    async def test_the_company_name_is_its_own_column(self, client, two_currencies):
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        assert ">Company<" in body
        assert '<td x-show="cols[\'name\']"' in body

    async def test_the_company_column_starts_hidden(self, client, two_currencies):
        """
        Declared to the view component as off by default. The cell and its
        header are both x-cloak'd, or the column flashes in on every load before
        Alpine gets round to hiding it.
        """
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        component = body.split("portfolioView(")[1].split(")'")[0]
        # Second argument is the default-hidden list.
        assert component.count("[") == 2
        assert '["name"]' in component.replace(" ", "").replace("\n", "")

        cell = body.split('<td x-show="cols[\'name\']"')[1].split(">")[0]
        assert "x-cloak" in cell

    async def test_the_dividend_columns_are_present_and_labelled(self, client, two_currencies):
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        assert ">Total dividend gain (USD)<" in body
        assert ">Total dividend (%)<" in body

    async def test_the_dividend_columns_report_realised_income_not_a_forecast(self, client, conn):
        """
        These columns changed meaning: they were a trailing-year ESTIMATE, they
        are now money actually received. A position whose stock pays but which
        was bought after the last payment has income of zero, not of a year's
        worth.
        """
        repo.insert_holding(conn, make_holding(ticker="AAPL", purchase_date=date(2026, 1, 1),
                                               average_purchase_price=100.0, shares=10.0))
        repo.upsert_quote(conn, make_quote(ticker="AAPL", last_close=100.0,
                                           dividend_ttm=4.0, dividend_ttm_payments=4))
        repo.replace_dividends(conn, "AAPL", [DividendPayment("AAPL", date(2025, 6, 1), 4.0, 1.0)])

        async with client as ac:
            body = (await ac.get("/portfolio")).text
        cell = body.split('<td x-show="cols[\'div_usd\']"')[1].split("</td>")[0]
        # Only the DISPLAYED value - the tooltip legitimately mentions the
        # current annual rate as context, which is not what the column shows.
        shown = re.sub(r'title="[^"]*"', "", cell)
        assert "0.00" in shown          # bought after the only payment
        assert "40.00" not in shown     # NOT the trailing-year figure

    async def test_the_percentage_is_cumulative_against_cost(self, client, conn):
        """The worked example: $10,000 cost, $1,000 of dividends, 10%."""
        repo.insert_holding(conn, make_holding(ticker="AAPL", purchase_date=date(2020, 1, 1),
                                               average_purchase_price=100.0, shares=100.0))
        repo.upsert_quote(conn, make_quote(ticker="AAPL", last_close=100.0))
        repo.replace_dividends(conn, "AAPL", [DividendPayment("AAPL", date(2021, 1, 1), 10.0, 1.0)])

        async with client as ac:
            body = (await ac.get("/portfolio")).text
        cell = body.split('<td x-show="cols[\'div_pct\']"')[1].split("</td>")[0]
        assert "10.00%" in cell

    async def test_a_non_payer_renders_n_a_or_zero_in_both_dividend_columns(self, client, conn):
        repo.insert_holding(conn, make_holding(ticker="PDD"))
        repo.upsert_quote(conn, make_quote(ticker="PDD", dividend_ttm=None))
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        for key in ("div_pct", "div_usd"):
            marker = f'<td x-show="cols[\'{key}\']"'
            cell = body.split(marker)[1].split("</td>")[0]
            assert "0.00" in cell or "N/A" in cell

    async def test_the_dividend_total_shows_its_working(self, client, conn):
        """Which currency, how many payments, and since when."""
        repo.insert_holding(conn, make_holding(ticker="8152.T", purchase_date=date(2024, 1, 1),
                                               shares=400.0, purchase_usd_rate=0.0068))
        repo.upsert_quote(conn, make_quote(ticker="8152.T", currency="JPY", usd_rate=0.0065))
        repo.replace_dividends(conn, "8152.T", [DividendPayment("8152.T", date(2025, 3, 28), 100.0, 0.0066)])

        async with client as ac:
            body = (await ac.get("/portfolio")).text
        cell = body.split('<td x-show="cols[\'div_usd\']"')[1].split("</td>")[0]
        assert "40,000.00 JPY across 1 lot-payment" in cell
        assert "since 2024-01-01" in cell

    async def test_both_dividend_columns_carry_a_clickable_explainer(self, client, two_currencies):
        """
        The headings do not give away that these are cumulative rather than
        annual, which is the one thing a reader is most likely to get wrong -
        so it is a popover you can read twice, not a hover tooltip.
        """
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        # One per explained column: these two, and Term.
        assert body.count('x-data="{ info: false }"') == 3
        assert "aria-label=\"What is Total dividend gain (USD)?\"" in body
        assert "aria-label=\"What is Total dividend (%)?\"" in body
        assert "CUMULATIVE" in body and "NOT a yearly rate" in body

    async def test_one_row_per_position_with_its_lots_underneath(self, client, conn):
        """
        Three lots of one ticker are ONE row, with a second row holding the
        lots. The lot row must carry no `data-holding`, or the sorter would
        treat it as a position and detach it from its parent.
        """
        for when, price in [(date(2022, 3, 14), 155.0), (date(2024, 1, 2), 185.5), (date(2025, 8, 20), 240.0)]:
            repo.insert_holding(conn, make_holding(ticker="AAPL", purchase_date=when,
                                                   average_purchase_price=price, shares=10.0))
        repo.upsert_quote(conn, make_quote(ticker="AAPL", last_close=300.0))

        async with client as ac:
            body = (await ac.get("/portfolio")).text
        assert body.count('data-holding="AAPL"') == 1
        assert "isOpen('AAPL')" in body
        assert body.count(">#1<") == 1 and body.count(">#3<") == 1

    async def test_the_average_price_shown_is_the_weighted_one(self, client, conn):
        repo.insert_holding(conn, make_holding(ticker="AAPL", average_purchase_price=10.0, shares=100.0))
        repo.insert_holding(conn, make_holding(ticker="AAPL", average_purchase_price=20.0, shares=900.0))
        repo.upsert_quote(conn, make_quote(ticker="AAPL", last_close=25.0))

        async with client as ac:
            body = (await ac.get("/portfolio")).text
        assert "19.00" in body     # share-weighted
        assert ">15.00<" not in body   # the naive mean of the two prices

    async def test_a_lot_is_removed_individually_not_the_position(self, client, conn):
        keep = repo.insert_holding(conn, make_holding(ticker="AAPL", purchase_date=date(2022, 1, 1)))
        drop = repo.insert_holding(conn, make_holding(ticker="AAPL", purchase_date=date(2024, 1, 1)))
        repo.upsert_quote(conn, make_quote(ticker="AAPL"))

        async with client as ac:
            response = await ac.post(f"/portfolio/holdings/{drop.id}/delete")
        assert response.status_code == 303
        remaining = repo.fetch_all_holdings(conn)
        assert [h.id for h in remaining] == [keep.id]
        # The ticker is still held, so its quote must NOT have been swept away.
        assert "AAPL" in repo.fetch_quotes(conn)

    async def test_the_total_return_columns_are_present_and_sortable(self, client, two_currencies):
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        assert ">Total gain (USD)<" in body and ">Total gain %<" in body
        assert "sortBy('total-usd')" in body and "sortBy('total-percent')" in body
        assert "data-total-usd=" in body and "data-total-percent=" in body

    async def test_the_total_shows_how_much_of_it_was_income(self, client, conn):
        """A total that does not say what it is made of is just a bigger number."""
        repo.insert_holding(conn, make_holding(ticker="AAPL", average_purchase_price=100.0, shares=10.0))
        repo.upsert_quote(conn, make_quote(ticker="AAPL", last_close=120.0))
        repo.replace_dividends(conn, "AAPL", [DividendPayment("AAPL", date(2025, 1, 1), 3.0, 1.0)])

        async with client as ac:
            body = (await ac.get("/portfolio")).text
        cell = body.split('<td x-show="cols[\'total_usd\']"')[1].split("</td>")[0]
        assert "200.00 price" in cell
        assert "30.00 dividends" in cell

    async def test_the_ticker_cell_holds_only_the_ticker(self, client, two_currencies):
        """
        The name moved out. What is left is the symbol, an error marker when a
        quote failed, and nothing else.
        """
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        # The ticker cell is the first <td> of a row.
        cell = body.split('data-holding="')[1].split("<td")[1].split("</td>")[0]
        assert "1346.HK" in cell or "AAPL" in cell
        assert "Lever Style" not in cell.replace('title="Lever Style"', "")

    async def test_hovering_the_ticker_still_gives_the_company_name(self, client, two_currencies):
        """
        The point of the tooltip: turning the Company column off must not lose
        the name, only stop it taking a column's width.
        """
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        cell = body.split('data-holding="')[1].split("<td")[1].split("</td>")[0]
        assert 'title="Lever Style"' in cell
        assert "cursor-help" in cell

    async def test_the_ticker_column_cannot_be_hidden(self, client, two_currencies):
        """A row with no ticker is not identifiable, so it is the one exception."""
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        assert "toggleColumn('ticker')" not in body

    async def test_the_purchase_price_has_no_currency_toggle(self, client, two_currencies):
        """
        Converting what you paid per share into USD would state a price that was
        never quoted - the original brief was explicit about this one.
        """
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        marker = '<td x-show="cols[\'avg_price\']"'
        cell = body.split(marker)[1].split("</td>")[0]
        assert "ccy." not in cell
        assert "HKD" in cell  # still labelled with the currency it was paid in


class TestPositions:
    """
    The table is one row per TICKER now, built from its lots. A lot is still the
    unit of truth - own price, own date, own purchase-date FX rate, own
    dividends - they are just totalled before being shown.
    """

    def _two_lots(self):
        return [
            make_holding(id=1, ticker="X.HK", purchase_date=date(2024, 1, 10),
                         average_purchase_price=10.0, shares=100.0, purchase_usd_rate=0.128),
            make_holding(id=2, ticker="X.HK", purchase_date=date(2025, 6, 1),
                         average_purchase_price=20.0, shares=900.0, purchase_usd_rate=0.127),
        ]

    def _quote(self):
        return make_quote(ticker="X.HK", currency="HKD", last_close=25.0, usd_rate=0.1275,
                          dividend_ttm=1.0, dividend_ttm_payments=2)

    def test_the_average_price_is_share_weighted_not_a_mean_of_prices(self):
        """
        100 at 10 and 900 at 20 averages 19, not 15. The naive mean of the two
        prices is a plausible-looking number that is simply wrong.
        """
        position = portfolio.value_position("X.HK", self._two_lots(), self._quote())
        assert position.average_price == pytest.approx(19.0)
        assert position.shares == pytest.approx(1000.0)
        assert position.cost_basis == pytest.approx(19_000.0)

    def test_each_lot_converts_at_its_own_purchase_rate(self):
        """
        Not at the position's average rate - there is no such thing. Lot one was
        bought at 0.128 and lot two at 0.127, and the USD cost is the sum of
        those, not 19,000 at either one.
        """
        position = portfolio.value_position("X.HK", self._two_lots(), self._quote())
        assert position.cost_basis_usd == pytest.approx(1_000 * 0.128 + 18_000 * 0.127)

    def test_the_position_spans_its_lots_dates(self):
        position = portfolio.value_position("X.HK", self._two_lots(), self._quote())
        assert position.first_purchase == date(2024, 1, 10)
        assert position.last_purchase == date(2025, 6, 1)
        assert position.lot_count == 2

    def test_one_lot_behaves_exactly_like_the_old_single_row(self):
        """The aggregation must be a no-op for the common case."""
        lot = make_holding(ticker="AAPL", average_purchase_price=100.0, shares=10.0)
        position = portfolio.value_position("AAPL", [lot], make_quote(ticker="AAPL", last_close=120.0))
        assert position.average_price == pytest.approx(100.0)
        assert position.gain_usd == pytest.approx(200.0)
        assert position.gain_percent_usd == pytest.approx(20.0)

    def test_positions_group_and_sort_by_ticker(self):
        holdings = self._two_lots() + [make_holding(id=3, ticker="AAPL")]
        quotes = {"X.HK": self._quote(), "AAPL": make_quote(ticker="AAPL")}
        positions = portfolio.value_positions(holdings, quotes)
        assert [p.ticker for p in positions] == ["AAPL", "X.HK"]
        assert [p.lot_count for p in positions] == [1, 2]


class TestDividendsReceived:
    """
    "What has this position paid ME" - which is not the trailing yield, and
    needs each payment's ex-date to know which lots existed when it went ex.
    """

    LOTS = [
        (1, date(2024, 1, 10), 100.0),
        (2, date(2025, 6, 1), 900.0),
    ]

    def _position(self, payments):
        holdings = [
            make_holding(id=i, ticker="X.HK", purchase_date=d, average_purchase_price=10.0,
                         shares=s, purchase_usd_rate=0.128)
            for i, d, s in self.LOTS
        ]
        quote = make_quote(ticker="X.HK", currency="HKD", last_close=12.0, usd_rate=0.128)
        return portfolio.value_position("X.HK", holdings, quote, payments)

    def test_a_payment_before_every_lot_credits_nobody(self):
        position = self._position([DividendPayment("X.HK", date(2023, 6, 1), 0.5, 0.128)])
        assert position.dividends_received == 0
        assert position.dividend_payments_received == 0

    def test_a_payment_between_two_lots_credits_only_the_older_one(self):
        position = self._position([DividendPayment("X.HK", date(2024, 6, 1), 0.5, 0.128)])
        assert position.dividends_received == pytest.approx(50.0)   # 100 shares only
        assert [lot.dividends_received for lot in position.lots] == [pytest.approx(50.0), 0.0]

    def test_a_payment_after_both_credits_both(self):
        position = self._position([DividendPayment("X.HK", date(2026, 1, 5), 0.5, 0.128)])
        assert position.dividends_received == pytest.approx(500.0)  # all 1000 shares

    def test_a_lot_bought_on_the_ex_date_receives_nothing(self):
        """
        Entitlement needs ownership BEFORE the ex-date. Off by one here silently
        credits income that was never paid.
        """
        position = self._position([DividendPayment("X.HK", date(2024, 1, 10), 0.5, 0.128)])
        assert position.dividends_received == 0

    def test_each_payment_converts_at_its_own_ex_date_rate(self):
        """Income earned in 2024 was worth 2024 dollars, like the cost basis."""
        position = self._position([
            DividendPayment("X.HK", date(2024, 6, 1), 1.0, 0.100),
            DividendPayment("X.HK", date(2026, 1, 5), 1.0, 0.200),
        ])
        # lot1: 100 x (1x0.10 + 1x0.20) = 30 ; lot2: 900 x 1 x 0.20 = 180
        assert position.dividends_received_usd == pytest.approx(30.0 + 180.0)

    def test_a_payment_with_no_rate_makes_the_usd_total_unknown(self):
        """Rather than summing the subset and looking complete."""
        position = self._position([
            DividendPayment("X.HK", date(2026, 1, 5), 1.0, None),
        ])
        assert position.dividends_received == pytest.approx(1000.0)
        assert position.dividends_received_usd is None
        assert position.total_gain_usd is None


class TestTotalReturn:
    def test_total_gain_is_price_plus_income(self):
        holdings = [make_holding(ticker="AAPL", average_purchase_price=100.0, shares=10.0)]
        quote = make_quote(ticker="AAPL", last_close=120.0)
        payments = [DividendPayment("AAPL", date(2025, 1, 1), 3.0, 1.0)]
        position = portfolio.value_position("AAPL", holdings, quote, payments)

        assert position.gain_usd == pytest.approx(200.0)             # price alone
        assert position.dividends_received_usd == pytest.approx(30.0)
        assert position.total_gain_usd == pytest.approx(230.0)
        assert position.total_gain_percent == pytest.approx(23.0)    # on 1000 cost

    def test_a_flat_stock_that_pays_still_shows_a_return(self):
        """
        The case the column exists for: price gain is zero, total return is not,
        and a table showing only the first is wrong about the position.
        """
        holdings = [make_holding(ticker="AAPL", average_purchase_price=100.0, shares=10.0)]
        quote = make_quote(ticker="AAPL", last_close=100.0)
        payments = [DividendPayment("AAPL", date(2025, 1, 1), 5.0, 1.0)]
        position = portfolio.value_position("AAPL", holdings, quote, payments)

        assert position.gain_usd == 0
        assert position.total_gain_usd == pytest.approx(50.0)
        assert position.total_gain_percent == pytest.approx(5.0)
        assert position.income_share == pytest.approx(100.0)

    def test_a_non_payer_has_a_total_equal_to_its_price_gain(self):
        holdings = [make_holding(ticker="PDD", average_purchase_price=100.0, shares=10.0)]
        position = portfolio.value_position("PDD", holdings, make_quote(ticker="PDD", last_close=120.0), [])
        assert position.total_gain_usd == position.gain_usd
        assert position.total_gain_percent == pytest.approx(position.gain_percent_usd)


class TestPositionWeights:
    """
    How much of the portfolio each position is. The one column that is not a
    fact about a position - the same holding is 40% of one portfolio and 4% of
    another - so it is computed over the set.

    The two ways to get it wrong both produce believable numbers: weighing by
    COST rather than market value (which understates whatever has run up), and
    counting an unpriced holding as zero (which inflates every other row).
    """

    def _positions(self, *specs):
        """(ticker, price, shares, last_close) -> valued positions, all in USD."""
        return [
            portfolio.value_position(
                ticker,
                [make_holding(ticker=ticker, average_purchase_price=price, shares=shares)],
                make_quote(ticker=ticker, last_close=close) if close is not None else None,
            )
            for ticker, price, shares, close in specs
        ]

    def test_weights_are_shares_of_market_value_and_add_up(self):
        positions = self._positions(("AAA", 10.0, 100, 30.0), ("BBB", 10.0, 100, 10.0))
        weights = portfolio.position_weights(positions)
        # 3,000 and 1,000 of a 4,000 portfolio.
        assert weights["AAA"] == pytest.approx(75.0)
        assert weights["BBB"] == pytest.approx(25.0)
        assert sum(weights.values()) == pytest.approx(100.0)

    def test_the_weight_is_by_value_not_by_cost(self):
        """
        Equal outlays, one of which has tripled. Weighing by cost would call
        them 50/50 - which is exactly what a weight is meant to correct.
        """
        positions = self._positions(("RUNUP", 10.0, 100, 30.0), ("FLAT", 10.0, 100, 10.0))
        weights = portfolio.position_weights(positions)
        assert weights["RUNUP"] == pytest.approx(75.0) and weights["FLAT"] == pytest.approx(25.0)

    def test_currencies_are_weighed_against_each_other_in_usd(self):
        hkd = portfolio.value_position(
            "1346.HK",
            [make_holding(ticker="1346.HK", average_purchase_price=1.0, shares=1_000, purchase_usd_rate=0.128)],
            make_quote(ticker="1346.HK", currency="HKD", last_close=2.0, usd_rate=0.10),
        )
        usd = self._positions(("AAPL", 10.0, 100, 8.0))[0]
        weights = portfolio.position_weights([hkd, usd])
        # 2,000 HKD is 200 USD, against an 800 USD position.
        assert weights["1346.HK"] == pytest.approx(20.0)
        assert weights["AAPL"] == pytest.approx(80.0)

    def test_an_unpriced_position_weighs_nothing_knowable_and_leaves_the_divisor_alone(self):
        """
        Not zero. A holding whose quote failed is worth an unknown amount, and
        counting it as nothing would silently hand its share to everyone else -
        the numbers would still add to 100 and still be wrong.
        """
        positions = self._positions(("AAA", 10.0, 100, 30.0), ("BROKEN", 10.0, 100, None))
        weights = portfolio.position_weights(positions)
        assert weights["BROKEN"] is None
        assert weights["AAA"] == pytest.approx(100.0)

    def test_a_position_sold_out_weighs_zero_rather_than_nothing(self):
        """It is worth nothing, which is a known amount - unlike an unpriced one."""
        holding = make_holding(id=1, ticker="GONE", average_purchase_price=10.0, shares=100.0)
        sold = portfolio.value_position(
            "GONE", [holding], make_quote(ticker="GONE", last_close=12.0),
            sales={1: [LotSale(id=1, holding_id=1, sold_on=date(2025, 6, 1), shares=100.0,
                               price=12.0, usd_rate=1.0)]},
        )
        held = self._positions(("HELD", 10.0, 100, 12.0))[0]
        weights = portfolio.position_weights([sold, held])
        assert weights["GONE"] == 0.0
        assert weights["HELD"] == pytest.approx(100.0)

    def test_a_portfolio_with_no_value_does_not_divide_by_zero(self):
        assert portfolio.position_weights([]) == {}
        nothing = self._positions(("BROKEN", 10.0, 100, None))
        assert portfolio.position_weights(nothing) == {"BROKEN": None}


class TestSelling:
    """
    A sale is an EVENT, not a deletion. The lot survives it, keeping its
    purchase date, its purchase-date FX rate and every dividend it earned before
    the shares went - which is what makes realised gain and historical income
    computable at all.
    """

    def _lot(self, **kw):
        return make_holding(id=1, ticker="T", purchase_date=date(2023, 1, 1),
                            average_purchase_price=10.0, shares=1000.0, purchase_usd_rate=1.0, **kw)

    def _quote(self):
        return make_quote(ticker="T", currency="USD", last_close=40.0, usd_rate=1.0)

    def test_selling_reduces_what_is_held_not_what_was_bought(self):
        sale = LotSale(id=1, holding_id=1, sold_on=date(2025, 6, 1), shares=400.0, price=35.0, usd_rate=1.0)
        p = portfolio.value_position("T", [self._lot()], self._quote(), [], {1: [sale]})
        assert p.shares == pytest.approx(600.0)
        assert p.shares_sold == pytest.approx(400.0)
        assert p.lots[0].holding.shares == pytest.approx(1000.0)   # the lot itself is untouched

    def test_the_cost_basis_follows_the_remaining_shares(self):
        """Sold shares' cost has moved into the realised gain; it cannot be in both."""
        sale = LotSale(id=1, holding_id=1, sold_on=date(2025, 6, 1), shares=400.0, price=35.0, usd_rate=1.0)
        p = portfolio.value_position("T", [self._lot()], self._quote(), [], {1: [sale]})
        assert p.cost_basis_usd == pytest.approx(6_000.0)          # 600 x 10
        assert p.market_value_usd == pytest.approx(24_000.0)       # 600 x 40

    def test_the_average_price_is_unchanged_by_a_sale(self):
        """Selling does not alter what the remaining shares cost you."""
        sale = LotSale(id=1, holding_id=1, sold_on=date(2025, 6, 1), shares=400.0, price=35.0, usd_rate=1.0)
        p = portfolio.value_position("T", [self._lot()], self._quote(), [], {1: [sale]})
        assert p.average_price == pytest.approx(10.0)

    def test_realised_gain_is_proceeds_minus_the_cost_of_those_shares(self):
        sale = LotSale(id=1, holding_id=1, sold_on=date(2025, 6, 1), shares=400.0, price=35.0, usd_rate=1.0)
        p = portfolio.value_position("T", [self._lot()], self._quote(), [], {1: [sale]})
        assert p.realised_gain_usd == pytest.approx(10_000.0)      # 400 x (35 - 10)

    def test_proceeds_convert_at_the_sale_date_rate_not_todays(self):
        """
        The mirror of the purchase-date rate on the lot. A currency move between
        buying and selling belongs in the realised gain, not nowhere.
        """
        lot = make_holding(id=1, ticker="T.HK", purchase_date=date(2023, 1, 1),
                           average_purchase_price=10.0, shares=100.0, purchase_usd_rate=0.10)
        sale = LotSale(id=1, holding_id=1, sold_on=date(2025, 6, 1), shares=100.0, price=10.0, usd_rate=0.20)
        quote = make_quote(ticker="T.HK", currency="HKD", last_close=10.0, usd_rate=0.20)
        p = portfolio.value_position("T.HK", [lot], quote, [], {1: [sale]})
        # Flat in local currency, but the currency doubled: 100x10x0.20 - 100x10x0.10
        assert p.realised_gain_usd == pytest.approx(100.0)

    def test_dividends_use_the_shares_held_on_each_ex_date(self):
        """
        THE subtlety selling introduces. A lot of 1000 that sold 400 earned on
        1000 shares before the sale and 600 after - not 1000 throughout, and not
        600 throughout.
        """
        sale = LotSale(id=1, holding_id=1, sold_on=date(2025, 6, 1), shares=400.0, price=35.0, usd_rate=1.0)
        payments = [
            DividendPayment("T", date(2024, 1, 1), 1.0, 1.0),   # before -> 1000
            DividendPayment("T", date(2026, 1, 1), 1.0, 1.0),   # after  ->  600
        ]
        p = portfolio.value_position("T", [self._lot()], self._quote(), payments, {1: [sale]})
        assert p.dividends_received_usd == pytest.approx(1_600.0)

    def test_a_dividend_going_ex_on_the_sale_date_credits_the_reduced_count(self):
        """The conservative direction: never credit shares already gone."""
        sale = LotSale(id=1, holding_id=1, sold_on=date(2025, 6, 1), shares=400.0, price=35.0, usd_rate=1.0)
        payments = [DividendPayment("T", date(2025, 6, 1), 1.0, 1.0)]
        p = portfolio.value_position("T", [self._lot()], self._quote(), payments, {1: [sale]})
        assert p.dividends_received_usd == pytest.approx(600.0)

    def test_a_fully_sold_position_still_reports_what_it_made(self):
        """
        The reason a sale is not a delete. Nothing is held, so there is no
        unrealised gain - but the realised gain and the income are still facts.
        """
        sale = LotSale(id=1, holding_id=1, sold_on=date(2025, 6, 1), shares=1000.0, price=35.0, usd_rate=1.0)
        payments = [DividendPayment("T", date(2024, 1, 1), 1.0, 1.0)]
        p = portfolio.value_position("T", [self._lot()], self._quote(), payments, {1: [sale]})

        assert p.is_closed and p.shares == 0
        assert p.gain_usd == 0                              # nothing left to move
        assert p.realised_gain_usd == pytest.approx(25_000.0)
        assert p.dividends_received_usd == pytest.approx(1_000.0)
        assert p.overall_gain_usd == pytest.approx(26_000.0)

    def test_the_overall_return_is_measured_against_everything_invested(self):
        """
        Not against what is left. Dividing a whole position's return by the
        remainder would inflate it, and a closed position would divide by zero.
        """
        sale = LotSale(id=1, holding_id=1, sold_on=date(2025, 6, 1), shares=400.0, price=35.0, usd_rate=1.0)
        p = portfolio.value_position("T", [self._lot()], self._quote(), [], {1: [sale]})
        assert p.total_invested_usd == pytest.approx(10_000.0)   # all 1000 shares at 10
        assert p.overall_gain_usd == pytest.approx(28_000.0)     # 18,000 unrealised + 10,000 realised
        assert p.overall_gain_percent == pytest.approx(280.0)

    def test_a_lot_with_no_sales_is_completely_unaffected(self):
        """Adding selling must not have moved a single existing number."""
        p = portfolio.value_position("T", [self._lot()], self._quote(), [])
        assert p.shares == 1000.0 and p.shares_sold == 0
        assert p.realised_gain_usd == 0
        assert p.cost_basis_usd == pytest.approx(10_000.0)
        assert p.overall_gain_usd == pytest.approx(p.gain_usd)


class TestSellRoute:
    async def test_a_sale_is_recorded_against_the_lot(self, client, conn):
        lot = repo.insert_holding(conn, make_holding(ticker="AAPL", shares=100.0,
                                                     average_purchase_price=100.0))
        repo.upsert_quote(conn, make_quote(ticker="AAPL", last_close=150.0))
        async with client as ac:
            response = await ac.post(f"/portfolio/lots/{lot.id}/sell",
                                     data={"sold_on": "2025-06-01", "shares": "40", "price": "150"})
        assert response.status_code == 303
        assert repo.shares_sold(conn, lot.id) == pytest.approx(40.0)
        # The lot is still there, with its original share count.
        assert repo.fetch_holding(conn, lot.id).shares == pytest.approx(100.0)

    @pytest.mark.parametrize(
        "field,value,expected",
        [
            ("sold_on", "", "sale date"),
            ("sold_on", "2020-01-01", "predates the lot"),
            ("shares", "0", "positive number"),
            ("shares", "999", "cannot sell"),
            ("price", "-1", "positive number"),
        ],
    )
    async def test_bad_input_is_rejected(self, client, conn, field, value, expected):
        lot = repo.insert_holding(conn, make_holding(ticker="AAPL", shares=100.0,
                                                     purchase_date=date(2024, 1, 2)))
        repo.upsert_quote(conn, make_quote(ticker="AAPL"))
        form = {"sold_on": "2025-06-01", "shares": "40", "price": "150"}
        form[field] = value
        async with client as ac:
            response = await ac.post(f"/portfolio/lots/{lot.id}/sell", data=form)
        assert response.status_code == 400
        assert expected in response.text
        assert repo.shares_sold(conn, lot.id) == 0

    async def test_selling_more_than_remains_across_two_sales_is_refused(self, client, conn):
        """The bound is what is LEFT after earlier sales, not what was bought."""
        lot = repo.insert_holding(conn, make_holding(ticker="AAPL", shares=100.0,
                                                     purchase_date=date(2024, 1, 2)))
        repo.upsert_quote(conn, make_quote(ticker="AAPL"))
        repo.insert_sale(conn, LotSale(holding_id=lot.id, sold_on=date(2025, 1, 1),
                                       shares=70.0, price=150.0, usd_rate=1.0))
        async with client as ac:
            response = await ac.post(f"/portfolio/lots/{lot.id}/sell",
                                     data={"sold_on": "2025-06-01", "shares": "40", "price": "150"})
        assert response.status_code == 400
        assert "30.0000 shares left" in response.text
        assert repo.shares_sold(conn, lot.id) == pytest.approx(70.0)

    async def test_a_sale_can_be_undone(self, client, conn):
        lot = repo.insert_holding(conn, make_holding(ticker="AAPL", shares=100.0))
        repo.upsert_quote(conn, make_quote(ticker="AAPL"))
        sale = repo.insert_sale(conn, LotSale(holding_id=lot.id, sold_on=date(2025, 6, 1),
                                              shares=40.0, price=150.0, usd_rate=1.0))
        async with client as ac:
            response = await ac.post(f"/portfolio/sales/{sale.id}/delete")
        assert response.status_code == 303
        assert repo.shares_sold(conn, lot.id) == 0

    async def test_deleting_a_lot_takes_its_sales_with_it(self, conn):
        """
        A lot deleted as a mis-entry must not leave orphaned sales behind - the
        foreign key cascades, which is what makes delete mean "this never
        happened".
        """
        lot = repo.insert_holding(conn, make_holding(ticker="AAPL", shares=100.0))
        repo.insert_sale(conn, LotSale(holding_id=lot.id, sold_on=date(2025, 6, 1),
                                       shares=40.0, price=150.0, usd_rate=1.0))
        repo.delete_holding(conn, lot.id)
        assert repo.fetch_sales(conn) == {}


class TestAddValidation:
    """
    Every rejection re-renders the form with what was typed. Losing three good
    fields to one bad one is the thing this is guarding against.
    """

    async def _post(self, client, **overrides):
        form = {
            "ticker": "AAPL",
            "purchase_date": "2024-01-02",
            "average_purchase_price": "100",
            "shares": "10",
        }
        form.update(overrides)
        async with client as ac:
            return await ac.post("/portfolio/holdings", data=form)

    @pytest.mark.parametrize(
        "field,value,expected",
        [
            ("purchase_date", "", "purchase date"),
            ("purchase_date", "not-a-date", "purchase date"),
            ("average_purchase_price", "0", "positive number"),
            ("average_purchase_price", "-5", "positive number"),
            ("average_purchase_price", "abc", "positive number"),
            ("shares", "0", "positive number"),
            ("shares", "-1", "positive number"),
        ],
    )
    async def test_bad_input_is_rejected_with_a_message(self, client, conn, field, value, expected):
        response = await self._post(client, **{field: value})
        assert response.status_code == 400
        assert expected in response.text
        assert repo.fetch_all_holdings(conn) == []

    async def test_a_future_purchase_date_is_rejected(self, client, conn):
        response = await self._post(client, purchase_date=str(date.today() + timedelta(days=1)))
        assert response.status_code == 400
        assert "future" in response.text
        assert repo.fetch_all_holdings(conn) == []

    async def test_the_other_fields_survive_a_rejection(self, client):
        response = await self._post(client, shares="-1", ticker="MSFT")
        assert 'value="MSFT"' in response.text


class TestHoldingPeriod:
    """
    Short, Long or Partial Long. A lot is long-term once it has been held MORE
    than a year, and that boundary is what is worth pinning: on the anniversary
    itself it is still short-term, and a sale that day is taxed as one.
    """

    TODAY = date(2026, 9, 23)

    def _position(self, *lots, sales=None, today=TODAY):
        """(purchase date, shares) per lot -> one valued position, lot ids from 1."""
        holdings = [
            make_holding(id=i, ticker="T", purchase_date=bought, shares=shares)
            for i, (bought, shares) in enumerate(lots, start=1)
        ]
        return portfolio.value_position("T", holdings, make_quote(ticker="T"), [], sales, today)

    def _sold(self, holding_id, shares):
        sale = LotSale(id=holding_id, holding_id=holding_id, sold_on=date(2025, 6, 1),
                       shares=shares, price=120.0, usd_rate=1.0)
        return {holding_id: [sale]}

    def test_the_anniversary_is_still_short_term_and_the_day_after_is_long(self):
        """IRS Publication 550's own worked example."""
        assert portfolio.first_long_term_day(date(2024, 2, 5)) == date(2025, 2, 6)
        assert portfolio.holding_term(date(2024, 2, 5), date(2025, 2, 5)) == portfolio.SHORT_TERM
        assert portfolio.holding_term(date(2024, 2, 5), date(2025, 2, 6)) == portfolio.LONG_TERM

    def test_a_lot_bought_today_is_short_term(self):
        assert portfolio.holding_term(self.TODAY, self.TODAY) == portfolio.SHORT_TERM

    @pytest.mark.parametrize(
        "bought,long_term_from",
        [
            (date(2024, 2, 29), date(2025, 3, 1)),   # 2025 has no 29 February
            (date(2024, 2, 28), date(2025, 3, 1)),   # held from the 29th, which 2025 lacks
            (date(2023, 2, 28), date(2024, 3, 1)),   # held from 1 March, so a year runs to 29 February
            (date(2024, 12, 31), date(2026, 1, 1)),  # across a year end
        ],
    )
    def test_a_year_is_a_calendar_year_counted_from_the_day_after(self, bought, long_term_from):
        """
        Not 365 days, and not the anniversary plus one. The 2023 purchase is
        where those two go wrong: held from 1 March 2023, its year ends on 29
        February 2024, so only a sale after that is long-term.
        """
        assert portfolio.first_long_term_day(bought) == long_term_from

    def test_a_position_whose_lots_are_all_long_term_is_long(self):
        p = self._position((date(2023, 1, 10), 100.0), (date(2025, 6, 1), 50.0))
        assert [lot.term for lot in p.lots] == [portfolio.LONG_TERM, portfolio.LONG_TERM]
        assert p.term == portfolio.LONG_TERM
        assert p.long_term_percent == pytest.approx(100.0)
        assert p.next_long_term is None

    def test_a_position_whose_lots_are_all_short_term_is_short(self):
        p = self._position((date(2026, 1, 10), 100.0), (date(2026, 6, 1), 50.0))
        assert p.term == portfolio.SHORT_TERM
        assert p.long_term_percent == 0
        # The older lot is the next to cross.
        assert p.next_long_term == date(2027, 1, 11)

    def test_lots_either_side_of_a_year_make_it_partial_long(self):
        p = self._position((date(2024, 1, 10), 600.0), (date(2026, 6, 1), 400.0))
        assert [lot.term for lot in p.lots] == [portfolio.LONG_TERM, portfolio.SHORT_TERM]
        assert p.term == portfolio.PARTIAL_LONG_TERM
        assert p.long_term_shares == pytest.approx(600.0)
        assert p.long_term_percent == pytest.approx(60.0)
        assert p.next_long_term == date(2027, 6, 2)

    def test_a_position_turns_long_the_day_after_its_newest_lot_s_anniversary(self):
        lots = ((date(2024, 1, 10), 100.0), (date(2025, 9, 23), 100.0))
        assert self._position(*lots, today=date(2026, 9, 23)).term == portfolio.PARTIAL_LONG_TERM
        assert self._position(*lots, today=date(2026, 9, 24)).term == portfolio.LONG_TERM

    def test_a_lot_sold_out_of_is_left_out(self):
        """
        No longer held, so not being held for any length of time. Counting it
        would call a position bought this year partly long-term on the strength
        of shares that are gone.
        """
        p = self._position((date(2023, 1, 10), 100.0), (date(2026, 6, 1), 50.0), sales=self._sold(1, 100.0))
        assert p.lots[0].is_closed and p.lots[0].term is None
        assert p.term == portfolio.SHORT_TERM

    def test_what_is_left_of_a_part_sold_lot_keeps_its_purchase_date(self):
        p = self._position((date(2023, 1, 10), 100.0), sales=self._sold(1, 40.0))
        assert p.term == portfolio.LONG_TERM
        assert p.long_term_shares == pytest.approx(60.0)

    def test_a_position_sold_out_entirely_has_no_term(self):
        p = self._position((date(2023, 1, 10), 100.0), sales=self._sold(1, 100.0))
        assert p.is_closed
        assert p.term is None and p.long_term_percent is None and p.next_long_term is None

    def test_every_position_is_measured_to_the_day_it_is_given(self):
        holdings = [
            make_holding(id=1, ticker="AAA", purchase_date=date(2025, 9, 23)),
            make_holding(id=2, ticker="BBB", purchase_date=date(2025, 9, 22)),
        ]
        quotes = {"AAA": make_quote(ticker="AAA"), "BBB": make_quote(ticker="BBB")}
        positions = portfolio.value_positions(holdings, quotes, today=date(2026, 9, 23))
        assert [p.term for p in positions] == [portfolio.SHORT_TERM, portfolio.LONG_TERM]


class TestTermColumn:
    async def test_the_column_is_offered_shown_by_default_and_sortable(self, client, conn):
        repo.insert_holding(conn, make_holding(ticker="AAPL"))
        repo.upsert_quote(conn, make_quote(ticker="AAPL"))
        async with client as ac:
            body = (await ac.get("/portfolio")).text

        assert ">Term<" in body
        assert "toggleColumn('term')" in body and "sortBy('term')" in body
        # In the component's list of columns, and not in its hidden-by-default one.
        columns, hidden = body.split("portfolioView(")[1].split(")'")[0].split("],")
        assert '"term"' in columns and '"term"' not in hidden

    async def test_a_position_and_each_of_its_lots_say_which_they_are(self, client, conn):
        today = date.today()
        repo.insert_holding(conn, make_holding(ticker="AAPL", purchase_date=today - timedelta(days=800)))
        repo.insert_holding(conn, make_holding(ticker="AAPL", purchase_date=today - timedelta(days=30)))
        repo.upsert_quote(conn, make_quote(ticker="AAPL"))

        async with client as ac:
            body = (await ac.get("/portfolio")).text
        position = body.split('<td x-show="cols[\'term\']"')[1].split("</td>")[0]
        assert ">Partial Long<" in position
        assert "10.00 of 20.00 shares held more than a year" in position
        assert 'data-term="50.0"' in body

        # A lot is one or the other, never partly.
        lots = body.split('<table class="w-full text-xs">')[1].split("</table>")[0]
        assert ">Long<" in lots and ">Short<" in lots
        assert "Partial" not in lots

    async def test_every_term_is_styled_alike(self, client, conn):
        """Short, Long and Partial Long differ in their word, not in their look."""
        today = date.today()
        for ticker, ages in [("LONG", [800]), ("MIXED", [800, 30]), ("SHORT", [30])]:
            for days in ages:
                repo.insert_holding(conn, make_holding(ticker=ticker, purchase_date=today - timedelta(days=days)))
            repo.upsert_quote(conn, make_quote(ticker=ticker))

        async with client as ac:
            body = (await ac.get("/portfolio")).text
        badges = re.findall(r'<span class="([^"]*)" title="[^"]*">(Long|Short|Partial Long)</span>', body)
        assert {word for _, word in badges} == {"Long", "Short", "Partial Long"}
        assert len({style for style, _ in badges}) == 1

    async def test_a_sold_out_lot_shows_a_dash_rather_than_a_term(self, client, conn):
        """In a position still held, a lot sold out of entirely is not being held for any length of time."""
        gone = repo.insert_holding(conn, make_holding(ticker="AAPL", purchase_date=date.today() - timedelta(days=800)))
        repo.insert_holding(conn, make_holding(ticker="AAPL", purchase_date=date.today() - timedelta(days=30)))
        repo.upsert_quote(conn, make_quote(ticker="AAPL"))
        repo.insert_sale(conn, LotSale(holding_id=gone.id, sold_on=date.today() - timedelta(days=10),
                                       shares=10.0, price=150.0, usd_rate=1.0))
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        lots = body.split("isOpen('AAPL')\" x-cloak")[1].split("</table>")[0]
        assert "Sold out — nothing left to hold" in lots

    async def test_the_column_explains_that_the_anniversary_is_still_short(self, client, conn):
        repo.insert_holding(conn, make_holding(ticker="AAPL"))
        repo.upsert_quote(conn, make_quote(ticker="AAPL"))
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        assert 'aria-label="What is Term?"' in body
        assert "year ago today is still Short" in body


class TestRealised:
    """
    The table of what selling made, under the holdings. What can go wrong is
    the TERM: it is fixed by how long the lot had been held on the day it was
    SOLD - not today, and not by the position's other lots - and a sale on the
    lot's first anniversary is still short-term.
    """

    def _lot(self, id, bought, price=100.0, rate=1.0, shares=10.0):
        return make_holding(id=id, ticker="T", purchase_date=bought, average_purchase_price=price,
                            shares=shares, purchase_usd_rate=rate)

    def _realised(self, lots, sales, quote=None):
        positions = portfolio.value_positions(
            lots, {"T": quote or make_quote(ticker="T")}, sales=sales, today=date(2026, 11, 25)
        )
        return portfolio.realised_positions(positions)

    def test_a_sale_takes_the_term_it_had_on_the_day_it_was_sold(self):
        lot = self._lot(1, date(2024, 2, 5))
        on_anniversary = LotSale(id=1, holding_id=1, sold_on=date(2025, 2, 5), shares=2.0, price=150.0, usd_rate=1.0)
        day_after = LotSale(id=2, holding_id=1, sold_on=date(2025, 2, 6), shares=3.0, price=150.0, usd_rate=1.0)
        [row] = self._realised([lot], {1: [day_after, on_anniversary]})
        assert [(s.sale.sold_on, s.term) for s in row.sales] == [
            (date(2025, 2, 5), portfolio.SHORT_TERM),
            (date(2025, 2, 6), portfolio.LONG_TERM),
        ]
        assert row.term == portfolio.PARTIAL_LONG_TERM and row.long_term_shares == 3.0
        assert (row.short_term_usd, row.long_term_usd) == (100.0, 150.0)

    def test_one_day_two_lots_two_terms(self):
        """The demo's MSFT: sold out of an old lot and a new one on the same day."""
        old, new = self._lot(1, date(2020, 3, 23), 135.98, shares=15.0), self._lot(2, date(2026, 2, 2), 423.37, shares=5.0)
        day = date(2026, 9, 30)
        [row] = self._realised([old, new], {
            1: [LotSale(id=1, holding_id=1, sold_on=day, shares=5.0, price=512.90, usd_rate=1.0)],
            2: [LotSale(id=2, holding_id=2, sold_on=day, shares=2.0, price=512.90, usd_rate=1.0)],
        })
        assert [(s.lot_number, s.term) for s in row.sales] == [(1, portfolio.LONG_TERM), (2, portfolio.SHORT_TERM)]
        assert row.shares_sold == 7.0 and row.shares_held == 13.0
        assert row.short_term_usd == pytest.approx(2 * (512.90 - 423.37))
        assert row.long_term_usd == pytest.approx(5 * (512.90 - 135.98))

    def test_cost_converts_at_the_purchase_rate_and_proceeds_at_the_sale_rate(self):
        lot = self._lot(1, date(2023, 1, 2), price=1_000.0, rate=0.0080)   # yen, bought at 0.0080
        sale = LotSale(id=1, holding_id=1, sold_on=date(2025, 6, 2), shares=10.0, price=1_000.0, usd_rate=0.0070)
        quote = make_quote(ticker="T", currency="JPY", last_close=1_000.0, usd_rate=0.0065)
        [row] = self._realised([lot], {1: [sale]}, quote)
        assert row.cost_usd == pytest.approx(80.0) and row.proceeds_usd == pytest.approx(70.0)
        assert row.realised == 0.0                                   # flat in yen
        assert row.realised_usd == pytest.approx(-10.0)              # the yen fell
        assert row.realised_percent == pytest.approx(-12.5)
        assert row.realised_usd == pytest.approx(row.position.realised_gain_usd)

    def test_a_sale_missing_its_rate_leaves_the_usd_figures_unknown_not_short(self):
        lots = [self._lot(1, date(2023, 1, 2)), self._lot(2, date(2023, 6, 1))]
        sales = {
            1: [LotSale(id=1, holding_id=1, sold_on=date(2025, 6, 2), shares=5.0, price=150.0, usd_rate=1.0)],
            2: [LotSale(id=2, holding_id=2, sold_on=date(2025, 6, 3), shares=5.0, price=150.0, usd_rate=None)],
        }
        [row] = self._realised(lots, sales)
        assert row.realised_usd is None and row.proceeds_usd is None and row.realised_percent is None
        assert row.cost_usd == 1_000.0
        assert portfolio.realised_totals([row]).realised_usd is None

    def test_only_positions_with_sales_and_their_sales_oldest_first(self):
        lots = [self._lot(1, date(2023, 1, 2)), make_holding(id=2, ticker="HELD")]
        sales = {1: [
            LotSale(id=1, holding_id=1, sold_on=date(2025, 6, 2), shares=1.0, price=150.0, usd_rate=1.0),
            LotSale(id=2, holding_id=1, sold_on=date(2024, 6, 2), shares=1.0, price=120.0, usd_rate=1.0),
        ]}
        realised = self._realised(lots, sales)
        assert [r.ticker for r in realised] == ["T"]
        assert [s.sale.sold_on for s in realised[0].sales] == [date(2024, 6, 2), date(2025, 6, 2)]
        assert (realised[0].first_sold, realised[0].last_sold) == (date(2024, 6, 2), date(2025, 6, 2))
        assert realised[0].average_sale_price == 135.0 and realised[0].average_cost == 100.0

    def test_the_totals_split_by_term(self):
        lot = self._lot(1, date(2024, 2, 5))
        sales = {1: [
            LotSale(id=1, holding_id=1, sold_on=date(2024, 6, 1), shares=2.0, price=90.0, usd_rate=1.0),
            LotSale(id=2, holding_id=1, sold_on=date(2025, 6, 1), shares=4.0, price=150.0, usd_rate=1.0),
        ]}
        totals = portfolio.realised_totals(self._realised([lot], sales))
        assert (totals.short_term_usd, totals.long_term_usd, totals.realised_usd) == (-20.0, 200.0, 180.0)
        assert totals.cost_usd == 600.0 and totals.realised_percent == 30.0 and totals.sale_count == 2


class TestSoldOutPositions:
    """A position sold out entirely leaves the holdings table for the realised one, and stays in the totals."""

    def _sell_out(self, conn, ticker="GONE"):
        lot = repo.insert_holding(conn, make_holding(ticker=ticker, average_purchase_price=100.0, shares=10.0))
        repo.upsert_quote(conn, make_quote(ticker=ticker, last_close=120.0))
        repo.insert_sale(conn, LotSale(holding_id=lot.id, sold_on=date(2026, 6, 1), shares=10.0,
                                       price=150.0, usd_rate=1.0))

    async def test_it_leaves_the_holdings_table_but_not_the_totals(self, client, conn):
        self._sell_out(conn)
        repo.insert_holding(conn, make_holding(ticker="AAPL"))
        repo.upsert_quote(conn, make_quote(ticker="AAPL"))
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        holdings, realised = body.split('id="realised"')
        assert 'data-holding="AAPL"' in holdings and 'data-holding="GONE"' not in holdings
        assert "GONE" in realised and "Sold out" in realised
        assert "+500.00" in holdings.split("<table")[0]       # 10 x (150 - 100) still in the strip

    async def test_with_everything_sold_the_table_says_where_it_went(self, client, conn):
        self._sell_out(conn)
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        assert "Nothing held right now" in body
        assert "No holdings yet" not in body
        assert 'id="realised"' in body


class TestRealisedTable:
    async def test_nothing_sold_no_table(self, client, conn):
        repo.insert_holding(conn, make_holding(ticker="AAPL"))
        repo.upsert_quote(conn, make_quote(ticker="AAPL"))
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        assert 'id="realised"' not in body

    async def test_a_position_sold_from_shows_its_sales_terms_and_what_is_left(self, client, conn):
        old = repo.insert_holding(conn, make_holding(ticker="MSFT", purchase_date=date(2020, 3, 23),
                                                     average_purchase_price=100.0, shares=15.0))
        new = repo.insert_holding(conn, make_holding(ticker="MSFT", purchase_date=date(2026, 2, 2),
                                                     average_purchase_price=400.0, shares=5.0))
        repo.upsert_quote(conn, make_quote(ticker="MSFT", name="Microsoft Corporation", last_close=500.0))
        for lot, shares in ((old, 5.0), (new, 2.0)):
            repo.insert_sale(conn, LotSale(holding_id=lot.id, sold_on=date(2026, 9, 30), shares=shares,
                                           price=500.0, usd_rate=1.0))
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        table = body.split('id="realised"')[1]
        assert "Realised gains and losses" in table
        assert ">Partial Long<" in table and ">Long<" in table and ">Short<" in table
        assert "+2,200.00" in table                       # 5 x 400 + 2 x 100
        assert "Short-term" in table and "+200.00" in table and "+2,000.00" in table
        assert re.search(r">\s*13\.00\s*</td>", table)          # still held: 10 + 3
        assert "isOpen('sold:MSFT')" in table
        # The headline strip's Realised points down to it.
        assert 'href="#realised"' in body

    async def test_a_sold_out_position_says_so(self, client, conn):
        lot = repo.insert_holding(conn, make_holding(ticker="META", purchase_date=date(2021, 5, 3), shares=10.0))
        repo.upsert_quote(conn, make_quote(ticker="META"))
        repo.insert_sale(conn, LotSale(holding_id=lot.id, sold_on=date(2024, 2, 2), shares=10.0, price=474.99, usd_rate=1.0))
        async with client as ac:
            body = (await ac.get("/portfolio")).text
        assert "Sold out" in body.split('id="realised"')[1]
