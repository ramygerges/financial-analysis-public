from fastapi import APIRouter, Request

from app.templating import templates

router = APIRouter()


@router.get("/screener", name="screener_page")
def screener_page(request: Request):
    return templates.TemplateResponse(
        request,
        "_placeholder.html",
        {"active_page": "screener", "page_title": "Company Screener"},
    )
