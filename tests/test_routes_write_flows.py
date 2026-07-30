"""
End-to-end tests for the write-heavy routes (Execute Commands, Populate
Companies, Delete Statements).

These drive the real ASGI app, but every FMP call is respx-mocked and the DB
dependency is overridden to the throwaway test connection - so no network and
no writes outside `financial_analysis_test`.
"""

import asyncio

import httpx
import pytest
import respx

import app.db.engine as engine_module
from app.db.repositories import companies, income_statements
from app.main import app as fastapi_app
from app.services import jobs
from tests.test_ingestion import balance_row, cash_flow_row, income_row, metrics_row, mock_fmp


@pytest.fixture
def client(conn, monkeypatch):
    """ASGI client whose DB dependency and background workers both use `conn`."""
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn

    class _SingleConnectionEngine:
        """Background workers call get_engine().connect() - hand them the test connection."""

        @staticmethod
        def connect():
            class _Ctx:
                def __enter__(self):
                    return conn

                def __exit__(self, *exc):
                    return False

            return _Ctx()

    monkeypatch.setattr("app.routers.commands.get_engine", lambda: _SingleConnectionEngine)
    monkeypatch.setattr("app.routers.populate_companies.get_engine", lambda: _SingleConnectionEngine, raising=False)

    transport = httpx.ASGITransport(app=fastapi_app)
    yield httpx.AsyncClient(transport=transport, base_url="http://test")
    fastapi_app.dependency_overrides.clear()


async def wait_for_job(client, job_id, timeout=5.0):
    """Poll the progress fragment the way the browser does, until terminal."""
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        job = jobs.registry.get(job_id)
        if job and job.is_terminal:
            return job
        await asyncio.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish within {timeout}s")


@respx.mock
async def test_execute_commands_ingests_and_reports_progress(client, conn):
    mock_fmp(
        income=[income_row("2023-12-31"), income_row("2024-12-31")],
        balance=[balance_row("2023-12-31")],
        cash_flow=[cash_flow_row("2023-12-31")],
        metrics=[metrics_row("2023-12-31")],
        dcf=[{"year": "2023", "wacc": 0.08}],
    )

    async with client as ac:
        response = await ac.post("/commands", data={"ticker": "tstx", "period": "annual"})
        assert response.status_code == 200
        assert 'hx-trigger="every 1s"' in response.text  # polls while running

        job_id = jobs.registry.recent(1)[0].id
        job = await wait_for_job(ac, job_id)

        assert job.state == jobs.JobState.SUCCEEDED
        assert job.summary["income_statements"] == 2

        fragment = await ac.get(f"/jobs/{job_id}")
        assert fragment.status_code == 200
        # Terminal fragment must NOT poll again.
        assert 'hx-trigger="every 1s"' not in fragment.text
        assert "Completed" in fragment.text

    company = companies.fetch_from_ticker(conn, "TSTX")
    assert company is not None
    assert len(income_statements.fetch_all_for_company_and_period(conn, company.id, "annual")) == 2


@respx.mock
async def test_execute_commands_reports_a_failed_job(client, conn):
    mock_fmp(profile=None)

    async with client as ac:
        await ac.post("/commands", data={"ticker": "NOPE", "period": "annual"})
        job = await wait_for_job(ac, jobs.registry.recent(1)[0].id)

        assert job.state == jobs.JobState.FAILED
        fragment = await ac.get(f"/jobs/{job.id}")
        assert "Failed" in fragment.text
        assert 'hx-trigger="every 1s"' not in fragment.text

    assert companies.fetch_from_ticker(conn, "NOPE") is None


async def test_execute_commands_rejects_a_blank_ticker(client):
    async with client as ac:
        response = await ac.post("/commands", data={"ticker": "   ", "period": "annual"})
    assert response.status_code == 200
    assert "Enter a ticker symbol." in response.text


async def test_unknown_job_id_renders_a_friendly_message(client):
    async with client as ac:
        response = await ac.get("/jobs/doesnotexist")
    assert response.status_code == 200
    assert "no longer available" in response.text


# --------------------------------------------------------------------------
# Populate Companies (bulk)
# --------------------------------------------------------------------------


@respx.mock
async def test_populate_companies_ingests_every_new_ticker(client, conn):
    mock_fmp(
        screener=[{"symbol": "AAA"}, {"symbol": "BBB"}, {"symbol": "ETF9", "isEtf": True}],
        income=[income_row("2024-12-31")],
        balance=[balance_row("2024-12-31")],
        cash_flow=[cash_flow_row("2024-12-31")],
        metrics=[metrics_row("2024-12-31")],
    )

    async with client as ac:
        await ac.post("/populate-companies", data={"period": "annual", "limit": "10"})
        job = await wait_for_job(ac, jobs.registry.recent(1)[0].id)

    assert job.state == jobs.JobState.SUCCEEDED
    assert job.summary["new_tickers"] == 2
    assert job.summary["skipped_etf_fund"] == 1
    assert job.summary["processed"] == 2
    assert job.summary["failed"] == 0
    assert job.completed == job.total == 2

    assert companies.fetch_from_ticker(conn, "AAA") is not None
    assert companies.fetch_from_ticker(conn, "BBB") is not None
    assert companies.fetch_from_ticker(conn, "ETF9") is None


@respx.mock
async def test_populate_companies_continues_past_a_failing_ticker(client, conn):
    """One bad ticker must not abort the batch (matches the original's per-ticker continue)."""
    # Registered before mock_fmp so this more specific route matches first:
    # BAD has no profile, GOOD falls through to the ticker-echoing default.
    respx.get(url__regex=r".*/api/v3/profile/BAD.*").mock(return_value=httpx.Response(200, json=[]))
    mock_fmp(
        screener=[{"symbol": "GOOD"}, {"symbol": "BAD"}],
        income=[income_row("2024-12-31")],
        balance=[balance_row("2024-12-31")],
        cash_flow=[cash_flow_row("2024-12-31")],
        metrics=[metrics_row("2024-12-31")],
    )

    async with client as ac:
        await ac.post("/populate-companies", data={"period": "annual"})
        job = await wait_for_job(ac, jobs.registry.recent(1)[0].id)

    assert job.state == jobs.JobState.SUCCEEDED
    assert job.summary["processed"] == 1
    assert job.summary["failed"] == 1
    assert companies.fetch_from_ticker(conn, "GOOD") is not None


async def test_populate_companies_rejects_inverted_market_cap_range(client):
    async with client as ac:
        response = await ac.post(
            "/populate-companies",
            data={"period": "annual", "market_cap_lower_limit": "100", "market_cap_upper_limit": "50"},
        )
    assert "lower limit must be less than the upper limit" in response.text


@respx.mock
async def test_populate_companies_handles_an_empty_screener_result(client):
    mock_fmp(screener=[])
    async with client as ac:
        await ac.post("/populate-companies", data={"period": "annual"})
        job = await wait_for_job(ac, jobs.registry.recent(1)[0].id)
    assert job.state == jobs.JobState.SUCCEEDED
    assert "Nothing new to populate." in [e.message for e in job.events]


# --------------------------------------------------------------------------
# Delete Statements
# --------------------------------------------------------------------------


async def test_delete_statements_removes_only_the_requested_range(client, conn):
    from datetime import date

    from tests.test_screener import seed_company

    company = seed_company(conn, "DELX", years=(2019, 2024))
    assert len(income_statements.fetch_all_for_company(conn, company.id)) == 2

    async with client as ac:
        response = await ac.post(
            "/delete-statements",
            data={"ticker": "DELX", "period": "annual", "from_date": "2019-01-01", "to_date": "2019-12-31"},
        )

    assert response.status_code == 200
    # seed_company writes income + balance + metrics (no cash flows), so one
    # fiscal date is 3 rows.
    assert "Deleted 3 record(s)" in response.text
    assert "0 cash flow statements" in response.text

    remaining = income_statements.fetch_all_for_company(conn, company.id)
    assert [s.fiscal_date for s in remaining] == [date(2024, 12, 31)]
    assert companies.fetch_from_ticker(conn, "DELX") is not None  # company row kept


async def test_delete_statements_with_no_range_clears_the_period(client, conn):
    from tests.test_screener import seed_company

    company = seed_company(conn, "DELY")
    async with client as ac:
        response = await ac.post("/delete-statements", data={"ticker": "DELY", "period": "annual"})

    # 2 fiscal dates x (income + balance + metrics) = 6
    assert "Deleted 6 record(s)" in response.text
    assert income_statements.fetch_all_for_company(conn, company.id) == []


async def test_delete_statements_rejects_an_inverted_date_range(client, conn):
    from tests.test_screener import seed_company

    company = seed_company(conn, "DELZ")
    async with client as ac:
        response = await ac.post(
            "/delete-statements",
            data={"ticker": "DELZ", "period": "annual", "from_date": "2024-12-31", "to_date": "2019-12-31"},
        )

    assert "must be on or before" in response.text
    assert len(income_statements.fetch_all_for_company(conn, company.id)) == 2  # nothing deleted


async def test_delete_statements_unknown_ticker_reports_an_error(client):
    async with client as ac:
        response = await ac.post("/delete-statements", data={"ticker": "GHOST", "period": "annual"})
    # Jinja autoescapes the quotes around the ticker.
    assert "No company found with ticker" in response.text
    assert "GHOST" in response.text


async def test_delete_statements_date_fragment_lists_stored_dates(client, conn):
    from tests.test_screener import seed_company

    seed_company(conn, "DELF")
    async with client as ac:
        response = await ac.get("/fragments/delete-fiscal-dates", params={"ticker": "DELF", "period": "annual"})

    assert "2024-12-31" in response.text
    assert "2019-12-31" in response.text


# --------------------------------------------------------------------------
# Cross-origin protection
# --------------------------------------------------------------------------


async def test_cross_origin_post_is_rejected(client):
    """A malicious page shouldn't be able to trigger a delete against localhost."""
    async with client as ac:
        response = await ac.post(
            "/delete-statements",
            data={"ticker": "ANY", "period": "annual"},
            headers={"Origin": "https://evil.example"},
        )
    assert response.status_code == 403
    assert "Cross-origin" in response.text


async def test_same_origin_post_is_allowed(client, conn):
    from tests.test_screener import seed_company

    seed_company(conn, "SAMEO")
    async with client as ac:
        response = await ac.post(
            "/delete-statements",
            data={"ticker": "SAMEO", "period": "annual"},
            headers={"Origin": "http://test", "Host": "test"},
        )
    assert response.status_code == 200


async def test_safe_methods_are_never_blocked(client):
    async with client as ac:
        response = await ac.get("/screener", headers={"Origin": "https://evil.example"})
    assert response.status_code == 200
