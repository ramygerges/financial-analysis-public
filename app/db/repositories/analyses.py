"""
Business analyses: one per company, each its own copy of the analysis
framework (see migrations/007). This module has the companies; the copies -
sections, headings, questions and their answers - are in the framework tables,
read and changed through the framework repository.
"""

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from app.db.repositories import framework as framework_repo
from app.db.repositories._rowmapping import row_to_model
from app.db.tables import analyses as analyses_table
from app.db.tables import framework_headings as headings_table
from app.db.tables import framework_questions as questions_table
from app.db.tables import framework_sections as sections_table
from app.models import Analysis


def fetch_all(conn: Connection) -> list[Analysis]:
    """
    Every analysis, alphabetically by company, with how far through it is and
    how many of its questions are monitored.
    """
    stmt = (
        sa.select(
            analyses_table,
            sa.func.count(questions_table.c.id).label("question_count"),
            # COUNT of a column counts its non-NULLs, and an answer left empty
            # is stored as NULL.
            sa.func.count(questions_table.c.answer).label("answered_count"),
            # And a question not monitored has no monitored_at.
            sa.func.count(questions_table.c.monitored_at).label("monitored_count"),
        )
        .select_from(
            analyses_table.outerjoin(sections_table, sections_table.c.analysis_id == analyses_table.c.id)
            .outerjoin(headings_table, headings_table.c.section_id == sections_table.c.id)
            .outerjoin(questions_table, questions_table.c.heading_id == headings_table.c.id)
        )
        .group_by(analyses_table.c.id)
        .order_by(sa.func.lower(analyses_table.c.company_name), analyses_table.c.id)
    )
    return [row_to_model(row, Analysis) for row in conn.execute(stmt).mappings().all()]


def fetch(conn: Connection, analysis_id: int) -> Analysis | None:
    row = conn.execute(sa.select(analyses_table).where(analyses_table.c.id == analysis_id)).mappings().first()
    return row_to_model(row, Analysis) if row else None


def find_by_ticker(conn: Connection, ticker: str) -> Analysis | None:
    row = conn.execute(sa.select(analyses_table).where(analyses_table.c.ticker == ticker)).mappings().first()
    return row_to_model(row, Analysis) if row else None


def find_by_name(conn: Connection, company_name: str) -> Analysis | None:
    """Any analysis of a company by this name, ignoring case - with a ticker or without."""
    stmt = sa.select(analyses_table).where(sa.func.lower(analyses_table.c.company_name) == company_name.lower())
    row = conn.execute(stmt.order_by(analyses_table.c.id)).mappings().first()
    return row_to_model(row, Analysis) if row else None


def delete(conn: Connection, analysis_id: int) -> int:
    """
    Removes one analysis, and with it its copy of the framework and every
    answer in it - the foreign keys cascade from section to heading to
    question. The template has no analysis_id and is never touched.
    """
    result = conn.execute(sa.delete(analyses_table).where(analyses_table.c.id == analysis_id))
    conn.commit()
    return result.rowcount


def set_verdict(conn: Connection, analysis_id: int, verdict: str | None) -> datetime | None:
    """
    Sets the verdict, or - with None - puts the analysis back to undecided.

    `decided_at` is written with it, so the page can say since when, and
    cleared with it - and handed back, since that is what the page then shows.
    Nothing else is touched: the reason and the thesis both stay, whichever
    verdict they belong to, so changing your mind twice loses neither.
    """
    decided = datetime.now() if verdict else None
    conn.execute(
        sa.update(analyses_table)
        .where(analyses_table.c.id == analysis_id)
        .values(verdict=verdict, decided_at=decided)
    )
    conn.commit()
    return decided


def save_reason(conn: Connection, analysis_id: int, reason: str | None) -> None:
    """Why it was rejected, as written - Markdown. None when the box is emptied."""
    _save(conn, analysis_id, reason=reason)


def save_thesis_eli5(conn: Connection, analysis_id: int, eli5: str | None) -> None:
    """The thesis explained like you are five, which the Analyses list shows - Markdown too."""
    _save(conn, analysis_id, thesis_eli5=eli5)


def save_thesis(conn: Connection, analysis_id: int, thesis: str | None) -> None:
    """The case for owning it, in full - Markdown, like an answer."""
    _save(conn, analysis_id, thesis=thesis)


def save_buy_below(conn: Connection, analysis_id: int, price: float | None) -> None:
    """
    The price worth paying, in the major unit of the currency the stock trades
    in. None clears it, which leaves the thesis with no price to wait for.
    """
    _save(conn, analysis_id, buy_below=price)


def _save(conn: Connection, analysis_id: int, **values) -> None:
    conn.execute(sa.update(analyses_table).where(analyses_table.c.id == analysis_id).values(**values))
    conn.commit()


def create(conn: Connection, ticker: str | None, company_name: str) -> int:
    """
    Starts an analysis: the company, and its own copy of the template as it
    stands now. One commit for both, so a failure part-way leaves neither.
    Raises IntegrityError if the ticker already has an analysis.
    """
    analysis_id = conn.execute(
        sa.insert(analyses_table).values(ticker=ticker, company_name=company_name)
    ).inserted_primary_key[0]
    framework_repo.copy_template(conn, analysis_id)
    conn.commit()
    return analysis_id
