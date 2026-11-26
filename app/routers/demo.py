"""
The demo's "Start here" page: a tour of what the app does, each stop a link to
a page already showing it on the demo's made-up companies (app/demo_seed.py).
Only in DEMO_MODE; anywhere else there is no such page.

The links are found, not assumed: an analysis is looked up by its company's
ticker, so a stop still lands somewhere sensible after a visitor deletes it -
the list it was in.
"""

from fastapi import APIRouter, Depends, HTTPException, Request

from app.config import get_settings
from app.db.engine import get_connection
from app.db.repositories import analyses, companies
from app.templating import templates

router = APIRouter()

# The seeded analyses the tour points at, by ticker (app/demo_seed.py).
TOURED_ANALYSES = ("CBLT", "SLVM", "NGFR", "487A.T")


@router.get("/start", name="demo_start")
def demo_start(request: Request, conn=Depends(get_connection)):
    if not get_settings().demo_mode:
        raise HTTPException(404)
    found = {ticker: analyses.find_by_ticker(conn, ticker) for ticker in TOURED_ANALYSES}
    return templates.TemplateResponse(
        request,
        "start.html",
        {
            "active_page": "start",
            "analysis_ids": {ticker: a.id for ticker, a in found.items() if a is not None},
            "silverline": companies.fetch_from_ticker(conn, "SLVM"),
            "public": get_settings().public_demo,
        },
    )
