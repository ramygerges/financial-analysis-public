"""
The Company Screener's columns go in the order they are dragged into and stay
in it, and any of them but Ticker can be hidden into the Hidden columns table
below the results (static/js/screener-columns.js). The page posts the whole
order whenever a column is dropped, and each column hidden or shown on its
own; what is saved is the order, and each change from the default visibility.

The drag itself is the browser's; what is pinned here is what a save accepts,
and that the page draws what is saved.
"""

import httpx
import pytest

import app.db.engine as engine_module
from app.db.repositories import screener_columns
from app.main import app as fastapi_app
from app.services.screener_columns import BY_KEY, DEFAULT_HIDDEN, DEFAULT_ORDER, arrange, hidden_columns
from tests.test_screener import seed_company

ORDER_URL = "/screener/column-order"
VISIBILITY_URL = "/screener/column-visibility"
RESET_URL = "/screener/columns/reset"
SEARCH = {"searched": "true", "exclude_seen": "false"}

MOVED = ["pe_ratio", "market_cap"] + [key for key in DEFAULT_ORDER if key not in ("pe_ratio", "market_cap")]


@pytest.fixture
def client(conn):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def company(conn):
    return seed_company(conn, "TSTX")


def results_section(body: str) -> str:
    return body[body.index("data-columns-table data-hide=") : body.index("data-hidden-columns")]


def header_order(body: str) -> list[str]:
    """The results' movable columns, left to right."""
    section = results_section(body)
    return [part.split('"', 1)[0] for part in section.split('<th scope="col" data-column="')[1:]]


def first_row_order(body: str) -> list[str]:
    section = results_section(body)
    row = section[section.index("<tbody") :]
    row = row[: row.index("</tr>")]
    return [part.split('"', 1)[0] for part in row.split('<td data-column="')[1:]]


def hidden_attribute(body: str) -> list[str]:
    start = body.index('data-columns-table data-hide="') + len('data-columns-table data-hide="')
    return body[start : body.index('"', start)].split()


def reset_shown(body: str) -> bool:
    """Whether Reset columns starts on show - only once something has been changed."""
    return 'x-show="customized" style="display: none"' not in body


async def page(ac) -> str:
    response = await ac.get("/screener", params=SEARCH)
    assert response.status_code == 200
    return response.text


# ---------------------------------------------------------------- arranging


def test_a_column_the_saved_order_does_not_know_goes_beside_its_default_neighbour():
    saved = [key for key in MOVED if key != "roce"]
    arranged = arrange(saved)
    assert sorted(arranged) == sorted(DEFAULT_ORDER)
    # ROCE follows EV/OI by default, so it goes right after it.
    assert arranged.index("roce") == arranged.index("ev_oi") + 1
    assert [key for key in arranged if key != "roce"] == saved


def test_a_saved_column_the_code_no_longer_has_is_dropped():
    assert arrange(["gone"] + DEFAULT_ORDER) == DEFAULT_ORDER
    assert arrange([]) == DEFAULT_ORDER


def test_hidden_columns_start_from_the_default():
    assert hidden_columns({}) == set(DEFAULT_HIDDEN)
    assert hidden_columns({"pe_ratio": True, "statement_currency": False, "gone": True}) == {"pe_ratio"}


# ---------------------------------------------------------------- the page


async def test_the_page_shows_the_default_order_and_hidden_columns(client, company):
    async with client as ac:
        body = await page(ac)
    assert header_order(body) == DEFAULT_ORDER
    assert first_row_order(body) == DEFAULT_ORDER
    assert set(hidden_attribute(body)) == set(DEFAULT_HIDDEN)
    # Ticker is no column of these: pinned first, with no grip or eye.
    assert 'data-column="ticker"' not in body
    assert "Drag to move Ticker" not in body and "Hide Ticker" not in body
    assert not reset_shown(body)
    # Every column has a header in Hidden columns, with a box to tick it back.
    for column in BY_KEY.values():
        assert f'aria-label="Show {column.label} in the results"' in body


async def test_a_saved_order_is_the_one_shown(client, company, conn):
    async with client as ac:
        response = await ac.post(ORDER_URL, data={"column": MOVED})
        assert response.status_code == 200
        assert screener_columns.fetch_order(conn) == MOVED
        body = await page(ac)
    assert header_order(body) == MOVED
    assert first_row_order(body) == MOVED
    assert reset_shown(body)


async def test_saving_the_default_order_stores_nothing(client, company, conn):
    screener_columns.save_order(conn, MOVED)
    async with client as ac:
        response = await ac.post(ORDER_URL, data={"column": DEFAULT_ORDER})
    assert response.status_code == 200
    assert screener_columns.fetch_order(conn) == []


@pytest.mark.parametrize(
    "order",
    [
        DEFAULT_ORDER[:-1],  # one missing
        DEFAULT_ORDER + ["pe_ratio"],  # one twice
        DEFAULT_ORDER[:-1] + ["gone"],  # one the screener has not got
        ["ticker"] + DEFAULT_ORDER,  # the pinned one
        [],
    ],
)
async def test_an_order_that_is_not_every_column_once_is_refused(client, company, conn, order):
    screener_columns.save_order(conn, MOVED)
    async with client as ac:
        response = await ac.post(ORDER_URL, data={"column": order})
    assert response.status_code == 409
    assert screener_columns.fetch_order(conn) == MOVED


async def test_hiding_a_column_takes_it_out_of_the_results(client, company, conn):
    async with client as ac:
        response = await ac.post(VISIBILITY_URL, data={"column": "pe_ratio", "hidden": "true"})
        assert response.status_code == 200
        body = await page(ac)
    assert screener_columns.fetch_visibility(conn) == {"pe_ratio": True}
    assert set(hidden_attribute(body)) == {"pe_ratio"} | set(DEFAULT_HIDDEN)
    # Still in the order, where it was - hidden, not removed.
    assert header_order(body) == DEFAULT_ORDER


async def test_showing_a_default_hidden_column_is_saved_and_undone(client, company, conn):
    async with client as ac:
        await ac.post(VISIBILITY_URL, data={"column": "statement_currency", "hidden": "false"})
        assert screener_columns.fetch_visibility(conn) == {"statement_currency": False}
        assert "statement_currency" not in hidden_attribute(await page(ac))

        # Back to the default: nothing left to keep.
        await ac.post(VISIBILITY_URL, data={"column": "statement_currency", "hidden": "true"})
    assert screener_columns.fetch_visibility(conn) == {}


async def test_hiding_a_column_the_screener_has_not_got_is_refused(client, company, conn):
    async with client as ac:
        for column in ("gone", "ticker", ""):
            response = await ac.post(VISIBILITY_URL, data={"column": column, "hidden": "true"})
            assert response.status_code == 409
    assert screener_columns.fetch_visibility(conn) == {}


async def test_reset_puts_every_column_back(client, company, conn):
    screener_columns.save_order(conn, MOVED)
    screener_columns.save_visibility(conn, "pe_ratio", True)
    async with client as ac:
        response = await ac.post(RESET_URL)
        assert response.status_code == 200
        body = await page(ac)
    assert screener_columns.fetch_order(conn) == []
    assert screener_columns.fetch_visibility(conn) == {}
    assert header_order(body) == DEFAULT_ORDER
    assert set(hidden_attribute(body)) == set(DEFAULT_HIDDEN)


async def test_a_ticker_links_to_its_annual_consolidated_analysis(client, conn):
    seed_company(conn, "M&M.NS")
    async with client as ac:
        body = await page(ac)
    results = results_section(body)
    assert 'href="http://test/consolidated-analysis?ticker=M%26M.NS&amp;period=annual"' in results
    assert "/metrics/" not in results
    # The Hidden columns table's tickers go to the same place.
    hidden = body[body.index("data-hidden-columns") :]
    assert 'href="http://test/consolidated-analysis?ticker=M%26M.NS&amp;period=annual"' in hidden
