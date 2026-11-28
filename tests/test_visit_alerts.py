"""
Visit alerts (app/visit_alerts.py): a browser opening a page from outside sends
one alert through ntfy, with its network and place from ipinfo.io; the owner,
bots, a page's own requests, Railway's health checks and repeat pages don't.
"""

import json

import httpx
import pytest
import respx
from pydantic import ValidationError

from app import demo_seed, visit_alerts
from app.config import Settings, get_settings
from app.db import engine as engine_module
from app.main import app as fastapi_app

VISITOR = "81.2.69.142"
CHROME_MAC = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36"
)
PAGE = {"user-agent": CHROME_MAC, "accept": "text/html,application/xhtml+xml,*/*;q=0.8"}
LOOKUP = {
    "ip": VISITOR,
    "city": "San Jose",
    "region": "California",
    "country": "US",
    "org": "AS7922 Comcast Cable Communications, LLC",
}


@pytest.fixture
def alerts_on(monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("VISIT_ALERTS_NTFY_TOPIC", "test-topic")
    monkeypatch.setenv("VISIT_ALERTS_ME_KEY", "the-owners-key")
    monkeypatch.setattr(visit_alerts, "SEEN", visit_alerts.Seen())
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def seeded(conn):
    demo_seed.reset(conn)


def _client(conn, ip=VISITOR):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=fastapi_app, client=(ip, 50000)), base_url="https://demo.example"
    )


@pytest.fixture
def outside(conn, seeded):
    yield _client(conn)
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def services():
    """ipinfo.io and ntfy, answered here; `services.ntfy.calls` holds what was sent."""
    with respx.mock(assert_all_called=False) as router:
        router.lookup = router.get(f"https://ipinfo.io/{VISITOR}/json").respond(200, json=LOOKUP)
        router.ntfy = router.post("https://ntfy.sh/").respond(200, json={"id": "x"})
        yield router


def _sent(services) -> list[dict]:
    return [json.loads(call.request.content) for call in services.ntfy.calls]


async def _open(client, path="/start", **headers):
    response = await client.get(path, headers={**PAGE, **headers})
    await visit_alerts.wait_for_alerts()
    return response


class TestWhoCounts:
    @pytest.mark.parametrize("user_agent", [
        CHROME_MAC,
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
    ])
    def test_browsers_are_people(self, user_agent):
        assert visit_alerts.looks_like_a_person(user_agent)

    @pytest.mark.parametrize("user_agent", [
        "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
        "LinkedInBot/1.0 (compatible; Mozilla/5.0; Apache-HttpClient +http://www.linkedin.com)",
        "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
        "Mozilla/5.0 (compatible; GPTBot/1.2; +https://openai.com/gptbot)",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/142.0.0.0",
        "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 Slackbot-LinkExpanding 1.0",
        "curl/8.7.1",
        "python-httpx/0.28.1",
        "",
    ])
    def test_bots_and_scripts_are_not(self, user_agent):
        assert not visit_alerts.looks_like_a_person(user_agent)

    @pytest.mark.parametrize("user_agent, described", [
        (CHROME_MAC, "Chrome on Mac"),
        ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
         "Chrome/142.0.0.0 Safari/537.36 Edg/142.0.0.0", "Edge on Windows"),
        ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 "
         "(KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1", "Safari on iPhone"),
        ("Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) "
         "Chrome/142.0.0.0 Mobile Safari/537.36", "Chrome on Android"),
        ("Mozilla/5.0 (Something new)", "A browser"),
    ])
    def test_the_browser_is_described(self, user_agent, described):
        assert visit_alerts.describe_browser(user_agent) == described

    def test_where_they_came_from_is_another_site_only(self):
        assert visit_alerts.came_from("https://www.linkedin.com/feed/", "demo.example") == "linkedin.com"
        assert visit_alerts.came_from("https://demo.example/start", "demo.example") is None
        assert visit_alerts.came_from(None, "demo.example") is None

    def test_an_address_is_alerted_on_once_a_while(self):
        seen = visit_alerts.Seen(every=60)
        assert seen.first_in_a_while(VISITOR, now=0)
        assert not seen.first_in_a_while(VISITOR, now=59)
        assert seen.first_in_a_while("8.8.8.8", now=59)
        assert seen.first_in_a_while(VISITOR, now=61)

    def test_a_bad_address_to_ignore_stops_the_app_starting(self):
        db = dict(db_host="h", db_user="u", db_password="p", db_name="n")
        Settings(visit_alerts_ignore_ips="81.2.69.142, 2001:db8::/32", **db)
        with pytest.raises(ValidationError, match="VISIT_ALERTS_IGNORE_IPS"):
            Settings(visit_alerts_ignore_ips="81.2.69.142, home", **db)


class TestTheAlert:
    def test_it_says_where_from_what_and_roughly_where(self):
        visit = visit_alerts.Visit(ip=VISITOR, path="/start", came_from="linkedin.com", browser="Chrome on Mac")
        assert visit_alerts.alert_text(visit, LOOKUP) == (
            "Opened /start · came from linkedin.com\n"
            "Chrome on Mac\n"
            f"{VISITOR} · Comcast Cable Communications, LLC\n"
            "San Jose, California, US (approximate)"
        )

    def test_without_a_lookup_it_has_the_address_alone(self):
        visit = visit_alerts.Visit(ip=VISITOR, path="/", came_from=None, browser="Safari on iPhone")
        assert visit_alerts.alert_text(visit, {}) == f"Opened /\nSafari on iPhone\n{VISITOR}"


class TestInTheApp:
    async def test_a_visitor_opening_a_page_sends_one_alert(self, alerts_on, outside, services):
        response = await _open(outside, referer="https://www.linkedin.com/feed/")
        assert response.status_code == 200

        [alert] = _sent(services)
        assert alert["topic"] == "test-topic"
        assert alert["title"] == "New visitor to your demo"
        assert alert["message"].startswith("Opened /start · came from linkedin.com\nChrome on Mac\n")
        assert "San Jose, California, US" in alert["message"]
        assert alert["click"] == f"https://ipinfo.io/{VISITOR}"

    async def test_more_pages_from_the_same_visitor_send_nothing_more(self, alerts_on, outside, services):
        await _open(outside, "/start")
        await _open(outside, "/")
        assert len(_sent(services)) == 1

    async def test_a_failed_lookup_still_sends_the_alert(self, alerts_on, outside, services):
        services.lookup.respond(429)
        await _open(outside)
        [alert] = _sent(services)
        assert alert["message"].endswith(VISITOR)

    async def test_nothing_is_sent_without_a_topic(self, alerts_on, outside, services, monkeypatch):
        monkeypatch.delenv("VISIT_ALERTS_NTFY_TOPIC")
        get_settings.cache_clear()
        await _open(outside)
        assert _sent(services) == []

    @pytest.mark.parametrize("headers", [
        {"user-agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"},
        {"hx-request": "true"},
        {"accept": "application/json"},
    ])
    async def test_bots_and_a_pages_own_requests_send_nothing(self, alerts_on, outside, services, headers):
        await _open(outside, **headers)
        assert _sent(services) == []

    async def test_a_page_that_isnt_there_sends_nothing(self, alerts_on, outside, services):
        response = await _open(outside, "/wp-admin")
        assert response.status_code == 404
        assert _sent(services) == []

    async def test_health_checks_from_inside_railway_send_nothing(self, alerts_on, conn, seeded, services):
        async with _client(conn, ip="fd12:0:8:0:3000:1aa:8000:1") as inside:
            await _open(inside)
        fastapi_app.dependency_overrides.clear()
        assert _sent(services) == []

    async def test_addresses_to_ignore_send_nothing(self, alerts_on, outside, services, monkeypatch):
        monkeypatch.setenv("VISIT_ALERTS_IGNORE_IPS", "10.0.0.1, 81.2.69.0/24")
        get_settings.cache_clear()
        await _open(outside)
        assert _sent(services) == []


class TestTheOwnersLink:
    async def test_it_marks_this_browser_and_its_visits_send_nothing(self, alerts_on, outside, services):
        response = await outside.get("/visit-alerts/me", params={"key": "the-owners-key"})
        assert response.status_code == 200
        assert visit_alerts.ME_COOKIE in response.cookies

        await _open(outside)
        assert _sent(services) == []

    async def test_a_wrong_key_is_not_found_and_marks_nothing(self, alerts_on, outside, services):
        response = await outside.get("/visit-alerts/me", params={"key": "a-guess"})
        assert response.status_code == 404
        assert visit_alerts.ME_COOKIE not in response.cookies

        await _open(outside)
        assert len(_sent(services)) == 1

    async def test_without_a_key_set_there_is_no_link(self, alerts_on, outside, monkeypatch):
        monkeypatch.delenv("VISIT_ALERTS_ME_KEY")
        get_settings.cache_clear()
        response = await outside.get("/visit-alerts/me", params={"key": ""})
        assert response.status_code == 404
