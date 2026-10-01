"""
Portfolio vs S&P 500.

The whole feature turns on one thing being right, and it is the thing the
obvious implementation gets wrong: A PORTFOLIO IS NOT A BASKET. Money goes in
and out of it, and (value_now / value_then - 1) counts every deposit as a
return. Most of this file is that one assertion under different disguises - a
purchase, a second lot, a sale, a position opened mid-window - each of which
must move the portfolio's VALUE without moving its RETURN.

The other three are the ones that produce a believable wrong number:

- DIVIDENDS ON ONE SIDE ONLY. `^GSPC` excludes dividends; a portfolio return
  that includes them beats it by the index's yield without anything having
  happened. The measure has to move both sides at once.
- CURRENCY. A holding flat in its own currency while that currency falls has
  lost money in USD, and the comparison is in USD.
- A HOLE TREATED AS A ZERO. A ticker with no price history is worth an unknown
  amount, not nothing, and a return computed as though it were nothing is not a
  rougher answer - it is a wrong one.
"""

import json
from datetime import date, datetime, timedelta

import httpx
import pytest

import app.db.engine as engine_module

from app.db.repositories import portfolio as repo
from app.main import app as fastapi_app
from app.models import DividendPayment, LotSale, PortfolioHolding, PortfolioQuote
from app.services import benchmark

# A 40-day window of consecutive days. Consecutive rather than business days
# because the arithmetic does not care which days a market was open - the axis
# is whatever the benchmark series contains - and a calendar here would only
# make the expected figures harder to check by hand.
START = date(2024, 1, 1)
DAYS = [START + timedelta(days=i) for i in range(40)]
LAST = DAYS[-1]


def series(values) -> dict[date, float]:
    return dict(zip(DAYS, values))


FLAT = series([100.0] * 40)
# 100 -> 120 in even steps, so any sub-window's return is checkable by hand.
RISING = series([100.0 + i * 20 / 39 for i in range(40)])
# 1000 -> 1039: +3.9% over the window.
INDEX = series([1000.0 + i for i in range(40)])


def lot(**overrides) -> PortfolioHolding:
    defaults = dict(
        id=1,
        ticker="AAA",
        purchase_date=DAYS[0],
        average_purchase_price=100.0,
        shares=10.0,
        purchase_usd_rate=1.0,
    )
    return PortfolioHolding(**{**defaults, **overrides})


def run(holdings, sales=None, dividends=None, closes=None, fx=None, currencies=None, **kwargs):
    """`compare` with the dollar, flat-price, one-ticker defaults filled in."""
    options = dict(
        start=DAYS[0],
        end=LAST,
        total_return=False,
        benchmark_symbol=benchmark.SP500_PRICE,
    )
    options.update(kwargs)
    return benchmark.compare(
        holdings=holdings,
        sales=sales or {},
        dividends=dividends or {},
        closes=closes or {"AAA": FLAT},
        fx=fx or {},
        currencies=currencies or {"AAA": "USD"},
        benchmark_closes=INDEX,
        **options,
    )


class TestMoneyInIsNotAReturn:
    """
    The reason this is a time-weighted return and not a ratio of two values.
    Every test here holds the PRICES still and moves only the cash, so any
    figure other than zero is the implementation reporting a deposit as
    performance.
    """

    def test_a_second_purchase_doubles_the_value_and_returns_nothing(self):
        result = run([
            lot(id=1, purchase_date=DAYS[0]),
            lot(id=2, purchase_date=DAYS[20]),
        ])
        assert result.end_value_usd == pytest.approx(2000.0)
        assert result.contributions_usd == pytest.approx(2000.0)
        assert result.portfolio_percent == pytest.approx(0.0, abs=1e-9)

    def test_a_sale_halves_the_value_and_returns_nothing(self):
        sale = LotSale(id=1, holding_id=1, sold_on=DAYS[20], shares=5.0, price=100.0, usd_rate=1.0)
        result = run([lot()], sales={1: [sale]})
        assert result.end_value_usd == pytest.approx(500.0)
        assert result.withdrawals_usd == pytest.approx(500.0)
        assert result.portfolio_percent == pytest.approx(0.0, abs=1e-9)

    def test_selling_out_entirely_and_buying_back_does_not_break_the_chain(self):
        """
        The portfolio is worth nothing for ten days, so there are ten days with
        no capital at work. Those days have no return to contribute, and must
        not zero or restart the chain either - the position that comes back
        picks up where the first one left off.
        """
        # Sold AT that day's close, so the only thing the sale can contribute is
        # the flow itself - any deviation here would be the sale leaking into
        # the return rather than out of it.
        sale = LotSale(
            id=1, holding_id=1, sold_on=DAYS[10], shares=10.0, price=RISING[DAYS[10]], usd_rate=1.0
        )
        result = run(
            [lot(id=1), lot(id=2, purchase_date=DAYS[20], average_purchase_price=RISING[DAYS[20]])],
            sales={1: [sale]},
            closes={"AAA": RISING},
        )
        # Held days 0-10 (100 -> 105.13) and days 20-39 (110.26 -> 120), with a
        # gap holding nothing. The two stretches chain; the gap contributes
        # nothing either way.
        first = RISING[DAYS[10]] / RISING[DAYS[0]]
        second = RISING[DAYS[39]] / RISING[DAYS[20]]
        assert result.portfolio_percent == pytest.approx((first * second - 1) * 100)

    def test_selling_the_whole_portfolio_out_is_not_a_total_loss(self):
        """
        The regression this convention exists for. Timing a withdrawal like a
        contribution leaves the day's base at the gap between the sale price and
        the close - a few dollars - and dividing by it reports -100%.

        Sold at 100 on a day that closed at 105.13, so the honest contribution
        is that 4.4% shortfall against the capital that was actually at work,
        and nothing more.
        """
        sale = LotSale(id=1, holding_id=1, sold_on=DAYS[10], shares=10.0, price=100.0, usd_rate=1.0)
        result = run([lot()], sales={1: [sale]}, closes={"AAA": RISING})

        held = RISING[DAYS[10]] / RISING[DAYS[0]]              # +5.13% while held
        shortfall = 100.0 / RISING[DAYS[10]]                   # sold below the close
        assert result.portfolio_percent == pytest.approx((held * shortfall - 1) * 100)
        assert result.portfolio_percent == pytest.approx(0.0, abs=1e-9)
        assert result.end_value_usd == 0.0

    def test_a_deposit_into_a_losing_portfolio_still_shows_the_loss(self):
        """Cash in must not dilute a bad result any more than it inflates a good one."""
        falling = series([100.0 - i * 20 / 39 for i in range(40)])
        result = run(
            [lot(id=1), lot(id=2, purchase_date=DAYS[20], average_purchase_price=falling[DAYS[20]])],
            closes={"AAA": falling},
        )
        assert result.portfolio_percent < -10


class TestTheReturnItself:
    def test_one_lot_held_throughout_is_its_price_move(self):
        result = run([lot()], closes={"AAA": RISING})
        assert result.portfolio_percent == pytest.approx(20.0)

    def test_the_first_day_is_measured_from_what_you_actually_paid(self):
        """
        Bought at 90 on a day that closed at 100. There is no previous close to
        measure from on the day a position opens, so the fill price is the
        basis - and 11.11% is a real gain that a close-to-close chain would
        throw away.
        """
        result = run([lot(average_purchase_price=90.0)])
        assert result.portfolio_percent == pytest.approx(100 / 90 * 100 - 100)

    def test_a_later_start_date_measures_from_that_day_s_close(self):
        result = run([lot()], closes={"AAA": RISING}, start=DAYS[20])
        expected = (RISING[LAST] / RISING[DAYS[20]] - 1) * 100
        assert result.portfolio_percent == pytest.approx(expected)

    def test_a_later_start_date_leaves_both_lines_at_zero_on_day_one(self):
        """
        An already-open position has a closing value behind it, so the first
        day contributes no return and the two lines leave the origin together.
        """
        result = run([lot()], closes={"AAA": RISING}, start=DAYS[20])
        assert result.points[0].portfolio_percent == pytest.approx(0.0, abs=1e-9)
        assert result.points[0].benchmark_percent == pytest.approx(0.0, abs=1e-9)

    def test_the_benchmark_is_its_own_closes_from_the_start_date(self):
        result = run([lot()])
        assert result.benchmark_percent == pytest.approx((INDEX[LAST] / INDEX[DAYS[0]] - 1) * 100)

    def test_the_difference_is_the_two_percentages_subtracted(self):
        result = run([lot()], closes={"AAA": RISING})
        assert result.difference == pytest.approx(result.portfolio_percent - result.benchmark_percent)
        assert result.ahead is True

    def test_behind_the_index_is_reported_as_behind(self):
        result = run([lot()])  # flat portfolio, rising index
        assert result.portfolio_percent == pytest.approx(0.0, abs=1e-9)
        assert result.ahead is False
        assert result.difference < 0

    def test_an_empty_portfolio_has_no_percentage_rather_than_zero(self):
        result = run([])
        assert result.portfolio_percent is None


class TestDividends:
    """
    `^GSPC` is a price index. A portfolio return that counts dividends against
    an index that does not is handed the index's yield for free, so the measure
    has to move both sides together.
    """

    PAYMENT = [DividendPayment(ticker="AAA", ex_date=DAYS[20], amount=5.0, usd_rate=1.0)]

    def test_total_return_counts_them(self):
        result = run([lot()], dividends={"AAA": self.PAYMENT}, total_return=True)
        assert result.dividends_usd == pytest.approx(50.0)
        assert result.portfolio_percent == pytest.approx(5.0)

    def test_price_only_leaves_them_out(self):
        result = run([lot()], dividends={"AAA": self.PAYMENT}, total_return=False)
        assert result.dividends_usd == pytest.approx(0.0)
        assert result.portfolio_percent == pytest.approx(0.0, abs=1e-9)

    def test_a_payment_that_went_ex_before_the_lot_was_bought_is_not_income(self):
        """The entitlement rule the portfolio table already uses: ex-date AFTER purchase."""
        result = run(
            [lot(purchase_date=DAYS[20])],
            dividends={"AAA": [DividendPayment(ticker="AAA", ex_date=DAYS[20], amount=5.0, usd_rate=1.0)]},
            total_return=True,
        )
        assert result.dividends_usd == pytest.approx(0.0)

    def test_a_payment_before_the_window_is_not_income_inside_it(self):
        result = run(
            [lot()],
            dividends={"AAA": [DividendPayment(ticker="AAA", ex_date=DAYS[5], amount=5.0, usd_rate=1.0)]},
            total_return=True,
            start=DAYS[20],
        )
        assert result.dividends_usd == pytest.approx(0.0)

    def test_shares_sold_before_the_ex_date_earn_nothing_on_it(self):
        sale = LotSale(id=1, holding_id=1, sold_on=DAYS[10], shares=5.0, price=100.0, usd_rate=1.0)
        result = run([lot()], sales={1: [sale]}, dividends={"AAA": self.PAYMENT}, total_return=True)
        assert result.dividends_usd == pytest.approx(25.0)  # 5 shares, not 10


class TestCurrency:
    """
    The comparison is in USD, so a currency's move is part of the answer. A HKD
    holding flat in HKD while the HKD falls has lost money against the S&P 500,
    and a version of this that converted both ends at today's rate would report
    a flat position.
    """

    HKD_FALLING = series([0.128 - i * 0.0128 / 39 for i in range(40)])  # -10%

    def test_a_falling_currency_is_a_loss_on_a_flat_stock(self):
        result = run(
            [lot(ticker="BBB", purchase_usd_rate=0.128)],
            closes={"BBB": FLAT},
            fx={"HKD": self.HKD_FALLING},
            currencies={"BBB": "HKD"},
        )
        assert result.portfolio_percent == pytest.approx(-10.0)

    def test_a_dollar_holding_needs_no_rate_at_all(self):
        result = run([lot()], fx={}, currencies={"AAA": "USD"})
        assert result.portfolio_percent == pytest.approx(0.0, abs=1e-9)
        assert result.missing == ()

    def test_a_currency_with_no_series_is_missing_not_unconverted(self):
        result = run(
            [lot(ticker="BBB", purchase_usd_rate=None)],
            closes={"BBB": FLAT},
            fx={},
            currencies={"BBB": "HKD"},
        )
        assert result.missing == ("BBB",)


class TestWhatCannotBePriced:
    def test_a_ticker_with_no_history_is_named_and_left_out(self):
        result = run(
            [lot(id=1, ticker="AAA"), lot(id=2, ticker="DEAD")],
            closes={"AAA": RISING},
            currencies={"AAA": "USD", "DEAD": "USD"},
        )
        assert result.missing == ("DEAD",)
        assert result.included == ("AAA",)
        assert result.is_complete is False
        # The priceable part still reports its own honest figure.
        assert result.portfolio_percent == pytest.approx(20.0)

    def test_its_purchase_is_left_out_of_the_flows_too(self):
        """
        Keeping the cash flow of a holding whose prices were dropped would
        report money paid for shares that never arrive - a permanent, invented
        loss the size of the position.
        """
        result = run(
            [lot(id=1, ticker="AAA"), lot(id=2, ticker="DEAD", purchase_date=DAYS[20])],
            closes={"AAA": FLAT},
            currencies={"AAA": "USD", "DEAD": "USD"},
        )
        assert result.contributions_usd == pytest.approx(1000.0)
        assert result.portfolio_percent == pytest.approx(0.0, abs=1e-9)

    def test_a_history_that_stops_before_the_window_counts_as_missing(self):
        stale = {DAYS[0] - timedelta(days=400): 100.0}
        result = run([lot()], closes={"AAA": stale}, start=DAYS[20])
        assert result.missing == ("AAA",)

    def test_nothing_priceable_leaves_the_percentage_unknown(self):
        result = run([lot(ticker="DEAD")], closes={}, currencies={"DEAD": "USD"})
        assert result.portfolio_percent is None
        assert result.missing == ("DEAD",)


class TestSeriesHandling:
    def test_align_forward_fills_a_day_the_market_was_shut(self):
        sparse = {DAYS[0]: 10.0, DAYS[5]: 12.0}
        assert benchmark.align(sparse, DAYS[:8]) == [10.0, 10.0, 10.0, 10.0, 10.0, 12.0, 12.0, 12.0]

    def test_align_gives_none_before_the_series_starts(self):
        """
        A security that had not listed yet has no price, and None is not zero -
        a caller that treated it as a price would value the holding at nothing.
        """
        assert benchmark.align({DAYS[3]: 10.0}, DAYS[:5]) == [None, None, None, 10.0, 10.0]

    def test_a_transaction_on_a_day_the_index_was_shut_still_lands(self):
        """
        Markets do not share holidays. A purchase on a day Wall Street was
        closed still happened, and dropping the day would drop its cash flow
        and leave the shares appearing out of nowhere.
        """
        closed = {day: 1000.0 for day in DAYS if day != DAYS[20]}
        result = benchmark.compare(
            holdings=[lot(id=1), lot(id=2, purchase_date=DAYS[20])],
            sales={}, dividends={},
            closes={"AAA": FLAT}, fx={}, currencies={"AAA": "USD"},
            benchmark_closes=closed, start=DAYS[0], end=LAST,
            total_return=False, benchmark_symbol=benchmark.SP500_PRICE,
        )
        assert DAYS[20] in [point.day for point in result.points]
        assert result.contributions_usd == pytest.approx(2000.0)
        assert result.portfolio_percent == pytest.approx(0.0, abs=1e-9)

    def test_downsampling_keeps_the_ends(self):
        points = [
            benchmark.Point(day=DAYS[0] + timedelta(days=i), portfolio_percent=float(i),
                            benchmark_percent=0.0, portfolio_value_usd=0.0)
            for i in range(5000)
        ]
        thinned = benchmark.downsample(points, limit=100)
        assert len(thinned) <= 101
        assert thinned[0] is points[0]
        assert thinned[-1] is points[-1]

    def test_the_chart_series_is_thinned_but_the_figure_is_not(self):
        """The arithmetic always runs over every day; only the drawing is sampled."""
        long_window = [START + timedelta(days=i) for i in range(3000)]
        rising = {day: 100.0 + i * 100 / 2999 for i, day in enumerate(long_window)}
        result = benchmark.compare(
            holdings=[lot(purchase_date=long_window[0])],
            sales={}, dividends={},
            closes={"AAA": rising}, fx={}, currencies={"AAA": "USD"},
            benchmark_closes={day: 1000.0 for day in long_window},
            start=long_window[0], end=long_window[-1],
            total_return=False, benchmark_symbol=benchmark.SP500_PRICE,
        )
        assert len(result.points) <= benchmark.MAX_CHART_POINTS + 1
        assert result.portfolio_percent == pytest.approx(100.0)


class TestAnnualising:
    def test_under_a_year_is_left_out_rather_than_extrapolated(self):
        """Annualising four months of a good run reads as a forecast."""
        result = run([lot()], closes={"AAA": RISING})
        assert result.years < 1
        assert result.portfolio_annualised is None

    def test_over_a_year_compounds_back_to_the_total(self):
        window = [START + timedelta(days=i) for i in range(731)]
        doubling = {day: 100.0 * (1 + i / 730) for i, day in enumerate(window)}
        result = benchmark.compare(
            holdings=[lot(purchase_date=window[0])],
            sales={}, dividends={},
            closes={"AAA": doubling}, fx={}, currencies={"AAA": "USD"},
            benchmark_closes={day: 1000.0 for day in window},
            start=window[0], end=window[-1],
            total_return=False, benchmark_symbol=benchmark.SP500_PRICE,
        )
        assert result.portfolio_percent == pytest.approx(100.0)
        # Two years to double is about 41.4% a year.
        assert result.portfolio_annualised == pytest.approx(41.4, abs=0.3)


class TestInception:
    def test_it_is_the_earliest_purchase(self):
        holdings = [lot(id=1, purchase_date=DAYS[20]), lot(id=2, purchase_date=DAYS[3])]
        assert benchmark.inception(holdings) == DAYS[3]

    def test_an_empty_portfolio_has_none(self):
        assert benchmark.inception([]) is None


class TestASelection:
    """
    Some of the positions - or one - compared as a portfolio of their own. The
    arithmetic is the same over fewer lots, so what is tested here is that the
    lots left out are really out.
    """

    TWO = dict(closes={"AAA": RISING, "BBB": FLAT}, currencies={"AAA": "USD", "BBB": "USD"})

    def test_one_position_is_its_own_return(self):
        result = run([lot(id=1, ticker="AAA")], **self.TWO)
        assert result.portfolio_percent == pytest.approx(20.0)
        assert result.included == ("AAA",)

    def test_the_whole_is_both_together(self):
        """Equal money in each, one up 20% and one flat: 10% between them."""
        result = run([lot(id=1, ticker="AAA"), lot(id=2, ticker="BBB")], **self.TWO)
        assert result.portfolio_percent == pytest.approx(10.0)


class TestSoldOut:
    """
    Nothing held at the end of the window: the comparison ends on the day the
    last share went. Run on to the end, the index would keep compounding over
    days the holding sat out - its head start, handed over at the other end.
    """

    def sold_out(self, **kwargs):
        sale = LotSale(
            id=1, holding_id=1, sold_on=DAYS[10], shares=10.0, price=RISING[DAYS[10]], usd_rate=1.0
        )
        return run([lot()], sales={1: [sale]}, closes={"AAA": RISING}, **kwargs)

    def test_the_window_ends_on_the_day_of_the_last_sale(self):
        result = self.sold_out()
        assert result.sold_out_on == DAYS[10]
        assert result.end == DAYS[10]
        assert result.points[-1].day == DAYS[10]

    def test_the_index_is_read_on_that_day_too(self):
        result = self.sold_out()
        assert result.benchmark_percent == pytest.approx((INDEX[DAYS[10]] / INDEX[DAYS[0]] - 1) * 100)

    def test_the_holding_s_own_return_is_what_it_made_while_held(self):
        result = self.sold_out()
        assert result.portfolio_percent == pytest.approx((RISING[DAYS[10]] / RISING[DAYS[0]] - 1) * 100)
        assert result.withdrawals_usd == pytest.approx(10 * RISING[DAYS[10]])

    def test_a_part_sale_leaves_the_window_running_to_the_end(self):
        sale = LotSale(id=1, holding_id=1, sold_on=DAYS[10], shares=5.0, price=100.0, usd_rate=1.0)
        result = run([lot()], sales={1: [sale]})
        assert result.sold_out_on is None
        assert result.end == LAST

    def test_selling_out_and_buying_back_is_not_the_end(self):
        sale = LotSale(id=1, holding_id=1, sold_on=DAYS[10], shares=10.0, price=100.0, usd_rate=1.0)
        result = run([lot(id=1), lot(id=2, purchase_date=DAYS[20])], sales={1: [sale]})
        assert result.sold_out_on is None
        assert result.end == LAST

    def test_sold_out_before_the_window_has_no_figure_and_no_end_to_move(self):
        """Nothing was at work on any day of it, so there is nothing to end."""
        sale = LotSale(id=1, holding_id=1, sold_on=DAYS[5], shares=10.0, price=100.0, usd_rate=1.0)
        result = run([lot()], sales={1: [sale]}, start=DAYS[20])
        assert result.portfolio_percent is None
        assert result.sold_out_on is None


def positions(holdings, sales=None, closes=None, start=None):
    """`compare_positions` with the dollar, two-ticker defaults filled in."""
    return benchmark.compare_positions(
        holdings=holdings,
        sales=sales or {},
        dividends={},
        closes=closes or {"AAA": RISING, "BBB": RISING},
        fx={},
        currencies={"AAA": "USD", "BBB": "USD"},
        benchmark_closes=INDEX,
        start=start,
        end=LAST,
        total_return=False,
        benchmark_symbol=benchmark.SP500_PRICE,
    )


class TestEachPositionOnItsOwn:
    """
    The table's figures: every position against the index over its own days,
    so one bought partway through is not set against the index's run from
    before it was held.
    """

    HOLDINGS = [
        lot(id=1, ticker="AAA"),
        lot(id=2, ticker="BBB", purchase_date=DAYS[20], average_purchase_price=RISING[DAYS[20]]),
    ]

    def test_one_figure_per_ticker_whatever_the_lots(self):
        results = positions(self.HOLDINGS + [lot(id=3, ticker="AAA", purchase_date=DAYS[5])])
        assert sorted(results) == ["AAA", "BBB"]

    def test_with_no_start_each_starts_from_its_own_first_purchase(self):
        results = positions(self.HOLDINGS)
        assert results["AAA"].start == DAYS[0]
        assert results["BBB"].start == DAYS[20]
        assert results["BBB"].portfolio_percent == pytest.approx(
            (RISING[LAST] / RISING[DAYS[20]] - 1) * 100
        )

    def test_the_index_is_measured_over_each_position_s_own_days(self):
        results = positions(self.HOLDINGS)
        assert results["AAA"].benchmark_percent == pytest.approx((INDEX[LAST] / INDEX[DAYS[0]] - 1) * 100)
        assert results["BBB"].benchmark_percent == pytest.approx((INDEX[LAST] / INDEX[DAYS[20]] - 1) * 100)

    def test_a_start_date_moves_only_the_positions_already_held_by_then(self):
        results = positions(self.HOLDINGS, start=DAYS[10])
        assert results["AAA"].start == DAYS[10]
        assert results["BBB"].start == DAYS[20]

    def test_a_sold_out_position_ends_on_its_sale_while_the_others_run_on(self):
        sale = LotSale(id=1, holding_id=1, sold_on=DAYS[10], shares=10.0, price=100.0, usd_rate=1.0)
        results = positions(self.HOLDINGS, sales={1: [sale]})
        assert results["AAA"].end == DAYS[10]
        assert results["BBB"].end == LAST

    def test_a_position_yahoo_cannot_price_is_flagged_on_its_own_row(self):
        results = positions(self.HOLDINGS, closes={"AAA": RISING})
        assert results["BBB"].missing == ("BBB",)
        assert results["BBB"].portfolio_percent is None
        assert results["AAA"].missing == ()


# ------------------------------------------------------------------ the page


@pytest.fixture
def client(conn):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def cached_histories(monkeypatch):
    """
    Serve the price histories from memory, so the page can be exercised without
    a network call. Patches the fetch layer rather than the HTTP client: what is
    under test here is the page, and `fetch_history`'s own behaviour has its own
    tests above it in portfolio_refresh.
    """
    from app.services import portfolio_refresh

    async def fake_history(client, symbol, now=None):
        return {
            "^GSPC": INDEX,
            "^SP500TR": INDEX,
            "AAPL": RISING,
            # Flat, so a pick of AAPL (+20%), of KO (0%) and of both (+10%)
            # each has its own answer.
            "KO": FLAT,
        }.get(symbol.upper(), {})

    async def fake_histories(client, symbols):
        return {s.upper(): await fake_history(client, s) for s in symbols}

    async def fake_fx(client, currencies):
        return {}

    monkeypatch.setattr(portfolio_refresh, "fetch_history", fake_history)
    monkeypatch.setattr(portfolio_refresh, "fetch_histories", fake_histories)
    monkeypatch.setattr(portfolio_refresh, "fetch_fx_histories", fake_fx)


def store(conn, ticker, purchase_date=None, name=None):
    """One lot plus the quote the page reads its currency from."""
    repo.insert_holding(conn, lot(id=None, ticker=ticker, purchase_date=purchase_date or DAYS[0]))
    repo.upsert_quote(
        conn,
        PortfolioQuote(
            ticker=ticker,
            fetched_at=datetime.now(),
            name=name,
            currency="USD",
            last_close=120.0,
            usd_rate=1.0,
        ),
    )


class TestPage:
    async def test_an_empty_portfolio_says_so_without_fetching_anything(self, client):
        async with client as ac:
            response = await ac.get("/portfolio/benchmark")
        assert response.status_code == 200
        assert "No holdings yet" in response.text

    async def test_the_page_defers_the_work_to_an_htmx_trigger(self, client, conn):
        """
        The comparison is a dozen Yahoo requests on a cold cache. The page must
        come up first and fill in afterwards, not block on them.
        """
        store(conn, "AAPL", name="Apple")
        async with client as ac:
            response = await ac.get("/portfolio/benchmark")
        assert 'hx-trigger="load, submit"' in response.text
        assert "benchmark/result" in response.text

    async def test_the_date_field_defaults_and_is_bounded_to_inception(self, client, conn):
        store(conn, "AAPL", purchase_date=DAYS[0])
        async with client as ac:
            response = await ac.get("/portfolio/benchmark")
        assert f'min="{DAYS[0].isoformat()}"' in response.text

    async def test_the_fragment_renders_both_percentages(self, client, conn, cached_histories):
        store(conn, "AAPL", name="Apple")
        async with client as ac:
            response = await ac.get(
                f"/portfolio/benchmark/result?start={DAYS[0].isoformat()}&mode=price"
            )
        body = response.text
        assert response.status_code == 200
        assert "+20.00%" in body          # the portfolio
        assert "+3.90%" in body           # the index
        assert "S&amp;P 500" in body

    async def test_the_fragment_carries_the_chart_series(self, client, conn, cached_histories):
        store(conn, "AAPL", name="Apple")
        async with client as ac:
            response = await ac.get(f"/portfolio/benchmark/result?start={DAYS[0].isoformat()}")
        assert 'id="benchmark-chart"' in response.text
        assert "data-series=" in response.text

    async def test_a_start_date_before_inception_is_clamped_and_explained(self, client, conn, cached_histories):
        """
        Left alone it would give the index a head start the portfolio could not
        have run, and the gap between the lines would be that head start.
        """
        store(conn, "AAPL", purchase_date=DAYS[20])
        async with client as ac:
            response = await ac.get(f"/portfolio/benchmark/result?start={DAYS[0].isoformat()}")
        assert "head start" in response.text

    async def test_the_measure_picks_the_matching_index(self, client, conn, cached_histories):
        store(conn, "AAPL", name="Apple")
        async with client as ac:
            total = await ac.get(f"/portfolio/benchmark/result?start={DAYS[0].isoformat()}&mode=total")
            price = await ac.get(f"/portfolio/benchmark/result?start={DAYS[0].isoformat()}&mode=price")
        assert "^SP500TR" in total.text
        assert "^GSPC" in price.text

    async def test_a_holding_with_no_history_is_named_on_the_page(self, client, conn, cached_histories):
        store(conn, "AAPL", name="Apple")
        store(conn, "DEAD")
        async with client as ac:
            response = await ac.get(f"/portfolio/benchmark/result?start={DAYS[0].isoformat()}&mode=price")
        assert "DEAD" in response.text
        assert "no usable price history" in response.text

    async def test_the_value_move_is_explained_as_not_being_the_return(self, client, conn, cached_histories):
        """
        The one line that stops the two value figures being read as performance.
        """
        store(conn, "AAPL", name="Apple")
        async with client as ac:
            response = await ac.get(f"/portfolio/benchmark/result?start={DAYS[0].isoformat()}&mode=price")
        assert "is not the return" in response.text


class TestPickingPositions:
    """
    The table to pick from, and a comparison of whatever is picked. The
    histories fixture has AAPL up 20% and KO flat, so every pick has its own
    answer: AAPL alone +20%, KO alone 0%, the two together +10% - against an
    index up 3.9% throughout.
    """

    async def test_the_page_lists_every_position_to_pick_from(self, client, conn):
        store(conn, "AAPL", name="Apple")
        store(conn, "KO", name="Coca-Cola")
        async with client as ac:
            response = await ac.get("/portfolio/benchmark")
        assert 'id="benchmark-positions"' in response.text
        assert response.text.count('x-model="selected"') == 2
        assert "Coca-Cola" in response.text

    async def test_the_address_picks_positions_and_nothing_picks_them_all(self, client, conn):
        store(conn, "AAPL")
        store(conn, "KO")
        async with client as ac:
            whole = await ac.get("/portfolio/benchmark")
            one = await ac.get("/portfolio/benchmark?tickers=ko")
        assert 'name="tickers" value=""' in whole.text
        assert 'name="tickers" value="KO"' in one.text

    async def test_a_link_to_positions_no_longer_held_opens_on_everything(self, client, conn):
        store(conn, "AAPL")
        async with client as ac:
            response = await ac.get("/portfolio/benchmark?tickers=GONE")
        assert 'name="tickers" value=""' in response.text

    async def test_the_date_field_opens_on_the_picked_position_s_first_purchase(self, client, conn):
        store(conn, "AAPL", purchase_date=DAYS[0])
        store(conn, "KO", purchase_date=DAYS[20])
        async with client as ac:
            response = await ac.get("/portfolio/benchmark?tickers=KO")
        assert f'value="{DAYS[20].isoformat()}"' in response.text

    async def test_only_the_picked_positions_are_compared(self, client, conn, cached_histories):
        store(conn, "AAPL")
        store(conn, "KO")
        async with client as ac:
            aapl = await ac.get("/portfolio/benchmark/result?tickers=AAPL&mode=price")
            ko = await ac.get("/portfolio/benchmark/result?tickers=KO&mode=price")
            both = await ac.get("/portfolio/benchmark/result?mode=price")
        # The gap to the index, which only the right return produces.
        assert "+16.10%" in aapl.text
        assert "-3.90%" in ko.text
        assert "+6.10%" in both.text

    async def test_one_position_is_named_where_my_portfolio_was(self, client, conn, cached_histories):
        store(conn, "AAPL", name="Apple Inc.")
        store(conn, "KO", name="Coca-Cola")
        async with client as ac:
            one = await ac.get("/portfolio/benchmark/result?tickers=AAPL")
            whole = await ac.get("/portfolio/benchmark/result")
        assert "My portfolio" not in one.text
        assert "Apple Inc." in one.text
        assert "My portfolio" in whole.text

    async def test_since_inception_starts_on_the_picked_position_s_first_purchase(
        self, client, conn, cached_histories
    ):
        """Nothing was asked for before the position existed, so nothing is clamped."""
        store(conn, "AAPL", purchase_date=DAYS[0])
        store(conn, "KO", purchase_date=DAYS[20])
        async with client as ac:
            response = await ac.get("/portfolio/benchmark/result?tickers=KO")
        assert "head start" not in response.text
        assert f"Growth since {DAYS[20]:%-d %b %Y}" in response.text

    async def test_an_earlier_date_is_clamped_to_the_pick_and_names_it(self, client, conn, cached_histories):
        store(conn, "AAPL", purchase_date=DAYS[0])
        store(conn, "KO", purchase_date=DAYS[20])
        async with client as ac:
            response = await ac.get(f"/portfolio/benchmark/result?tickers=KO&start={DAYS[0].isoformat()}")
        assert f"You first bought KO on {DAYS[20]:%-d %b %Y}" in response.text
        assert "head start the position never had" in response.text

    async def test_a_ticker_not_in_the_portfolio_is_named_and_left_out(self, client, conn, cached_histories):
        store(conn, "AAPL")
        store(conn, "KO")
        async with client as ac:
            response = await ac.get("/portfolio/benchmark/result?tickers=AAPL,NOPE&mode=price")
        assert "NOPE is not in your portfolio, so it is left out." in response.text
        assert "+20.00%" in response.text

    async def test_no_ticker_the_portfolio_has_is_an_error(self, client, conn, cached_histories):
        store(conn, "AAPL")
        async with client as ac:
            response = await ac.get("/portfolio/benchmark/result?tickers=NOPE")
        assert "NOPE is not in your portfolio, so there is nothing to compare." in response.text
        assert "HX-Replace-Url" not in response.headers

    async def test_every_position_s_own_figures_ride_along_in_an_event(self, client, conn, cached_histories):
        """All of them, not only the picked ones: the table shows every row."""
        store(conn, "AAPL")
        store(conn, "KO")
        async with client as ac:
            response = await ac.get("/portfolio/benchmark/result?tickers=KO&mode=price")
        figures = json.loads(response.headers["HX-Trigger"])["benchmark-drawn"]["positions"]
        assert sorted(figures) == ["AAPL", "KO"]
        assert figures["AAPL"]["percent"] == pytest.approx(20.0)
        assert figures["AAPL"]["difference"] == pytest.approx(16.1)
        assert figures["KO"]["percent"] == pytest.approx(0.0)

    async def test_an_error_clears_the_table_s_figures(self, client, conn, cached_histories):
        """Left alone, the table would go on showing figures for a window no longer asked for."""
        store(conn, "AAPL")
        async with client as ac:
            response = await ac.get("/portfolio/benchmark/result?tickers=NOPE")
        assert json.loads(response.headers["HX-Trigger"]) == {"benchmark-drawn": {"positions": {}}}

    async def test_the_address_bar_carries_the_pick(self, client, conn, cached_histories):
        store(conn, "AAPL")
        store(conn, "KO")
        store(conn, "DEAD")
        async with client as ac:
            picked = await ac.get(
                f"/portfolio/benchmark/result?tickers=KO,AAPL&start={DAYS[5].isoformat()}&mode=price"
            )
            whole = await ac.get("/portfolio/benchmark/result")
        # In the portfolio's order, whatever order they were ticked in.
        assert picked.headers["HX-Replace-Url"] == (
            f"/portfolio/benchmark?tickers=AAPL,KO&start={DAYS[5].isoformat()}&mode=price"
        )
        assert whole.headers["HX-Replace-Url"] == "/portfolio/benchmark"

    async def test_a_sold_out_pick_ends_on_the_sale_and_says_so(self, client, conn, cached_histories):
        store(conn, "AAPL")
        store(conn, "KO")
        aapl = next(h for h in repo.fetch_all_holdings(conn) if h.ticker == "AAPL")
        repo.insert_sale(
            conn,
            LotSale(holding_id=aapl.id, sold_on=DAYS[10], shares=10.0, price=RISING[DAYS[10]], usd_rate=1.0),
        )
        async with client as ac:
            response = await ac.get("/portfolio/benchmark/result?tickers=AAPL&mode=price")
        assert f"You sold the last of AAPL on {DAYS[10]:%-d %b %Y}" in response.text
        assert f"Growth from {DAYS[0]:%-d %b %Y} to {DAYS[10]:%-d %b %Y}" in response.text
        assert "Value at end" in response.text


class TestHistoryCache:
    async def test_a_series_is_fetched_once_and_reused(self):
        """
        Changing the start date must not refetch twenty years of closes. A close
        for a day that has already ended is not going to be revised.
        """
        from app.services import portfolio_refresh

        portfolio_refresh.clear_history_cache()
        calls = []

        class FakeYahoo:
            async def daily_closes(self, symbol):
                calls.append(symbol)
                return FLAT

        fake = FakeYahoo()
        await portfolio_refresh.fetch_history(fake, "AAPL")
        await portfolio_refresh.fetch_history(fake, "AAPL")
        assert calls == ["AAPL"]
        portfolio_refresh.clear_history_cache()

    async def test_a_symbol_yahoo_will_not_serve_comes_back_empty_not_raising(self):
        """One dead ticker must leave the rest of the portfolio comparable."""
        from app.services import portfolio_refresh
        from app.services.yahoo_client import YahooError

        portfolio_refresh.clear_history_cache()

        class FakeYahoo:
            async def daily_closes(self, symbol):
                raise YahooError("no history")

        assert await portfolio_refresh.fetch_history(FakeYahoo(), "NOPE") == {}
        portfolio_refresh.clear_history_cache()

    async def test_a_stale_entry_is_refetched(self):
        from datetime import datetime

        from app.services import portfolio_refresh

        portfolio_refresh.clear_history_cache()
        calls = []

        class FakeYahoo:
            async def daily_closes(self, symbol):
                calls.append(symbol)
                return FLAT

        fake = FakeYahoo()
        now = datetime(2026, 1, 1, 12, 0)
        await portfolio_refresh.fetch_history(fake, "AAPL", now=now)
        await portfolio_refresh.fetch_history(fake, "AAPL", now=now + timedelta(hours=7))
        assert calls == ["AAPL", "AAPL"]
        portfolio_refresh.clear_history_cache()
