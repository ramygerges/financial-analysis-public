"""
Claude answering a business analysis's questions in their boxes
(app/services/claude_answers.py), from the investor's own figures
(app/services/analysis_figures.py).

Claude itself is never asked: every test that starts a run stands a fake in
for `ask_claude`, which says what a reply would - its text in whatever pieces
the test likes, searches between them, and how it ended - so what is pinned is
everything this app does with a reply: splitting it into answers, saving each
in its box and nowhere it should not go, and saying what happened when one
could not be.
"""

import asyncio
from datetime import date

import httpx
import pytest
import sqlalchemy as sa

import app.db.engine as engine_module
from app.db.repositories import (
    analyses as analyses_repo,
)
from app.db.repositories import (
    balance_sheets,
    cash_flow_statements,
    companies,
    financial_metrics,
    income_statements,
)
from app.db.repositories import (
    framework as framework_repo,
)
from app.db.tables import framework_sections
from app.main import app as fastapi_app
from app.models import Analysis
from app.services import analysis_figures, claude_answers
from app.services.claude_answers import End, Status, Text, Usage
from tests.fixtures.sample_data import (
    make_balance_sheet,
    make_cash_flow_statement,
    make_company,
    make_financial_metrics,
    make_income_statement,
)

# ------------------------------------------------------- splitting the reply


def split(*pieces: str) -> claude_answers.AnswerSplitter:
    splitter = claude_answers.AnswerSplitter()
    for piece in pieces:
        splitter.feed(piece)
    splitter.close()
    return splitter


class TestSplittingTheReply:
    def test_each_marker_opens_an_answer_and_what_comes_before_the_first_is_dropped(self):
        splitter = split("Let me look.\n@@ANSWER 1@@\nRevenue was 1.2B.\n\n@@ANSWER 2@@\nMargins held.\n")
        assert splitter.answer(1) == "Revenue was 1.2B."
        assert splitter.answer(2) == "Margins held."

    def test_a_marker_split_across_pieces_is_still_one(self):
        splitter = split("@@ANSWER 1@@\nFirst.\n@@ANS", "WER ", "2@", "@\nSecond.")
        assert (splitter.answer(1), splitter.answer(2)) == ("First.", "Second.")

    def test_a_marker_with_no_line_break_before_it_still_counts(self):
        splitter = split("@@ANSWER 1@@First, ending a block.@@ANSWER 2@@Second.")
        assert (splitter.answer(1), splitter.answer(2)) == ("First, ending a block.", "Second.")

    def test_feeding_says_which_answers_a_marker_closed(self):
        splitter = claude_answers.AnswerSplitter()
        assert splitter.feed("@@ANSWER 1@@ one ") == []
        assert splitter.feed("more @@ANSWER 2@@ two @@ANSWER 3@@") == [1, 2]
        assert splitter.close() == 3

    def test_an_at_sign_in_an_answer_is_only_held_until_it_cannot_be_a_marker(self):
        splitter = claude_answers.AnswerSplitter()
        splitter.feed("@@ANSWER 1@@ Write to ir@")
        assert splitter.answer(1) == "Write to ir"
        splitter.feed("company.com")
        assert splitter.answer(1) == "Write to ir@company.com"

    def test_the_end_of_the_reply_belongs_to_the_last_answer(self):
        splitter = claude_answers.AnswerSplitter()
        splitter.feed("@@ANSWER 1@@ costs 5 @")
        assert splitter.close() == 1
        assert splitter.answer(1) == "costs 5 @"

    def test_a_reply_with_no_marker_answers_nothing(self):
        splitter = split("I could not find this company.")
        assert splitter.current is None
        assert splitter.answer(1) == ""


# ------------------------------------------------------------- the request


def a_section(conn, analysis_id):
    return framework_repo.fetch_framework(conn, analysis_id)[0]


class TestTheRequest:
    def section(self):
        from app.models import FrameworkHeading, FrameworkQuestion, FrameworkSection

        return FrameworkSection(
            "Business Economics", 1, "What the business earns.", id=1,
            headings=(
                FrameworkHeading(1, "Financial Information", 1, id=1, questions=(
                    FrameworkQuestion(1, "Revenue (latest fiscal year)", 1, id=11),
                    FrameworkQuestion(1, "Operating margin", 2, prompt="Operating margin, 10 years", id=12),
                )),
                FrameworkHeading(1, "Resilience", 2, id=2, questions=(
                    FrameworkQuestion(2, "How cyclical is demand?", 1, id=13),
                )),
            ),
        )

    def test_the_figures_come_first_and_are_cached(self):
        request = claude_answers.build_request(Analysis("Pop Mart", "9992.HK", id=1), self.section(), "# FIGURES")
        figures, questions = request["messages"][0]["content"]
        assert figures == {"type": "text", "text": "# FIGURES", "cache_control": {"type": "ephemeral"}}
        assert questions["text"].startswith("Answer each of the following 3 questions for Pop Mart (ticker 9992.HK).")
        assert request["system"] == claude_answers.SYSTEM_PROMPT

    def test_the_questions_are_numbered_as_the_page_shows_them_with_each_prompt_in_place_of_its_question(self):
        request = claude_answers.build_request(Analysis("Pop Mart", "9992.HK", id=1), self.section(), None)
        text = request["messages"][0]["content"][1]["text"]
        assert "@@ANSWER 1@@" in text
        assert (
            "## Business Economics\nWhat the business earns.\n\n### Financial Information\n\n"
            "1. Revenue (latest fiscal year)\n\n2. Operating margin, 10 years\n\n### Resilience\n\n"
            "3. How cyclical is demand?\n"
        ) in text
        assert [q.id for q in claude_answers.questions_in_order(self.section())] == [11, 12, 13]

    def test_without_figures_claude_is_told_there_are_none(self):
        request = claude_answers.build_request(Analysis("Acme"), self.section(), None)
        assert request["messages"][0]["content"][0] == {"type": "text", "text": claude_answers.NO_FIGURES}

    def test_one_question_is_asked_as_one(self):
        from dataclasses import replace

        section = self.section()
        one = replace(section, headings=section.headings[1:])
        text = claude_answers.build_request(Analysis("Acme"), one, None)["messages"][0]["content"][1]["text"]
        assert text.startswith("Answer the following question for Acme.")

    def test_what_claude_is_doing_reads_as_a_sentence(self):
        assert claude_answers.describe_tool_use("web_search", {"query": "Pop Mart annual report"}) == (
            "Searching the web for “Pop Mart annual report”"
        )
        assert claude_answers.describe_tool_use("web_fetch", {"url": "https://ir.example.com/ar.pdf"}) == (
            "Reading https://ir.example.com/ar.pdf"
        )
        assert claude_answers.describe_tool_use("code_execution", {}) == "Going through what it found"


# ----------------------------------------------------- the investor's figures


def seed(conn, ticker="TSTX", years=(2023, 2024), quarters=()):
    company = companies.insert(conn, make_company(ticker=ticker, currency="USD"))
    for period, dates in (("annual", [date(y, 12, 31) for y in years]), ("quarter", list(quarters))):
        income_statements.bulk_insert_new(
            conn,
            [make_income_statement(company.id, d, period, revenue=100_000_000 + i * 20_000_000) for i, d in enumerate(dates)],
        )
        balance_sheets.bulk_insert_new(conn, [make_balance_sheet(company.id, d, period) for d in dates])
        cash_flow_statements.bulk_insert_new(conn, [make_cash_flow_statement(company.id, d, period) for d in dates])
        financial_metrics.bulk_insert_new(conn, [make_financial_metrics(company.id, d, period) for d in dates])
    conn.commit()
    return company


class TestTheInvestorsFigures:
    def test_the_financials_view_as_a_table_a_year_a_column(self, conn):
        seed(conn)
        figures = analysis_figures.stored_figures(conn, "TSTX")
        assert figures.startswith("# Testonic Widgets Inc: the investor's own figures")
        assert "Amounts are in USD, as reported" in figures
        assert "## Fiscal years\n\n| Metric | 2023-12-31 | 2024-12-31 |\n| --- | ---: | ---: |" in figures
        assert "| Revenue | 100.00M | 120.00M |" in figures
        assert "| Revenue Growth Rate | N/A | 20.00% |" in figures
        assert "| Cap Empl | 130.00M | 130.00M |" in figures
        # The valuation view is not the investor's figures for a business.
        assert "Limit Price" not in figures
        assert "## Latest interim periods" not in figures

    def test_it_says_how_the_investors_own_metrics_are_worked_out(self, conn):
        seed(conn)
        figures = analysis_figures.stored_figures(conn, "TSTX")
        assert "- Ramy FCF D&A: operating cash flow less depreciation and amortisation" in figures
        assert analysis_figures.NET_CASH in figures
        assert "Industry: Widgets" in figures

    def test_a_metric_with_nothing_in_any_year_is_left_out(self, conn):
        company = companies.insert(conn, make_company(ticker="NOCF"))
        income_statements.bulk_insert_new(conn, [make_income_statement(company.id, date(2024, 12, 31))])
        balance_sheets.bulk_insert_new(conn, [make_balance_sheet(company.id, date(2024, 12, 31))])
        conn.commit()
        figures = analysis_figures.stored_figures(conn, "NOCF")
        # No cash flow statement, so nothing a cash flow is needed for.
        assert "| Operating Cash Flow |" not in figures
        assert "| Ramy FCF D&A |" not in figures
        assert "| Revenue | 100.00M |" in figures
        # A row the table shows as 0 when the figure is missing is still a figure.
        assert "| Long Term Debt | 25.00M |" in figures

    def test_only_the_last_ten_years_and_four_interim_periods(self, conn):
        quarters = [date(2024, m, d) for m, d in ((3, 31), (6, 30), (9, 30), (12, 31))] + [date(2025, 3, 31)]
        seed(conn, years=range(2011, 2025), quarters=quarters)
        figures = analysis_figures.stored_figures(conn, "TSTX")
        years = figures.split("## Fiscal years")[1].split("\n")[2]
        assert years.startswith("| Metric | 2015-12-31 |") and years.endswith("| 2024-12-31 |")
        interim = figures.split("## Latest interim periods")[1]
        assert "| Metric | 2024-06-30 | 2024-09-30 | 2024-12-31 | 2025-03-31 |" in interim

    def test_nothing_stored_is_no_figures(self, conn):
        companies.insert(conn, make_company(ticker="EMPTY"))
        conn.commit()
        assert analysis_figures.stored_figures(conn, "EMPTY") is None
        assert analysis_figures.stored_figures(conn, "NOPE") is None
        assert analysis_figures.stored_figures(conn, None) is None


# ----------------------------------------------------------------- the runs


@pytest.fixture
def client(conn):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def claude(monkeypatch, test_engine):
    """
    Claude, as the test scripts it: `claude.reply = [...]` is what the next
    run hears. Answers are saved by the run through the app's engine, which is
    the throwaway database's here, and the runs start from none.
    """

    class Script:
        reply: list = []
        requests: list = []
        # Set to make the reply wait, part-way, until the test lets it go on.
        hold: asyncio.Event | None = None

    async def fake_ask(request):
        Script.requests.append(request)
        for event in Script.reply:
            if event == "HOLD":
                await Script.hold.wait()
                continue
            if callable(event):
                event()
                continue
            yield event

    monkeypatch.setattr(claude_answers, "ask_claude", fake_ask)
    monkeypatch.setattr(claude_answers, "available", lambda: True)
    monkeypatch.setattr(claude_answers, "get_engine", lambda: test_engine)
    monkeypatch.setattr(claude_answers, "runs", claude_answers.AnswerRuns())
    return Script


def add_section(conn, title: str, position: int) -> int:
    result = conn.execute(sa.insert(framework_sections).values(title=title, position=position))
    conn.commit()
    return result.inserted_primary_key[0]


@pytest.fixture
def pop_mart(conn):
    """An analysis of Pop Mart: Business Economics, with three questions under two headings."""
    economics = add_section(conn, "Business Economics", 1)
    figures = framework_repo.insert_heading(conn, economics, "Financial Information")
    framework_repo.insert_question(conn, figures.id, "Revenue (latest fiscal year)")
    framework_repo.insert_question(conn, figures.id, "Operating margin")
    resilience = framework_repo.insert_heading(conn, economics, "Resilience")
    framework_repo.insert_question(conn, resilience.id, "How cyclical is demand?")
    return analyses_repo.create(conn, "9992.HK", "Pop Mart")


def questions(conn, analysis_id):
    conn.rollback()  # A fresh look, at what the run committed through its own connection.
    return [q for h in a_section(conn, analysis_id).headings for q in h.questions]


async def finish(response):
    assert response.status_code == 200, response.text
    run = claude_answers.runs.get(response.json()["run"])
    await run.task
    return run


class TestAnsweringASection:
    async def test_every_empty_question_is_answered_in_its_own_box(self, client, conn, claude, pop_mart):
        revenue, margin, cyclical = questions(conn, pop_mart)
        framework_repo.save_answer(conn, revenue.id, "Mine: 13.0B")
        claude.reply = [
            Status("Searching the web for “Pop Mart 2025 annual report”"),
            Text("@@ANSWER 1@@\n**18%**, from your figures.\n"),
            Text("@@ANSWER 2@@\nVery little: collectibles sell through downturns."),
            Usage(input_tokens=1000, output_tokens=200, searches=1),
            End("end_turn"),
        ]
        async with client as ac:
            response = await ac.post(f"/analyses/sections/{a_section(conn, pop_mart).id}/claude")
            run = await finish(response)

        assert response.json()["questions"] == [margin.id, cyclical.id]
        revenue, margin, cyclical = questions(conn, pop_mart)
        assert revenue.answer == "Mine: 13.0B"  # never asked about, never touched
        assert margin.answer == "**18%**, from your figures."
        assert cyclical.answer == "Very little: collectibles sell through downturns."
        assert run.state == "finished"
        assert run.summary()["answered"] == 2
        assert run.usage.searches == 1

        # Claude was asked only the empty questions, numbered from 1.
        text = claude.requests[0]["messages"][0]["content"][1]["text"]
        assert "1. Operating margin" in text and "2. How cyclical is demand?" in text
        assert "Revenue (latest fiscal year)" not in text

    async def test_the_page_hears_how_it_went(self, client, conn, claude, pop_mart):
        claude.reply = [Text("@@ANSWER 1@@ A **bold** start"), End("end_turn")]
        heading = a_section(conn, pop_mart).headings[1]
        async with client as ac:
            run = await finish(await ac.post(f"/analyses/headings/{heading.id}/claude"))
            status = (await ac.get(f"/analyses/{pop_mart}/claude")).json()

        (cyclical,) = heading.questions
        assert status["questions"] == {
            str(cyclical.id): {
                "run": run.id,
                "state": "saved",
                "text": "A **bold** start",
                "html": "<p>A <strong>bold</strong> start</p>\n",
                "note": None,
            }
        }
        assert status["runs"][0]["state"] == "finished"
        assert status["runs"][0]["count"] == 1

    async def test_while_it_writes_the_page_sees_the_answer_so_far(self, client, conn, claude, pop_mart):
        claude.hold = asyncio.Event()
        claude.reply = [Status("Reading https://ir.example.com"), "HOLD", Text("@@ANSWER 1@@ Half an ans"), "HOLD"]
        async with client as ac:
            response = await ac.post(f"/analyses/sections/{a_section(conn, pop_mart).id}/claude")
            run = claude_answers.runs.get(response.json()["run"])
            await asyncio.sleep(0)
            assert run.status == "Reading https://ir.example.com"
            claude.hold.set()
            claude.hold = asyncio.Event()
            for _ in range(5):
                await asyncio.sleep(0)
            status = (await ac.get(f"/analyses/{pop_mart}/claude")).json()
            claude_answers.stop(run)
            await run.task

        first = questions(conn, pop_mart)[0]
        assert status["questions"][str(first.id)]["state"] == "writing"
        assert status["questions"][str(first.id)]["text"] == "Half an ans"
        assert status["runs"][0]["status"] == "Writing answer 1 of 3"

    async def test_an_answer_written_by_hand_meanwhile_is_kept(self, client, conn, claude, pop_mart, test_engine):
        revenue = questions(conn, pop_mart)[0]

        def write_by_hand():
            with test_engine.connect() as other:
                framework_repo.save_answer(other, revenue.id, "My own, typed while Claude wrote")

        claude.reply = [write_by_hand, Text("@@ANSWER 1@@ Claude's"), Text("@@ANSWER 2@@ b @@ANSWER 3@@ c"), End("end_turn")]
        async with client as ac:
            run = await finish(await ac.post(f"/analyses/sections/{a_section(conn, pop_mart).id}/claude"))

        assert [q.answer for q in questions(conn, pop_mart)] == ["My own, typed while Claude wrote", "b", "c"]
        assert run.questions[0].state == "kept"
        assert run.questions[0].note == "You answered this while Claude was writing, so your answer was kept."

    async def test_a_question_left_unanswered_says_so(self, client, conn, claude, pop_mart):
        claude.reply = [Text("@@ANSWER 1@@ one @@ANSWER 3@@ three"), End("end_turn")]
        async with client as ac:
            run = await finish(await ac.post(f"/analyses/sections/{a_section(conn, pop_mart).id}/claude"))
        assert [q.answer for q in questions(conn, pop_mart)] == ["one", None, "three"]
        assert [q.state for q in run.questions] == ["saved", "failed", "saved"]
        assert "had no answer to this one" in run.questions[1].note

    async def test_an_answer_cut_off_is_not_saved_but_those_before_it_are(self, client, conn, claude, pop_mart):
        claude.reply = [Text("@@ANSWER 1@@ whole @@ANSWER 2@@ half of"), End("max_tokens")]
        async with client as ac:
            run = await finish(await ac.post(f"/analyses/sections/{a_section(conn, pop_mart).id}/claude"))
        assert [q.answer for q in questions(conn, pop_mart)] == ["whole", None, None]
        assert "ran out of room" in run.questions[1].note

    async def test_a_refusal_answers_nothing_more(self, client, conn, claude, pop_mart):
        claude.reply = [End("refusal")]
        async with client as ac:
            run = await finish(await ac.post(f"/analyses/sections/{a_section(conn, pop_mart).id}/claude"))
        assert [q.answer for q in questions(conn, pop_mart)] == [None, None, None]
        assert {q.note for q in run.questions} == {"Claude declined to answer this."}

    async def test_something_going_wrong_fails_the_run_instead_of_leaving_it_running(self, client, conn, claude, pop_mart):
        def break_down():
            raise RuntimeError("the line went dead")

        claude.reply = [Text("@@ANSWER 1@@ done @@ANSWER 2@@"), break_down]
        async with client as ac:
            run = await finish(await ac.post(f"/analyses/sections/{a_section(conn, pop_mart).id}/claude"))
        assert run.state == "failed"
        assert run.error == "Something went wrong answering with Claude: the line went dead"
        assert [q.answer for q in questions(conn, pop_mart)] == ["done", None, None]

    async def test_stopping_keeps_what_was_finished(self, client, conn, claude, pop_mart):
        claude.hold = asyncio.Event()
        claude.reply = [Text("@@ANSWER 1@@ finished @@ANSWER 2@@ under way"), "HOLD"]
        async with client as ac:
            response = await ac.post(f"/analyses/sections/{a_section(conn, pop_mart).id}/claude")
            run = claude_answers.runs.get(response.json()["run"])
            await asyncio.sleep(0)
            stopped = await ac.post(f"/analyses/claude/{run.id}/stop")
            await run.task

        assert stopped.json() == {"stopped": True}
        assert run.state == "stopped"
        assert [q.answer for q in questions(conn, pop_mart)] == ["finished", None, None]
        assert [q.state for q in run.questions] == ["saved", "stopped", "stopped"]


class TestAnsweringOneQuestion:
    async def test_it_replaces_the_answer_it_was_asked_over(self, client, conn, claude, pop_mart):
        margin = questions(conn, pop_mart)[1]
        framework_repo.save_answer(conn, margin.id, "An old answer")
        claude.reply = [Text("@@ANSWER 1@@ A better one"), End("end_turn")]
        async with client as ac:
            await finish(await ac.post(f"/analyses/questions/{margin.id}/claude"))
        assert [q.answer for q in questions(conn, pop_mart)] == [None, "A better one", None]
        text = claude.requests[0]["messages"][0]["content"][1]["text"]
        assert text.startswith("Answer the following question for Pop Mart (ticker 9992.HK).")
        assert "### Financial Information\n\n1. Operating margin\n" in text

    async def test_it_is_given_the_investors_figures(self, client, conn, claude, pop_mart):
        seed(conn, ticker="9992.HK")
        claude.reply = [End("end_turn")]
        async with client as ac:
            await finish(await ac.post(f"/analyses/questions/{questions(conn, pop_mart)[0].id}/claude"))
        assert claude.requests[0]["messages"][0]["content"][0]["text"] == analysis_figures.stored_figures(conn, "9992.HK")

    async def test_not_twice_at_once(self, client, conn, claude, pop_mart):
        claude.hold = asyncio.Event()
        claude.reply = ["HOLD"]
        margin = questions(conn, pop_mart)[1]
        async with client as ac:
            first = await ac.post(f"/analyses/questions/{margin.id}/claude")
            again = await ac.post(f"/analyses/questions/{margin.id}/claude")
            section = await ac.post(f"/analyses/sections/{a_section(conn, pop_mart).id}/claude")
            claude.hold.set()
            await claude_answers.runs.get(first.json()["run"]).task
        assert again.status_code == 409
        assert again.json()["detail"] == "Claude is already answering this question."
        assert section.status_code == 409


class TestRefusals:
    async def test_without_an_api_key(self, client, conn, claude, pop_mart, monkeypatch):
        monkeypatch.setattr(claude_answers, "available", lambda: False)
        async with client as ac:
            response = await ac.post(f"/analyses/sections/{a_section(conn, pop_mart).id}/claude")
        assert response.status_code == 400
        assert "ANTHROPIC_API_KEY" in response.json()["detail"]
        assert claude.requests == []

    async def test_the_template_has_no_company_to_ask_about(self, client, conn, claude, pop_mart):
        template = framework_repo.fetch_framework(conn)[0]
        async with client as ac:
            section = await ac.post(f"/analyses/sections/{template.id}/claude")
            question = await ac.post(f"/analyses/questions/{template.headings[0].questions[0].id}/claude")
        assert section.status_code == question.status_code == 400

    async def test_every_question_answered_leaves_nothing_to_ask(self, client, conn, claude, pop_mart):
        for question in questions(conn, pop_mart):
            framework_repo.save_answer(conn, question.id, "done")
        async with client as ac:
            response = await ac.post(f"/analyses/sections/{a_section(conn, pop_mart).id}/claude")
        assert response.status_code == 400
        assert response.json()["detail"] == "Every question here already has an answer."

    async def test_a_run_that_has_gone_cannot_be_stopped(self, client, claude):
        async with client as ac:
            response = await ac.post("/analyses/claude/nope/stop")
        assert response.status_code == 404


class TestThePage:
    async def test_a_business_analysis_has_the_buttons_and_the_template_does_not(self, client, conn, claude, pop_mart):
        section = a_section(conn, pop_mart)
        template = framework_repo.fetch_framework(conn)[0]
        async with client as ac:
            business = (await ac.get(f"/analyses/{pop_mart}/{section.id}")).text
            blank = (await ac.get(f"/analyses/framework/{template.id}")).text
        assert f"/analyses/sections/{section.id}/claude" in business
        assert f"/analyses/headings/{section.headings[0].id}/claude" in business
        assert f"/analyses/questions/{section.headings[0].questions[0].id}/claude" in business
        assert f'data-claude-status="http://test/analyses/{pop_mart}/claude"' in business
        assert "/static/js/claude.js" in business
        assert "claudeButton(" not in blank
        assert "/static/js/claude.js" not in blank
