"""
End-to-end tests for the write-heavy routes (Execute Commands, Populate
Companies, Delete Statements, and Consolidated Analysis' Update).

These drive the real ASGI app, but every FMP call is respx-mocked and the DB
dependency is overridden to the throwaway test connection - so no network and
no writes outside `financial_analysis_test`.
"""

import asyncio
import contextlib

import httpx
import pytest
import respx

import app.db.engine as engine_module
from app.db.repositories import companies, income_statements
from app.main import app as fastapi_app
from app.services import jobs, providers
from tests.fixtures.sample_data import make_company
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
# Consolidated Analysis - Update
# --------------------------------------------------------------------------


class StubProvider:
    """One new 2025 income statement and nothing else, for tests that replace the provider."""

    async def get_company_profile(self, ticker):
        return None

    async def get_income_statements(self, ticker, period):
        return [income_row("2025-12-31")]

    async def get_balance_sheets(self, ticker, period):
        return []

    async def get_cash_flow_statements(self, ticker, period):
        return []

    async def get_key_metrics(self, ticker, period):
        return []

    async def get_advanced_dcf(self, ticker):
        return []


def use_provider(monkeypatch, provider) -> list[str]:
    """Serve every source from `provider`, returning the list of sources that were opened."""
    opened = []

    @contextlib.asynccontextmanager
    async def open_provider(source=providers.FMP):
        opened.append(source)
        yield provider

    monkeypatch.setattr(providers, "open_provider", open_provider)
    return opened


@respx.mock
async def test_update_stores_the_fiscal_dates_an_analysis_is_missing(client, conn):
    """The case the button exists for: the latest year hasn't been fetched yet."""
    from tests.test_screener import seed_company

    company = seed_company(conn, "UPDA")  # 2019 and 2024 stored
    mock_fmp(
        income=[income_row("2019-12-31"), income_row("2024-12-31"), income_row("2025-12-31")],
        balance=[balance_row("2019-12-31"), balance_row("2024-12-31"), balance_row("2025-12-31")],
        metrics=[metrics_row("2019-12-31"), metrics_row("2024-12-31"), metrics_row("2025-12-31")],
    )

    async with client as ac:
        response = await ac.post("/consolidated-analysis/update", data={"ticker": " upda ", "period": "annual"})
        assert response.status_code == 200
        job = jobs.registry.recent(1)[0]
        # Polls the analysis page's own route, not Execute Commands' - that is
        # what lets the finished card refresh the analysis.
        assert f'/consolidated-analysis/update/{job.id}"' in response.text
        assert 'hx-trigger="every 1s"' in response.text

        await wait_for_job(ac, job.id)

    assert job.state == jobs.JobState.SUCCEEDED, job.error
    assert job.title == "Update UPDA (annual, fmp)"
    # Only 2025 is new, and seed_company stores no cash flows to compare against.
    assert job.summary["total"] == 3
    stored = income_statements.fetch_all_for_company_and_period(conn, company.id, "annual")
    assert [s.fiscal_date.year for s in stored] == [2019, 2024, 2025]


async def test_update_fetches_from_the_source_the_company_was_added_with(client, conn, monkeypatch):
    """
    A DART company updated through FMP would fail on a profile FMP doesn't have,
    so the source is read off the company rather than defaulting to FMP.
    """
    companies.insert(
        conn, make_company(ticker="054950.KQ", name="JVM", stock_exchange_short_name="KQ", data_source="dart")
    )
    opened = use_provider(monkeypatch, StubProvider())

    async with client as ac:
        await ac.post("/consolidated-analysis/update", data={"ticker": "054950.KQ", "period": "annual"})
        job = await wait_for_job(ac, jobs.registry.recent(1)[0].id)

    assert opened == [providers.DART]
    assert job.state == jobs.JobState.SUCCEEDED, job.error
    assert job.title == "Update 054950.KQ (annual, dart)"
    assert job.summary["income_statements"] == 1


async def test_update_is_scoped_to_the_period_in_the_form(client, conn, monkeypatch):
    from tests.test_screener import seed_company

    company = seed_company(conn, "UPDQ")
    use_provider(monkeypatch, StubProvider())

    async with client as ac:
        await ac.post("/consolidated-analysis/update", data={"ticker": "UPDQ", "period": "quarter"})
        job = await wait_for_job(ac, jobs.registry.recent(1)[0].id)

    assert job.state == jobs.JobState.SUCCEEDED, job.error
    quarterly = income_statements.fetch_all_for_company_and_period(conn, company.id, "quarter")
    assert [s.fiscal_date.year for s in quarterly] == [2025]
    assert len(income_statements.fetch_all_for_company_and_period(conn, company.id, "annual")) == 2


async def test_update_refuses_a_ticker_that_is_not_stored(client, conn):
    """Adding a company means choosing its source, which is Execute Commands' job."""
    before = jobs.registry.recent(1)
    async with client as ac:
        response = await ac.post("/consolidated-analysis/update", data={"ticker": "GHOST", "period": "annual"})

    assert response.status_code == 200
    assert "No company found with ticker" in response.text
    assert "Execute Commands" in response.text
    assert 'hx-trigger="every 1s"' not in response.text
    assert jobs.registry.recent(1) == before
    assert companies.fetch_from_ticker(conn, "GHOST") is None


async def test_update_rejects_a_blank_ticker(client):
    async with client as ac:
        response = await ac.post("/consolidated-analysis/update", data={"ticker": "  ", "period": "annual"})
    assert "Enter a ticker symbol." in response.text


async def test_a_second_click_shows_the_running_update_instead_of_starting_another(client, conn, monkeypatch):
    """
    Both runs would find the same dates missing, and whichever inserted second
    would fail on the unique key - reporting a failure for data that was stored.
    """
    from tests.test_screener import seed_company

    company = seed_company(conn, "UPDB")
    release = asyncio.Event()

    class SlowProvider(StubProvider):
        async def get_income_statements(self, ticker, period):
            await release.wait()
            return await super().get_income_statements(ticker, period)

    opened = use_provider(monkeypatch, SlowProvider())

    async with client as ac:
        try:
            await ac.post("/consolidated-analysis/update", data={"ticker": "UPDB", "period": "annual"})
            job = jobs.registry.recent(1)[0]

            second = await ac.post("/consolidated-analysis/update", data={"ticker": "updb", "period": "annual"})
            assert jobs.registry.recent(1)[0] is job
            assert f'/consolidated-analysis/update/{job.id}"' in second.text
        finally:
            release.set()
        await wait_for_job(ac, job.id)

    assert opened == [providers.FMP]
    assert job.state == jobs.JobState.SUCCEEDED, job.error
    assert len(income_statements.fetch_all_for_company_and_period(conn, company.id, "annual")) == 3


async def test_a_finished_update_does_not_block_the_next_one(client, conn, monkeypatch):
    from tests.test_screener import seed_company

    seed_company(conn, "UPDC")
    use_provider(monkeypatch, StubProvider())

    async with client as ac:
        await ac.post("/consolidated-analysis/update", data={"ticker": "UPDC", "period": "annual"})
        first = await wait_for_job(ac, jobs.registry.recent(1)[0].id)

        await ac.post("/consolidated-analysis/update", data={"ticker": "UPDC", "period": "annual"})
        second = await wait_for_job(ac, jobs.registry.recent(1)[0].id)

    assert second is not first
    assert second.state == jobs.JobState.SUCCEEDED, second.error
    assert second.summary["total"] == 0  # the first run already stored 2025


def finished_job(state, summary):
    job = jobs.registry.create("Update TSTX (annual, fmp)", total=1)
    job.summary = summary
    job.finish(state)
    return job


@pytest.mark.parametrize(
    ("state", "summary", "refreshes"),
    [
        (jobs.JobState.SUCCEEDED, {"total": 3}, True),
        (jobs.JobState.SUCCEEDED, {"total": 0}, False),
        (jobs.JobState.FAILED, {}, False),
    ],
)
async def test_the_finished_card_refreshes_the_analysis_only_when_something_was_stored(
    client, state, summary, refreshes
):
    """
    "Already up to date" and a failure leave the page alone - including any
    cells clicked for a comparison while the fetch ran.
    """
    job = finished_job(state, summary)
    async with client as ac:
        response = await ac.get(f"/consolidated-analysis/update/{job.id}")

    body = response.text
    assert 'hx-trigger="every 1s"' not in body
    assert ('hx-select="#analysis-results"' in body) is refreshes
    assert ("/fragments/fiscal-dates" in body) is refreshes


async def test_the_refresh_keeps_whatever_the_form_holds(client):
    """
    The date options follow the form, not the URL - re-rendering them from the
    page would undo a ticker or date range changed while the fetch ran.
    """
    job = finished_job(jobs.JobState.SUCCEEDED, {"total": 1})
    async with client as ac:
        response = await ac.get(f"/consolidated-analysis/update/{job.id}")

    assert 'hx-include="#ticker, #period, #from_date, #to_date"' in response.text
    # The CSV links are inside the results it re-renders; nothing else needs bringing in.
    assert "hx-select-oob" not in response.text


async def test_execute_commands_card_for_the_same_job_never_refreshes_anything(client):
    """The refresh belongs to the analysis page's card; the shared one is unchanged."""
    job = finished_job(jobs.JobState.SUCCEEDED, {"total": 3})
    async with client as ac:
        response = await ac.get(f"/jobs/{job.id}")

    assert "Completed" in response.text
    assert "hx-select" not in response.text


async def test_update_progress_for_an_unknown_job_is_a_friendly_message(client):
    async with client as ac:
        response = await ac.get("/consolidated-analysis/update/doesnotexist")
    assert response.status_code == 200
    assert "no longer available" in response.text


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
