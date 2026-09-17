from fastapi import APIRouter, Depends, Request

from app.db.engine import check_status, get_connection
from app.db.schema_check import check
from app.templating import templates

router = APIRouter()


@router.get("/", name="dashboard")
def dashboard(request: Request):
    return templates.TemplateResponse(
        request, "dashboard.html", {"active_page": "dashboard"}
    )


@router.get("/fragments/db-status", name="db_status_fragment")
def db_status_fragment(request: Request, conn=Depends(get_connection)):
    """
    Connectivity AND schema currency. The second half is the one that used to
    have no answer anywhere: a database missing a migration looked perfectly
    healthy here right up until a page touched the missing column.

    Read-only - it reports what needs running, it never runs it.
    """
    status = check_status()
    return templates.TemplateResponse(
        request,
        "partials/db_status.html",
        {"status": status, "schema": check(conn) if status["connected"] else None},
    )
