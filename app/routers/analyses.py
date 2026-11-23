"""
Analyses: qualitative research on individual businesses, every one of them
worked through the same framework.

Two kinds of framework live here, and they are the same thing in the same
tables (see migrations/006 and 007):

- THE TEMPLATE, at /analyses/framework: the sections, headings and questions a
  new analysis starts from. Its answer boxes show what an analysis will look
  like; what is typed into them is not saved.
- A BUSINESS ANALYSIS, at /analyses/<id>: one company's own copy of the
  template, taken when the analysis was started and independent of it from
  then on. Its answers are saved.

Both are edited where they are read - a section's name, description and place
among the others on its tile, its headings and questions on its own page - and
by the same endpoints. Those go by row id, so they neither know nor care which
framework a row belongs to, which is what keeps the two behaving identically.
The exception is the sections themselves - adding one, removing one, and their
order. A new section has no row yet to go by and the order belongs to the
framework as a whole, so these are posted to the template's address or to the
analysis's - and so is removing one, which lands back on that framework's page.

Edits arrive in two shapes and are answered in kind. Renaming is posted by the
click-to-edit text (static/js/inline-edit.js), and a question's prompt by its
own box (static/js/prompts.js); both are answered with JSON: the value as
stored, which is what the page then shows. An answer, saved as it is typed
(static/js/answers.js), is answered with JSON too: the answer rendered from
Markdown, which its box shows once it is left. So is the flag that marks a
question to monitor (static/js/monitor.js): with whether it now is. Adding and
removing are htmx requests answered with HTML - the new tile, card or row to
insert, or nothing, which htmx swaps in for the one removed. Removing a section
is the exception: a plain form, answered with a redirect back to the page it
was on, since what it takes is counted elsewhere on that page too - the
answers, and the questions flagged to monitor.

A business analysis's prompts can also be read as plain text, a section's or a
heading's at once, addressed to its company - the message its copy buttons put
on the clipboard (static/js/copy-prompts.js). Or Claude can answer them
outright, writing into the answer boxes itself (app/services/claude_answers.py,
static/js/claude.js).
"""

import math
from dataclasses import replace

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from sqlalchemy.exc import IntegrityError

from app import demo_data
from app.db.engine import get_connection
from app.db.repositories import analyses as analyses_repo
from app.db.repositories import companies as companies_repo
from app.db.repositories import framework as framework_repo
from app.models import VERDICTS
from app.services import analysis_figures, claude_answers, market_prices, markdown, price_gap
from app.services.combined_prompt import combined_prompt
from app.templating import templates

router = APIRouter()

# Titles and company names are stored in VARCHAR(255), tickers in VARCHAR(50).
# Descriptions and questions are TEXT, which holds far more; that bound is for a
# stray paste, not for anything written. Prompts and answers can run to
# paragraphs - a prompt's bound is what TEXT holds at four bytes a character.
MAX_TITLE = 255
MAX_TICKER = 50
MAX_TEXT = 2000
MAX_PROMPT = 10_000
MAX_ANSWER = 20_000


def _clean(raw: str | None) -> str:
    """
    Trimmed, with every run of whitespace - line breaks included - made one
    space. Each of these is one line of text, and a pasted line break would
    otherwise be stored where nothing shows it.
    """
    return " ".join((raw or "").split())


def _required(raw: str | None, what: str, limit: int) -> str:
    value = _clean(raw)
    if not value:
        raise HTTPException(400, f"{what} can't be empty.")
    if len(value) > limit:
        raise HTTPException(400, f"{what} is too long - keep it under {limit:,} characters.")
    return value


def _same_items(posted: list[int], stored: list[int], what: str) -> None:
    """
    A posted order must name exactly the rows that are stored - each once. A
    page that has fallen out of step (something added or removed in another
    tab) gets a 409, and reloads on it, instead of shuffling rows it never
    showed.
    """
    if sorted(posted) != sorted(stored):
        raise HTTPException(409, f"The {what} have changed since this page was loaded.")


def _optional(raw: str | None, what: str, limit: int) -> str | None:
    """None when left empty, so the column never holds an empty string."""
    value = _clean(raw)
    if len(value) > limit:
        raise HTTPException(400, f"{what} is too long - keep it under {limit:,} characters.")
    return value or None


def _saves_answers(conn, section_id: int) -> bool:
    """Whether the section is a business analysis's, whose answer boxes save."""
    section = framework_repo.fetch_section(conn, section_id)
    return section is not None and section.analysis_id is not None


# ------------------------------------------------------------------ analyses tab


def _analyses_page(request: Request, conn, error: str | None = None, typed: str = "", status_code: int = 200):
    analyses = analyses_repo.fetch_all(conn)
    urls = {a.id: str(request.url_for("business_analysis_page", analysis_id=a.id)) for a in analyses}
    context = {
        "active_page": "analyses",
        "sections": framework_repo.fetch_framework(conn),
        "analyses": analyses,
        # For the company picker (static/js/analysis-picker.js), so a company
        # already analysed is offered as "Open" rather than "Start" - the same
        # two keys the server decides by.
        "analysed": {
            "tickers": {a.ticker: urls[a.id] for a in analyses if a.ticker},
            "names": {a.company_name.lower(): urls[a.id] for a in analyses},
        },
        "error": error,
        "typed": typed,
    }
    return templates.TemplateResponse(request, "analyses.html", context, status_code=status_code)


@router.get("/analyses", name="analyses_page")
def analyses_page(request: Request, conn=Depends(get_connection)):
    return _analyses_page(request, conn)


@router.post("/analyses", name="business_analysis_create")
def business_analysis_create(
    request: Request,
    ticker: str = Form(default=""),
    company_name: str = Form(default=""),
    conn=Depends(get_connection),
):
    """
    Opens the analysis of the company picked or named, starting it first if
    there is none yet.

    One per ticker, and one per name for a company entered without one: asking
    for a company already analysed opens its analysis rather than starting a
    second. A new one is a copy of the template as it stands now.
    """
    ticker = _clean(ticker).upper()
    name = _clean(company_name)

    # A ticker typed out in full rather than picked from the suggestions is
    # still that company, not a name-only analysis called "AAPL".
    if not ticker and name:
        company = companies_repo.fetch_from_ticker(conn, name)
        if company is not None:
            ticker, name = company.ticker.upper(), company.name

    if not ticker and not name:
        return _analyses_page(
            request, conn, error="Pick a company, or type the name of one that isn't listed.", status_code=400
        )
    if len(ticker) > MAX_TICKER or len(name) > MAX_TITLE:
        return _analyses_page(
            request, conn, error="That name is too long - keep it under 255 characters.", typed=name,
            status_code=400,
        )

    existing = analyses_repo.find_by_ticker(conn, ticker) if ticker else analyses_repo.find_by_name(conn, name)
    if existing is not None:
        analysis_id = existing.id
    else:
        if not name:
            company = companies_repo.fetch_from_ticker(conn, ticker)
            name = company.name if company is not None else ticker
        try:
            analysis_id = analyses_repo.create(conn, ticker or None, name)
        except IntegrityError:
            # Started a moment ago, from another tab: open that one. Anything
            # else that breaks the insert is not ours to paper over.
            conn.rollback()
            existing = analyses_repo.find_by_ticker(conn, ticker) if ticker else None
            if existing is None:
                raise
            analysis_id = existing.id

    # POST-redirect-GET, so reloading the analysis does not ask to start it again.
    return RedirectResponse(request.url_for("business_analysis_page", analysis_id=analysis_id), status_code=303)


@router.post("/analyses/{analysis_id:int}/delete", name="business_analysis_delete")
def business_analysis_delete(request: Request, analysis_id: int, conn=Depends(get_connection)):
    """
    Removes one business analysis: its copy of the framework, and every answer
    in it. The template is untouched, and the company is free to be analysed
    again from scratch.

    Back to the tab afterwards rather than swapping the row out, so the list,
    its empty state and the picker's marks on companies already analysed are
    all of one mind again.
    """
    analyses_repo.delete(conn, analysis_id)
    return RedirectResponse(request.url_for("analyses_page"), status_code=303)


# ------------------------------------------------------------------------ pages


def _section_page(request: Request, sections, section_id: int, analysis=None, business: bool = False):
    """
    A section's page, from the template's sections or - `business` - a business
    analysis's, whose answer boxes save. `analysis` is None on a business page
    only when the analysis itself does not exist.
    """
    index = next((i for i, section in enumerate(sections) if section.id == section_id), None)
    context = {
        "active_page": "analyses",
        "analysis": analysis,
        "business": business,
        "saves_answers": business,
        "section": None,
    }
    if index is not None:
        context.update(
            section=sections[index],
            # The sections are worked through in order, so each page leads to
            # its neighbours rather than back up to the tiles every time.
            previous_section=sections[index - 1] if index > 0 else None,
            next_section=sections[index + 1] if index + 1 < len(sections) else None,
        )
    return templates.TemplateResponse(
        request, "analysis_section.html", context, status_code=200 if index is not None else 404
    )


@router.get("/analyses/framework", name="analysis_framework_page")
def analysis_framework_page(request: Request, conn=Depends(get_connection)):
    context = {"active_page": "analyses", "analysis": None, "sections": framework_repo.fetch_framework(conn)}
    return templates.TemplateResponse(request, "analysis_framework.html", context)


@router.get("/analyses/framework/{section_id:int}", name="analysis_section_page")
def analysis_section_page(request: Request, section_id: int, conn=Depends(get_connection)):
    return _section_page(request, framework_repo.fetch_framework(conn), section_id)


def _monitored(sections) -> list[tuple]:
    """
    Every question marked to monitor, as (section, heading, question), in the
    order the analysis has them - so the list reads like the analysis does.
    """
    return [
        (section, heading, question)
        for section in sections
        for heading in section.headings
        for question in heading.questions
        if question.monitored_at
    ]


@router.get("/analyses/{analysis_id:int}", name="business_analysis_page")
def business_analysis_page(request: Request, analysis_id: int, conn=Depends(get_connection)):
    analysis = analyses_repo.fetch(conn, analysis_id)
    sections = framework_repo.fetch_framework(conn, analysis_id) if analysis else []
    context = {
        "active_page": "analyses",
        "analysis": analysis,
        "missing": analysis is None,
        "sections": sections,
        "monitored": _monitored(sections),
    }
    return templates.TemplateResponse(
        request, "analysis_framework.html", context, status_code=200 if analysis else 404
    )


@router.get("/analyses/{analysis_id:int}/{section_id:int}", name="business_section_page")
def business_section_page(request: Request, analysis_id: int, section_id: int, conn=Depends(get_connection)):
    analysis = analyses_repo.fetch(conn, analysis_id)
    sections = framework_repo.fetch_framework(conn, analysis_id) if analysis else []
    return _section_page(request, sections, section_id, analysis, business=True)


# ------------------------------------------------------------------- the verdict
#
# Where a business ended up once it had been put through the framework: the
# card at the top of its page (templates/partials/analysis_verdict.html).
#
# The verdict itself is answered with JSON - what was stored, and the day it
# was decided (static/js/verdict.js) - because the card rearranges itself
# around it rather than being replaced. The reason, the ELI5 thesis and the
# thesis are answered like an answer, with the Markdown rendered, since they
# are written in the same box.
#
# The price worth paying is the exception: saving it answers with the line
# beneath it, which has to be fetched from Yahoo.


def _analysis(conn, analysis_id: int):
    analysis = analyses_repo.fetch(conn, analysis_id)
    if analysis is None:
        raise HTTPException(404, "This analysis no longer exists.")
    return analysis


@router.post("/analyses/{analysis_id:int}/verdict", name="business_verdict_save")
def business_verdict_save(analysis_id: int, verdict: str = Form(default=""), conn=Depends(get_connection)):
    """
    Sets the verdict, or - with nothing posted - puts the analysis back to
    undecided. What was written for the other outcomes is kept either way.
    """
    _analysis(conn, analysis_id)
    verdict = _clean(verdict)
    if verdict and verdict not in VERDICTS:
        raise HTTPException(400, "That is not one of the three outcomes.")
    decided = analyses_repo.set_verdict(conn, analysis_id, verdict or None)
    return {"verdict": verdict, "decided": f"{decided.day} {decided:%b %Y}" if decided else ""}


def _written(text: str, what: str) -> str:
    """
    One of the verdict's pieces of writing, kept as written - each can run to
    paragraphs, so their line breaks stay - and only trimmed at the ends. An
    emptied box stores nothing.
    """
    text = text.strip()
    if len(text) > MAX_ANSWER:
        raise HTTPException(400, f"{what} is too long - keep it under {MAX_ANSWER:,} characters.")
    return text


@router.post("/analyses/{analysis_id:int}/reason", name="analysis_reason_save")
def analysis_reason_save(analysis_id: int, reason: str = Form(default=""), conn=Depends(get_connection)):
    """
    Why the business was rejected - the flags, or the parameters it failed.
    Answered with the Markdown rendered, which the box shows once it is left,
    exactly as an answer is.
    """
    _analysis(conn, analysis_id)
    reason = _written(reason, "The reason")
    analyses_repo.save_reason(conn, analysis_id, reason or None)
    return {"html": markdown.to_html(reason)}


@router.post("/analyses/{analysis_id:int}/thesis", name="analysis_thesis_save")
def analysis_thesis_save(analysis_id: int, thesis: str = Form(default=""), conn=Depends(get_connection)):
    """The case for owning the business, in full - answered the same way."""
    _analysis(conn, analysis_id)
    thesis = _written(thesis, "The thesis")
    analyses_repo.save_thesis(conn, analysis_id, thesis or None)
    return {"html": markdown.to_html(thesis)}


@router.post("/analyses/{analysis_id:int}/eli5", name="analysis_eli5_save")
def analysis_eli5_save(analysis_id: int, thesis_eli5: str = Form(default=""), conn=Depends(get_connection)):
    """
    The thesis explained like you are five, which is also what the Analyses
    list shows. Meant to be short, but held to no tighter bound than the
    thesis in full - keeping it short is the writer's call - and answered the
    same way.
    """
    _analysis(conn, analysis_id)
    eli5 = _written(thesis_eli5, "The ELI5 thesis")
    analyses_repo.save_thesis_eli5(conn, analysis_id, eli5 or None)
    return {"html": markdown.to_html(eli5)}


def _buy_price_context(analysis, basis=None, error: str | None = None) -> dict:
    """
    What the buy-price line shows: both prices in the major unit of the
    currency the stock trades in, and how far the close is below the price
    worth paying - the discount Consolidated Analysis measures against a limit
    price (services/price_gap.py).
    """
    price = basis.in_currency(basis.major_currency) if basis else None
    return {
        "analysis": analysis,
        "basis": basis,
        "error": error,
        "price": price,
        "currency": basis.major_currency if basis else None,
        "percent": price_gap.gap(analysis.buy_below, price),
    }


async def _buy_price(request: Request, conn, analysis_id: int):
    """
    The line under the price worth paying, fetched rather than rendered with
    the page: Yahoo's latest close for the company, against that price.

    No rates are asked for - both prices are in the currency the stock trades
    in - so this is one request to Yahoo and nothing more.
    """
    analysis = _analysis(conn, analysis_id)
    if not analysis.ticker:
        raise HTTPException(400, "This analysis was started from a name alone, so it has no price.")
    company = companies_repo.fetch_from_ticker(conn, analysis.ticker)
    basis = await market_prices.fetch_price_basis(
        analysis.ticker, typed=None, fallback_currency=company.currency if company else None, value_currencies=[]
    )
    context = _buy_price_context(analysis, basis)
    return templates.TemplateResponse(request, "partials/analysis_buy_price.html", context)


@router.get("/analyses/{analysis_id:int}/price", name="analysis_buy_price_fragment")
async def analysis_buy_price_fragment(request: Request, analysis_id: int, conn=Depends(get_connection)):
    return await _buy_price(request, conn, analysis_id)


@router.post("/analyses/{analysis_id:int}/buy-below", name="analysis_buy_below_save")
async def analysis_buy_below_save(
    request: Request, analysis_id: int, buy_below: str = Form(default=""), conn=Depends(get_connection)
):
    """
    Saves the price worth paying - in the major unit of the currency the stock
    trades in, which is the currency the line beneath names - and answers with
    that line, worked out against the latest close.

    An emptied box clears it, which leaves the thesis with no price to wait
    for. A price that is not one is left unsaved and said so in that line -
    a notice, as the price box on Consolidated Analysis answers one, rather
    than an error page over a mistyped number.
    """
    analysis = _analysis(conn, analysis_id)
    typed = _clean(buy_below).replace(",", "")
    price = None
    if typed:
        try:
            price = float(typed)
        except ValueError:
            price = None
        if price is None or not math.isfinite(price) or price <= 0:
            return templates.TemplateResponse(
                request,
                "partials/analysis_buy_price.html",
                _buy_price_context(analysis, error="A price has to be a number more than zero."),
            )
    analyses_repo.save_buy_below(conn, analysis_id, price)
    return await _buy_price(request, conn, analysis_id)


# --------------------------------------------------------------------- sections


@router.post("/analyses/sections/{section_id}/edit", name="analysis_section_edit")
def analysis_section_edit(
    section_id: int,
    title: str | None = Form(default=None),
    description: str | None = Form(default=None),
    conn=Depends(get_connection),
):
    """Renames a section or rewrites its description - whichever was posted."""
    if framework_repo.fetch_section(conn, section_id) is None:
        raise HTTPException(404, "This section no longer exists.")

    changes = {}
    if title is not None:
        changes["title"] = _required(title, "The name", MAX_TITLE)
    if description is not None:
        changes["description"] = _optional(description, "The description", MAX_TEXT)
    if not changes:
        raise HTTPException(400, "Nothing to save.")

    framework_repo.update_section(conn, section_id, **changes)
    return {field: value or "" for field, value in changes.items()}


def _save_section_order(conn, analysis_id: int | None, section_ids: list[int]) -> dict:
    """
    Saves the order of one framework's sections: every id, first to last, as
    its tiles now show them (static/js/reorder.js) - the same shape as a
    section's headings, and refused in the same way when it has fallen out of
    step.
    """
    stored = [s.id for s in framework_repo.fetch_sections(conn, analysis_id)]
    _same_items(section_ids, stored, "sections")
    framework_repo.reorder_sections(conn, analysis_id, section_ids)
    return {"order": section_ids}


@router.post("/analyses/framework/order", name="analysis_sections_order")
def analysis_sections_order(section: list[int] = Form(default=[]), conn=Depends(get_connection)):
    """The template's sections, moved on the Analysis Framework page."""
    return _save_section_order(conn, None, section)


@router.post("/analyses/{analysis_id:int}/order", name="business_sections_order")
def business_sections_order(
    analysis_id: int, section: list[int] = Form(default=[]), conn=Depends(get_connection)
):
    """A business analysis's own sections, moved on its page. The template's stay where they are."""
    if analyses_repo.fetch(conn, analysis_id) is None:
        raise HTTPException(404, "This analysis no longer exists.")
    return _save_section_order(conn, analysis_id, section)


def _add_section(request: Request, conn, analysis, title: str | None):
    """
    Adds a section after the last of one framework's - the template's when
    `analysis` is None - and answers with its tile for htmx to insert.
    """
    title = _required(title, "The name", MAX_TITLE)
    section = framework_repo.insert_section(conn, analysis.id if analysis else None, title)
    # `just_added` focuses the new tile's link, so Enter opens it - its
    # headings are what a new section is for.
    context = {"analysis": analysis, "section": section, "just_added": True}
    return templates.TemplateResponse(request, "partials/framework_section.html", context)


@router.post("/analyses/framework/sections", name="analysis_section_add")
def analysis_section_add(request: Request, title: str = Form(default=""), conn=Depends(get_connection)):
    """
    Adds a section to the template. Analyses already started do not get it;
    those started afterwards do.
    """
    return _add_section(request, conn, None, title)


@router.post("/analyses/{analysis_id:int}/sections", name="business_section_add")
def business_section_add(
    request: Request, analysis_id: int, title: str = Form(default=""), conn=Depends(get_connection)
):
    """Adds a section to a business analysis alone. The template and the other analyses are untouched."""
    analysis = analyses_repo.fetch(conn, analysis_id)
    if analysis is None:
        raise HTTPException(404, "This analysis no longer exists.")
    return _add_section(request, conn, analysis, title)


def _delete_section(conn, analysis_id: int | None, section_id: int) -> None:
    """
    Removes the section, if it is still there, from the framework whose address
    it was posted to - never from another one. Already gone is not an error:
    the page it was removed from is about to be shown again without it.
    """
    section = framework_repo.fetch_section(conn, section_id)
    if section is None:
        return
    if section.analysis_id != analysis_id:
        raise HTTPException(404, "This section belongs to another framework.")
    framework_repo.delete_section(conn, section_id)


@router.post("/analyses/framework/sections/{section_id:int}/delete", name="analysis_section_delete")
def analysis_section_delete(request: Request, section_id: int, conn=Depends(get_connection)):
    """
    Removes one of the template's sections, with its headings and questions.
    Analyses already started keep their copies of it.
    """
    _delete_section(conn, None, section_id)
    return RedirectResponse(request.url_for("analysis_framework_page"), status_code=303)


@router.post("/analyses/{analysis_id:int}/sections/{section_id:int}/delete", name="business_section_delete")
def business_section_delete(request: Request, analysis_id: int, section_id: int, conn=Depends(get_connection)):
    """
    Removes one of a business analysis's sections, with its headings, its
    questions and their answers. The template's is untouched, as are the other
    analyses'.
    """
    _delete_section(conn, analysis_id, section_id)
    return RedirectResponse(request.url_for("business_analysis_page", analysis_id=analysis_id), status_code=303)


# --------------------------------------------------------------------- headings


@router.post("/analyses/sections/{section_id}/headings", name="analysis_heading_add")
def analysis_heading_add(
    request: Request, section_id: int, title: str = Form(default=""), conn=Depends(get_connection)
):
    """Adds a heading after the last one, and answers with its card for htmx to insert."""
    if framework_repo.fetch_section(conn, section_id) is None:
        raise HTTPException(404, "This section no longer exists.")
    heading = framework_repo.insert_heading(conn, section_id, _required(title, "The heading", MAX_TITLE))
    # `just_added` focuses the new card's question box, since questions are
    # what a new heading is for.
    context = {"heading": heading, "just_added": True, "saves_answers": _saves_answers(conn, section_id)}
    return templates.TemplateResponse(request, "partials/framework_heading.html", context)


@router.post("/analyses/sections/{section_id}/order", name="analysis_headings_order")
def analysis_headings_order(
    section_id: int, heading: list[int] = Form(default=[]), conn=Depends(get_connection)
):
    """
    Saves the order of a section's headings: every id, top to bottom, as the
    page now shows them (static/js/reorder.js). The whole order rather than
    "move this one up", so saving the same order twice changes nothing.
    """
    if framework_repo.fetch_section(conn, section_id) is None:
        raise HTTPException(404, "This section no longer exists.")
    _same_items(heading, [h.id for h in framework_repo.fetch_headings(conn, section_id)], "headings")
    framework_repo.reorder_headings(conn, section_id, heading)
    return {"order": heading}


@router.post("/analyses/headings/{heading_id}/edit", name="analysis_heading_edit")
def analysis_heading_edit(heading_id: int, title: str = Form(default=""), conn=Depends(get_connection)):
    if framework_repo.fetch_heading(conn, heading_id) is None:
        raise HTTPException(404, "This heading no longer exists.")
    title = _required(title, "The heading", MAX_TITLE)
    framework_repo.update_heading(conn, heading_id, title)
    return {"title": title}


@router.post("/analyses/headings/{heading_id}/delete", name="analysis_heading_delete")
def analysis_heading_delete(heading_id: int, conn=Depends(get_connection)):
    """
    Removes a heading and its questions - and on a business analysis, their
    answers. Answers with nothing, which htmx swaps in for the card - also when
    the heading was already gone, since the card still needs to go.
    """
    framework_repo.delete_heading(conn, heading_id)
    return HTMLResponse("")


# -------------------------------------------------------------------- questions


@router.post("/analyses/headings/{heading_id}/questions", name="analysis_question_add")
def analysis_question_add(
    request: Request, heading_id: int, text: str = Form(default=""), conn=Depends(get_connection)
):
    """Adds a question after the heading's last, and answers with its row for htmx to insert."""
    heading = framework_repo.fetch_heading(conn, heading_id)
    if heading is None:
        raise HTTPException(404, "This heading no longer exists.")
    question = framework_repo.insert_question(conn, heading_id, _required(text, "The question", MAX_TEXT))
    saves_answers = _saves_answers(conn, heading.section_id)
    # Marked by the rule of the framework it was added to (app/models.py).
    context = {"question": replace(question, in_analysis=saves_answers), "saves_answers": saves_answers}
    return templates.TemplateResponse(request, "partials/framework_question.html", context)


@router.post("/analyses/headings/{heading_id}/order", name="analysis_questions_order")
def analysis_questions_order(
    heading_id: int, question: list[int] = Form(default=[]), conn=Depends(get_connection)
):
    """Saves the order of a heading's questions, as dragged - the same shape as the headings'."""
    if framework_repo.fetch_heading(conn, heading_id) is None:
        raise HTTPException(404, "This heading no longer exists.")
    _same_items(question, [q.id for q in framework_repo.fetch_questions(conn, heading_id)], "questions")
    framework_repo.reorder_questions(conn, heading_id, question)
    return {"order": question}


@router.post("/analyses/questions/{question_id}/edit", name="analysis_question_edit")
def analysis_question_edit(question_id: int, text: str = Form(default=""), conn=Depends(get_connection)):
    if framework_repo.fetch_question(conn, question_id) is None:
        raise HTTPException(404, "This question no longer exists.")
    text = _required(text, "The question", MAX_TEXT)
    framework_repo.update_question(conn, question_id, text)
    return {"text": text}


@router.post("/analyses/questions/{question_id}/prompt", name="analysis_prompt_save")
def analysis_prompt_save(question_id: int, prompt: str = Form(default=""), conn=Depends(get_connection)):
    """
    Saves the prompt under a question, sent by its box when the check beside
    it is clicked (static/js/prompts.js). The template's are saved as well as
    an analysis's - a new analysis starts with a copy of them. Kept as written,
    line breaks and all, and only trimmed at the ends; an emptied prompt
    stores nothing. Answers with what was stored, which the page then shows.
    """
    if framework_repo.fetch_question(conn, question_id) is None:
        raise HTTPException(404, "This question no longer exists.")
    prompt = prompt.strip()
    if len(prompt) > MAX_PROMPT:
        raise HTTPException(400, f"The prompt is too long - keep it under {MAX_PROMPT:,} characters.")
    framework_repo.save_prompt(conn, question_id, prompt or None)
    return {"prompt": prompt}


@router.post("/analyses/questions/{question_id}/answer", name="analysis_answer_save")
def analysis_answer_save(question_id: int, answer: str = Form(default=""), conn=Depends(get_connection)):
    """
    Saves what is written under one of a business analysis's questions, sent by
    its answer box as it is typed (static/js/answers.js). Kept as written - an
    answer can run to paragraphs, so its line breaks stay - and only trimmed at
    the ends; an emptied box stores nothing. Answers with it rendered from
    Markdown (app/services/markdown.py), which the box shows once it is left.
    """
    exists, analysis_id = framework_repo.question_scope(conn, question_id)
    if not exists:
        raise HTTPException(404, "This question no longer exists.")
    if analysis_id is None:
        raise HTTPException(400, "The template's answers are not saved.")
    answer = answer.strip()
    if len(answer) > MAX_ANSWER:
        raise HTTPException(400, f"The answer is too long - keep it under {MAX_ANSWER:,} characters.")
    framework_repo.save_answer(conn, question_id, answer or None)
    return {"html": markdown.to_html(answer)}


@router.post("/analyses/questions/{question_id}/monitor", name="analysis_question_monitor")
def analysis_question_monitor(question_id: int, monitored: bool = Form(...), conn=Depends(get_connection)):
    """
    Marks one of a business analysis's questions to monitor, or stops
    monitoring it - sent by its flag (static/js/monitor.js), beside the
    question on its section page and in the analysis's To Monitor list.
    Answers with whether it now is, which the flag then shows.
    """
    exists, analysis_id = framework_repo.question_scope(conn, question_id)
    if not exists:
        raise HTTPException(404, "This question no longer exists.")
    if analysis_id is None:
        raise HTTPException(400, "The template's questions are not monitored - only an analysis's are.")
    framework_repo.set_monitored(conn, question_id, monitored)
    return {"monitored": monitored}


@router.post("/analyses/questions/{question_id}/delete", name="analysis_question_delete")
def analysis_question_delete(question_id: int, conn=Depends(get_connection)):
    """Answers with nothing, which htmx swaps in for the row."""
    framework_repo.delete_question(conn, question_id)
    return HTMLResponse("")


# -------------------------------------------------------------- copying prompts


def _business_section(conn, section_id: int):
    """
    A business analysis's section, whole - its headings and their questions -
    and the analysis it belongs to. The template's sections name no company,
    so they have no message to copy.
    """
    stored = framework_repo.fetch_section(conn, section_id)
    if stored is None:
        raise HTTPException(404, "This section no longer exists.")
    if stored.analysis_id is None:
        raise HTTPException(400, "The template names no company - copy its prompts from a business analysis.")
    analysis = analyses_repo.fetch(conn, stored.analysis_id)
    section = next(s for s in framework_repo.fetch_framework(conn, stored.analysis_id) if s.id == section_id)
    return analysis, section


def _prompts_text(analysis, section) -> PlainTextResponse:
    if not section.question_count:
        raise HTTPException(400, "There are no questions here to copy yet.")
    return PlainTextResponse(combined_prompt(analysis, section))


@router.get("/analyses/sections/{section_id}/prompts", name="analysis_section_prompts")
def analysis_section_prompts(section_id: int, conn=Depends(get_connection)):
    """
    Every prompt in one of a business analysis's sections, as one message for
    an AI model that names the company (app/services/combined_prompt.py). Read
    when its copy button is clicked, so a prompt changed a moment ago is in it.
    """
    return _prompts_text(*_business_section(conn, section_id))


@router.get("/analyses/headings/{heading_id}/prompts", name="analysis_heading_prompts")
def analysis_heading_prompts(heading_id: int, conn=Depends(get_connection)):
    """The same message as the section's, with only this heading's prompts in it."""
    heading = framework_repo.fetch_heading(conn, heading_id)
    if heading is None:
        raise HTTPException(404, "This heading no longer exists.")
    analysis, section = _business_section(conn, heading.section_id)
    only = replace(section, headings=tuple(h for h in section.headings if h.id == heading_id))
    return _prompts_text(analysis, only)


# ------------------------------------------------------- answering with Claude
#
# Claude answers a business analysis's questions in their boxes
# (app/services/claude_answers.py): one question from the button beside it, or
# every unanswered question in a section or under a heading at once, in the
# background. Starting one answers with the run to follow; the page then asks
# how the analysis's runs are going until they are done (static/js/claude.js).


def _start_claude(conn, analysis, section, replacing: dict[int, str | None]) -> dict:
    """
    Starts Claude on every question left in `section`, which is refused when
    there is no API key to ask with, the company is a made-up demo one, or
    another run is still answering one of them.
    """
    if not claude_answers.available():
        raise HTTPException(
            400, "Answering with Claude needs an Anthropic API key: add ANTHROPIC_API_KEY to .env and restart the app."
        )
    if analysis.ticker and demo_data.is_demo_ticker(analysis.ticker):
        raise HTTPException(400, f"{analysis.company_name} is a made-up demo company, so there is nothing for Claude to read about it.")
    questions = claude_answers.questions_in_order(section)
    if claude_answers.runs.busy(q.id for q in questions):
        raise HTTPException(
            409,
            "Claude is already answering this question." if len(questions) == 1
            else "Claude is already answering some of these questions - wait for it to finish, or stop it.",
        )
    figures = analysis_figures.stored_figures(conn, analysis.ticker)
    run = claude_answers.start(analysis, section, figures, replacing)
    return {"run": run.id, "questions": [q.id for q in questions]}


def _unanswered(section):
    """The section with only its unanswered questions left, and none of its headings without one."""
    headings = tuple(
        replace(heading, questions=tuple(q for q in heading.questions if not q.answer)) for heading in section.headings
    )
    return replace(section, headings=tuple(h for h in headings if h.questions))


@router.post("/analyses/questions/{question_id}/claude", name="analysis_question_claude")
async def analysis_question_claude(question_id: int, conn=Depends(get_connection)):
    """
    Claude answers one of a business analysis's questions, replacing the answer
    it has - the page asks before that - unless it is changed while Claude writes.
    """
    question = framework_repo.fetch_question(conn, question_id)
    if question is None:
        raise HTTPException(404, "This question no longer exists.")
    heading = framework_repo.fetch_heading(conn, question.heading_id)
    analysis, section = _business_section(conn, heading.section_id)
    only = replace(
        section,
        headings=tuple(
            replace(h, questions=tuple(q for q in h.questions if q.id == question_id))
            for h in section.headings
            if h.id == heading.id
        ),
    )
    return _start_claude(conn, analysis, only, {question_id: question.answer})


def _start_unanswered(conn, analysis, section) -> dict:
    unanswered = _unanswered(section)
    if not unanswered.question_count:
        raise HTTPException(400, "Every question here already has an answer.")
    return _start_claude(conn, analysis, unanswered, {})


@router.post("/analyses/sections/{section_id}/claude", name="analysis_section_claude")
async def analysis_section_claude(section_id: int, conn=Depends(get_connection)):
    """Claude answers every question in one of a business analysis's sections that has no answer yet."""
    return _start_unanswered(conn, *_business_section(conn, section_id))


@router.post("/analyses/headings/{heading_id}/claude", name="analysis_heading_claude")
async def analysis_heading_claude(heading_id: int, conn=Depends(get_connection)):
    """The same, under one heading."""
    heading = framework_repo.fetch_heading(conn, heading_id)
    if heading is None:
        raise HTTPException(404, "This heading no longer exists.")
    analysis, section = _business_section(conn, heading.section_id)
    only = replace(section, headings=tuple(h for h in section.headings if h.id == heading_id))
    return _start_unanswered(conn, analysis, only)


@router.get("/analyses/{analysis_id:int}/claude", name="analysis_claude_status")
def analysis_claude_status(analysis_id: int):
    """How the analysis's runs are going, and where each of their questions has got to."""
    return claude_answers.runs.status(analysis_id)


@router.post("/analyses/claude/{run_id}/stop", name="analysis_claude_stop")
def analysis_claude_stop(run_id: str):
    """
    Stops a run. The answers it finished are saved already, and stay; the one
    it was writing is dropped.
    """
    run = claude_answers.runs.get(run_id)
    if run is None:
        raise HTTPException(404, "Claude has already finished.")
    claude_answers.stop(run)
    return {"stopped": True}
