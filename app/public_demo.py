"""
The demo at a public URL (PUBLIC_DEMO, on top of DEMO_MODE): what keeps it
safe to leave open to anyone.

- **Nothing that costs money or quota, or reaches a provider on a visitor's
  behalf.** Execute Commands, Populate Companies and Delete Statements, and
  Consolidated Analysis' Update, fetch statements from FMP, OpenDART, MOPS,
  HKEX and Yahoo; Answer with Claude is a paid API call. Their pages say what
  they do instead, and their requests are refused. Real stocks' prices come
  from a frozen Yahoo snapshot (app/demo_prices.py), never from Yahoo itself.
- **Visitors share one database,** and can change anything in it - that is the
  point of a demo. So writes are rate-limited per visitor, request bodies are
  capped, and the database goes back to the seed on a schedule
  (`demo_seed.reset`, DEMO_RESET_HOURS).
- **No API explorer:** FastAPI's /docs, /redoc and /openapi.json are not found.

All of it is one middleware, read per request, so a test can switch the demo
on and off through the settings alone.
"""

import asyncio
import logging
import re
import time
from collections import deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, PlainTextResponse

from app.config import get_settings

logger = logging.getLogger(__name__)

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# The tools that fetch or delete statements, by the path their page and every
# request they make start with: the sidebar's name for each, its title, and
# what its page says in place of its form.
TOOLS = {
    "/commands": (
        "commands",
        "Execute Commands",
        "Fetches a company's statements from Financial Modeling Prep, OpenDART (Korea), MOPS (Taiwan), "
        "HKEX filings or Yahoo, maps each provider's accounts onto one schema, and reports any subtotal "
        "that doesn't reconcile.",
    ),
    "/populate-companies": (
        "populate",
        "Populate Companies",
        "Finds companies through FMP's screener by country and size, and fetches every one not tracked "
        "yet, a few at a time to stay within the API's limits.",
    ),
    "/delete-statements": (
        "delete",
        "Delete Statements",
        "Removes a company's statements for the fiscal dates you pick, so they can be fetched again "
        "after a mapping fix.",
    ),
}
# Requests those pages make, refused with them.
TOOL_REQUESTS = ("/jobs/", "/fragments/delete-fiscal-dates")

UPDATE_PATH = "/consolidated-analysis/update"
CLAUDE_PATH = re.compile(r"^/analyses/(?:(?:questions|sections|headings)/[^/]+/claude|claude/[^/]+/stop)$")
API_EXPLORER = {"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}

FETCHING_OFF = (
    "Fetching statements is switched off in the public demo: it calls paid and rate-limited providers. "
    "The companies here are made up, and were stored by the demo's seed."
)
CLAUDE_OFF = (
    "Answering with Claude is switched off in the public demo, since every answer is a paid API call. "
    "On a running copy it answers a question, or a whole section, from the company's own figures, "
    "straight into these boxes."
)

# A visitor typing an answer saves a moment after each pause, so a minute of
# writing is a few dozen saves; a script hammering the database is thousands.
WRITE_LIMIT = 300
WRITE_WINDOW_SECONDS = 600
# The largest form anything here posts is an answer, at most 20,000 characters.
MAX_BODY_BYTES = 256 * 1024


class WriteLimiter:
    """At most `limit` writes per `window` seconds from one visitor, over a sliding window."""

    def __init__(self, limit: int = WRITE_LIMIT, window: float = WRITE_WINDOW_SECONDS):
        self.limit = limit
        self.window = window
        self._writes: dict[str, deque] = {}

    def allow(self, visitor: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        writes = self._writes.setdefault(visitor, deque())
        while writes and writes[0] <= now - self.window:
            writes.popleft()
        if len(writes) >= self.limit:
            return False
        writes.append(now)
        if len(self._writes) > 10_000:
            self._forget_idle(now)
        return True

    def _forget_idle(self, now: float) -> None:
        for visitor in [v for v, w in self._writes.items() if not w or w[-1] <= now - self.window]:
            del self._writes[visitor]


def _tool(path: str) -> tuple[str, str, str] | None:
    for prefix, tool in TOOLS.items():
        if path == prefix or path.startswith(prefix + "/"):
            return tool
    return None


# One for the app, shared by every request.
LIMITER = WriteLimiter()


class PublicDemoMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if not get_settings().public_demo:
            return await call_next(request)

        path = request.url.path
        unsafe = request.method in UNSAFE_METHODS

        if path in API_EXPLORER:
            return PlainTextResponse("Not Found", status_code=404)

        if unsafe:
            length = request.headers.get("content-length")
            if length and length.isdigit() and int(length) > MAX_BODY_BYTES:
                return JSONResponse({"detail": "That is more than anything here needs to send."}, status_code=413)
            visitor = request.client.host if request.client else "unknown"
            if not LIMITER.allow(visitor):
                return JSONResponse(
                    {"detail": "That's a lot of changes in a short time - wait a few minutes and try again."},
                    status_code=429,
                )

        tool = _tool(path)
        if tool or path.startswith(TOOL_REQUESTS):
            if unsafe or tool is None:
                return JSONResponse({"detail": FETCHING_OFF}, status_code=403)
            return _tool_page(request, *tool)

        if unsafe and path == UPDATE_PATH:
            from app.templating import templates

            return templates.TemplateResponse(
                request, "partials/analysis_update_progress.html", {"job": None, "error": FETCHING_OFF}
            )

        if unsafe and CLAUDE_PATH.match(path):
            return JSONResponse({"detail": CLAUDE_OFF}, status_code=403)

        return await call_next(request)


def _tool_page(request, active_page: str, name: str, what: str):
    """A fetching tool's page in the public demo: what it does, in place of its form."""
    from app.templating import templates

    return templates.TemplateResponse(
        request,
        "public_demo_off.html",
        {"tool": name, "what": what, "why": FETCHING_OFF, "active_page": active_page},
    )


def start_resets() -> asyncio.Task | None:
    """
    In the public demo with DEMO_RESET_HOURS set, put the database back as the
    seed left it every that many hours, for as long as the app runs. Kept in the
    app rather than left to a host's scheduler, so the demo needs one process
    and nothing else wherever it is deployed. None when there is nothing to do.
    """
    settings = get_settings()
    if not (settings.public_demo and settings.demo_reset_hours):
        return None
    return asyncio.create_task(_reset_every(settings.demo_reset_hours * 3600))


async def _reset_every(seconds: float) -> None:
    while True:
        await asyncio.sleep(seconds)
        try:
            await asyncio.to_thread(_reset_once)
        except Exception:
            # A refused or failed reset leaves the demo as it is; the next try
            # is the next interval, and the log says why.
            logger.exception("The scheduled demo reset failed")


def _reset_once() -> None:
    from app import demo_seed
    from app.db.engine import get_engine

    with get_engine().connect() as conn:
        demo_seed.reset(conn)
