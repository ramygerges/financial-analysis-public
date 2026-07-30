"""
Cross-origin protection for state-changing requests.

This app has no login and no session cookie, so a classic per-session CSRF
token has nothing to bind to. What it does have is destructive endpoints
(delete statements, bulk ingestion) served on localhost - and any website the
user happens to visit can POST to localhost in the background. Checking that
unsafe requests originate from this app closes that off without introducing
token plumbing.

Requests are allowed when the Origin (or, if absent, Referer) matches the Host
being served. Requests with neither header are allowed: those are non-browser
clients like curl and the test suite, which aren't the threat here - browsers
always send Origin on cross-origin form posts and fetches.
"""

from urllib.parse import urlparse

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import PlainTextResponse

SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}


class SameOriginMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.method in SAFE_METHODS:
            return await call_next(request)

        source = request.headers.get("origin") or request.headers.get("referer")
        if source:
            host = request.headers.get("host", "")
            if urlparse(source).netloc != host:
                return PlainTextResponse(
                    "Cross-origin request rejected.", status_code=403
                )

        return await call_next(request)
