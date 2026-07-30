from fastapi import APIRouter, Request

from app.templating import templates

router = APIRouter()


@router.get("/delete-statements", name="delete_statements_page")
def delete_statements_page(request: Request):
    return templates.TemplateResponse(
        request,
        "_placeholder.html",
        {"active_page": "delete", "page_title": "Delete Statements"},
    )
