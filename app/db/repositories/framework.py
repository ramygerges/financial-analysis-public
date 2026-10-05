"""
The analysis framework: its sections, the headings within each section, and
the questions under each heading (see migrations/006) - the template's, and
each business analysis's own copy (migrations/007).

Read whole, one framework at a time. A framework is a few dozen rows, so every
page asks for all of it and picks out what it shows - one query per table,
assembled here, rather than a count query for the tiles and a nested one for a
section page that could disagree with each other.

Everything that changes a heading or question goes by its id, and so works the
same on the template and on an analysis. Only reading, adding a section and
the order of the sections - which belong to a framework as a whole - need to
be told which.
"""

from collections import defaultdict
from dataclasses import replace

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from app.db.repositories._rowmapping import row_to_model
from app.db.tables import framework_headings as headings_table
from app.db.tables import framework_questions as questions_table
from app.db.tables import framework_sections as sections_table
from app.models import FrameworkHeading, FrameworkQuestion, FrameworkSection


def _in_order(table: sa.Table) -> sa.Select:
    # `id` breaks ties, so two rows given the same position keep a stable order.
    return sa.select(table).order_by(table.c.position, table.c.id)


def _renumber(conn: Connection, parent: sa.Column, parent_id: int | None, ids: list[int]) -> None:
    """
    Numbers rows 1, 2, 3... in the order given, among one parent's children.
    The caller checks the ids are exactly that parent's; `parent` is in the
    WHERE so that a row from anywhere else could never be moved regardless. A
    `parent_id` of None - the template, as the sections' parent - compares as
    IS NULL.
    """
    table = parent.table
    for position, row_id in enumerate(ids, start=1):
        conn.execute(
            sa.update(table).where(table.c.id == row_id, parent == parent_id).values(position=position)
        )
    conn.commit()


def _next_position(conn: Connection, column: sa.Column, parent_id: int | None) -> int:
    """
    One after the last sibling's, so a new row always lands at the end. A
    `parent_id` of None - the template, as the sections' parent - compares as
    IS NULL, as in `_renumber`.
    """
    table = column.table
    stmt = sa.select(sa.func.coalesce(sa.func.max(table.c.position), 0) + 1).where(column == parent_id)
    return conn.execute(stmt).scalar_one()


# ---------------------------------------------------------------------- reading


def fetch_sections(conn: Connection, analysis_id: int | None = None) -> list[FrameworkSection]:
    """
    One framework's sections in order, without their headings: the template's
    by default, or the business analysis's whose id is given.
    """
    in_scope = (
        sections_table.c.analysis_id.is_(None)
        if analysis_id is None
        else sections_table.c.analysis_id == analysis_id
    )
    stmt = _in_order(sections_table).where(in_scope)
    return [row_to_model(row, FrameworkSection) for row in conn.execute(stmt).mappings().all()]


def fetch_framework(conn: Connection, analysis_id: int | None = None) -> list[FrameworkSection]:
    """
    One framework's sections in order, each carrying its headings and their
    questions: the template's by default, or the business analysis's whose id
    is given.
    """
    sections = fetch_sections(conn, analysis_id)
    section_ids = [section.id for section in sections]
    heading_rows = (
        conn.execute(_in_order(headings_table).where(headings_table.c.section_id.in_(section_ids))).mappings().all()
        if section_ids
        else []
    )
    heading_ids = [row["id"] for row in heading_rows]
    question_rows = (
        conn.execute(_in_order(questions_table).where(questions_table.c.heading_id.in_(heading_ids))).mappings().all()
        if heading_ids
        else []
    )

    # A business analysis's questions need an answer to be complete, the
    # template's only a prompt (app/models.py).
    in_analysis = analysis_id is not None
    questions = defaultdict(list)
    for row in question_rows:
        question = replace(row_to_model(row, FrameworkQuestion), in_analysis=in_analysis)
        questions[question.heading_id].append(question)

    headings = defaultdict(list)
    for row in heading_rows:
        heading = row_to_model(row, FrameworkHeading)
        headings[heading.section_id].append(replace(heading, questions=tuple(questions[heading.id])))

    return [replace(section, headings=tuple(headings[section.id])) for section in sections]


def copy_template(conn: Connection, analysis_id: int) -> None:
    """
    Gives a new business analysis its own copy of the template: every section,
    heading and question, prompts included, in the same order. Does NOT commit
    - the caller commits the analysis and its copy together, so a failure
    part-way leaves neither.
    """
    for section in fetch_framework(conn):
        section_id = conn.execute(
            sa.insert(sections_table).values(
                analysis_id=analysis_id,
                title=section.title,
                description=section.description,
                position=section.position,
            )
        ).inserted_primary_key[0]
        for heading in section.headings:
            heading_id = conn.execute(
                sa.insert(headings_table).values(section_id=section_id, title=heading.title, position=heading.position)
            ).inserted_primary_key[0]
            if heading.questions:
                conn.execute(
                    sa.insert(questions_table),
                    [
                        {
                            "heading_id": heading_id,
                            "text": question.text,
                            "prompt": question.prompt,
                            "position": question.position,
                        }
                        for question in heading.questions
                    ],
                )


def fetch_section(conn: Connection, section_id: int) -> FrameworkSection | None:
    """The section alone, without its headings."""
    row = conn.execute(sa.select(sections_table).where(sections_table.c.id == section_id)).mappings().first()
    return row_to_model(row, FrameworkSection) if row else None


def fetch_heading(conn: Connection, heading_id: int) -> FrameworkHeading | None:
    """The heading alone, without its questions."""
    row = conn.execute(sa.select(headings_table).where(headings_table.c.id == heading_id)).mappings().first()
    return row_to_model(row, FrameworkHeading) if row else None


def fetch_headings(conn: Connection, section_id: int) -> list[FrameworkHeading]:
    """One section's headings in order, without their questions."""
    stmt = _in_order(headings_table).where(headings_table.c.section_id == section_id)
    return [row_to_model(row, FrameworkHeading) for row in conn.execute(stmt).mappings().all()]


def fetch_question(conn: Connection, question_id: int) -> FrameworkQuestion | None:
    row = conn.execute(sa.select(questions_table).where(questions_table.c.id == question_id)).mappings().first()
    return row_to_model(row, FrameworkQuestion) if row else None


def question_scope(conn: Connection, question_id: int) -> tuple[bool, int | None]:
    """
    Whether the question exists, and the business analysis it belongs to - None
    for the template's.
    """
    stmt = (
        sa.select(sections_table.c.analysis_id)
        .select_from(
            questions_table.join(headings_table, headings_table.c.id == questions_table.c.heading_id).join(
                sections_table, sections_table.c.id == headings_table.c.section_id
            )
        )
        .where(questions_table.c.id == question_id)
    )
    row = conn.execute(stmt).first()
    return (row is not None, row[0] if row is not None else None)


def fetch_questions(conn: Connection, heading_id: int) -> list[FrameworkQuestion]:
    """One heading's questions in order."""
    stmt = _in_order(questions_table).where(questions_table.c.heading_id == heading_id)
    return [row_to_model(row, FrameworkQuestion) for row in conn.execute(stmt).mappings().all()]


# ---------------------------------------------------------------------- sections


def update_section(conn: Connection, section_id: int, **values) -> int:
    """`title` and/or `description` - whichever the caller is changing."""
    result = conn.execute(sa.update(sections_table).where(sections_table.c.id == section_id).values(**values))
    conn.commit()
    return result.rowcount


def insert_section(conn: Connection, analysis_id: int | None, title: str) -> FrameworkSection:
    """
    A new section after the last of one framework's: the template's when
    `analysis_id` is None, otherwise that analysis's. It starts with no
    description and no headings.
    """
    position = _next_position(conn, sections_table.c.analysis_id, analysis_id)
    result = conn.execute(
        sa.insert(sections_table).values(analysis_id=analysis_id, title=title, position=position)
    )
    conn.commit()
    return fetch_section(conn, result.inserted_primary_key[0])


def reorder_sections(conn: Connection, analysis_id: int | None, section_ids: list[int]) -> None:
    """The template's sections when `analysis_id` is None, otherwise that analysis's."""
    _renumber(conn, sections_table.c.analysis_id, analysis_id, section_ids)


def delete_section(conn: Connection, section_id: int) -> int:
    """
    Its headings go with it, and their questions - answers and all, on a
    business analysis: the foreign keys cascade.
    """
    result = conn.execute(sa.delete(sections_table).where(sections_table.c.id == section_id))
    conn.commit()
    return result.rowcount


# ---------------------------------------------------------------------- headings


def insert_heading(conn: Connection, section_id: int, title: str) -> FrameworkHeading:
    position = _next_position(conn, headings_table.c.section_id, section_id)
    result = conn.execute(
        sa.insert(headings_table).values(section_id=section_id, title=title, position=position)
    )
    conn.commit()
    return fetch_heading(conn, result.inserted_primary_key[0])


def update_heading(conn: Connection, heading_id: int, title: str) -> int:
    result = conn.execute(
        sa.update(headings_table).where(headings_table.c.id == heading_id).values(title=title)
    )
    conn.commit()
    return result.rowcount


def reorder_headings(conn: Connection, section_id: int, heading_ids: list[int]) -> None:
    _renumber(conn, headings_table.c.section_id, section_id, heading_ids)


def delete_heading(conn: Connection, heading_id: int) -> int:
    """Its questions go with it: the foreign key cascades."""
    result = conn.execute(sa.delete(headings_table).where(headings_table.c.id == heading_id))
    conn.commit()
    return result.rowcount


# --------------------------------------------------------------------- questions


def insert_question(conn: Connection, heading_id: int, text: str) -> FrameworkQuestion:
    position = _next_position(conn, questions_table.c.heading_id, heading_id)
    result = conn.execute(
        sa.insert(questions_table).values(heading_id=heading_id, text=text, position=position)
    )
    conn.commit()
    return fetch_question(conn, result.inserted_primary_key[0])


def reorder_questions(conn: Connection, heading_id: int, question_ids: list[int]) -> None:
    _renumber(conn, questions_table.c.heading_id, heading_id, question_ids)


def update_question(conn: Connection, question_id: int, text: str) -> int:
    result = conn.execute(
        sa.update(questions_table).where(questions_table.c.id == question_id).values(text=text)
    )
    conn.commit()
    return result.rowcount


def save_prompt(conn: Connection, question_id: int, prompt: str | None) -> int:
    result = conn.execute(
        sa.update(questions_table).where(questions_table.c.id == question_id).values(prompt=prompt)
    )
    conn.commit()
    return result.rowcount


def save_answer(conn: Connection, question_id: int, answer: str | None) -> int:
    result = conn.execute(
        sa.update(questions_table).where(questions_table.c.id == question_id).values(answer=answer)
    )
    conn.commit()
    return result.rowcount


def set_monitored(conn: Connection, question_id: int, monitored: bool) -> int:
    """
    Marks the question to monitor, or stops monitoring it. Marking one that is
    already marked keeps when it was first marked.
    """
    column = questions_table.c.monitored_at
    result = conn.execute(
        sa.update(questions_table)
        .where(questions_table.c.id == question_id)
        .values(monitored_at=sa.func.coalesce(column, sa.func.now()) if monitored else None)
    )
    conn.commit()
    return result.rowcount


def delete_question(conn: Connection, question_id: int) -> int:
    result = conn.execute(sa.delete(questions_table).where(questions_table.c.id == question_id))
    conn.commit()
    return result.rowcount
