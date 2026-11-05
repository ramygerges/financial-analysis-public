"""
Consolidated Analysis' rows go in the order they are dragged into, and stay in
it. The table has two views - Financials, a section per statement, and
Valuation - and each section is a list of its own: the page posts its every
metric, top to bottom, whenever one of its rows is dropped
(static/js/reorder.js), and shows the table in that order from then on.

The drag itself is the browser's; what is pinned here is what the page offers
it to drag, what a save accepts, and that the saved order is the one shown.
"""

import html
import re

import httpx
import pytest

import app.db.engine as engine_module
from app.db.repositories import consolidated_row_order
from app.main import app as fastapi_app
from app.services.consolidated_analysis import COLUMN_ORDER, ROW_GROUPS, ROW_METRICS, VIEWS, view_metrics
from tests.test_screener import seed_company

ORDER_URL = "/consolidated-analysis/row-order"

STATEMENTS = list(view_metrics("statements"))
VALUATION = list(view_metrics("valuation"))
INCOME = list(VIEWS["statements"][0].metrics)
# Every row as the page lists them by default: Financials' sections, then Valuation.
DEFAULT = STATEMENTS + VALUATION


@pytest.fixture
def client(conn):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def company(conn):
    return seed_company(conn, "TSTX")


def shown_order(body: str) -> list[str]:
    """The rows as the page lists them, top to bottom - both views."""
    return [html.unescape(name) for name in re.findall(r'<tr data-order-id="([^"]+)" @pointerdown="grab\(\$el, \$event\)"', body)]


def panel(body: str, view: str) -> str:
    """One view's panel of the page."""
    start = body.index(f'<section id="view-{view}"')
    return body[start : body.index("</section>", start)]


# A new Valuation order: EV/OI and FCF Yield - hidden, but still in the list - to
# the top, everything else as it was.
MOVED = ["EV/OI <= 7", "FCF Yield"] + [m for m in VALUATION if m not in ("EV/OI <= 7", "FCF Yield")]
# And the income statement's, upside down.
INCOME_MOVED = list(reversed(INCOME))


async def page(ac, **params):
    response = await ac.get("/consolidated-analysis", params={"ticker": "TSTX", **params})
    assert response.status_code == 200
    return response.text


class TestTheViews:
    def test_every_metric_is_in_exactly_one_view(self):
        assert sorted(STATEMENTS + VALUATION) == sorted(ROW_METRICS)

    def test_financials_has_the_statements_lines_and_valuation_the_price_measures(self):
        assert {"Revenue", "Operating Income", "Net Income", "Total Assets", "Operating Cash Flow"} <= set(STATEMENTS)
        assert {"PE", "Limit Price OI EV", "Market Cap", "EV/OI <= 7", "FCF Yield"} <= set(VALUATION)

    def test_the_returns_on_capital_are_financials_own_section(self):
        returns = {group.key: group for group in VIEWS["statements"]}["returns"]
        capital = {"ROCE", "ROCE (ex cash)", "FCFROCE D&A & capex", "FCFROCE D&A & capex (ex cash)"}
        assert capital <= set(returns.metrics)
        assert not capital & set(VALUATION)

    async def test_each_panel_holds_its_own_views_rows(self, client, company):
        async with client as ac:
            body = await page(ac)
        assert shown_order(panel(body, "statements")) == STATEMENTS
        assert shown_order(panel(body, "valuation")) == VALUATION

    async def test_financials_is_headed_by_section(self, client, company):
        async with client as ac:
            body = await page(ac)
        statements = panel(body, "statements")
        for group in VIEWS["statements"]:
            assert group.label in statements
        # The limit prices' percentages are Valuation's; the price box is over both views.
        assert "gap-0-" not in statements and "gap-0-" in panel(body, "valuation")
        assert body.count("latestPrice(") == 1
        assert body.index("latestPrice(") < body.index('<section id="view-statements"')

    @pytest.mark.parametrize(
        ("asked", "opens_on"), [(None, "statements"), ("statements", "statements"), ("valuation", "valuation"), ("nonsense", "statements")]
    )
    async def test_the_page_opens_on_the_view_asked_for(self, client, company, asked, opens_on):
        """The tabs keep the view in the address and the form, so a reload or another ticker stays on it."""
        async with client as ac:
            body = await page(ac, **({"view": asked} if asked else {}))
        assert f'<input type="hidden" id="view-field" name="view" value="{opens_on}">' in body
        assert f"""x-data='consolidatedView("{opens_on}", """ in body
        selected = re.findall(r'id="tab-(\w+)"[^>]*aria-selected="true"', body)
        assert selected == [opens_on]
        other = "valuation" if opens_on == "statements" else "statements"
        assert re.search(rf'<section id="view-{other}"[^>]*x-cloak', body)
        assert not re.search(rf'<section id="view-{opens_on}"[^>]*x-cloak', body)
        assert "/static/js/consolidated-view.js" in body


class TestTheTable:
    async def test_every_row_can_be_picked_up_and_has_a_grip(self, client, company):
        async with client as ac:
            body = await page(ac)
        assert shown_order(body) == DEFAULT
        assert body.count("data-drag-handle") == len(ROW_METRICS)
        # One list per section, each saved on its own.
        assert body.count("""x-data='reorderable("http://test/consolidated-analysis/row-order", "row")'""") == len(ROW_GROUPS)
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
        assert len(re.findall(r'<button type="button" x-show="customOrder" x-cloak', body)) == len(VIEWS)
        assert body.count("customOrder: false") == len(VIEWS)


class TestSavingAnOrder:
    async def test_a_dropped_order_is_saved_and_shown_from_then_on(self, client, conn, company):
        async with client as ac:
            response = await ac.post(ORDER_URL, data={"row": MOVED})
            body = await page(ac)
        assert response.status_code == 200
        assert response.json() == {"order": MOVED}
        assert consolidated_row_order.fetch(conn) == STATEMENTS + MOVED
        assert shown_order(body) == STATEMENTS + MOVED

    async def test_a_section_moves_without_disturbing_the_others(self, client, conn, company):
        async with client as ac:
            await ac.post(ORDER_URL, data={"row": MOVED})
            assert (await ac.post(ORDER_URL, data={"row": INCOME_MOVED})).status_code == 200
            body = await page(ac)
        assert shown_order(body) == INCOME_MOVED + STATEMENTS[len(INCOME) :] + MOVED

    async def test_an_order_saved_before_the_views_still_orders_each_section(self, client, conn, company):
        """One stored list of every metric, as the table used to save it: each section takes its rows' order from it."""
        saved = list(reversed(ROW_METRICS))
        consolidated_row_order.save(conn, saved)
        async with client as ac:
            body = await page(ac)
        assert shown_order(body) == [m for group in ROW_GROUPS for m in saved if m in group.metrics]

    async def test_dragging_back_to_the_default_order_stores_nothing(self, client, conn, company):
        async with client as ac:
            await ac.post(ORDER_URL, data={"row": MOVED})
            await ac.post(ORDER_URL, data={"row": VALUATION})
        assert consolidated_row_order.fetch(conn) == []

    async def test_it_holds_for_every_company(self, client, conn, company):
        """One order for the table, not one per company: the rows are the same metrics everywhere."""
        seed_company(conn, "OTHR")
        async with client as ac:
            await ac.post(ORDER_URL, data={"row": MOVED})
            other = await page(ac, ticker="OTHR")
        assert shown_order(other) == STATEMENTS + MOVED

    async def test_saving_the_same_order_twice_changes_nothing(self, client, conn, company):
        async with client as ac:
            for _ in range(2):
                assert (await ac.post(ORDER_URL, data={"row": MOVED})).status_code == 200
        assert consolidated_row_order.fetch(conn) == STATEMENTS + MOVED

    @pytest.mark.parametrize("shape", ["missing one", "repeating one", "with a stranger", "empty", "two sections at once", "every row"])
    async def test_an_order_that_is_not_exactly_one_sections_rows_is_refused(self, client, conn, company, shape):
        """A page out of step - loaded before a metric was added or moved, say - gets a 409, and reloads on it."""
        order = {
            "missing one": MOVED[:-1],
            "repeating one": MOVED + ["PE"],
            "with a stranger": MOVED[:-1] + ["Made-up metric"],
            "empty": [],
            "two sections at once": INCOME + list(VIEWS["statements"][1].metrics),
            "every row": list(ROW_METRICS),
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

    async def test_a_custom_order_offers_the_reset_from_the_start_in_its_own_view(self, client, conn, company):
        consolidated_row_order.save(conn, STATEMENTS + MOVED)
        async with client as ac:
            body = await page(ac)
        assert body.count("customOrder: true") == 1 and body.count("customOrder: false") == 1
        assert body.index("customOrder: false") < body.index("customOrder: true"), "Financials' tools come first, and are not custom"
        assert re.search(
            r'<button type="button" x-show="customOrder"\s+hx-post="http://test/consolidated-analysis/row-order/reset" hx-vals=\'\{"view": "valuation"\}\'',
            body,
        )

    async def test_the_csv_keeps_the_standard_column_order(self, client, conn, company):
        """What reads the export - a spreadsheet, a script - is not upset by a drag."""
        consolidated_row_order.save(conn, INCOME_MOVED + STATEMENTS[len(INCOME) :] + MOVED)
        async with client as ac:
            everything = (await ac.get("/consolidated-analysis.csv", params={"ticker": "TSTX"})).text
            statements = await ac.get("/consolidated-analysis.csv", params={"ticker": "TSTX", "view": "statements"})
            valuation = (await ac.get("/consolidated-analysis.csv", params={"ticker": "TSTX", "view": "valuation"})).text
        assert everything.splitlines()[0].split(",") == COLUMN_ORDER
        # Less the rows hidden by default, ROE and ROA.
        assert statements.text.splitlines()[0].split(",") == ["Fiscal Date", *(m for m in STATEMENTS if m not in ("ROE", "ROA"))]
        assert valuation.splitlines()[0].split(",")[:4] == ["Fiscal Date", *VALUATION[:3]]
        assert 'filename="TSTX_annual_consolidated_analysis_statements.csv"' in statements.headers["content-disposition"]

    async def test_each_views_export_link_names_its_view(self, client, company):
        async with client as ac:
            body = await page(ac, view="valuation")
        links = re.findall(r'<a href="([^"]+)" aria-label="Export this view as CSV"', body)
        assert [html.unescape(link) for link in links] == [
            f"http://test/consolidated-analysis.csv?ticker=TSTX&period=annual&view={view}" for view in VIEWS
        ]


class TestResetting:
    async def test_it_puts_one_views_rows_back_and_reloads_the_page(self, client, conn, company):
        consolidated_row_order.save(conn, INCOME_MOVED + STATEMENTS[len(INCOME) :] + MOVED)
        async with client as ac:
            response = await ac.post(f"{ORDER_URL}/reset", data={"view": "valuation"})
            body = await page(ac)
        assert (response.status_code, response.headers["hx-refresh"]) == (200, "true")
        assert shown_order(body) == INCOME_MOVED + STATEMENTS[len(INCOME) :] + VALUATION

    async def test_resetting_the_last_custom_view_stores_nothing(self, client, conn, company):
        consolidated_row_order.save(conn, STATEMENTS + MOVED)
        async with client as ac:
            await ac.post(f"{ORDER_URL}/reset", data={"view": "valuation"})
            body = await page(ac)
        assert consolidated_row_order.fetch(conn) == []
        assert shown_order(body) == DEFAULT

    async def test_an_unknown_view_is_refused(self, client, conn, company):
        consolidated_row_order.save(conn, STATEMENTS + MOVED)
        async with client as ac:
            response = await ac.post(f"{ORDER_URL}/reset", data={"view": "nonsense"})
        assert response.status_code == 422
        assert consolidated_row_order.fetch(conn) == STATEMENTS + MOVED
