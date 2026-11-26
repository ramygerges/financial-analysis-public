"""
Ticker/name autocomplete behind the consolidated-analysis form.

The ordering is the part worth pinning. Typing "05495" has to offer 054950.KQ
first, not a company that merely contains those digits somewhere - and with
~14,000 companies stored, a search that ranks badly is as unusable as one that
returns nothing.
"""

import httpx
import pytest

import app.db.engine as engine_module
from app.db.repositories import companies
from app.main import app as fastapi_app
from tests.fixtures.sample_data import make_company


@pytest.fixture
def client(conn):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def seeded(conn):
    for ticker, name in [
        ("054950.KQ", "JVMCO.,LTD"),
        ("120240.KQ", "Daejung Chemicals & Metals Co., Ltd"),
        ("0549.HK", "Some Other Holdings"),
        ("AAPL", "Apple Inc."),
        ("EMN", "Eastman Chemical Company"),
    ]:
        companies.insert(conn, make_company(ticker=ticker, name=name, stock_exchange_short_name=ticker.split(".")[-1]))
    return conn


class TestSearchRepository:
    def test_matches_a_ticker_prefix(self, seeded):
        assert [c.ticker for c in companies.search(seeded, "05495")] == ["054950.KQ"]

    def test_matches_a_company_name(self, seeded):
        assert "054950.KQ" in [c.ticker for c in companies.search(seeded, "JVM")]

    def test_matches_a_name_in_the_middle(self, seeded):
        found = [c.ticker for c in companies.search(seeded, "Chemical")]
        assert "120240.KQ" in found and "EMN" in found

    def test_is_case_insensitive(self, seeded):
        assert companies.search(seeded, "apple") == companies.search(seeded, "APPLE")

    def test_ticker_prefix_outranks_a_mid_string_match(self, seeded):
        """Typing digits should surface the ticker that starts with them."""
        results = [c.ticker for c in companies.search(seeded, "0549")]
        assert results[0] == "0549.HK"
        assert "054950.KQ" in results

    def test_an_empty_query_returns_nothing(self, seeded):
        assert companies.search(seeded, "") == []
        assert companies.search(seeded, "   ") == []

    def test_respects_the_limit(self, seeded):
        assert len(companies.search(seeded, "0", limit=2)) <= 2

    def test_wildcards_in_the_query_are_literal(self, seeded):
        """A user typing % must not match everything."""
        assert companies.search(seeded, "%") == []
        assert companies.search(seeded, "_") == []


class TestExampleTickers:
    """What the ticker fields' hints name: stored companies, one of each ticker form."""

    def test_the_largest_without_a_suffix_then_the_largest_with_one(self, conn):
        for ticker, cap in (("TSAE", 41), ("NGFR", 1), ("5540.T", 624), ("2839.HK", 8), ("NOCAP", None)):
            companies.insert(conn, make_company(ticker=ticker, market_cap=cap and cap * 10**9))
        assert companies.example_tickers(conn) == ["TSAE", "5540.T"]

    def test_a_company_with_no_market_cap_is_named_when_it_is_all_there_is(self, conn):
        companies.insert(conn, make_company(ticker="NOCAP", market_cap=None))
        assert companies.example_tickers(conn) == ["NOCAP"]

    def test_no_companies_no_examples(self, conn):
        assert companies.example_tickers(conn) == []


class TestHints:
    """
    Every field that searches stored companies hints at stored ones. The demo
    stores only made-up companies, where "e.g. AAPL" would find nothing.
    """

    @pytest.fixture
    def stored(self, conn):
        for ticker, cap in (("TSAE", 41), ("5540.T", 624)):
            companies.insert(conn, make_company(ticker=ticker, market_cap=cap * 10**9))

    @pytest.mark.parametrize("path", ["/consolidated-analysis", "/delete-statements"])
    async def test_a_single_field_names_both(self, client, stored, path):
        async with client as ac:
            body = (await ac.get(path)).text
        assert 'placeholder="e.g. TSAE or 5540.T"' in body
        assert "e.g. AAPL" not in body

    async def test_compare_fundamentals_names_one_in_each_field(self, client, stored):
        async with client as ac:
            body = (await ac.get("/compare-fundamentals")).text
        assert 'placeholder="e.g. TSAE"' in body and 'placeholder="e.g. 5540.T"' in body
        assert "e.g. AAPL" not in body and "e.g. 1346.HK" not in body

    async def test_with_no_companies_the_hint_is_empty_rather_than_wrong(self, client, conn):
        async with client as ac:
            body = (await ac.get("/consolidated-analysis")).text
        assert 'placeholder=""' in body and "e.g. AAPL" not in body


class TestSearchEndpoint:
    async def test_returns_ticker_name_and_exchange(self, client, seeded):
        async with client as ac:
            response = await ac.get("/fragments/company-search", params={"q": "05495"})
        assert response.status_code == 200
        results = response.json()["results"]
        assert results[0]["ticker"] == "054950.KQ"
        assert results[0]["name"] == "JVMCO.,LTD"
        assert "exchange" in results[0]

    async def test_an_empty_query_returns_an_empty_list(self, client, seeded):
        async with client as ac:
            response = await ac.get("/fragments/company-search", params={"q": ""})
        assert response.status_code == 200
        assert response.json()["results"] == []

    async def test_no_match_is_an_empty_list_not_an_error(self, client, seeded):
        async with client as ac:
            response = await ac.get("/fragments/company-search", params={"q": "zzzzzz"})
        assert response.status_code == 200
        assert response.json()["results"] == []

    @pytest.mark.parametrize("limit", [0, 26, -1])
    def test_the_limit_is_bounded(self, limit):
        """Guards against a query asking for the whole table."""
        from fastapi.testclient import TestClient

        with TestClient(fastapi_app) as sync_client:
            assert sync_client.get("/fragments/company-search", params={"q": "a", "limit": limit}).status_code == 422


class TestFormWiring:
    async def test_the_page_renders_the_autocomplete(self, client, seeded):
        async with client as ac:
            response = await ac.get("/consolidated-analysis")
        body = response.text
        assert "tickerSearch(" in body
        assert 'name="ticker"' in body

    async def test_the_ticker_input_still_drives_the_fiscal_date_fields(self, client, seeded):
        """
        Selecting a suggestion dispatches `change`, which is what this htmx
        binding listens for - if the trigger were dropped, picking a company
        would silently stop reloading its date range.
        """
        async with client as ac:
            response = await ac.get("/consolidated-analysis")
        assert 'hx-trigger="change"' in response.text
        assert "fiscal-dates" in response.text


class TestExecuteCommandsAutocomplete:
    """
    Same component, different job. The analysis form can only offer what is
    stored, because you can only analyse what you have. Execute Commands exists
    to ADD companies, so its dropdown suggests without restricting - an
    unrecognised ticker must still submit.
    """

    async def test_the_commands_page_renders_the_autocomplete(self, client, seeded):
        async with client as ac:
            response = await ac.get("/commands")
        assert "tickerSearch(" in response.text

    async def test_it_passes_the_source_map_so_the_dropdown_can_follow_the_ticker(self, client, seeded):
        """
        The component owns the source select as well as the suggestions, because
        which sources apply depends on the ticker's exchange. Picking a stored
        company carries its provider across too - re-ingesting a DART company
        under FMP fails on a profile that doesn't exist there.
        """
        async with client as ac:
            response = await ac.get("/commands")
        body = response.text
        assert "fallbacks" in body and "labels" in body
        assert "availableSources()" in body

    async def test_the_ticker_input_is_not_a_select(self, client, seeded):
        """A closed list here would make the page unable to do its main job."""
        async with client as ac:
            response = await ac.get("/commands")
        assert '<input id="ticker" name="ticker"' in response.text

    async def test_results_carry_the_data_source(self, client, seeded):
        companies.insert(seeded, make_company(ticker="998877.KQ", name="Dart Sourced Co", data_source="dart"))
        async with client as ac:
            response = await ac.get("/fragments/company-search", params={"q": "998877"})
        assert response.json()["results"][0]["source"] == "dart"

    async def test_an_fmp_company_reports_fmp(self, client, seeded):
        async with client as ac:
            response = await ac.get("/fragments/company-search", params={"q": "AAPL"})
        assert response.json()["results"][0]["source"] == "fmp"


class TestDeleteStatementsAutocomplete:
    """
    Same component again, on the destructive page - where the suggestions ARE
    the valid universe, since you can only delete what is stored.
    """

    async def test_the_delete_page_renders_the_autocomplete(self, client, seeded):
        async with client as ac:
            response = await ac.get("/delete-statements")
        assert "tickerSearch(" in response.text

    async def test_the_ticker_field_stays_free_text(self, client, seeded):
        """
        A closed list would make an unknown ticker unenterable; the page's own
        "No company found" message is the better answer.
        """
        async with client as ac:
            response = await ac.get("/delete-statements")
        assert '<input id="ticker" name="ticker"' in response.text

    async def test_picking_a_suggestion_re_arms_the_delete_confirmation(self, client, seeded):
        """
        The safety property. Deleting takes two clicks, and `confirming` is
        reset on input - but picking a suggestion sets the value
        programmatically, which fires no input event. Without the change handler
        a second click would delete for a ticker that was never confirmed.
        """
        async with client as ac:
            response = await ac.get("/delete-statements")
        body = response.text
        assert '@input="confirming = false"' in body
        assert '@change="confirming = false"' in body

    async def test_selecting_a_ticker_still_reloads_its_fiscal_dates(self, client, seeded):
        """
        Deleting a range you cannot see would be worse here than anywhere else,
        so the date selects must follow the chosen company.
        """
        async with client as ac:
            response = await ac.get("/delete-statements")
        assert 'hx-trigger="change"' in response.text
        assert "delete-fiscal-dates" in response.text


class TestMetricsCompanySwitcher:
    """
    Same component again, this time as the View Metrics heading. Every tab on
    that page is one company's data, and until this existed changing which
    company meant going back to the list - so the heading itself became the
    picker, and picking navigates rather than filling a field.
    """

    async def test_results_carry_the_company_id(self, client, seeded):
        """The only consumer that needs it: /metrics/{id} is keyed by id, not ticker."""
        async with client as ac:
            response = await ac.get("/fragments/company-search", params={"q": "AAPL"})
        result = response.json()["results"][0]
        assert result["id"] == companies.fetch_from_ticker(seeded, "AAPL").id

    async def test_the_heading_renders_the_switcher(self, client, seeded):
        company = companies.fetch_from_ticker(seeded, "AAPL")
        async with client as ac:
            response = await ac.get(f"/metrics/{company.id}")
        assert response.status_code == 200
        assert "tickerSwitcher(" in response.text

    async def test_it_gets_the_detail_route_with_an_id_placeholder(self, client, seeded):
        """
        The component builds the destination by substituting `__ID__`, so the
        path itself stays url_for's business rather than being hardcoded in JS.
        """
        company = companies.fetch_from_ticker(seeded, "AAPL")
        async with client as ac:
            response = await ac.get(f"/metrics/{company.id}")
        assert "/metrics/__ID__" in response.text

    async def test_the_open_tab_is_kept_in_the_hash(self, client, seeded):
        """
        What makes switching from the heading worth having: land on Valuation
        for one company and the next one opens on Valuation too, instead of
        bouncing back to Trends.
        """
        company = companies.fetch_from_ticker(seeded, "AAPL")
        async with client as ac:
            response = await ac.get(f"/metrics/{company.id}")
        body = response.text
        assert "location.hash.slice(1)" in body
        assert "history.replaceState" in body
        # Every tab key the buttons set must also be one the hash can restore.
        for key in ["trends", "valuation", "metrics", "income", "balance", "cashflow"]:
            assert f'"{key}"' in body
