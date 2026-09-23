"""
Consolidated Analysis' rows go in the order they are dragged into, and stay in
it: the page posts every metric, top to bottom, whenever a row is dropped
(static/js/reorder.js), and shows the table in that order from then on.

The drag itself is the browser's; what is pinned here is what the page offers
it to drag, what a save accepts, and that the saved order is the one shown.
"""

import re

import httpx
import pytest

import app.db.engine as engine_module
from app.db.repositories import consolidated_row_order
from app.main import app as fastapi_app
from app.services.consolidated_analysis import COLUMN_ORDER, ROW_METRICS
from tests.test_screener import seed_company

ORDER_URL = "/consolidated-analysis/row-order"


@pytest.fixture
def client(conn):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def company(conn):
    return seed_company(conn, "TSTX")


def shown_order(body: str) -> list[str]:
    """The rows as the page lists them, top to bottom."""
    import html

    return [html.unescape(name) for name in re.findall(r'<tr data-order-id="([^"]+)" @pointerdown="grab\(\$el, \$event\)"', body)]


# A new order: ROCE and FCF Yield to the top, everything else as it was.
MOVED = ["ROCE", "FCF Yield"] + [m for m in ROW_METRICS if m not in ("ROCE", "FCF Yield")]


async def page(ac, **params):
    response = await ac.get("/consolidated-analysis", params={"ticker": "TSTX", **params})
    assert response.status_code == 200
    return response.text


class TestTheTable:
    async def test_every_row_can_be_picked_up_and_has_a_grip(self, client, company):
        async with client as ac:
            body = await page(ac)
        assert shown_order(body) == list(ROW_METRICS)
        assert body.count("data-drag-handle") == len(ROW_METRICS)
        assert """x-data='reorderable("http://test/consolidated-analysis/row-order", "row")'""" in body
        assert "/static/js/reorder.js" in body

    async def test_a_name_with_symbols_in_it_survives_the_round_trip(self, client, company):
        """"MCAP/FCF <= 8" is escaped in the page and posted back as itself."""
        async with client as ac:
            body = await page(ac)
        assert '<tr data-order-id="MCAP/FCF &lt;= 8"' in body
        assert "MCAP/FCF <= 8" in shown_order(body)

    async def test_the_default_order_offers_no_reset(self, client, company):
        async with client as ac:
            body = await page(ac)
        assert re.search(r'<button type="button" x-show="customOrder" x-cloak', body)
        assert "customOrder: false" in body


class TestSavingAnOrder:
    async def test_a_dropped_order_is_saved_and_shown_from_then_on(self, client, conn, company):
        async with client as ac:
            response = await ac.post(ORDER_URL, data={"row": MOVED})
            body = await page(ac)
        assert response.status_code == 200
        assert response.json() == {"order": MOVED}
        assert consolidated_row_order.fetch(conn) == MOVED
        assert shown_order(body) == MOVED

    async def test_it_holds_for_every_company(self, client, conn, company):
        """One order for the table, not one per company: the rows are the same metrics everywhere."""
        seed_company(conn, "OTHR")
        async with client as ac:
            await ac.post(ORDER_URL, data={"row": MOVED})
            other = await page(ac, ticker="OTHR")
        assert shown_order(other) == MOVED

    async def test_saving_the_same_order_twice_changes_nothing(self, client, conn, company):
        async with client as ac:
            for _ in range(2):
                assert (await ac.post(ORDER_URL, data={"row": MOVED})).status_code == 200
        assert consolidated_row_order.fetch(conn) == MOVED

    @pytest.mark.parametrize("shape", ["missing one", "repeating one", "with a stranger", "empty"])
    async def test_an_order_that_is_not_exactly_the_tables_rows_is_refused(self, client, conn, company, shape):
        """A page out of step - loaded before a metric was added, say - gets a 409, and reloads on it."""
        order = {
            "missing one": MOVED[:-1],
            "repeating one": MOVED + ["ROCE"],
            "with a stranger": MOVED[:-1] + ["Made-up metric"],
            "empty": [],
        }[shape]
        async with client as ac:
            response = await ac.post(ORDER_URL, data={"row": order})
        assert response.status_code == 409
        assert consolidated_row_order.fetch(conn) == []

    async def test_an_order_from_another_site_is_refused(self, client, conn, company):
        async with client as ac:
            response = await ac.post(ORDER_URL, data={"row": MOVED}, headers={"Origin": "http://elsewhere.example"})
        assert response.status_code == 403
        assert consolidated_row_order.fetch(conn) == []

    async def test_a_custom_order_offers_the_reset_from_the_start(self, client, conn, company):
        consolidated_row_order.save(conn, MOVED)
        async with client as ac:
            body = await page(ac)
        assert "customOrder: true" in body
        assert re.search(r'<button type="button" x-show="customOrder"\s+hx-post="http://test/consolidated-analysis/row-order/reset"', body)

    async def test_the_csv_keeps_the_standard_column_order(self, client, conn, company):
        """What reads the export - a spreadsheet, a script - is not upset by a drag."""
        consolidated_row_order.save(conn, MOVED)
        async with client as ac:
            csv = (await ac.get("/consolidated-analysis.csv", params={"ticker": "TSTX"})).text
        assert csv.splitlines()[0].split(",")[:4] == COLUMN_ORDER[:4]


class TestResetting:
    async def test_it_goes_back_to_the_default_order_and_reloads_the_page(self, client, conn, company):
        consolidated_row_order.save(conn, MOVED)
        async with client as ac:
            response = await ac.post(f"{ORDER_URL}/reset")
            body = await page(ac)
        assert (response.status_code, response.headers["hx-refresh"]) == (200, "true")
        assert consolidated_row_order.fetch(conn) == []
        assert shown_order(body) == list(ROW_METRICS)
