"""
Static files are revalidated on every load (app/static_files.py): kept by the
browser, but asked about first, so a changed script is never run stale.
"""

import httpx

from app.main import app as fastapi_app


def client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")


async def test_a_script_is_to_be_checked_before_each_use():
    async with client() as ac:
        response = await ac.get("/static/js/ticker-search.js")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["etag"]


async def test_an_unchanged_script_costs_a_304_and_no_body():
    async with client() as ac:
        first = await ac.get("/static/js/ticker-search.js")
        again = await ac.get("/static/js/ticker-search.js", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304
    assert again.content == b""
    assert again.headers["cache-control"] == "no-cache"
