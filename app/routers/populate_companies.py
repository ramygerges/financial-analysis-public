from fastapi import APIRouter, Request

from app.templating import templates

router = APIRouter()


@router.get("/populate-companies", name="populate_companies_page")
def populate_companies_page(request: Request):
    return templates.TemplateResponse(
        request,
        "_placeholder.html",
        {"active_page": "populate", "page_title": "Populate Companies"},
    )
