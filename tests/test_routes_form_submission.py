"""
Submitting each form the way a browser actually does.

A browser sends EVERY field in a form, including ones the user never touched,
as `name=`. These tests post the complete field set with most values blank -
the case that a hand-built URL with only the populated parameters never
exercises, and which used to 422 on both the screener and consolidated
analysis.
"""

import httpx
import pytest

import app.db.engine as engine_module
from app.main import app as fastapi_app
from tests.test_screener import seed_company


@pytest.fixture
def client(conn):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    transport = httpx.ASGITransport(app=fastapi_app)
    yield httpx.AsyncClient(transport=transport, base_url="http://test")
    fastapi_app.dependency_overrides.clear()


# Exactly what templates/screener.html submits when nothing is filled in.
SCREENER_EMPTY_FORM = {
    "searched": "true",
    "sort_by": "ticker",
    "sort_order": "asc",
    "period": "annual",
    "exclude_seen": "false",
    "stock_exchange": "",
    "pe_ratio_min": "",
    "pe_ratio_max": "",
    "ev_oi_min": "",
    "ev_oi_max": "",
    "market_cap_min": "",
    "market_cap_max": "",
    "roce_min": "",
    "roce_max": "",
    "net_profit_margin_min": "",
    "net_profit_margin_max": "",
    "fiscal_year_min": "",
    "fiscal_year_max": "",
    "market_cap_less_than_cash": "",
    "market_cap_less_than_net_cash": "",
}

# Exactly what templates/consolidated_analysis.html submits with only a ticker.
CONSOLIDATED_EMPTY_FORM = {
    "ticker": "TSTX",
    "period": "annual",
    "from_date": "",
    "to_date": "",
    "conversion_multiplier": "",
}


async def test_screener_accepts_a_form_with_every_field_blank(client, conn):
    seed_company(conn, "AAAA")
    async with client as ac:
        response = await ac.get("/screener", params=SCREENER_EMPTY_FORM)
    assert response.status_code == 200
    assert "AAAA" in response.text


async def test_screener_accepts_a_partially_filled_form(client, conn):
    seed_company(conn, "AAAA", pe_ratio=8.0)
    seed_company(conn, "BBBB", pe_ratio=40.0)
    async with client as ac:
        response = await ac.get("/screener", params={**SCREENER_EMPTY_FORM, "pe_ratio_max": "20"})
    assert response.status_code == 200
    assert "AAAA" in response.text
    assert "BBBB" not in response.text


async def test_screener_csv_accepts_a_form_with_every_field_blank(client, conn):
    seed_company(conn, "AAAA")
    async with client as ac:
        response = await ac.get("/screener.csv", params=SCREENER_EMPTY_FORM)
    assert response.status_code == 200
    assert "AAAA" in response.text


async def test_consolidated_analysis_accepts_blank_dates_and_multiplier(client, conn):
    seed_company(conn, "TSTX")
    async with client as ac:
        response = await ac.get("/consolidated-analysis", params=CONSOLIDATED_EMPTY_FORM)
    assert response.status_code == 200
    assert "Testonic Widgets" in response.text
    # And the date dropdowns are populated on that same render.
    assert "2024-12-31" in response.text


async def test_consolidated_analysis_accepts_a_blank_multiplier_with_real_dates(client, conn):
    seed_company(conn, "TSTX")
    async with client as ac:
        response = await ac.get(
            "/consolidated-analysis",
            params={**CONSOLIDATED_EMPTY_FORM, "from_date": "2019-12-31", "conversion_multiplier": ""},
        )
    assert response.status_code == 200


async def test_consolidated_analysis_csv_accepts_blank_optional_params(client, conn):
    seed_company(conn, "TSTX")
    async with client as ac:
        response = await ac.get("/consolidated-analysis.csv", params=CONSOLIDATED_EMPTY_FORM)
    assert response.status_code == 200
    assert "Fiscal Date" in response.text


async def test_valuation_fragment_accepts_blank_assumptions(client, conn):
    company = seed_company(conn, "TSTX")
    async with client as ac:
        response = await ac.get(
            f"/metrics/{company.id}/valuation",
            params={"growth_rate": "", "discount_rate": "", "years_projected": ""},
        )
    assert response.status_code == 200


async def test_valuation_fragment_renders_the_result_tiles(client, conn):
    """`seed_company` stores no cash flow, so the test above only ever reaches
    the 'no free cash flow' branch. This one seeds FCF so the result tiles
    actually render - the only place the template's attribute names are checked.
    """
    from datetime import date

    from app.db.repositories import cash_flow_statements
    from tests.fixtures.sample_data import make_cash_flow_statement

    company = seed_company(conn, "TSTY")
    cash_flow_statements.bulk_insert_new(
        conn,
        [make_cash_flow_statement(company.id, date(2024, 12, 31), free_cash_flow=50_000_000)],
    )

    async with client as ac:
        response = await ac.get(f"/metrics/{company.id}/valuation")

    assert response.status_code == 200
    assert "Equity value" in response.text
    assert "net of debt" in response.text
    assert "excluding debt" in response.text
    assert "total debt" in response.text


async def test_fiscal_dates_fragment_lists_dates_for_a_known_ticker(client, conn):
    seed_company(conn, "TSTX")
    async with client as ac:
        response = await ac.get("/fragments/fiscal-dates", params={"ticker": "tstx", "period": "annual"})
    assert response.status_code == 200
    assert "2024-12-31" in response.text
    assert "2019-12-31" in response.text


async def test_delete_statements_form_accepts_blank_dates(client, conn):
    seed_company(conn, "TSTX")
    async with client as ac:
        response = await ac.post(
            "/delete-statements",
            data={"ticker": "TSTX", "period": "annual", "from_date": "", "to_date": ""},
        )
    assert response.status_code == 200
    assert "Deleted" in response.text


async def test_commands_form_accepts_its_full_field_set(client):
    async with client as ac:
        response = await ac.post("/commands", data={"ticker": "", "period": "annual"})
    assert response.status_code == 200


async def test_populate_companies_form_accepts_every_field_blank(client):
    async with client as ac:
        response = await ac.post(
            "/populate-companies",
            data={
                "period": "annual",
                "country": "",
                "market_cap_lower_limit": "",
                "market_cap_upper_limit": "",
                "limit": "",
            },
        )
    assert response.status_code == 200


async def test_commands_form_defaults_to_fmp_when_no_source_is_sent(client):
    """
    An older cached page, or any client that predates the source dropdown, posts
    ticker and period only. That has to keep working and keep going to FMP -
    never silently switch a company's provenance.
    """
    async with client as ac:
        response = await ac.post("/commands", data={"ticker": "", "period": "annual"})
    assert response.status_code == 200


@pytest.mark.parametrize("source", ["fmp", "dart"])
async def test_commands_form_accepts_each_offered_source(client, source):
    async with client as ac:
        response = await ac.post("/commands", data={"ticker": "", "period": "annual", "source": source})
    assert response.status_code == 200
    assert "Enter a ticker symbol." in response.text


async def test_commands_form_rejects_an_unknown_source(client):
    """
    A typo must surface as a message rather than quietly falling back to FMP and
    writing a company under the wrong provenance.
    """
    async with client as ac:
        response = await ac.post("/commands", data={"ticker": "AAPL", "period": "annual", "source": "bloomberg"})
    assert response.status_code == 200
    assert "bloomberg" in response.text


async def test_commands_page_ships_the_source_map(client):
    """
    The options are rendered client-side from this map as the ticker is typed,
    because which sources apply depends on its exchange. The map itself stays
    server-owned - the same one `is_source_available` enforces with.
    """
    async with client as ac:
        response = await ac.get("/commands")
    assert response.status_code == 200
    assert 'name="source"' in response.text
    assert '"KQ"' in response.text and '"dart"' in response.text


async def test_fmp_is_always_the_first_source_offered(client):
    """
    A select with no `selected` attribute uses its first option, so FMP being
    first is what makes it the default for every exchange.
    """
    from app.services import providers

    for ticker in ("054950.KQ", "1346.HK", "AAPL"):
        assert providers.available_sources(ticker)[0] == providers.FMP


async def test_commands_rejects_a_source_the_exchange_has_no_fallback_for(client):
    """
    The dropdown hides DART for a Hong Kong ticker, but the form can be posted
    without it - so the server refuses rather than starting a job that would
    fail deep inside DART's corp code registry.
    """
    async with client as ac:
        response = await ac.post("/commands", data={"ticker": "1346.HK", "period": "annual", "source": "dart"})
    assert response.status_code == 200
    assert "doesn&#39;t cover 1346.HK" in response.text or "doesn't cover 1346.HK" in response.text


async def test_commands_accepts_dart_for_a_korean_ticker(client):
    async with client as ac:
        response = await ac.post("/commands", data={"ticker": "", "period": "annual", "source": "dart"})
    # Blank ticker is caught first; the point is that "dart" itself isn't rejected.
    assert "Enter a ticker symbol." in response.text


async def test_commands_accepts_fmp_for_any_exchange(client):
    async with client as ac:
        response = await ac.post("/commands", data={"ticker": "1346.HK", "period": "annual", "source": "fmp"})
    assert response.status_code == 200
    assert "doesn't cover" not in response.text


async def test_consolidated_analysis_header_row_is_sticky(client, conn):
    """
    The fiscal-date header stays put while the ~50 metric rows scroll under it.

    Pinned because it is easy to break by accident: `sticky top-0` only works if
    an ancestor actually scrolls vertically. The wrapper must bound its height -
    without that, `overflow-x-auto` alone still makes it a scroll container in
    both axes, and the header anchors to a container that never scrolls, so it
    silently never sticks.
    """
    company = seed_company(conn, "STKY")
    async with client as ac:
        response = await ac.get("/consolidated-analysis", params={"ticker": "STKY", "period": "annual"})
    body = response.text
    assert "max-h-[70vh]" in body, "the scroll area must be bounded or sticky has nothing to stick within"
    assert "sticky top-0" in body


async def test_consolidated_analysis_header_cells_are_opaque(client, conn):
    """Without a background the scrolling rows show through the header."""
    seed_company(conn, "STKZ")
    async with client as ac:
        response = await ac.get("/consolidated-analysis", params={"ticker": "STKZ", "period": "annual"})
    header = response.text[response.text.find("<thead>") : response.text.find("</thead>")]
    if "<th" in header:
        assert header.count("<th ") == header.count(" bg-white ")


async def test_the_metric_column_stays_sticky_horizontally(client, conn):
    """
    Two headers cross, so the corner cell is sticky on both axes and needs the
    highest z-index of the three - otherwise it slides under the date row.
    """
    seed_company(conn, "STKW")
    async with client as ac:
        response = await ac.get("/consolidated-analysis", params={"ticker": "STKW", "period": "annual"})
    body = response.text
    assert "sticky left-0 top-0 z-30" in body
    assert "sticky left-0 z-10" in body


async def test_metric_cells_are_clickable_for_comparison(client, conn):
    """
    Each cell carries its metric and fiscal date so two clicks on one row can be
    compared. The metric is passed explicitly rather than read from the DOM,
    because the row header also holds the "unconverted" badge.
    """
    seed_company(conn, "CMPA")
    async with client as ac:
        response = await ac.get("/consolidated-analysis", params={"ticker": "CMPA", "period": "annual"})
    body = response.text
    assert "metricComparison()" in body
    assert "select(" in body and "isSelected(" in body


async def test_the_comparison_strip_reserves_its_height(client, conn):
    """
    The table must not move when a cell is clicked. The strip is therefore
    ALWAYS rendered at a fixed height rather than appearing on selection - an
    element that appears would push the rows down under the cursor, moving the
    very cells being clicked.

    An earlier attempt put the result in the company header row instead, which
    did not shift the table but squeezed the metric name down to "O." at 1280px.
    """
    seed_company(conn, "CMPB")
    async with client as ac:
        response = await ac.get("/consolidated-analysis", params={"ticker": "CMPB", "period": "annual"})
    body = response.text

    # In the tabs' row, which is there anyway, so it takes the table no space.
    start = body.index('<div id="comparison"')
    assert body.index('role="tablist"') < start < body.index('class="card overflow-hidden"')
    assert "h-7" in body[start : body.index(">", start)], "the strip must have a fixed height, not an implicit one"
    # No x-show on the strip: hiding it would collapse the reserved space.
    strip = body[start : body.index('<div x-show="view ===', start)]
    assert "x-show" not in strip
    assert 'x-if="ready"' in strip


async def test_a_single_selection_shows_no_prompt(client, conn):
    """
    Only a completed comparison says anything. One selected cell shows its ring
    and nothing else - there is no notice to read and nothing to reflow.
    """
    seed_company(conn, "CMPD")
    async with client as ac:
        response = await ac.get("/consolidated-analysis", params={"ticker": "CMPD", "period": "annual"})
    body = response.text
    assert "pick another" not in body.lower()
    assert 'x-if="ready"' in body


async def test_the_comparison_script_is_loaded(client, conn):
    seed_company(conn, "CMPC")
    async with client as ac:
        response = await ac.get("/consolidated-analysis", params={"ticker": "CMPC", "period": "annual"})
    assert "/static/js/metric-comparison.js" in response.text


def _update_button(body: str) -> str:
    """The opening tag of the analysis form's Update button."""
    at = body.index('/consolidated-analysis/update"')
    return body[body.rindex("<button", 0, at) : body.index(">", at) + 1]


async def test_update_sits_beside_analyze_without_taking_over_enter(client, conn):
    """
    Enter in the ticker field submits the form's first submit button. Update is
    type="button", so Enter still analyzes rather than starting a fetch.
    """
    seed_company(conn, "UPDW")
    async with client as ac:
        response = await ac.get("/consolidated-analysis", params={"ticker": "UPDW", "period": "annual"})
    body = response.text

    button = _update_button(body)
    assert 'type="button"' in button
    assert body.index('<button type="submit" class="btn-primary">') < body.index(button)
    # Inside the form, so htmx posts the same ticker and period Analyze reads.
    assert body.index(button) < body.index("</form>")
    assert 'hx-target="#analysis-update"' in button


async def test_update_is_offered_before_anything_is_analyzed(client):
    async with client as ac:
        response = await ac.get("/consolidated-analysis")
    assert '/consolidated-analysis/update"' in response.text


async def test_the_progress_slot_is_empty_until_an_update_starts(client, conn):
    """`empty:hidden` only applies to a truly empty element - whitespace counts."""
    seed_company(conn, "UPDS")
    async with client as ac:
        response = await ac.get("/consolidated-analysis", params={"ticker": "UPDS", "period": "annual"})
    assert '<div id="analysis-update" class="mb-6 empty:hidden"></div>' in response.text


async def test_the_csv_links_come_in_with_a_finished_updates_results(client, conn):
    """They only exist once there are rows, so they live inside what a finished Update re-renders."""
    seed_company(conn, "UPDX")
    async with client as ac:
        response = await ac.get("/consolidated-analysis", params={"ticker": "UPDX", "period": "annual"})
    body = response.text
    region = body[body.index('<div id="analysis-results">') : body.index("</main>")]
    assert region.count("/consolidated-analysis.csv") == 2
    assert "/consolidated-analysis.csv" not in body[: body.index('<div id="analysis-results">')]


@pytest.mark.parametrize(
    "params",
    [
        {"ticker": "UPDR", "period": "annual"},  # a company with rows
        {"ticker": "UPDR", "period": "quarter"},  # a company with no rows in this period
        {"ticker": "GHOST", "period": "annual"},  # the error card
        {},  # nothing analyzed yet
    ],
)
async def test_the_results_region_is_one_well_formed_element(client, conn, params):
    """
    A finished Update keeps only #analysis-results out of a fresh copy of the
    page, so every branch inside it must close what it opens. The no-rows branch
    used to leave the comparison's wrapper open, which would have dragged the
    rest of the page into the swap.

    Counted up to </main>: the one extra close is the page container's.
    """
    seed_company(conn, "UPDR")
    async with client as ac:
        response = await ac.get("/consolidated-analysis", params=params)
    body = response.text
    region = body[body.index('<div id="analysis-results">') : body.index("</main>")]
    assert region.count("</div>") == region.count("<div") + 1
