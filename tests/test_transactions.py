"""
The transaction ledger and the edits made through it.

Three things here decide whether a correction is safe, and each is a place where
a wrong answer looks entirely plausible:

- THE RUNNING POSITION. Every row says what was held after it, which is only
  meaningful if the events are accumulated in the order they happened - and a
  buy and a sell on the same day are not interchangeable.
- CONTRADICTION. A lot's share count bounds everything sold out of it and its
  date bounds when that could have happened. An edit that breaks either produces
  a negative holding, or dividends credited to shares nobody owned.
- THE FX RATE. It belongs to the DATE, so moving a date without moving the rate
  reports a dollar figure that was never paid - silently, and forever.
"""

from datetime import date, datetime

import httpx
import pytest

import app.db.engine as engine_module
from app.db.repositories import portfolio as repo
from app.main import app as fastapi_app
from app.models import DividendPayment, LotSale, PortfolioHolding, PortfolioQuote
from app.services import transactions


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


def make_sale(**overrides) -> LotSale:
    defaults = dict(id=1, holding_id=1, sold_on=date(2025, 6, 1), shares=4.0, price=150.0, usd_rate=1.0)
    defaults.update(overrides)
    return LotSale(**defaults)


def title_binding(armed: str, idle: str) -> str:
    """
    The `:title` attribute as it must render: single-quoted on the outside,
    because what Jinja puts inside it is double-quoted JavaScript.
    """
    return f""":title='confirming ? "{armed}" : "{idle}"'"""


class TestLedger:
    def test_a_purchase_and_a_sale_are_one_list(self):
        """
        Two tables, one kind of event. A ledger showing only lots would be a
        record of half of every decision.
        """
        entries = transactions.ledger([make_holding()], {1: [make_sale()]})
        assert [e.kind for e in entries] == ["sell", "buy"]  # newest first
        assert [e.on for e in entries] == [date(2025, 6, 1), date(2024, 1, 2)]

    def test_the_newest_transaction_is_first(self):
        holdings = [
            make_holding(id=1, purchase_date=date(2024, 1, 2)),
            make_holding(id=2, purchase_date=date(2026, 3, 9)),
        ]
        entries = transactions.ledger(holdings, {})
        assert [e.on for e in entries] == [date(2026, 3, 9), date(2024, 1, 2)]

    def test_the_running_position_accumulates_forwards(self):
        """
        Read newest-first but accumulated oldest-first: the top row must show
        what is held NOW, not what the first purchase bought.
        """
        holdings = [
            make_holding(id=1, purchase_date=date(2024, 1, 2), shares=10.0),
            make_holding(id=2, purchase_date=date(2025, 1, 2), shares=5.0),
        ]
        entries = transactions.ledger(holdings, {1: [make_sale(shares=4.0)]})

        # newest first: sale (2025-06-01), buy 5 (2025-01-02), buy 10 (2024-01-02)
        assert [e.shares_after for e in entries] == [11.0, 15.0, 10.0]

    def test_a_same_day_buy_comes_before_its_sale(self):
        """
        Otherwise the running position dips negative on its own arithmetic, on a
        day when nothing of the sort happened.
        """
        holding = make_holding(purchase_date=date(2025, 6, 1), shares=10.0)
        entries = transactions.ledger([holding], {1: [make_sale(sold_on=date(2025, 6, 1), shares=4.0)]})

        oldest_first = list(reversed(entries))
        assert [e.kind for e in oldest_first] == ["buy", "sell"]
        assert [e.shares_after for e in oldest_first] == [10.0, 6.0]

    def test_each_ticker_has_its_own_running_position(self):
        holdings = [
            make_holding(id=1, ticker="AAPL", shares=10.0),
            make_holding(id=2, ticker="MSFT", shares=7.0),
        ]
        entries = {e.ticker: e.shares_after for e in transactions.ledger(holdings, {})}
        assert entries == {"AAPL": 10.0, "MSFT": 7.0}

    def test_a_sale_reports_what_it_made_against_its_own_lot(self):
        entries = transactions.ledger([make_holding()], {1: [make_sale()]})
        sale = entries[0]
        assert sale.realised == pytest.approx(200.0)      # 4 x (150 - 100)
        assert sale.realised_usd == pytest.approx(200.0)
        assert entries[1].realised is None                # a purchase made nothing

    def test_value_converts_at_the_rate_on_its_own_day(self):
        """
        Not today's. What a trade cost or returned in dollars was settled on the
        day it happened, and no later rate revises it.
        """
        holding = make_holding(
            ticker="1346.HK", average_purchase_price=1.0, shares=10_000, purchase_usd_rate=0.08
        )
        sale = make_sale(sold_on=date(2026, 6, 1), shares=4_000, price=1.5, usd_rate=0.13)
        quotes = {"1346.HK": make_quote(ticker="1346.HK", currency="HKD", usd_rate=0.10)}
        entries = transactions.ledger([holding], {1: [sale]}, quotes)

        assert entries[1].value_usd == pytest.approx(800.0)    # 10,000 x 1.00 x 0.08
        assert entries[0].value_usd == pytest.approx(780.0)    # 4,000 x 1.50 x 0.13

    def test_a_missing_rate_leaves_the_value_unknown_not_zero(self):
        holding = make_holding(purchase_usd_rate=None)
        assert transactions.ledger([holding], {})[0].value_usd is None

    def test_lots_are_numbered_as_the_portfolio_page_numbers_them(self):
        """So "#2" means the same lot on both pages."""
        holdings = [
            make_holding(id=7, purchase_date=date(2024, 1, 2)),
            make_holding(id=3, purchase_date=date(2025, 1, 2)),
        ]
        by_id = {e.id: e.lot_number for e in transactions.ledger(holdings, {}) if e.is_buy}
        assert by_id == {7: 1, 3: 2}  # by purchase date, not by row id

    def test_a_sale_says_which_lot_it_came_out_of(self):
        entries = transactions.ledger([make_holding()], {1: [make_sale()]})
        assert entries[0].lot_number == 1
        assert entries[0].lot_purchase_date == date(2024, 1, 2)
        assert entries[0].lot_price == 100.0

    def test_an_empty_portfolio_has_an_empty_ledger(self):
        assert transactions.ledger([], {}) == []


class TestSummary:
    def test_gross_flows_are_not_netted(self):
        """
        `bought_usd` counts every purchase ever made, including shares since
        sold. It is deliberately not the portfolio's cost basis, which nets
        those away, and the two must not be confused.
        """
        entries = transactions.ledger([make_holding()], {1: [make_sale()]})
        summary = transactions.summarise(entries)

        assert summary.transactions == 2 and summary.buys == 1 and summary.sells == 1
        assert summary.bought_usd == pytest.approx(1000.0)   # the whole lot, though 4 are gone
        assert summary.sold_usd == pytest.approx(600.0)
        assert summary.realised_usd == pytest.approx(200.0)

    def test_an_unconvertible_transaction_leaves_the_flow_unknown(self):
        entries = transactions.ledger([make_holding(purchase_usd_rate=None)], {})
        assert transactions.summarise(entries).bought_usd is None


class TestEditValidation:
    """
    A lot is not free-standing once it has been sold out of. Its share count is
    an upper bound on everything sold from it, and its purchase date is a lower
    bound on when any of that could have happened.
    """

    def test_a_lot_cannot_be_cut_below_what_has_been_sold_out_of_it(self):
        error = transactions.buy_edit_error(
            make_holding(shares=10.0), [make_sale(shares=6.0)], date(2024, 1, 2), 5.0
        )
        assert error and "6.0000 shares have been sold" in error

    def test_a_lot_can_be_cut_to_exactly_what_has_been_sold(self):
        """The boundary: nothing is left, but nothing is contradicted either."""
        assert (
            transactions.buy_edit_error(
                make_holding(shares=10.0), [make_sale(shares=6.0)], date(2024, 1, 2), 6.0
            )
            is None
        )

    def test_a_purchase_cannot_move_past_a_sale_out_of_it(self):
        error = transactions.buy_edit_error(
            make_holding(), [make_sale(sold_on=date(2025, 6, 1))], date(2025, 9, 1), 10.0
        )
        assert error and "2025-06-01" in error

    def test_a_purchase_cannot_be_in_the_future(self):
        error = transactions.buy_edit_error(
            make_holding(), [], date(2030, 1, 1), 10.0, today=date(2026, 9, 8)
        )
        assert error == "The purchase date is in the future."

    def test_an_untouched_lot_edits_freely(self):
        assert transactions.buy_edit_error(make_holding(), [], date(2023, 5, 5), 99.0) is None

    def test_a_sale_cannot_exceed_what_the_lot_held(self):
        error = transactions.sell_edit_error(
            make_holding(shares=10.0), [make_sale(id=1, shares=4.0)], 1, date(2025, 6, 1), 11.0
        )
        assert error and "10.0000 shares available" in error

    def test_a_sale_being_edited_does_not_count_against_itself(self):
        """
        The rule that would otherwise make every edit fail: amending a sale puts
        its own shares back on the table, so leaving the quantity alone must be
        accepted.
        """
        sales = [make_sale(id=1, shares=6.0), make_sale(id=2, shares=3.0)]
        assert (
            transactions.sell_edit_error(
                make_holding(shares=10.0), sales, 1, date(2025, 6, 1), 6.0
            )
            is None
        )
        # ...and 7 would take the pair to 10, which is exactly the lot.
        assert (
            transactions.sell_edit_error(
                make_holding(shares=10.0), sales, 1, date(2025, 6, 1), 7.0
            )
            is None
        )
        assert transactions.sell_edit_error(
            make_holding(shares=10.0), sales, 1, date(2025, 6, 1), 8.0
        )

    def test_a_sale_cannot_predate_its_lot(self):
        error = transactions.sell_edit_error(
            make_holding(purchase_date=date(2024, 1, 2)), [], 1, date(2023, 12, 1), 1.0
        )
        assert error and "predates the lot" in error

    def test_a_sale_cannot_be_in_the_future(self):
        error = transactions.sell_edit_error(
            make_holding(), [], 1, date(2030, 1, 1), 1.0, today=date(2026, 9, 8)
        )
        assert error == "The sale date is in the future."


class TestLedgerPage:
    async def test_an_empty_ledger_says_so(self, client):
        async with client as ac:
            response = await ac.get("/portfolio/transactions")
        assert response.status_code == 200
        assert "No transactions yet" in response.text

    async def test_every_buy_and_sell_is_listed(self, client, conn):
        holding = repo.insert_holding(
            conn, make_holding(id=None, ticker="AAPL", average_purchase_price=100.0, shares=10.0)
        )
        repo.upsert_quote(conn, make_quote(ticker="AAPL"))
        repo.insert_sale(
            conn,
            LotSale(holding_id=holding.id, sold_on=date(2025, 6, 1), shares=4.0, price=150.0, usd_rate=1.0),
        )

        async with client as ac:
            response = await ac.get("/portfolio/transactions")
        body = response.text

        assert "Buy" in body and "Sell" in body
        assert "2024-01-02" in body and "2025-06-01" in body
        assert "+200.00" in body    # the realised gain on the sale
        assert "6.00" in body       # held after

    async def test_the_confirm_labels_survive_being_put_in_an_attribute(self, client, conn):
        """
        `tojson` emits a DOUBLE-quoted string, so a double-quoted host attribute
        is closed by the first one and Alpine is left parsing "confirming ?".
        It is a syntax error thrown into the browser console at runtime and
        nowhere else, which is exactly what a rendering test is for.
        """
        holding = repo.insert_holding(conn, make_holding(id=None, ticker="AAPL"))
        repo.upsert_quote(conn, make_quote(ticker="AAPL"))
        repo.insert_sale(
            conn,
            LotSale(holding_id=holding.id, sold_on=date(2025, 6, 1), shares=4.0, price=150.0, usd_rate=1.0),
        )

        async with client as ac:
            body = (await ac.get("/portfolio/transactions")).text

        assert title_binding(
            "Click again to remove this purchase and its 1 recorded sale", "Remove this purchase"
        ) in body
        assert title_binding("Click again to remove this sale", "Remove this sale") in body


class TestEditRoutes:
    async def test_editing_a_purchase_price_changes_the_position(self, client, conn):
        holding = repo.insert_holding(conn, make_holding(id=None, average_purchase_price=100.0))
        repo.upsert_quote(conn, make_quote())

        async with client as ac:
            response = await ac.post(
                f"/portfolio/lots/{holding.id}/edit",
                data={"purchase_date": "2024-01-02", "average_purchase_price": "80", "shares": "10"},
            )
        assert response.status_code == 303
        assert repo.fetch_holding(conn, holding.id).average_purchase_price == pytest.approx(80.0)

    async def test_a_date_that_does_not_move_keeps_its_stored_rate(self, client, conn):
        """
        No network call, and no chance of a transient failure blanking a rate the
        edit never touched. `respx` is not mocking anything here - a request
        would fail the test by trying to leave.
        """
        holding = repo.insert_holding(conn, make_holding(id=None, purchase_usd_rate=0.128))
        repo.upsert_quote(conn, make_quote(currency="HKD"))

        async with client as ac:
            response = await ac.post(
                f"/portfolio/lots/{holding.id}/edit",
                data={"purchase_date": "2024-01-02", "average_purchase_price": "120", "shares": "10"},
            )
        assert response.status_code == 303
        assert repo.fetch_holding(conn, holding.id).purchase_usd_rate == pytest.approx(0.128)

    async def test_a_usd_lot_moving_date_re_rates_without_a_request(self, client, conn):
        """A dollar holding short-circuits to 1.0, so the date can move offline."""
        holding = repo.insert_holding(conn, make_holding(id=None, purchase_usd_rate=1.0))
        repo.upsert_quote(conn, make_quote(currency="USD"))

        async with client as ac:
            response = await ac.post(
                f"/portfolio/lots/{holding.id}/edit",
                data={"purchase_date": "2023-05-05", "average_purchase_price": "100", "shares": "10"},
            )
        assert response.status_code == 303
        updated = repo.fetch_holding(conn, holding.id)
        assert updated.purchase_date == date(2023, 5, 5)
        assert updated.purchase_usd_rate == pytest.approx(1.0)

    async def test_an_edit_that_contradicts_a_sale_is_refused(self, client, conn):
        holding = repo.insert_holding(conn, make_holding(id=None, shares=10.0))
        repo.upsert_quote(conn, make_quote())
        repo.insert_sale(
            conn,
            LotSale(holding_id=holding.id, sold_on=date(2025, 6, 1), shares=6.0, price=150.0, usd_rate=1.0),
        )

        async with client as ac:
            response = await ac.post(
                f"/portfolio/lots/{holding.id}/edit",
                data={"purchase_date": "2024-01-02", "average_purchase_price": "100", "shares": "5"},
            )
        assert response.status_code == 400
        assert "have been sold out of this lot" in response.text
        assert repo.fetch_holding(conn, holding.id).shares == pytest.approx(10.0)  # unchanged

    async def test_editing_a_sale_changes_what_it_realised(self, client, conn):
        holding = repo.insert_holding(conn, make_holding(id=None, average_purchase_price=100.0))
        repo.upsert_quote(conn, make_quote())
        sale = repo.insert_sale(
            conn,
            LotSale(holding_id=holding.id, sold_on=date(2025, 6, 1), shares=4.0, price=150.0, usd_rate=1.0),
        )

        async with client as ac:
            response = await ac.post(
                f"/portfolio/sales/{sale.id}/edit",
                data={"sold_on": "2025-06-01", "shares": "4", "price": "200"},
            )
        assert response.status_code == 303

        entries = transactions.ledger(
            repo.fetch_all_holdings(conn), repo.fetch_sales(conn), repo.fetch_quotes(conn)
        )
        assert entries[0].realised_usd == pytest.approx(400.0)  # 4 x (200 - 100)

    async def test_a_sale_edited_beyond_the_lot_is_refused(self, client, conn):
        holding = repo.insert_holding(conn, make_holding(id=None, shares=10.0))
        repo.upsert_quote(conn, make_quote())
        sale = repo.insert_sale(
            conn,
            LotSale(holding_id=holding.id, sold_on=date(2025, 6, 1), shares=4.0, price=150.0, usd_rate=1.0),
        )

        async with client as ac:
            response = await ac.post(
                f"/portfolio/sales/{sale.id}/edit",
                data={"sold_on": "2025-06-01", "shares": "12", "price": "150"},
            )
        assert response.status_code == 400
        assert "shares available to sell" in response.text
        assert repo.fetch_sale(conn, sale.id).shares == pytest.approx(4.0)

    async def test_editing_a_purchase_date_re_credits_its_dividends(self, client, conn):
        """
        The reason the date is editable at all rather than being a delete and a
        re-add: entitlement is decided by the purchase date, so correcting it
        has to move the income with it.
        """
        holding = repo.insert_holding(conn, make_holding(id=None, ticker="AAPL", shares=10.0))
        repo.upsert_quote(conn, make_quote(ticker="AAPL"))
        repo.replace_dividends(conn, "AAPL", [DividendPayment("AAPL", date(2024, 6, 1), 3.0, 1.0)])

        async with client as ac:
            # Bought 2024-01-02, so the June payment counts: 10 shares x 3.00.
            before = (await ac.get("/portfolio")).text.split("<table")[0]
            assert "+30.00" in before and "+230.00" in before  # income, and the total with it

            # Moved to after the payment went ex - it is no longer owed.
            await ac.post(
                f"/portfolio/lots/{holding.id}/edit",
                data={"purchase_date": "2024-08-01", "average_purchase_price": "100", "shares": "10"},
            )
            after = (await ac.get("/portfolio")).text.split("<table")[0]

        assert "+30.00" not in after
        assert "+200.00" in after  # price alone now

    async def test_removing_a_transaction_returns_to_the_ledger(self, client, conn):
        """The delete is shared with the portfolio page, so it has to be told."""
        holding = repo.insert_holding(conn, make_holding(id=None))
        async with client as ac:
            response = await ac.post(
                f"/portfolio/holdings/{holding.id}/delete", data={"back": "transactions"}
            )
        assert response.status_code == 303
        assert response.headers["location"].endswith("/portfolio/transactions")
        assert repo.fetch_all_holdings(conn) == []

    async def test_a_delete_without_that_field_still_returns_to_the_portfolio(self, client, conn):
        holding = repo.insert_holding(conn, make_holding(id=None))
        async with client as ac:
            response = await ac.post(f"/portfolio/holdings/{holding.id}/delete")
        assert response.headers["location"].endswith("/portfolio")

    async def test_an_unknown_redirect_target_is_not_followed(self, client, conn):
        """A redirect target taken from a request body is an open redirect."""
        holding = repo.insert_holding(conn, make_holding(id=None))
        async with client as ac:
            response = await ac.post(
                f"/portfolio/holdings/{holding.id}/delete", data={"back": "https://example.com/"}
            )
        assert response.headers["location"].endswith("/portfolio")



HTMX = {"HX-Request": "true"}


class TestEditingALotOnThePortfolio:
    """
    The same correction, made one cell at a time in My Portfolio's lots table -
    click-to-edit, like a question on Analyses. Each save posts just the one
    field, as an htmx-style request, and answers with the table rather than a
    redirect, so the lots being edited stay open and every figure that depends
    on the lot is redrawn. A refusal is a 400 whose detail the box shows.
    """

    async def test_each_lot_has_its_three_fields_and_their_bounds(self, client, conn):
        holding = repo.insert_holding(conn, make_holding(id=None, shares=10.0, average_purchase_price=120.5))
        repo.upsert_quote(conn, make_quote())
        repo.insert_sale(
            conn,
            LotSale(holding_id=holding.id, sold_on=date(2025, 6, 1), shares=4.0, price=150.0, usd_rate=1.0),
        )

        async with client as ac:
            body = (await ac.get("/portfolio")).text

        for field in ("purchase_date", "shares", "average_purchase_price"):
            assert f'id="lot-{holding.id}-{field}"' in body
        # The box opens on the value as it would be typed.
        assert '"field": "shares", "swap": "#portfolio-table", "url": ' in body
        assert '"value": "10"' in body and '"value": "120.5"' in body
        assert 'max="2025-06-01"' in body  # not after shares had already left
        assert "/static/js/inline-edit.js" in body

    async def test_one_field_saved_returns_the_redrawn_table(self, client, conn):
        holding = repo.insert_holding(conn, make_holding(id=None, average_purchase_price=100.0))
        repo.upsert_quote(conn, make_quote())

        async with client as ac:
            response = await ac.post(
                f"/portfolio/lots/{holding.id}/edit", data={"average_purchase_price": "80"}, headers=HTMX
            )

        assert response.status_code == 200
        assert 'id="portfolio-table"' in response.text
        assert "<html" not in response.text  # the fragment, not the page
        assert "+400.00" in response.text    # 10 x (120 - 80), redrawn from the new price
        assert repo.fetch_holding(conn, holding.id).average_purchase_price == pytest.approx(80.0)

    async def test_the_fields_not_posted_keep_what_is_stored(self, client, conn):
        holding = repo.insert_holding(
            conn, make_holding(id=None, purchase_date=date(2024, 1, 2), average_purchase_price=100.0, shares=10.0)
        )
        repo.upsert_quote(conn, make_quote())

        async with client as ac:
            await ac.post(f"/portfolio/lots/{holding.id}/edit", data={"shares": "12.5"}, headers=HTMX)

        updated = repo.fetch_holding(conn, holding.id)
        assert updated.shares == pytest.approx(12.5)
        assert updated.purchase_date == date(2024, 1, 2)
        assert updated.average_purchase_price == pytest.approx(100.0)
        assert updated.purchase_usd_rate == pytest.approx(1.0)  # the date did not move

    async def test_a_refusal_is_a_message_for_the_box(self, client, conn):
        holding = repo.insert_holding(conn, make_holding(id=None, shares=10.0))
        repo.upsert_quote(conn, make_quote())
        repo.insert_sale(
            conn,
            LotSale(holding_id=holding.id, sold_on=date(2025, 6, 1), shares=6.0, price=150.0, usd_rate=1.0),
        )

        async with client as ac:
            response = await ac.post(f"/portfolio/lots/{holding.id}/edit", data={"shares": "5"}, headers=HTMX)

        assert response.status_code == 400
        assert "have been sold out of this lot" in response.json()["detail"]
        assert repo.fetch_holding(conn, holding.id).shares == pytest.approx(10.0)  # unchanged

    async def test_a_field_sent_empty_keeps_what_is_stored(self, client, conn):
        """
        FastAPI reads an empty form value as one never sent, so a blank changes
        nothing rather than erroring - the box puts an emptied value back by
        itself anyway, and the ledger's inputs are required.
        """
        holding = repo.insert_holding(conn, make_holding(id=None, purchase_date=date(2024, 1, 2)))
        repo.upsert_quote(conn, make_quote())

        async with client as ac:
            response = await ac.post(f"/portfolio/lots/{holding.id}/edit", data={"purchase_date": ""}, headers=HTMX)

        assert response.status_code == 200
        assert repo.fetch_holding(conn, holding.id).purchase_date == date(2024, 1, 2)

    async def test_a_lot_removed_meanwhile_says_so(self, client, conn):
        async with client as ac:
            response = await ac.post("/portfolio/lots/999999/edit", data={"shares": "10"}, headers=HTMX)

        assert response.status_code == 404
        assert "no longer exists" in response.json()["detail"]

    async def test_the_ledger_still_gets_the_ledger_back(self, client, conn):
        holding = repo.insert_holding(conn, make_holding(id=None))
        repo.upsert_quote(conn, make_quote())

        async with client as ac:
            response = await ac.post(
                f"/portfolio/lots/{holding.id}/edit",
                data={"purchase_date": "2024-01-02", "average_purchase_price": "90", "shares": "10"},
            )

        assert response.status_code == 303
        assert response.headers["location"].endswith("/portfolio/transactions")
