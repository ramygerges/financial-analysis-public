"""
The Claude Desktop connector (app/mcp_server.py), called the way Claude calls
it: through an MCP client connected to the server, here in-process. What is
pinned is what Claude can see and do - every analysis and section, a section's
unanswered questions with the investor's figures, and saving an answer only
where one may be saved.
"""

import json
from datetime import date

import pytest
import sqlalchemy as sa
from mcp import Client

from app import mcp_server
from app.db.repositories import analyses as analyses_repo
from app.db.repositories import companies, income_statements
from app.db.repositories import framework as framework_repo
from app.db.tables import framework_sections
from app.services import analysis_figures, claude_answers
from tests.fixtures.sample_data import make_company, make_income_statement


@pytest.fixture
def claude(monkeypatch, test_engine):
    """Claude's side of the connector, reaching the throwaway database."""
    monkeypatch.setattr(mcp_server, "get_engine", lambda: test_engine)
    # A client connects once: each call opens its own.
    return lambda: Client(mcp_server.server)


@pytest.fixture
def pop_mart(conn):
    """An analysis of Pop Mart: Business Economics, with three questions under two headings, and Growth Runway."""
    economics = conn.execute(sa.insert(framework_sections).values(title="Business Economics", position=1, description="What it earns."))
    conn.execute(sa.insert(framework_sections).values(title="Growth Runway", position=2))
    conn.commit()
    figures = framework_repo.insert_heading(conn, economics.inserted_primary_key[0], "Financial Information")
    revenue = framework_repo.insert_question(conn, figures.id, "Revenue (latest fiscal year)")
    framework_repo.save_prompt(conn, revenue.id, "Revenue for the latest fiscal year, and its growth")
    framework_repo.insert_question(conn, figures.id, "Operating margin")
    resilience = framework_repo.insert_heading(conn, economics.inserted_primary_key[0], "Resilience")
    framework_repo.insert_question(conn, resilience.id, "How cyclical is demand?")
    return analyses_repo.create(conn, "9992.HK", "Pop Mart")


def questions(conn, analysis_id):
    conn.rollback()  # A fresh look, at what the connector committed through its own connection.
    economics = framework_repo.fetch_framework(conn, analysis_id)[0]
    return [q for h in economics.headings for q in h.questions]


async def call(client, tool, **arguments):
    async with client() as session:
        return await session.call_tool(tool, arguments)


def read(result) -> dict:
    """What a tool answered, as Claude reads it: JSON, in its text."""
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


class TestTheTools:
    async def test_claude_sees_three_tools_and_which_only_read(self, claude):
        async with claude() as session:
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
        assert set(tools) == {"list_analyses", "get_section", "save_answer"}
        assert tools["list_analyses"].annotations.read_only_hint is True
        assert tools["get_section"].annotations.read_only_hint is True
        assert tools["save_answer"].annotations.read_only_hint is False
        assert "replace" in tools["save_answer"].input_schema["properties"]


class TestListingAnalyses:
    async def test_every_analysis_with_its_sections_and_how_far_each_is_answered(self, claude, conn, pop_mart):
        first = questions(conn, pop_mart)[0]
        framework_repo.save_answer(conn, first.id, "13.0B")
        (analysis,) = read(await call(claude, "list_analyses"))["analyses"]
        economics, runway = framework_repo.fetch_framework(conn, pop_mart)
        assert analysis == {
            "analysis_id": pop_mart,
            "company": "Pop Mart",
            "ticker": "9992.HK",
            "verdict": None,
            "sections": [
                {"section_id": economics.id, "title": "Business Economics", "questions": 3, "answered": 1},
                {"section_id": runway.id, "title": "Growth Runway", "questions": 0, "answered": 0},
            ],
        }


class TestReadingASection:
    async def test_its_unanswered_questions_with_their_prompts_and_how_to_answer(self, claude, conn, pop_mart):
        revenue, margin, cyclical = questions(conn, pop_mart)
        framework_repo.save_answer(conn, margin.id, "18%")
        section = framework_repo.fetch_framework(conn, pop_mart)[0]
        result = read(await call(claude, "get_section", section_id=section.id))
        assert result["company"] == "Pop Mart (ticker 9992.HK)"
        assert result["section"] == "Business Economics"
        assert result["how_to_answer"] == claude_answers.SYSTEM_PROMPT
        assert result["unanswered"] == 2
        assert result["questions"] == [
            {
                "question_id": revenue.id,
                "heading": "Financial Information",
                "question": "Revenue (latest fiscal year)",
                "prompt": "Revenue for the latest fiscal year, and its growth",
            },
            {"question_id": cyclical.id, "heading": "Resilience", "question": "How cyclical is demand?", "prompt": None},
        ]

    async def test_answered_questions_too_when_asked_for(self, claude, conn, pop_mart):
        margin = questions(conn, pop_mart)[1]
        framework_repo.save_answer(conn, margin.id, "18%")
        section = framework_repo.fetch_framework(conn, pop_mart)[0]
        result = read(await call(claude, "get_section", section_id=section.id, include_answered=True))
        assert [q.get("answer") for q in result["questions"]] == [None, "18%", None]

    async def test_with_the_investors_figures_or_word_that_there_are_none(self, claude, conn, pop_mart):
        section = framework_repo.fetch_framework(conn, pop_mart)[0]
        none_stored = read(await call(claude, "get_section", section_id=section.id))
        assert none_stored["figures"] == claude_answers.NO_FIGURES

        company = companies.insert(conn, make_company(ticker="9992.HK"))
        income_statements.bulk_insert_new(conn, [make_income_statement(company.id, date(2025, 12, 31))])
        conn.commit()
        stored = read(await call(claude, "get_section", section_id=section.id))
        assert stored["figures"] == analysis_figures.stored_figures(conn, "9992.HK")
        assert "| Revenue | 100.00M |" in stored["figures"]

        without = read(await call(claude, "get_section", section_id=section.id, include_figures=False))
        assert "figures" not in without

    async def test_the_template_and_a_missing_section_are_refused(self, claude, conn, pop_mart):
        template = framework_repo.fetch_framework(conn)[0]
        on_template = await call(claude, "get_section", section_id=template.id)
        missing = await call(claude, "get_section", section_id=999_999)
        assert on_template.is_error and "template" in on_template.content[0].text
        assert missing.is_error and "There is no section 999999" in missing.content[0].text


class TestSavingAnAnswer:
    async def test_it_goes_into_the_box(self, claude, conn, pop_mart):
        revenue = questions(conn, pop_mart)[0]
        result = read(await call(claude, "save_answer", question_id=revenue.id, answer="  **13.0B** in 2025  \n"))
        assert result == {
            "saved": True,
            "question_id": revenue.id,
            "question": "Revenue (latest fiscal year)",
            "company": "Pop Mart",
            "replaced": False,
        }
        assert questions(conn, pop_mart)[0].answer == "**13.0B** in 2025"

    async def test_an_answer_already_written_is_kept_unless_replacing_was_asked_for(self, claude, conn, pop_mart):
        revenue = questions(conn, pop_mart)[0]
        framework_repo.save_answer(conn, revenue.id, "My own")
        refused = await call(claude, "save_answer", question_id=revenue.id, answer="Claude's")
        assert refused.is_error and "already has an answer, which was kept" in refused.content[0].text
        assert questions(conn, pop_mart)[0].answer == "My own"

        replaced = await call(claude, "save_answer", question_id=revenue.id, answer="Claude's", replace=True)
        assert read(replaced)["replaced"] is True
        assert questions(conn, pop_mart)[0].answer == "Claude's"

    async def test_nothing_is_saved_where_it_should_not_be(self, claude, conn, pop_mart):
        revenue = questions(conn, pop_mart)[0]
        template_question = framework_repo.fetch_framework(conn)[0].headings[0].questions[0]
        empty = await call(claude, "save_answer", question_id=revenue.id, answer="   ")
        too_long = await call(claude, "save_answer", question_id=revenue.id, answer="x" * 20_001)
        on_template = await call(claude, "save_answer", question_id=template_question.id, answer="An answer")
        missing = await call(claude, "save_answer", question_id=999_999, answer="An answer")
        assert all(result.is_error for result in (empty, too_long, on_template, missing))
        assert "an answer box holds 20,000" in too_long.content[0].text
        assert "template" in on_template.content[0].text
        conn.rollback()
        assert questions(conn, pop_mart)[0].answer is None
        assert framework_repo.fetch_question(conn, template_question.id).answer is None
