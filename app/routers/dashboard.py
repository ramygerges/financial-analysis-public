from fastapi import APIRouter, Request

from app.db.engine import check_status
from app.templating import templates

router = APIRouter()


@router.get("/", name="dashboard")
def dashboard(request: Request):
    return templates.TemplateResponse(
        request, "dashboard.html", {"active_page": "dashboard"}
    )


@router.get("/fragments/db-status", name="db_status_fragment")
def db_status_fragment(request: Request):
    return templates.TemplateResponse(
        request, "partials/db_status.html", {"status": check_status()}
    )
