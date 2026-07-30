from fastapi import APIRouter, Request

from app.templating import templates

router = APIRouter()


@router.get("/commands", name="commands_page")
def commands_page(request: Request):
    return templates.TemplateResponse(
        request,
        "_placeholder.html",
        {"active_page": "commands", "page_title": "Execute Commands"},
    )
