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
