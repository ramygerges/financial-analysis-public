"""
The Claude Desktop connector: this app's business analyses opened to Claude, in
the Claude app, as an MCP server - so Claude can answer an analysis's questions
straight into their boxes on the investor's own Claude plan, rather than
through Anthropic's API, which the Answer with Claude buttons use and bill
separately (app/services/claude_answers.py).

Same job, same rules. Claude is given the investor's own figures for the
company (app/services/analysis_figures.py) and told to take every figure from
them, reading the filings only for what they don't have. It answers only the
questions that have no answer, and a written answer is never replaced unless
the investor asks.

Three tools:

- `list_analyses`: every analysis, and each of its sections with how far it is
  answered - where Claude finds the section the investor means;
- `get_section`: a section ready to answer - its unanswered questions, each
  with its prompt, the investor's figures and how to answer;
- `save_answer`: one answer, into its box.

Claude Desktop starts it - `python -m app.mcp_server` - and talks to it over
stdin and stdout, so nothing else may ever be printed to stdout. It reads the
database named in the project's .env, the same one the app uses: an answer
saved here is on the analysis's page at the next refresh.
"""

import os
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from app.db.engine import get_engine
from app.db.repositories import analyses as analyses_repo
from app.db.repositories import framework as framework_repo
from app.routers.analyses import MAX_ANSWER
from app.services import analysis_figures, claude_answers
from app.services.combined_prompt import company_label

PROJECT_ROOT = Path(__file__).resolve().parent.parent

INSTRUCTIONS = """\
This connects to the investor's own financial-analysis app. Every business they research is put \
through the same framework - sections of questions under headings, each with an answer box - and \
these tools let you answer those questions for them, straight into the boxes.

To answer questions: find the analysis and the section the investor means with list_analyses, read \
the section with get_section - its unanswered questions, the investor's own figures for the company, \
and how to answer - research what the figures don't cover, then save each answer with save_answer as \
soon as it is written, rather than all at the end.

The investor's figures come first: use them for every figure they cover, and search the web and the \
company's filings only for figures they don't have and for what figures can't answer. If you can't \
search the web here, answer from the figures and say which answers need facts you couldn't check. \
Never replace an answer the investor has written unless they ask you to.\
"""

server = MCPServer(name="financial-analysis", title="Financial Analysis", instructions=INSTRUCTIONS)


@server.tool(title="List business analyses", annotations=ToolAnnotations(read_only_hint=True))
def list_analyses() -> dict:
    """
    Every business analysis in the investor's app: the company, its ticker, its
    verdict if one has been reached, and each of its sections with its
    section_id and how many of its questions are answered. Use it to find the
    section_id of the section the investor wants answered.
    """
    with get_engine().connect() as conn:
        analyses = []
        for analysis in analyses_repo.fetch_all(conn):
            sections = framework_repo.fetch_framework(conn, analysis.id)
            analyses.append(
                {
                    "analysis_id": analysis.id,
                    "company": analysis.company_name,
                    "ticker": analysis.ticker,
                    "verdict": analysis.verdict,
                    "sections": [
                        {
                            "section_id": section.id,
                            "title": section.title,
                            "questions": section.question_count,
                            "answered": section.answered_count,
                        }
                        for section in sections
                    ],
                }
            )
    return {"analyses": analyses}


@server.tool(title="Read a section to answer", annotations=ToolAnnotations(read_only_hint=True))
def get_section(section_id: int, include_answered: bool = False, include_figures: bool = True) -> dict:
    """
    One section of a business analysis, ready to answer: the company, how to
    answer, the investor's own figures for the company, and the section's
    questions - only those with no answer yet, unless include_answered is true.
    Each question has its question_id, its heading, the question, and its
    prompt: how the investor wants it asked. Answer the prompt when there is
    one, the question when there is not. Pass include_figures=false if you
    already have this company's figures from earlier in the conversation.
    """
    with get_engine().connect() as conn:
        stored = framework_repo.fetch_section(conn, section_id)
        if stored is None:
            raise ToolError(f"There is no section {section_id}. list_analyses gives every analysis's sections.")
        if stored.analysis_id is None:
            raise ToolError(
                f"Section {section_id} is the template every analysis starts from, which has no company to answer "
                "for. list_analyses gives each analysis's own sections."
            )
        analysis = analyses_repo.fetch(conn, stored.analysis_id)
        section = next(s for s in framework_repo.fetch_framework(conn, analysis.id) if s.id == section_id)
        figures = analysis_figures.stored_figures(conn, analysis.ticker) if include_figures else None

    questions = [
        {
            "question_id": question.id,
            "heading": heading.title,
            "question": question.text,
            "prompt": question.prompt,
            **({"answer": question.answer} if include_answered else {}),
        }
        for heading in section.headings
        for question in heading.questions
        if include_answered or not question.answer
    ]
    result = {
        "analysis_id": analysis.id,
        "company": company_label(analysis),
        "section": section.title,
        "description": section.description,
        "how_to_answer": claude_answers.SYSTEM_PROMPT,
        "questions": questions,
        "unanswered": sum(1 for h in section.headings for q in h.questions if not q.answer),
    }
    if include_figures:
        result["figures"] = figures or claude_answers.NO_FIGURES
    return result


@server.tool(
    title="Save an answer",
    annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True),
)
def save_answer(question_id: int, answer: str, replace: bool = False) -> dict:
    """
    Saves an answer, written in Markdown, into one question's answer box in the
    investor's app, where they will read it. Save each answer as soon as it is
    written. A question that already has an answer is refused unless replace
    is true - set replace only when the investor has asked for that answer to
    be replaced.
    """
    answer = answer.strip()
    if not answer:
        raise ToolError("The answer is empty. Nothing was saved.")
    if len(answer) > MAX_ANSWER:
        raise ToolError(
            f"The answer is {len(answer):,} characters, and an answer box holds {MAX_ANSWER:,}. "
            "Shorten it and save it again."
        )
    with get_engine().connect() as conn:
        question = framework_repo.fetch_question(conn, question_id)
        if question is None:
            raise ToolError(f"There is no question {question_id}. get_section gives a section's question_ids.")
        _, analysis_id = framework_repo.question_scope(conn, question_id)
        if analysis_id is None:
            raise ToolError(
                f"Question {question_id} is on the template, whose answers are not saved. "
                "get_section on an analysis's section gives the questions to answer."
            )
        if question.answer and not replace:
            raise ToolError(
                f"Question {question_id} already has an answer, which was kept. Pass replace=true only if the "
                "investor has asked for it to be replaced."
            )
        framework_repo.save_answer(conn, question_id, answer)
        analysis = analyses_repo.fetch(conn, analysis_id)
    return {
        "saved": True,
        "question_id": question_id,
        "question": question.text,
        "company": analysis.company_name,
        "replaced": bool(question.answer),
    }


def main() -> None:
    # Claude Desktop starts this from a directory of its own choosing; the
    # settings are read from the project's .env.
    os.chdir(PROJECT_ROOT)
    server.run("stdio")


if __name__ == "__main__":
    main()
