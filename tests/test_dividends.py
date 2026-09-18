"""
The dividend history: every payment you received, per ticker, and the totals
over them.

Three things decide whether it is right, and each is a place where a wrong
answer looks entirely plausible:

- ENTITLEMENT. A payment is yours only for the shares you held before it went
  ex - not the shares you hold today, and not every share you ever bought.
- RECONCILIATION. The page itemises a figure the portfolio table already shows.
  If the two disagree, one of them is wrong, and neither page alone can say
  which.
- THE HONEST GAP. A payment with no USD rate makes a USD total unknown, not
  smaller.
"""

from datetime import date, datetime, timedelta

import httpx
import pytest

import app.db.engine as engine_module
from app.db.repositories import portfolio as repo
from app.main import app as fastapi_app
from app.models import DividendPayment, LotSale, PortfolioHolding, PortfolioQuote
from app.services import dividends, portfolio


@pytest.fixture
def client(conn):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


def make_holding(**overrides) -> PortfolioHolding:
    defaults = dict(
        id=1,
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


def pay(ex_date: date, amount: float, rate: float | None = 1.0, ticker: str = "TSTX") -> DividendPayment:
    return DividendPayment(ticker=ticker, ex_date=ex_date, amount=amount, usd_rate=rate)


def sale(sold_on: date, shares: float, holding_id: int = 1) -> LotSale:
    return LotSale(id=1, holding_id=holding_id, sold_on=sold_on, shares=shares, price=150.0, usd_rate=1.0)


class TestReceipts:
    def test_a_payment_before_the_first_purchase_is_not_yours(self):
        """Yahoo's history goes back decades; almost none of it was paid to you."""
        assert dividends.received([make_holding()], {}, {"TSTX": [pay(date(2023, 6, 1), 1.0)]}) == []

    def test_a_lot_bought_on_the_ex_date_receives_nothing(self):
        """Entitlement needs ownership BEFORE the ex-date."""
        assert dividends.received([make_holding()], {}, {"TSTX": [pay(date(2024, 1, 2), 1.0)]}) == []

    def test_one_row_per_payment_however_many_lots_it_landed_on(self):
        """The payment is the event; the lots only decide how many shares it was paid on."""
        holdings = [
            make_holding(id=1, purchase_date=date(2024, 1, 2), shares=10.0),
            make_holding(id=2, purchase_date=date(2024, 3, 1), shares=5.0),
        ]
        [ticker] = dividends.received(holdings, {}, {"TSTX": [pay(date(2024, 6, 1), 2.0)]})
        [receipt] = ticker.receipts
        assert receipt.shares == pytest.approx(15.0)
        assert receipt.amount == pytest.approx(30.0)

    def test_a_payment_between_two_lots_counts_only_the_older_one(self):
        holdings = [
            make_holding(id=1, purchase_date=date(2024, 1, 2), shares=10.0),
            make_holding(id=2, purchase_date=date(2024, 9, 1), shares=5.0),
        ]
        [ticker] = dividends.received(holdings, {}, {"TSTX": [pay(date(2024, 6, 1), 2.0)]})
        assert ticker.receipts[0].shares == pytest.approx(10.0)

    def test_shares_are_counted_as_held_on_each_ex_date(self):
        """
        Not today's count and not the original one: 10 before the sale, 6
        after - and a payment going ex on the sale date itself already sees 6.
        """
        payments = [pay(date(2025, 3, 1), 1.0), pay(date(2025, 6, 1), 1.0), pay(date(2025, 9, 1), 1.0)]
        [ticker] = dividends.received(
            [make_holding()], {1: [sale(date(2025, 6, 1), 4.0)]}, {"TSTX": payments}
        )
        assert [r.shares for r in ticker.receipts] == [6.0, 6.0, 10.0]  # newest first

    def test_a_sold_out_position_keeps_what_it_was_paid(self):
        """The reason a sale is not a delete: the income before it was still earned."""
        payments = [pay(date(2025, 3, 1), 1.0), pay(date(2025, 9, 1), 1.0)]
        [ticker] = dividends.received(
            [make_holding()], {1: [sale(date(2025, 6, 1), 10.0)]}, {"TSTX": payments}
        )
        assert ticker.is_closed
        assert [r.ex_date for r in ticker.receipts] == [date(2025, 3, 1)]
        assert ticker.total == pytest.approx(10.0)

    def test_a_position_still_held_is_not_closed(self):
        [ticker] = dividends.received([make_holding()], {}, {"TSTX": [pay(date(2024, 6, 1), 1.0)]})
        assert not ticker.is_closed

    def test_the_newest_payment_comes_first(self):
        payments = [pay(date(2024, 3, 1), 1.0), pay(date(2024, 9, 1), 1.0), pay(date(2024, 6, 1), 1.0)]
        [ticker] = dividends.received([make_holding()], {}, {"TSTX": payments})
        assert [r.ex_date for r in ticker.receipts] == [date(2024, 9, 1), date(2024, 6, 1), date(2024, 3, 1)]
        assert (ticker.first_ex_date, ticker.last_ex_date) == (date(2024, 3, 1), date(2024, 9, 1))

    def test_each_payment_converts_at_its_own_ex_date_rate(self):
        """Income from 2024 was worth 2024 dollars - never today's rate."""
        holding = make_holding(ticker="X.HK", purchase_usd_rate=0.128)
        payments = [pay(date(2024, 6, 1), 1.0, 0.10, "X.HK"), pay(date(2025, 6, 1), 1.0, 0.20, "X.HK")]
        [ticker] = dividends.received([holding], {}, {"X.HK": payments})
        assert [r.amount_usd for r in ticker.receipts] == [pytest.approx(2.0), pytest.approx(1.0)]
        assert ticker.total == pytest.approx(20.0)  # in HKD
        assert ticker.total_usd == pytest.approx(3.0)

    def test_a_payment_with_no_rate_leaves_the_usd_total_unknown(self):
        """Rather than a sum that looks complete and is short."""
        payments = [pay(date(2024, 6, 1), 1.0), pay(date(2025, 6, 1), 1.0, None)]
        [ticker] = dividends.received([make_holding()], {}, {"TSTX": payments})
        assert ticker.total == pytest.approx(20.0)
        assert ticker.receipts[0].amount_usd is None
        assert ticker.total_usd is None

    def test_the_name_and_currency_come_from_the_quote(self):
        [ticker] = dividends.received(
            [make_holding()], {}, {"TSTX": [pay(date(2024, 6, 1), 1.0)]}, {"TSTX": make_quote()}
        )
        assert (ticker.name, ticker.currency) == ("Testonic Widgets Inc", "USD")

    def test_the_largest_payer_comes_first_and_an_unknown_total_last(self):
        """An unconvertible total is not zero, so it is not ranked as if it were."""
        holdings = [
            make_holding(id=1, ticker="AAA"),
            make_holding(id=2, ticker="BBB"),
            make_holding(id=3, ticker="CCC"),
        ]
        history = {
            "AAA": [pay(date(2024, 6, 1), 1.0, None, "AAA")],
            "BBB": [pay(date(2024, 6, 1), 1.0, 1.0, "BBB")],  # 10 USD
            "CCC": [pay(date(2024, 6, 1), 5.0, 1.0, "CCC")],  # 50 USD
        }
        assert [t.ticker for t in dividends.received(holdings, {}, history)] == ["CCC", "BBB", "AAA"]


class TestAgreesWithThePortfolioTable:
    """
    Every way the two pages could disagree, in one position: two lots bought
    apart, a payment on the day the second was bought, a sale between payments
    and a payment on the sale date, a foreign currency whose rate moves, and a
    payment with no rate at all.
    """

    HOLDINGS = [
        make_holding(id=1, ticker="X.HK", purchase_date=date(2023, 2, 1), shares=1000.0, purchase_usd_rate=0.128),
        make_holding(id=2, ticker="X.HK", purchase_date=date(2024, 8, 15), shares=400.0, purchase_usd_rate=0.129),
    ]
    SALES = {1: [sale(date(2025, 2, 1), 300.0)]}
    QUOTE = make_quote(ticker="X.HK", currency="HKD", last_close=13.0, usd_rate=0.1282)

    def _payments(self, last_rate):
        return [
            pay(date(2023, 1, 5), 0.30, 0.1275, "X.HK"),   # before either lot
            pay(date(2023, 8, 20), 0.35, 0.1279, "X.HK"),  # lot 1 only
            pay(date(2024, 8, 15), 0.40, 0.1281, "X.HK"),  # the day lot 2 was bought: still lot 1 only
            pay(date(2024, 12, 1), 0.25, 0.1287, "X.HK"),  # both
            pay(date(2025, 2, 1), 0.45, 0.1284, "X.HK"),   # the sale date: 700 + 400
            pay(date(2025, 8, 20), 0.50, last_rate, "X.HK"),
        ]

    def _both(self, payments):
        position = portfolio.value_position("X.HK", self.HOLDINGS, self.QUOTE, payments, self.SALES)
        [ticker] = dividends.received(self.HOLDINGS, self.SALES, {"X.HK": payments}, {"X.HK": self.QUOTE})
        return position, ticker

    def test_the_totals_match_the_position(self):
        position, ticker = self._both(self._payments(last_rate=0.1283))
        assert [r.shares for r in ticker.receipts] == [1100.0, 1100.0, 1400.0, 1000.0, 1000.0]
        assert ticker.total == pytest.approx(position.dividends_received)
        assert ticker.total_usd == pytest.approx(position.dividends_received_usd)

    def test_a_missing_rate_blanks_both_the_same_way(self):
        position, ticker = self._both(self._payments(last_rate=None))
        assert ticker.total == pytest.approx(position.dividends_received)
        assert ticker.total_usd is None and position.dividends_received_usd is None


class TestSummary:
    TODAY = date(2026, 9, 18)

    def _tickers(self, payments):
        return dividends.received([make_holding(purchase_date=date(2022, 1, 3))], {}, {"TSTX": payments})

    def test_the_totals(self):
        summary = dividends.summarise(
            self._tickers([pay(date(2023, 6, 1), 1.0), pay(date(2025, 6, 1), 2.0)]), today=self.TODAY
        )
        assert summary.total_usd == pytest.approx(30.0)
        assert (summary.payments, summary.tickers) == (2, 1)
        assert summary.first_ex_date == date(2023, 6, 1)

    def test_the_last_twelve_months_are_the_365_days_the_quote_uses(self):
        tickers = self._tickers([
            pay(self.TODAY - timedelta(days=365), 1.0),  # the first day inside the window
            pay(self.TODAY - timedelta(days=366), 2.0),  # the last day outside it
        ])
        assert dividends.summarise(tickers, today=self.TODAY).trailing_year_usd == pytest.approx(10.0)

    def test_a_year_that_paid_nothing_shows_as_zero_not_as_a_gap(self):
        """And the current year is always there, even before it has paid anything."""
        tickers = self._tickers([pay(date(2023, 6, 1), 1.0), pay(date(2025, 6, 1), 2.0)])
        by_year = dividends.summarise(tickers, today=self.TODAY).by_year
        assert by_year == ((2023, 10.0), (2024, 0), (2025, 20.0), (2026, 0))

    def test_a_year_with_an_unconvertible_payment_is_unknown(self):
        tickers = self._tickers([
            pay(date(2025, 3, 1), 1.0),
            pay(date(2025, 9, 1), 1.0, None),
            pay(date(2026, 6, 1), 1.0),
        ])
        summary = dividends.summarise(tickers, today=self.TODAY)
        assert summary.by_year == ((2025, None), (2026, 10.0))
        assert summary.total_usd is None

    def test_nothing_received_summarises_to_nothing(self):
        summary = dividends.summarise([], today=self.TODAY)
        assert (summary.total_usd, summary.payments, summary.first_ex_date) == (0, 0, None)
        assert summary.by_year == ()


class TestIncomeShares:
    def test_the_shares_add_up_to_everything_that_converted(self):
        """The same rule as the Weight column: unknown is left out of the divisor, not counted as zero."""
        holdings = [
            make_holding(id=1, ticker="AAA"),
            make_holding(id=2, ticker="BBB"),
            make_holding(id=3, ticker="CCC"),
        ]
        history = {
            "AAA": [pay(date(2024, 6, 1), 3.0, 1.0, "AAA")],   # 30 USD
            "BBB": [pay(date(2024, 6, 1), 1.0, 1.0, "BBB")],   # 10 USD
            "CCC": [pay(date(2024, 6, 1), 1.0, None, "CCC")],  # unknown
        }
        shares = dividends.income_shares(dividends.received(holdings, {}, history))
        assert shares["AAA"] == pytest.approx(75.0)
        assert shares["BBB"] == pytest.approx(25.0)
        assert shares["CCC"] is None


class TestNotYetPaid:
    def test_a_ticker_with_nothing_received_is_named(self):
        holdings = [
            make_holding(id=1, ticker="PAYS"),
            make_holding(id=2, ticker="GROW"),
            make_holding(id=3, ticker="ALSO"),
        ]
        tickers = dividends.received(holdings, {}, {"PAYS": [pay(date(2024, 6, 1), 1.0, 1.0, "PAYS")]})
        assert dividends.not_yet_paid(holdings, tickers) == ["ALSO", "GROW"]


class TestDividendsPage:
    async def test_with_no_holdings_it_says_so(self, client):
        async with client as ac:
            response = await ac.get("/portfolio/dividends")
        assert response.status_code == 200
        assert "No holdings yet" in response.text

    async def test_holdings_that_have_paid_nothing_say_so(self, client, conn):
        repo.insert_holding(conn, make_holding(id=None, ticker="GROW"))
        repo.upsert_quote(conn, make_quote(ticker="GROW"))
        async with client as ac:
            body = (await ac.get("/portfolio/dividends")).text
        assert "None of your holdings has paid you a dividend yet" in body

    async def test_every_payment_is_listed_under_its_ticker(self, client, conn):
        repo.insert_holding(conn, make_holding(id=None, ticker="AAPL", shares=10.0))
        repo.upsert_quote(conn, make_quote(ticker="AAPL", name="Apple Inc."))
        repo.replace_dividends(
            conn, "AAPL", [pay(date(2024, 5, 10), 0.25, 1.0, "AAPL"), pay(date(2024, 8, 12), 0.2375, 1.0, "AAPL")]
        )

        async with client as ac:
            body = (await ac.get("/portfolio/dividends")).text

        assert "AAPL" in body and "Apple Inc." in body
        assert "2024-05-10" in body and "2024-08-12" in body
        assert "2.38" in body       # 10 x 0.2375
        assert "4.88" in body       # the ticker's total

    async def test_per_share_amounts_are_as_precise_as_the_ticker_needs(self, client, conn):
        """
        Four places where two would round a payment away - for every payment of
        that ticker, so its column lines up - and two where two are exact.
        """
        for ticker, amounts in (("AAPL", (0.25, 0.2375)), ("KO", (0.48, 0.51))):
            repo.insert_holding(conn, make_holding(id=None, ticker=ticker))
            repo.replace_dividends(
                conn, ticker, [pay(date(2024, 5 + i, 10), a, 1.0, ticker) for i, a in enumerate(amounts)]
            )

        async with client as ac:
            body = (await ac.get("/portfolio/dividends")).text
        assert "0.2375" in body and "0.2500" in body
        assert "0.48" in body and "0.4800" not in body

    async def test_a_sold_out_ticker_is_listed_and_marked(self, client, conn):
        holding = repo.insert_holding(conn, make_holding(id=None, ticker="GONE", shares=10.0))
        repo.upsert_quote(conn, make_quote(ticker="GONE"))
        repo.insert_sale(
            conn,
            LotSale(holding_id=holding.id, sold_on=date(2025, 6, 1), shares=10.0, price=150.0, usd_rate=1.0),
        )
        repo.replace_dividends(conn, "GONE", [pay(date(2024, 6, 1), 1.0, 1.0, "GONE")])

        async with client as ac:
            body = (await ac.get("/portfolio/dividends")).text
        assert "GONE" in body and ">sold</span>" in body

    async def test_a_ticker_that_has_paid_nothing_is_named_beneath(self, client, conn):
        repo.insert_holding(conn, make_holding(id=None, ticker="AAPL"))
        repo.insert_holding(conn, make_holding(id=None, ticker="GROW"))
        repo.replace_dividends(conn, "AAPL", [pay(date(2024, 6, 1), 1.0, 1.0, "AAPL")])

        async with client as ac:
            body = (await ac.get("/portfolio/dividends")).text
        assert "Nothing received yet from" in body
        assert '<span class="font-mono">GROW</span>' in body

    async def test_the_portfolio_and_the_ledger_both_link_to_it(self, client):
        async with client as ac:
            for page in ("/portfolio", "/portfolio/transactions"):
                assert '/portfolio/dividends"' in (await ac.get(page)).text
