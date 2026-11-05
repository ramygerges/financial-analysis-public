"""
Consolidated Analysis' rows can be hidden: the eye beside a row's name takes it
out of its table and lists it under its view's Hidden rows, at the bottom,
which open to show it with a box to tick it back (static/js/consolidated-view.js).
FCF Yield, ROE and ROA start there. What is saved is each change from that
default, and the page draws every row in both places from the start, shown or
not from the saved state.
"""

import html
import re

import httpx
import pytest

import app.db.engine as engine_module
from app.db.repositories import consolidated_row_order, consolidated_row_visibility
from app.main import app as fastapi_app
from app.services.consolidated_analysis import DEFAULT_HIDDEN, VIEWS, hidden_rows, view_metrics
from tests.test_screener import seed_company

VISIBILITY_URL = "/consolidated-analysis/row-visibility"
STATEMENTS = list(view_metrics("statements"))
VALUATION = list(view_metrics("valuation"))
CASH_FLOW = list({group.key: group for group in VIEWS["statements"]}["cash_flow"].metrics)


@pytest.fixture
def client(conn):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def company(conn):
    return seed_company(conn, "TSTX")


async def page(ac, **params):
    response = await ac.get("/consolidated-analysis", params={"ticker": "TSTX", **params})
    assert response.status_code == 200
    return response.text


def table_rows(body: str) -> list[tuple[str, bool]]:
    """Each row of the tables, top to bottom, and whether it starts hidden."""
    return [
        (html.unescape(name), bool(hidden))
        for name, hidden in re.findall(
            r'<tr data-order-id="([^"]+)" @pointerdown="grab\(\$el, \$event\)" x-show="[^"]*"( style="display: none")?', body
        )
    ]


def hidden_in_tables(body: str) -> set[str]:
    return {name for name, hidden in table_rows(body) if hidden}


def hidden_section(body: str, view: str) -> str:
    """A view's Hidden rows, from its opening tag."""
    start = body.index(f'<section id="view-{view}"')
    start = body.index("<tbody data-hidden-rows", start)
    return body[start : body.index("</tbody>", start)]


async def set_hidden(ac, metric, hidden, **headers):
    return await ac.post(VISIBILITY_URL, data={"metric": metric, "hidden": "true" if hidden else "false"}, headers=headers)


class TestByDefault:
    def test_fcf_yield_roe_and_roa_start_hidden(self):
        assert DEFAULT_HIDDEN == {"FCF Yield", "ROE", "ROA"}
        assert hidden_rows({}) == DEFAULT_HIDDEN

    async def test_the_tables_leave_them_out_and_keep_their_place(self, client, company):
        """Out of sight but still in their lists, so a drag saves each section whole."""
        async with client as ac:
            body = await page(ac)
        assert hidden_in_tables(body) == DEFAULT_HIDDEN
        assert [name for name, _ in table_rows(body)] == STATEMENTS + VALUATION

    async def test_the_page_starts_with_them_hidden(self, client, company):
        async with client as ac:
            body = await page(ac)
        assert """x-data='consolidatedView("statements", ["FCF Yield", "ROA", "ROE"], "http://test/consolidated-analysis/row-visibility", """ in body

    async def test_each_view_lists_its_own_hidden_rows_with_a_box_to_tick_them_back(self, client, company):
        async with client as ac:
            body = await page(ac)
        for view, count in (("statements", 2), ("valuation", 1)):
            section = hidden_section(body, view)
            assert 'style="display: none"' not in section[: section.index(">")]
            assert f">{count}</span>" in section
            # Every row of the view is drawn there, to be shown once it is hidden.
            assert section.count('type="checkbox"') == len(view_metrics(view))

    async def test_a_row_can_be_hidden_from_its_name(self, client, company):
        async with client as ac:
            body = await page(ac)
        assert "setHidden('Revenue', true)" in body and 'aria-label="Hide Revenue"' in body
        assert "setHidden('MCAP/FCF &lt;= 8', true)" in body


class TestHidingAndShowing:
    async def test_a_hidden_row_stays_hidden(self, client, conn, company):
        async with client as ac:
            response = await set_hidden(ac, "Revenue", True)
            body = await page(ac)
        assert (response.status_code, response.json()) == (200, {"metric": "Revenue", "hidden": True})
        assert consolidated_row_visibility.fetch(conn) == {"Revenue": True}
        assert hidden_in_tables(body) == DEFAULT_HIDDEN | {"Revenue"}

    async def test_a_row_hidden_by_default_can_be_shown(self, client, conn, company):
        async with client as ac:
            await set_hidden(ac, "ROE", False)
            body = await page(ac)
        assert consolidated_row_visibility.fetch(conn) == {"ROE": False}
        assert hidden_in_tables(body) == {"FCF Yield", "ROA"}

    async def test_back_to_the_default_stores_nothing(self, client, conn, company):
        async with client as ac:
            await set_hidden(ac, "Revenue", True)
            await set_hidden(ac, "Revenue", False)
            await set_hidden(ac, "ROE", False)
            await set_hidden(ac, "ROE", True)
        assert consolidated_row_visibility.fetch(conn) == {}

    async def test_it_holds_for_every_company(self, client, conn, company):
        seed_company(conn, "OTHR")
        async with client as ac:
            await set_hidden(ac, "Net Income", True)
            other = await page(ac, ticker="OTHR")
        assert "Net Income" in hidden_in_tables(other)

    async def test_a_metric_the_table_does_not_have_is_refused(self, client, conn, company):
        async with client as ac:
            response = await set_hidden(ac, "Made-up metric", True)
        assert response.status_code == 409
        assert consolidated_row_visibility.fetch(conn) == {}

    async def test_a_change_from_another_site_is_refused(self, client, conn, company):
        async with client as ac:
            response = await set_hidden(ac, "Revenue", True, Origin="http://elsewhere.example")
        assert response.status_code == 403
        assert consolidated_row_visibility.fetch(conn) == {}

    async def test_a_view_with_nothing_hidden_has_no_hidden_rows_line(self, client, conn, company):
        consolidated_row_visibility.save(conn, "FCF Yield", False)
        async with client as ac:
            body = await page(ac)
        section = hidden_section(body, "valuation")
        assert 'style="display: none"' in section[: section.index(">")]

    async def test_a_section_with_every_row_hidden_loses_its_heading(self, client, conn, company):
        for metric in CASH_FLOW:
            consolidated_row_visibility.save(conn, metric, True)
        async with client as ac:
            body = await page(ac)
        heading = body[: body.index(">Cash flow")]
        assert 'style="display: none"' in heading[heading.rindex("<tbody") :]
        heading = body[: body.index(">Balance sheet")]
        assert 'style="display: none"' not in heading[heading.rindex("<tbody") :]

    async def test_a_hidden_rows_place_is_kept_by_a_drag(self, client, conn, company):
        """The order saved is the whole section's, hidden rows and all."""
        moved = ["FCF Yield"] + [metric for metric in VALUATION if metric != "FCF Yield"]
        async with client as ac:
            assert (await ac.post("/consolidated-analysis/row-order", data={"row": moved})).status_code == 200
            body = await page(ac)
        assert consolidated_row_order.fetch(conn)[len(STATEMENTS) :] == moved
        assert [name for name, _ in table_rows(body)][len(STATEMENTS)] == "FCF Yield"


class TestTheExport:
    async def test_a_views_csv_leaves_its_hidden_rows_out(self, client, conn, company):
        consolidated_row_visibility.save(conn, "Revenue", True)
        async with client as ac:
            statements = (await ac.get("/consolidated-analysis.csv", params={"ticker": "TSTX", "view": "statements"})).text
            valuation = (await ac.get("/consolidated-analysis.csv", params={"ticker": "TSTX", "view": "valuation"})).text
            everything = (await ac.get("/consolidated-analysis.csv", params={"ticker": "TSTX"})).text
        assert statements.splitlines()[0].split(",") == ["Fiscal Date", *(m for m in STATEMENTS if m not in {"Revenue", "ROE", "ROA"})]
        assert "FCF Yield" not in valuation.splitlines()[0]
        # The whole table's export is every column, hidden or not.
        assert {"Revenue", "FCF Yield", "ROE", "ROA"} <= set(everything.splitlines()[0].split(","))
