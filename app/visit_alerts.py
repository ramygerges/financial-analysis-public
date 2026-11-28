"""
Visit alerts: a notification on the owner's phone when someone new opens the
demo, through ntfy (ntfy.sh), a free push-notification app. Off unless
VISIT_ALERTS_NTFY_TOPIC is set.

An alert says which page they opened and where from, their browser and
device, their address, the network it belongs to and roughly where it is:

    Opened /start · came from linkedin.com
    Chrome on Mac
    81.2.69.142 · Comcast Cable Communications, LLC
    San Jose, California, US (approximate)

Only a browser loading a page counts: not the requests an open page makes,
not pages that failed, not search engines, link previews or scripts, and not
Railway's health checks, which come from inside its private network. One
alert per address every few hours, however many pages it opens.

The owner's own browsers are left out by a cookie, set by opening
/visit-alerts/me?key=VISIT_ALERTS_ME_KEY once on each - an address would not
do, since a home's changes now and then and a phone's all the time.
VISIT_ALERTS_IGNORE_IPS leaves out fixed addresses as well.

The network and place come from ipinfo.io, so each new visitor's address goes
there as well as to ntfy. An alert whose lookup fails is sent without them.
"""

import asyncio
import hashlib
import hmac
import ipaddress
import logging
import re
import time
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, HTTPException, Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import PlainTextResponse

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

ALERT_EVERY_SECONDS = 6 * 3600
ME_PATH = "/visit-alerts/me"
ME_COOKIE = "visit_alerts_me"
# Browsers keep a cookie at most 400 days; opening the link again renews it.
ME_COOKIE_MAX_AGE = 400 * 24 * 3600
LOOKUP_URL = "https://ipinfo.io/{ip}/json"
TIMEOUT_SECONDS = 5.0

# Every browser's user agent starts "Mozilla/", and so do many crawlers' and
# link previewers', which then name themselves somewhere after it.
NOT_A_PERSON = re.compile(
    r"bot|crawl|spider|slurp|preview|externalhit|externalagent|headless|lighthouse|"
    r"scan|monitor|uptime|python|curl|wget|httpx|okhttp|go-http|java/|axios|node-fetch|libwww|scrapy",
    re.IGNORECASE,
)

# The first name found wins, so each is listed before those whose names its
# user agent also carries: Edge's says Chrome and Safari, Android's says Linux.
BROWSERS = (
    ("Edg", "Edge"),
    ("OPR/", "Opera"),
    ("SamsungBrowser/", "Samsung Internet"),
    ("Firefox/", "Firefox"),
    ("FxiOS/", "Firefox"),
    ("CriOS/", "Chrome"),
    ("Chrome/", "Chrome"),
    ("Safari/", "Safari"),
)
DEVICES = (
    ("iPhone", "iPhone"),
    ("iPad", "iPad"),
    ("Android", "Android"),
    ("Windows", "Windows"),
    ("Macintosh", "Mac"),
    ("CrOS", "ChromeOS"),
    ("Linux", "Linux"),
)


@dataclass(frozen=True)
class Visit:
    ip: str
    path: str
    came_from: str | None
    browser: str


def looks_like_a_person(user_agent: str) -> bool:
    return user_agent.startswith("Mozilla/") and not NOT_A_PERSON.search(user_agent)


def describe_browser(user_agent: str) -> str:
    browser = next((name for token, name in BROWSERS if token in user_agent), "A browser")
    device = next((name for token, name in DEVICES if token in user_agent), None)
    return f"{browser} on {device}" if device else browser


def came_from(referer: str | None, host: str) -> str | None:
    """The site a visitor followed a link from, or None when it was this one or isn't known."""
    if not referer:
        return None
    netloc = urlparse(referer).netloc.lower()
    if not netloc or netloc == host.lower():
        return None
    return netloc.removeprefix("www.")


def me_cookie_value(key: str) -> str:
    """What the owner's cookie holds: derived from the key, so a new key retires old cookies."""
    return hashlib.sha256(f"visit-alerts-me:{key}".encode()).hexdigest()[:32]


def ignored_networks(raw: str) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    return [ipaddress.ip_network(part.strip(), strict=False) for part in raw.split(",") if part.strip()]


class Seen:
    """When each address was last alerted on, so it is alerted on at most once every `every` seconds."""

    def __init__(self, every: float = ALERT_EVERY_SECONDS):
        self.every = every
        self._last: dict[str, float] = {}

    def first_in_a_while(self, ip: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        last = self._last.get(ip)
        if last is not None and now - last < self.every:
            return False
        self._last[ip] = now
        if len(self._last) > 10_000:
            self._last = {k: v for k, v in self._last.items() if now - v < self.every}
        return True


# One for the app, shared by every request.
SEEN = Seen()
# Alerts being sent, kept so a task is not collected before it finishes.
_sending: set[asyncio.Task] = set()


def visit_worth_an_alert(request: Request, response, settings: Settings) -> Visit | None:
    if request.method != "GET" or response.status_code != 200:
        return None
    if not response.headers.get("content-type", "").startswith("text/html"):
        return None
    # A page's own requests - htmx swaps, fetches - rather than a page being opened.
    if "hx-request" in request.headers or "text/html" not in request.headers.get("accept", ""):
        return None
    user_agent = request.headers.get("user-agent", "")
    if not looks_like_a_person(user_agent):
        return None
    key = settings.visit_alerts_me_key
    if key and hmac.compare_digest(request.cookies.get(ME_COOKIE, "").encode(), me_cookie_value(key).encode()):
        return None

    ip = request.client.host if request.client else ""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return None
    # Railway's health checks and anything else from inside its network.
    if not address.is_global:
        return None
    if any(address in network for network in ignored_networks(settings.visit_alerts_ignore_ips)):
        return None
    if not SEEN.first_in_a_while(ip):
        return None

    return Visit(
        ip=ip,
        path=request.url.path,
        came_from=came_from(request.headers.get("referer"), request.headers.get("host", "")),
        browser=describe_browser(user_agent),
    )


def alert_text(visit: Visit, lookup: dict) -> str:
    opened = f"Opened {visit.path}"
    if visit.came_from:
        opened += f" · came from {visit.came_from}"
    address = visit.ip
    network = re.sub(r"^AS\d+\s+", "", lookup.get("org") or "")
    if network:
        address += f" · {network}"
    lines = [opened, visit.browser, address]
    place = ", ".join(part for part in (lookup.get("city"), lookup.get("region"), lookup.get("country")) if part)
    if place:
        lines.append(f"{place} (approximate)")
    return "\n".join(lines)


async def send_alert(visit: Visit, settings: Settings) -> None:
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        try:
            found = await client.get(LOOKUP_URL.format(ip=visit.ip))
            found.raise_for_status()
            lookup = found.json()
        except Exception as exc:
            logger.warning("Visit alert: could not look up %s (%s); sending without its place", visit.ip, exc)
            lookup = {}
        try:
            sent = await client.post(
                settings.visit_alerts_ntfy_server.rstrip("/") + "/",
                json={
                    "topic": settings.visit_alerts_ntfy_topic,
                    "title": "New visitor to your demo",
                    "message": alert_text(visit, lookup),
                    "tags": ["eyes"],
                    "click": f"https://ipinfo.io/{visit.ip}",
                },
            )
            sent.raise_for_status()
        except Exception:
            logger.exception("Visit alert: could not send it to ntfy")


async def wait_for_alerts() -> None:
    """Until every alert started has been sent or has failed. For tests."""
    while _sending:
        await asyncio.gather(*list(_sending), return_exceptions=True)


class VisitAlertsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        settings = get_settings()
        if settings.visit_alerts_ntfy_topic:
            visit = visit_worth_an_alert(request, response, settings)
            if visit is not None:
                # After the page is on its way: a slow lookup never holds it up.
                task = asyncio.create_task(send_alert(visit, settings))
                _sending.add(task)
                task.add_done_callback(_sending.discard)
        return response


router = APIRouter()


@router.get(ME_PATH, include_in_schema=False)
def mark_this_browser_as_mine(request: Request, key: str = ""):
    """Opened with the right key, leaves this browser out of visit alerts for good."""
    expected = get_settings().visit_alerts_me_key
    if not expected or not hmac.compare_digest(key.encode(), expected.encode()):
        raise HTTPException(404)
    response = PlainTextResponse(
        "Done: opening the demo in this browser won't send you a visit alert. "
        "Open the same link on each of your other devices and browsers."
    )
    response.set_cookie(
        ME_COOKIE,
        me_cookie_value(expected),
        max_age=ME_COOKIE_MAX_AGE,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
    )
    return response
