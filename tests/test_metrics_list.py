"""
The View Metrics company list: paged in SQL, searched on the server.

The page used to render every stored company and filter them in the browser
with Alpine. At ~14,000 companies that was 18 MB of HTML, ~168,000 DOM nodes,
and a multi-second relayout on every keystroke. These tests pin the two
properties that keep it small: a page never carries more than PAGE_SIZE rows,
and narrowing happens in the database rather than the DOM.
"""

import httpx
import pytest

import app.db.engine as engine_module
from app.db.repositories import companies
from app.main import app as fastapi_app
from app.routers.metrics import PAGE_SIZE
from tests.fixtures.sample_data import make_company


@pytest.fixture
def client(conn):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def many(conn):
    """More companies than fit on one page, plus two searchable outliers."""
    for index in range(PAGE_SIZE * 2 + 5):
        companies.insert(conn, make_company(ticker=f"T{index:04d}", name=f"Testonic {index}"))
    companies.insert(conn, make_company(ticker="AAPL", name="Apple Inc."))
    companies.insert(conn, make_company(ticker="054950.KQ", name="JVMCO.,LTD", stock_exchange_short_name="KQ"))
    return conn


class TestFetchPage:
    def test_an_empty_query_pages_through_everything(self, many):
        """The opposite of `search`, which returns nothing until something is typed."""
        assert companies.search(many, "") == []
        assert len(companies.fetch_page(many, "", limit=PAGE_SIZE)) == PAGE_SIZE

    def test_never_returns_more_than_the_page_size(self, many):
        assert len(companies.fetch_page(many, "", limit=PAGE_SIZE)) == PAGE_SIZE

    def test_the_offset_moves_the_window(self, many):
        first = companies.fetch_page(many, "", limit=PAGE_SIZE, offset=0)
        second = companies.fetch_page(many, "", limit=PAGE_SIZE, offset=PAGE_SIZE)
        assert {c.ticker for c in first}.isdisjoint({c.ticker for c in second})

    def test_browsing_is_ordered_by_ticker(self, many):
        tickers = [c.ticker for c in companies.fetch_page(many, "", limit=PAGE_SIZE)]
        assert tickers == sorted(tickers)

    def test_a_query_narrows_the_page(self, many):
        assert [c.ticker for c in companies.fetch_page(many, "AAPL")] == ["AAPL"]

    def test_a_query_still_ranks_best_match_first(self, many):
        """Same ordering as the autocomplete - both go through `_match`."""
        assert companies.fetch_page(many, "05495")[0].ticker == "054950.KQ"

    def test_wildcards_in_the_query_are_literal(self, many):
        """A user typing % must not fall through to the whole table."""
        assert companies.fetch_page(many, "%") == []


class TestCountMatching:
    def test_counts_everything_when_nothing_is_typed(self, many):
        assert companies.count_matching(many, "") == PAGE_SIZE * 2 + 7

    def test_counts_only_the_matches(self, many):
        assert companies.count_matching(many, "AAPL") == 1

    def test_no_match_counts_zero(self, many):
        assert companies.count_matching(many, "zzzzzz") == 0


class TestListPage:
    async def test_renders_only_one_page_of_rows(self, client, many):
        async with client as ac:
            body = (await ac.get("/metrics")).text
        assert body.count('data-search') == 0  # the old client-side filter is gone
        assert body.count("/metrics/") <= PAGE_SIZE + 1  # + the switcher's own link, if any

    async def test_shows_the_total_and_the_page_count(self, client, many):
        async with client as ac:
            body = (await ac.get("/metrics")).text
        assert "companies" in body
        assert "Page 1 of 3" in body

    async def test_a_page_past_the_end_clamps_to_the_last_one(self, client, many):
        async with client as ac:
            response = await ac.get("/metrics", params={"page": 9999})
        assert response.status_code == 200
        assert "Page 3 of 3" in response.text

    async def test_page_zero_is_rejected(self, client, many):
        async with client as ac:
            assert (await ac.get("/metrics", params={"page": 0})).status_code == 422

    async def test_a_query_is_kept_in_the_search_box(self, client, many):
        async with client as ac:
            body = (await ac.get("/metrics", params={"q": "AAPL"})).text
        assert 'value="AAPL"' in body


class TestListFragment:
    async def test_returns_the_rows_without_the_page_chrome(self, client, many):
        async with client as ac:
            response = await ac.get("/fragments/metrics-companies", params={"q": "AAPL"})
        assert response.status_code == 200
        assert "Apple Inc." in response.text
        assert "<html" not in response.text

    async def test_pushes_the_page_url_not_its_own(self, client, many):
        """Otherwise a reload, or back after opening a company, lands on a bare fragment."""
        async with client as ac:
            response = await ac.get("/fragments/metrics-companies", params={"q": "AAPL", "page": 1})
        assert response.headers["HX-Push-Url"] == "/metrics?q=AAPL"

    async def test_a_clean_first_page_pushes_a_bare_url(self, client, many):
        async with client as ac:
            response = await ac.get("/fragments/metrics-companies")
        assert response.headers["HX-Push-Url"] == "/metrics"

    async def test_the_pagers_carry_the_query(self, client, many):
        """Paging while searching must not silently drop back to browsing everything."""
        async with client as ac:
            body = (await ac.get("/fragments/metrics-companies", params={"q": "Testonic"})).text
        assert "q=Testonic&amp;page=2" in body

    async def test_no_match_says_so_and_offers_no_pager(self, client, many):
        async with client as ac:
            body = (await ac.get("/fragments/metrics-companies", params={"q": "zzzzzz"})).text
        assert "No company matches" in body
        assert "hx-get" not in body
