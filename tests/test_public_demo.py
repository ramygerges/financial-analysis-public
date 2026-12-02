"""
The demo at a public URL (app/public_demo.py, app/demo_prices.py,
app/demo_seed.reset): nothing a visitor does costs money or reaches a provider,
real stocks are priced from the frozen snapshot, writes are limited, the
database goes back to the seed, and the tour links to pages that work.
"""

import asyncio
from datetime import date, timedelta

import httpx
import pytest
import respx
import sqlalchemy as sa
from pydantic import ValidationError

from app import demo_prices, demo_seed, public_demo
from app.config import Settings, get_settings
from app.db import engine as engine_module
from app.db.repositories import analyses, companies
from app.db.tables import companies as companies_table
from app.main import app as fastapi_app
from app.services.yahoo_client import YahooClient, YahooError
from tests.fixtures.sample_data import make_company


def _demo(monkeypatch, public: bool):
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("PUBLIC_DEMO", "true" if public else "false")
    monkeypatch.setenv("DEMO_RESET_HOURS", "24")
    get_settings.cache_clear()


@pytest.fixture
def public(monkeypatch):
    _demo(monkeypatch, public=True)
    yield
    get_settings.cache_clear()


@pytest.fixture
def private_demo(monkeypatch):
    """The Docker demo on someone's own machine: DEMO_MODE alone."""
    _demo(monkeypatch, public=False)
    yield
    get_settings.cache_clear()


@pytest.fixture
def client(conn):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def seeded(public, conn):
    """A demo database as a fresh start, or a reset, leaves it."""
    demo_seed.reset(conn)


@pytest.fixture
def no_network():
    """Any request leaving the app is caught here, and answered with an error."""
    with respx.mock(assert_all_called=False) as router:
        yield router.route().respond(500)


class TestSettings:
    def test_the_public_demo_needs_the_demo(self):
        db = dict(db_host="h", db_user="u", db_password="p", db_name="n")
        with pytest.raises(ValidationError, match="PUBLIC_DEMO needs DEMO_MODE"):
            Settings(public_demo=True, demo_mode=False, **db)
        with pytest.raises(ValidationError, match="DEMO_RESET_HOURS"):
            Settings(demo_mode=True, demo_reset_hours=0, **db)


class TestWhatIsSwitchedOff:
    @pytest.mark.parametrize("path, tool", [
        ("/commands", "Execute Commands"),
        ("/populate-companies", "Populate Companies"),
        ("/delete-statements", "Delete Statements"),
    ])
    async def test_a_fetching_tool_says_what_it_does_instead_of_offering_its_form(self, public, client, path, tool):
        async with client as ac:
            page = await ac.get(path)
            run = await ac.post(path, data={"ticker": "AAPL"})
        assert page.status_code == 200
        assert f"<h1 class=\"text-2xl font-semibold tracking-tight\">{tool}</h1>" in page.text
        assert "switched off in the public demo" in page.text
        assert "hx-post" not in page.text
        assert run.status_code == 403 and run.json()["detail"] == public_demo.FETCHING_OFF

    async def test_the_tools_requests_are_refused_too(self, public, client):
        async with client as ac:
            job = await ac.get("/jobs/abc")
            dates = await ac.get("/fragments/delete-fiscal-dates?ticker=CBLT")
        assert job.status_code == dates.status_code == 403

    async def test_updating_a_company_says_why_it_cannot(self, public, client):
        async with client as ac:
            update = await ac.post("/consolidated-analysis/update", data={"ticker": "CBLT"})
        assert update.status_code == 200
        assert "switched off in the public demo" in update.text

    @pytest.mark.parametrize("path", [
        "/analyses/questions/1/claude",
        "/analyses/sections/1/claude",
        "/analyses/headings/1/claude",
        "/analyses/claude/run-1/stop",
    ])
    async def test_claude_says_it_is_off_where_the_button_shows_its_errors(self, public, client, path):
        async with client as ac:
            refused = await ac.post(path)
        assert refused.status_code == 403
        assert refused.json()["detail"] == public_demo.CLAUDE_OFF

    async def test_no_api_explorer(self, public, client):
        async with client as ac:
            statuses = [(await ac.get(path)).status_code for path in ("/docs", "/redoc", "/openapi.json")]
        assert statuses == [404, 404, 404]

    async def test_on_someones_own_copy_everything_is_there(self, private_demo, client):
        async with client as ac:
            commands = await ac.get("/commands")
            docs = await ac.get("/openapi.json")
        assert "hx-post" in commands.text and "switched off" not in commands.text
        assert docs.status_code == 200


class TestWrites:
    def test_a_visitor_gets_so_many_writes_in_a_window(self):
        limiter = public_demo.WriteLimiter(limit=2, window=60)
        assert [limiter.allow("a", now) for now in (0, 1, 2)] == [True, True, False]
        assert limiter.allow("b", 2)  # another visitor has their own
        assert limiter.allow("a", 61)  # the first write has left the window

    async def test_too_many_writes_are_refused_until_the_window_moves(self, public, client, monkeypatch):
        monkeypatch.setattr(public_demo, "LIMITER", public_demo.WriteLimiter(limit=2, window=60))
        async with client as ac:
            statuses = [(await ac.post("/commands")).status_code for _ in range(3)]
            reading = await ac.get("/start")
        assert statuses == [403, 403, 429]
        assert reading.status_code == 200  # reading is never limited

    async def test_a_body_bigger_than_any_answer_is_refused(self, public, client):
        async with client as ac:
            huge = await ac.post("/analyses/questions/1/answer", data={"answer": "x" * 300_000})
        assert huge.status_code == 413


@pytest.mark.skipif(
    not demo_prices.SNAPSHOT.exists(), reason="needs Yahoo's price snapshot, which the public copy leaves out"
)
class TestPrices:
    async def test_real_stocks_come_from_the_snapshot_and_never_from_yahoo(self, public, no_network):
        async with YahooClient() as client:
            apple = await client.price_history("AAPL")
            nestle = await client.market_snapshot("NESN.SW")
            with pytest.raises(YahooError, match="snapshot"):
                await client.price_history("TSLA")
            with pytest.raises(YahooError):
                await client.get_income_statements("AAPL", "annual")
        recorded = date.fromisoformat(demo_prices.recorded_on())
        assert apple.currency == "USD"
        assert recorded - timedelta(days=7) <= max(apple.closes) <= recorded
        assert nestle.currency == "CHF" and nestle.dividend_history
        assert not no_network.called

    def test_every_real_stock_and_rate_the_demo_shows_is_recorded(self):
        from app import demo_data
        from app.services.benchmark import SP500_PRICE, SP500_TOTAL_RETURN

        wanted = {lot.ticker for lot in demo_data.PORTFOLIO} | {SP500_PRICE, SP500_TOTAL_RETURN}
        wanted |= {f"{p.currency}USD=X" for p in demo_data.PROFILES if p.currency != "USD"}
        assert wanted <= set(demo_prices._snapshot()["charts"])

    async def test_the_banner_says_the_prices_day_and_that_changes_are_undone(self, public, client):
        async with client as ac:
            page = (await ac.get("/start")).text
        assert f"up to {demo_prices.recorded_label()}" in page
        assert "everyone visiting shares this copy" in page
        assert "goes back to how it started every day" in page


class TestReset:
    async def test_it_puts_back_what_visitors_changed_template_included(self, seeded, conn):
        template = sa.text("SELECT COUNT(*) FROM framework_sections WHERE analysis_id IS NULL")
        sections = conn.execute(template).scalar()
        analyses.delete(conn, analyses.find_by_ticker(conn, "CBLT").id)
        conn.execute(sa.text("DELETE FROM framework_sections WHERE analysis_id IS NULL ORDER BY position LIMIT 1"))
        conn.execute(sa.text("INSERT INTO schema_migrations (filename, applied_at) VALUES ('999_kept.sql', NOW())"))
        conn.commit()

        demo_seed.reset(conn)

        assert len(analyses.fetch_all(conn)) == 5
        assert analyses.find_by_ticker(conn, "CBLT") is not None
        assert sections > 0 and conn.execute(template).scalar() == sections
        kept = conn.execute(sa.text("SELECT COUNT(*) FROM schema_migrations WHERE filename = '999_kept.sql'")).scalar()
        assert kept == 1

    def test_it_never_empties_a_database_with_real_companies(self, public, conn):
        companies.insert(conn, make_company(ticker="AAPL"))  # fetched from FMP
        conn.commit()
        with pytest.raises(demo_seed.ResetRefused, match="someone's own"):
            demo_seed.reset(conn)
        assert conn.execute(sa.select(sa.func.count()).select_from(companies_table)).scalar() == 1

    def test_it_never_runs_outside_the_demo(self, conn):
        get_settings.cache_clear()
        with pytest.raises(demo_seed.ResetRefused, match="DEMO_MODE is off"):
            demo_seed.reset(conn)

    async def test_the_app_resets_on_the_schedule_it_is_given(self, public, monkeypatch):
        slept, reset = [], []

        async def sleep(seconds):
            slept.append(seconds)
            if len(slept) > 1:
                raise asyncio.CancelledError

        monkeypatch.setattr(public_demo.asyncio, "sleep", sleep)
        monkeypatch.setattr(public_demo, "_reset_once", lambda: reset.append(True))
        task = public_demo.start_resets()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert slept == [24 * 3600, 24 * 3600] and reset == [True]

    def test_no_schedule_no_resets(self, private_demo):
        assert public_demo.start_resets() is None


class TestTheTour:
    async def test_every_stop_and_every_page_it_links_to_works_without_the_network(self, seeded, client, conn, no_network):
        silverline = companies.fetch_from_ticker(conn, "SLVM")
        async with client as ac:
            tour = await ac.get("/start")
            links = sorted({
                href for href in _links(tour.text)
                if href.startswith("/") and not href.startswith("/static")
            })
            pages = {href: (await ac.get(href)).status_code for href in links}
            fragments = {
                path: (await ac.get(path)).status_code
                for path in (
                    "/compare-stocks/result?tickers=CBLT,MDWB,NGFR",
                    "/portfolio/benchmark/result?mode=total",
                    f"/metrics/{silverline.id}/valuation",
                    "/consolidated-analysis/price-gaps?ticker=CBLT",
                )
            }
            refresh = await ac.post("/portfolio/refresh")
        assert tour.status_code == 200
        assert len(links) >= 15
        assert {href: status for href, status in pages.items() if status != 200} == {}
        assert {path: status for path, status in fragments.items() if status != 200} == {}
        assert refresh.status_code == 200
        assert not no_network.called

    async def test_the_tour_links_the_seeded_analyses(self, seeded, client, conn):
        cobalt = analyses.find_by_ticker(conn, "CBLT")
        async with client as ac:
            tour = (await ac.get("/start")).text
        assert f'href="http://test/analyses/{cobalt.id}"' in tour

    async def test_there_is_no_tour_outside_the_demo(self, client):
        get_settings.cache_clear()
        async with client as ac:
            assert (await ac.get("/start")).status_code == 404


def _links(page: str) -> list[str]:
    import re

    return [href.removeprefix("http://test").replace("&amp;", "&") for href in re.findall(r'href="([^"]+)"', page)]
