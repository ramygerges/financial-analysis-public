"""
The Company Screener's pages: the arrows a page at a time, links to the first,
the last and the pages around the current one, and a box to jump to any page
that keeps every filter and the sort.
"""

import html
import re

import httpx
import pytest

import app.db.engine as engine_module
import app.routers.screener as screener_router
from app.main import app as fastapi_app
from app.routers.screener import page_numbers
from tests.test_screener import seed_company


@pytest.mark.parametrize(
    "page, total, expected",
    [
        (1, 2, [1, 2]),
        (1, 5, [1, 2, 3, 4, 5]),
        (6, 278, [1, None, 4, 5, 6, 7, 8, None, 278]),
        (1, 278, [1, 2, 3, None, 278]),
        (278, 278, [1, None, 276, 277, 278]),
        # A gap of one page shows the page rather than dots; of two, dots.
        (4, 10, [1, 2, 3, 4, 5, 6, None, 10]),
        (6, 10, [1, None, 4, 5, 6, 7, 8, 9, 10]),
        (5, 10, [1, 2, 3, 4, 5, 6, 7, None, 10]),
    ],
)
def test_page_numbers(page, total, expected):
    assert page_numbers(page, total) == expected


@pytest.fixture
def client(conn, monkeypatch):
    # Two to a page, so a handful of companies makes several pages.
    monkeypatch.setattr(screener_router, "PAGE_SIZE", 2)
    for ticker in ("AAAA", "BBBB", "CCCC", "DDDD", "EEEE", "FFFF", "GGGG"):
        seed_company(conn, ticker)
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


SEARCH = {"searched": "true", "exclude_seen": "false", "pe_ratio_max": "20", "sort_by": "ticker", "sort_order": "desc"}


def pagination(body: str) -> str:
    start = body.index('<nav aria-label="Pages"')
    return body[start : body.index("</nav>", start)]


async def test_every_page_is_a_link_and_the_current_one_is_marked(client):
    async with client as ac:
        body = pagination((await ac.get("/screener", params={**SEARCH, "page": "2"})).text)
    assert re.findall(r'aria-label="Page (\d+)"', body) == ["1", "3", "4"]
    assert re.search(r'aria-current="page"[^>]*>2<', body)
    # Each link keeps the filters and the sort, and changes only the page.
    link = html.unescape(re.search(r'href="\?([^"]*)" aria-label="Page 4"', body).group(1))
    assert dict(part.split("=") for part in link.split("&")) == {**SEARCH, "page": "4"}


async def test_the_jump_box_carries_every_filter_and_the_sort(client):
    async with client as ac:
        body = pagination((await ac.get("/screener", params={**SEARCH, "page": "2"})).text)
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)">', body))
    assert fields == SEARCH
    assert 'name="page" min="1" max="4"' in body
    assert 'value="2" required' in body
    assert "of 4" in body


async def test_jumping_past_the_last_page_lands_on_it(client):
    async with client as ac:
        body = (await ac.get("/screener", params={**SEARCH, "page": "99"})).text
    assert "page 4 of 4" in body
    assert re.search(r'aria-current="page"[^>]*>4<', pagination(body))


async def test_one_page_of_results_has_no_pagination(client, monkeypatch):
    monkeypatch.setattr(screener_router, "PAGE_SIZE", 50)
    async with client as ac:
        body = (await ac.get("/screener", params=SEARCH)).text
    assert 'aria-label="Pages"' not in body
