"""
The Analyses tab and the framework every business is put through.

The framework is data (migrations/006), edited on the pages that show it: a
section's name and description on its tile, its headings and questions on its
own page. So besides "does each page show what is stored", these pin the edits
- each one reaches the database, arrives cleaned up, and is refused when it
would leave something nameless behind - and the starting framework the
migration writes, which a real database only ever gets once.
"""

import json
import re
from dataclasses import replace
from datetime import date, datetime
from types import SimpleNamespace

import httpx
import pytest
import sqlalchemy as sa
from markupsafe import escape

import app.db.engine as engine_module
from app.db import migrations
from app.db.repositories import analyses as analyses_repo
from app.db.repositories import framework as framework_repo
from app.db.tables import framework_questions, framework_sections
from app.main import app as fastapi_app
from app.models import Analysis, FrameworkHeading, FrameworkQuestion, FrameworkSection
from app.services.combined_prompt import combined_prompt

MIGRATION = migrations.MIGRATIONS_DIR / "006_add_analysis_framework.sql"


@pytest.fixture
def client(conn):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


def add_section(conn, title: str, position: int, description: str | None = None) -> int:
    """
    Straight into the table, with a description and a position of the test's
    choosing: the pages add a section by name alone, after the last.
    """
    result = conn.execute(
        sa.insert(framework_sections).values(title=title, description=description, position=position)
    )
    conn.commit()
    return result.inserted_primary_key[0]


@pytest.fixture
def framework(conn):
    """Three sections: the first with two headings of questions, the last with no description."""
    economics = add_section(conn, "Business Economics", 1, "What the business earns on its capital.")
    management = add_section(conn, "Management", 2, "Who runs the business.")
    runway = add_section(conn, "Growth Runway", 3)
    figures = framework_repo.insert_heading(conn, economics, "Financial Information")
    revenue = framework_repo.insert_question(conn, figures.id, "Revenue (latest fiscal year)")
    margin = framework_repo.insert_question(conn, figures.id, "Operating margin")
    resilience = framework_repo.insert_heading(conn, economics, "Resilience")
    cyclical = framework_repo.insert_question(conn, resilience.id, "How cyclical is demand?")
    return SimpleNamespace(
        economics=economics, management=management, runway=runway,
        figures=figures.id, resilience=resilience.id,
        revenue=revenue.id, margin=margin.id, cyclical=cyclical.id,
    )


def section_links(body: str) -> list[int]:
    """The id of every section page the body links to, in document order."""
    return [int(i) for i in re.findall(r'href="[^"]*/analyses/framework/(\d+)"', body)]


def stored(conn, section_id: int):
    return next(s for s in framework_repo.fetch_framework(conn) if s.id == section_id)


class TestTheStartingFramework:
    def test_the_migration_fills_in_every_section(self, conn):
        """
        Only its INSERTs - the test database has the tables already, from
        tests/schema.sql - and run the way `migrations.apply` runs them: split
        by the same function and handed to the driver one at a time. A percent
        sign or a stray semicolon in a question fails here, not on a real
        database.
        """
        for statement in migrations.split_statements(MIGRATION.read_text()):
            if statement.startswith("INSERT"):
                conn.exec_driver_sql(statement)
        conn.commit()

        sections = framework_repo.fetch_framework(conn)
        assert [section.title for section in sections] == [
            "Business Economics",
            "Management",
            "Products/Services",
            "Competitive Advantages",
            "Business Model",
            "Growth Runway",
        ]
        for section in sections:
            assert section.description, section.title
            assert section.headings, section.title
            for heading in section.headings:
                assert heading.questions, heading.title
        # A doubled quote in the SQL is one apostrophe in the text.
        assert sections[1].description.endswith("shareholders'.")


class TestReading:
    def test_the_framework_reads_back_in_order(self, conn, framework):
        sections = framework_repo.fetch_framework(conn)
        assert [s.title for s in sections] == ["Business Economics", "Management", "Growth Runway"]
        economics = sections[0]
        assert [h.title for h in economics.headings] == ["Financial Information", "Resilience"]
        assert [q.text for q in economics.headings[0].questions] == [
            "Revenue (latest fiscal year)",
            "Operating margin",
        ]
        assert economics.question_count == 3
        assert sections[2].headings == ()

    def test_something_new_goes_last_even_after_a_gap(self, conn, framework):
        framework_repo.delete_question(conn, framework.revenue)
        framework_repo.insert_question(conn, framework.figures, "Free cash flow")
        questions = stored(conn, framework.economics).headings[0].questions
        assert [q.text for q in questions] == ["Operating margin", "Free cash flow"]

    def test_removing_a_heading_takes_its_questions(self, conn, framework):
        framework_repo.delete_heading(conn, framework.figures)
        assert framework_repo.fetch_question(conn, framework.revenue) is None
        assert framework_repo.fetch_question(conn, framework.cyclical) is not None


class TestPages:
    async def test_the_tab_is_in_the_navigation(self, client, framework):
        async with client as ac:
            response = await ac.get("/analyses")
        assert response.status_code == 200
        assert re.search(r'href="[^"]*/analyses"[^>]*>\s*<svg', response.text)

    async def test_the_framework_tile_describes_the_template(self, client, framework):
        async with client as ac:
            response = await ac.get("/analyses")
        assert re.search(r'href="[^"]*/analyses/framework"', response.text)
        assert "The template every business is worked through." in response.text
        assert "3 sections" in response.text
        assert "3 questions" in response.text

    async def test_the_framework_has_one_tile_per_section_in_order(self, client, framework):
        async with client as ac:
            response = await ac.get("/analyses/framework")
        assert response.status_code == 200
        assert section_links(response.text) == [framework.economics, framework.management, framework.runway]
        assert "The template every business is worked through." in response.text

    async def test_each_tile_edits_its_own_name_and_description(self, client, framework):
        async with client as ac:
            body = (await ac.get("/analyses/framework")).text
        for section_id in (framework.economics, framework.management, framework.runway):
            assert body.count(f"/analyses/sections/{section_id}/edit") == 2
        # The section with nothing to describe offers to have something added.
        assert "Add a description" in body

    async def test_a_section_page_shows_its_headings_and_questions(self, client, framework):
        async with client as ac:
            response = await ac.get(f"/analyses/framework/{framework.economics}")
        assert response.status_code == 200
        body = response.text
        assert re.search(r"<h1[^>]*>\s*Business Economics\s*</h1>", body)
        for text in ("Financial Information", "Resilience", "Revenue (latest fiscal year)",
                     "Operating margin", "How cyclical is demand?"):
            assert str(escape(text)) in body

    async def test_every_question_has_its_own_labelled_answer_box(self, client, framework):
        async with client as ac:
            body = (await ac.get(f"/analyses/framework/{framework.economics}")).text
        labels = re.findall(r'<textarea aria-labelledby="(question-\d+)"', body)
        assert labels == [f"question-{framework.revenue}", f"question-{framework.margin}",
                          f"question-{framework.cyclical}"]
        for label in labels:
            assert f'id="{label}"' in body

    @pytest.mark.parametrize("name, neighbours", [
        ("economics", ["management"]),
        ("management", ["economics", "runway"]),
        ("runway", ["management"]),
    ])
    async def test_a_section_leads_to_its_neighbours(self, client, framework, name, neighbours):
        async with client as ac:
            body = (await ac.get(f"/analyses/framework/{getattr(framework, name)}")).text
        assert section_links(body) == [getattr(framework, n) for n in neighbours]

    async def test_an_unknown_section_is_a_404_with_a_way_back(self, client, framework):
        async with client as ac:
            response = await ac.get("/analyses/framework/999999")
        assert response.status_code == 404
        assert "Section not found" in response.text
        assert re.search(r'href="[^"]*/analyses/framework"', response.text)

    async def test_an_empty_framework_offers_to_add_a_section(self, client):
        async with client as ac:
            response = await ac.get("/analyses/framework")
        assert response.status_code == 200
        assert "The framework has no sections yet." in response.text
        assert 'hx-post="http://test/analyses/framework/sections"' in response.text


class TestEditingSections:
    async def test_renaming_a_section(self, client, conn, framework):
        async with client as ac:
            response = await ac.post(
                f"/analyses/sections/{framework.economics}/edit", data={"title": "  Unit \n Economics "}
            )
        assert response.status_code == 200
        assert response.json() == {"title": "Unit Economics"}
        assert stored(conn, framework.economics).title == "Unit Economics"

    async def test_rewriting_a_description(self, client, conn, framework):
        async with client as ac:
            response = await ac.post(
                f"/analyses/sections/{framework.runway}/edit", data={"description": "How far it can go."}
            )
        assert response.json() == {"description": "How far it can go."}
        assert stored(conn, framework.runway).description == "How far it can go."

    async def test_a_section_cannot_lose_its_name(self, client, conn, framework):
        async with client as ac:
            response = await ac.post(f"/analyses/sections/{framework.economics}/edit", data={"title": "   "})
        assert response.status_code == 400
        assert response.json()["detail"] == "The name can't be empty."
        assert stored(conn, framework.economics).title == "Business Economics"

    async def test_a_description_can_be_cleared(self, client, conn, framework):
        async with client as ac:
            response = await ac.post(f"/analyses/sections/{framework.economics}/edit", data={"description": " "})
        assert response.json() == {"description": ""}
        assert stored(conn, framework.economics).description is None

    async def test_a_name_that_will_not_fit_is_refused(self, client, conn, framework):
        async with client as ac:
            response = await ac.post(f"/analyses/sections/{framework.economics}/edit", data={"title": "x" * 256})
        assert response.status_code == 400
        assert stored(conn, framework.economics).title == "Business Economics"

    async def test_editing_a_missing_section_is_a_404(self, client, framework):
        async with client as ac:
            response = await ac.post("/analyses/sections/999999/edit", data={"title": "Anything"})
        assert response.status_code == 404

    async def test_an_edit_from_another_site_is_refused(self, client, conn, framework):
        """These are writes a page on any other site could otherwise post to localhost."""
        async with client as ac:
            response = await ac.post(
                f"/analyses/sections/{framework.economics}/edit",
                data={"title": "Hijacked"},
                headers={"Origin": "http://elsewhere.example"},
            )
        assert response.status_code == 403
        assert stored(conn, framework.economics).title == "Business Economics"


class TestEditingHeadings:
    async def test_adding_a_heading_answers_with_its_card(self, client, conn, framework):
        async with client as ac:
            response = await ac.post(
                f"/analyses/sections/{framework.economics}/headings", data={"title": " Balance Sheet "}
            )
        assert response.status_code == 200
        headings = stored(conn, framework.economics).headings
        assert [h.title for h in headings] == ["Financial Information", "Resilience", "Balance Sheet"]
        body = response.text
        assert "data-heading" in body and "Balance Sheet" in body
        # Ready for its first question, with the cursor already in the box.
        assert f"/analyses/headings/{headings[-1].id}/questions" in body
        assert " autofocus" in body

    async def test_a_blank_heading_is_not_added(self, client, conn, framework):
        async with client as ac:
            response = await ac.post(f"/analyses/sections/{framework.runway}/headings", data={"title": "  "})
        assert response.status_code == 400
        assert stored(conn, framework.runway).headings == ()

    async def test_renaming_a_heading(self, client, conn, framework):
        async with client as ac:
            response = await ac.post(
                f"/analyses/headings/{framework.figures}/edit", data={"title": "Key Figures"}
            )
        assert response.json() == {"title": "Key Figures"}
        assert framework_repo.fetch_heading(conn, framework.figures).title == "Key Figures"

    async def test_a_heading_cannot_lose_its_name(self, client, conn, framework):
        async with client as ac:
            response = await ac.post(f"/analyses/headings/{framework.figures}/edit", data={"title": ""})
        assert response.status_code == 400
        assert framework_repo.fetch_heading(conn, framework.figures).title == "Financial Information"

    async def test_removing_a_heading_takes_its_questions(self, client, conn, framework):
        async with client as ac:
            response = await ac.post(f"/analyses/headings/{framework.figures}/delete")
        # Empty, which htmx swaps in for the card.
        assert response.status_code == 200
        assert response.text == ""
        assert framework_repo.fetch_heading(conn, framework.figures) is None
        assert framework_repo.fetch_question(conn, framework.revenue) is None


class TestEditingQuestions:
    async def test_adding_a_question_answers_with_its_row(self, client, conn, framework):
        async with client as ac:
            response = await ac.post(
                f"/analyses/headings/{framework.figures}/questions",
                data={"text": "Net cash or net debt"},
            )
        assert response.status_code == 200
        questions = stored(conn, framework.economics).headings[0].questions
        assert [q.text for q in questions][-1] == "Net cash or net debt"
        assert "data-question" in response.text
        assert f'<textarea aria-labelledby="question-{questions[-1].id}"' in response.text

    async def test_a_blank_question_is_not_added(self, client, conn, framework):
        async with client as ac:
            response = await ac.post(
                f"/analyses/headings/{framework.figures}/questions", data={"text": " \n "}
            )
        assert response.status_code == 400
        assert stored(conn, framework.economics).question_count == 3

    async def test_adding_to_a_missing_heading_is_a_404(self, client, framework):
        async with client as ac:
            response = await ac.post("/analyses/headings/999999/questions", data={"text": "Anything"})
        assert response.status_code == 404

    async def test_rewording_a_question(self, client, conn, framework):
        async with client as ac:
            response = await ac.post(
                f"/analyses/questions/{framework.margin}/edit",
                data={"text": "Operating margin, and its range over 10 years"},
            )
        assert response.json() == {"text": "Operating margin, and its range over 10 years"}
        assert framework_repo.fetch_question(conn, framework.margin).text.endswith("over 10 years")

    async def test_removing_a_question(self, client, conn, framework):
        async with client as ac:
            response = await ac.post(f"/analyses/questions/{framework.margin}/delete")
        assert response.status_code == 200
        assert response.text == ""
        questions = stored(conn, framework.economics).headings[0].questions
        assert [q.text for q in questions] == ["Revenue (latest fiscal year)"]


class TestReorderingHeadings:
    """
    The arrows move cards on the page and post the order the page then shows,
    whole - so what is checked here is that a whole order is saved as given,
    and that one which does not match the section's headings is refused.
    """

    @pytest.fixture
    def three(self, conn, framework):
        """Business Economics with a third heading, so there is a middle to move."""
        returns = framework_repo.insert_heading(conn, framework.economics, "Returns on Capital")
        return SimpleNamespace(figures=framework.figures, resilience=framework.resilience, returns=returns.id)

    def order_of(self, conn, section_id):
        return [h.id for h in stored(conn, section_id).headings]

    async def test_every_heading_has_arrows_and_the_list_saves_its_order(self, client, framework):
        async with client as ac:
            body = (await ac.get(f"/analyses/framework/{framework.economics}")).text
        assert re.findall(r'<section data-heading data-order-id="(\d+)"', body) == [
            str(framework.figures), str(framework.resilience)
        ]
        assert body.count('data-move="up"') == 2
        assert body.count('data-move="down"') == 2
        # Labelled by the two-second hover label, not by `title` - the browser
        # would show that one sooner, on its own schedule.
        assert body.count('aria-label="Move Up"') == 2
        assert body.count('aria-label="Move Down"') == 2
        assert ">Move Up</span>" in body and ">Move Down</span>" in body
        assert not re.search(r'data-move="(up|down)"[^>]*\btitle=', body)
        assert f'reorderable("http://test/analyses/sections/{framework.economics}/order", "heading")' in body

    async def test_saving_a_new_order(self, client, conn, framework, three):
        order = [three.returns, three.figures, three.resilience]
        async with client as ac:
            response = await ac.post(
                f"/analyses/sections/{framework.economics}/order", data={"heading": [str(i) for i in order]}
            )
            page = (await ac.get(f"/analyses/framework/{framework.economics}")).text
        assert response.status_code == 200
        assert response.json() == {"order": order}
        assert self.order_of(conn, framework.economics) == order
        assert re.findall(r'<section data-heading data-order-id="(\d+)"', page) == [str(i) for i in order]

    async def test_saving_the_same_order_twice_changes_nothing(self, client, conn, framework, three):
        order = [three.resilience, three.returns, three.figures]
        async with client as ac:
            for _ in range(2):
                response = await ac.post(
                    f"/analyses/sections/{framework.economics}/order", data={"heading": [str(i) for i in order]}
                )
                assert response.status_code == 200
        assert self.order_of(conn, framework.economics) == order

    @pytest.mark.parametrize("shape", ["missing one", "repeating one", "with a stranger"])
    async def test_an_order_that_does_not_match_the_headings_is_refused(
        self, client, conn, framework, three, shape
    ):
        """A page out of step with the database - the 409 is what makes it reload."""
        stranger = framework_repo.insert_heading(conn, framework.management, "Leadership").id
        order = {
            "missing one": [three.returns, three.figures],
            "repeating one": [three.returns, three.returns, three.figures, three.resilience],
            "with a stranger": [three.returns, three.figures, three.resilience, stranger],
        }[shape]
        before = self.order_of(conn, framework.economics)
        async with client as ac:
            response = await ac.post(
                f"/analyses/sections/{framework.economics}/order", data={"heading": [str(i) for i in order]}
            )
        assert response.status_code == 409
        assert self.order_of(conn, framework.economics) == before
        assert self.order_of(conn, framework.management) == [stranger]

    async def test_ordering_a_missing_section_is_a_404(self, client, framework):
        async with client as ac:
            response = await ac.post("/analyses/sections/999999/order", data={"heading": ["1"]})
        assert response.status_code == 404

    def test_a_heading_added_after_reordering_still_goes_last(self, conn, framework, three):
        framework_repo.reorder_headings(conn, framework.economics, [three.returns, three.figures, three.resilience])
        added = framework_repo.insert_heading(conn, framework.economics, "Balance Sheet")
        assert self.order_of(conn, framework.economics)[-1] == added.id

    def test_reordering_never_moves_another_sections_heading(self, conn, framework, three):
        stranger = framework_repo.insert_heading(conn, framework.management, "Leadership")
        framework_repo.reorder_headings(conn, framework.economics, [stranger.id, three.figures])
        assert framework_repo.fetch_heading(conn, stranger.id).position == stranger.position


class TestReorderingQuestions:
    """
    Questions are dragged rather than arrowed, but saved the same way: the
    whole order of one heading's questions, refused when it does not match.
    """

    @pytest.fixture
    def three(self, conn, framework):
        """Financial Information with a third question, so there is a middle to move."""
        cash = framework_repo.insert_question(conn, framework.figures, "Free cash flow")
        return SimpleNamespace(revenue=framework.revenue, margin=framework.margin, cash=cash.id)

    def order_of(self, conn, heading_id):
        return [q.id for q in framework_repo.fetch_questions(conn, heading_id)]

    async def test_every_question_has_a_grip_and_each_heading_saves_its_own_order(
        self, client, framework, three
    ):
        async with client as ac:
            body = (await ac.get(f"/analyses/framework/{framework.economics}")).text
        rows = re.findall(r'<div data-question data-order-id="(\d+)"', body)
        assert rows == [str(i) for i in (three.revenue, three.margin, three.cash, framework.cyclical)]
        # The whole row picks the question up, not only its grip.
        assert len(re.findall(r'<div data-question data-order-id="\d+" @pointerdown="grab\(\$el, \$event\)"', body)) == 4
        assert body.count("data-drag-handle") == 4
        assert body.count('aria-label="Drag to move"') == 4
        for heading in (framework.figures, framework.resilience):
            assert f'reorderable("http://test/analyses/headings/{heading}/order", "question")' in body

    async def test_saving_a_new_order(self, client, conn, framework, three):
        order = [three.cash, three.revenue, three.margin]
        async with client as ac:
            response = await ac.post(
                f"/analyses/headings/{framework.figures}/order", data={"question": [str(i) for i in order]}
            )
            page = (await ac.get(f"/analyses/framework/{framework.economics}")).text
        assert response.status_code == 200
        assert response.json() == {"order": order}
        assert self.order_of(conn, framework.figures) == order
        rows = re.findall(r'<div data-question data-order-id="(\d+)"', page)
        assert rows[:3] == [str(i) for i in order]

    @pytest.mark.parametrize("shape", ["missing one", "repeating one", "with a stranger"])
    async def test_an_order_that_does_not_match_the_questions_is_refused(
        self, client, conn, framework, three, shape
    ):
        order = {
            "missing one": [three.cash, three.revenue],
            "repeating one": [three.cash, three.cash, three.revenue, three.margin],
            # A question from the heading next door.
            "with a stranger": [three.cash, three.revenue, three.margin, framework.cyclical],
        }[shape]
        before = self.order_of(conn, framework.figures)
        async with client as ac:
            response = await ac.post(
                f"/analyses/headings/{framework.figures}/order", data={"question": [str(i) for i in order]}
            )
        assert response.status_code == 409
        assert self.order_of(conn, framework.figures) == before
        assert self.order_of(conn, framework.resilience) == [framework.cyclical]

    async def test_ordering_a_missing_heading_is_a_404(self, client, framework):
        async with client as ac:
            response = await ac.post("/analyses/headings/999999/order", data={"question": ["1"]})
        assert response.status_code == 404

    def test_a_question_added_after_reordering_still_goes_last(self, conn, framework, three):
        framework_repo.reorder_questions(conn, framework.figures, [three.cash, three.revenue, three.margin])
        added = framework_repo.insert_question(conn, framework.figures, "Net cash or net debt")
        assert self.order_of(conn, framework.figures)[-1] == added.id

    def test_reordering_never_moves_another_headings_question(self, conn, framework, three):
        stranger = framework_repo.fetch_question(conn, framework.cyclical)
        framework_repo.reorder_questions(conn, framework.figures, [framework.cyclical, three.revenue])
        assert framework_repo.fetch_question(conn, framework.cyclical).position == stranger.position


class TestReorderingSections:
    """
    A framework's tiles are dragged into a new order, saved the same way as the
    headings and questions - the whole order, refused when it does not match -
    but posted to the framework: the template's address, or the analysis's.
    """

    @pytest.fixture
    def apple(self, conn, framework):
        return analyses_repo.create(conn, "AAPL", "Apple Inc.")

    def order_of(self, conn, analysis_id=None):
        return [s.id for s in framework_repo.fetch_sections(conn, analysis_id)]

    async def post_order(self, ac, order, analysis_id=None, **kwargs):
        url = f"/analyses/{analysis_id}/order" if analysis_id else "/analyses/framework/order"
        return await ac.post(url, data={"section": [str(i) for i in order]}, **kwargs)

    def tiles(self, body: str) -> list[int]:
        return [int(i) for i in re.findall(r'<div data-order-id="(\d+)" @pointerdown="grab\(\$el, \$event\)"', body)]

    async def test_every_tile_has_a_grip_and_the_grid_saves_the_templates_order(self, client, framework):
        async with client as ac:
            body = (await ac.get("/analyses/framework")).text
        assert self.tiles(body) == [framework.economics, framework.management, framework.runway]
        assert body.count("data-drag-handle") == 3
        assert body.count('aria-label="Drag to move"') == 3
        # Each grip names its section, by the tile's own title - which stays
        # right when the title is edited in place.
        for section_id in (framework.economics, framework.management, framework.runway):
            assert f'aria-describedby="section-{section_id}-title"' in body
        assert 'reorderable("http://test/analyses/framework/order", "section")' in body
        assert "/static/js/reorder.js" in body

    async def test_saving_a_new_order(self, client, conn, framework):
        order = [framework.runway, framework.economics, framework.management]
        async with client as ac:
            response = await self.post_order(ac, order)
            page = (await ac.get("/analyses/framework")).text
            economics = (await ac.get(f"/analyses/framework/{framework.economics}")).text
        assert response.status_code == 200
        assert response.json() == {"order": order}
        assert self.order_of(conn) == order
        assert self.tiles(page) == section_links(page) == order
        # Its section pages lead on to each other in the new order.
        assert section_links(economics) == [framework.runway, framework.management]

    async def test_saving_the_same_order_twice_changes_nothing(self, client, conn, framework):
        order = [framework.management, framework.runway, framework.economics]
        async with client as ac:
            for _ in range(2):
                assert (await self.post_order(ac, order)).status_code == 200
        assert self.order_of(conn) == order

    @pytest.mark.parametrize("shape", ["missing one", "repeating one", "with an analysis's"])
    async def test_an_order_that_does_not_match_the_sections_is_refused(self, client, conn, framework, apple, shape):
        """A page out of step with the database - the 409 is what makes it reload."""
        theirs = self.order_of(conn, apple)
        order = {
            "missing one": [framework.runway, framework.economics],
            "repeating one": [framework.runway, framework.runway, framework.economics, framework.management],
            "with an analysis's": [framework.runway, framework.economics, framework.management, theirs[0]],
        }[shape]
        before = self.order_of(conn)
        async with client as ac:
            response = await self.post_order(ac, order)
        assert response.status_code == 409
        assert response.json()["detail"] == "The sections have changed since this page was loaded."
        assert self.order_of(conn) == before
        assert self.order_of(conn, apple) == theirs

    async def test_an_analysis_saves_its_own_order_and_no_one_elses(self, client, conn, framework, apple):
        beta = analyses_repo.create(conn, None, "Beta Corp")
        template_before = shape(framework_repo.fetch_framework(conn))
        beta_before = shape(framework_repo.fetch_framework(conn, beta))
        economics, management, runway = self.order_of(conn, apple)
        order = [management, runway, economics]
        async with client as ac:
            before = (await ac.get(f"/analyses/{apple}")).text
            response = await self.post_order(ac, order, apple)
            after = (await ac.get(f"/analyses/{apple}")).text
        assert f'reorderable("http://test/analyses/{apple}/order", "section")' in before
        assert self.tiles(before) == [economics, management, runway]
        assert response.status_code == 200
        assert response.json() == {"order": order}
        assert self.order_of(conn, apple) == order
        assert self.tiles(after) == order
        assert [int(i) for i in re.findall(rf'href="[^"]*/analyses/{apple}/(\d+)"', after)] == order
        assert shape(framework_repo.fetch_framework(conn)) == template_before
        assert shape(framework_repo.fetch_framework(conn, beta)) == beta_before

    async def test_an_analysis_is_not_given_the_templates_sections(self, client, conn, framework, apple):
        theirs = self.order_of(conn, apple)
        async with client as ac:
            response = await self.post_order(ac, [framework.runway, framework.economics, framework.management], apple)
        assert response.status_code == 409
        assert self.order_of(conn, apple) == theirs
        assert self.order_of(conn) == [framework.economics, framework.management, framework.runway]

    async def test_moving_the_templates_sections_leaves_an_analysis_alone(self, client, conn, framework, apple):
        analysis_before = shape(framework_repo.fetch_framework(conn, apple))
        async with client as ac:
            await self.post_order(ac, [framework.runway, framework.management, framework.economics])
        assert shape(framework_repo.fetch_framework(conn, apple)) == analysis_before

    async def test_an_analysis_started_afterwards_has_the_new_order(self, client, conn, framework):
        async with client as ac:
            await self.post_order(ac, [framework.runway, framework.economics, framework.management])
        later = analyses_repo.create(conn, None, "Beta Corp")
        titles = [s.title for s in framework_repo.fetch_sections(conn, later)]
        assert titles == ["Growth Runway", "Business Economics", "Management"]

    async def test_ordering_a_missing_analysis_is_a_404(self, client, framework):
        async with client as ac:
            response = await self.post_order(ac, [framework.economics], 999999)
        assert response.status_code == 404

    async def test_an_order_from_another_site_is_refused(self, client, conn, framework):
        async with client as ac:
            response = await self.post_order(
                ac, [framework.runway, framework.economics, framework.management],
                headers={"Origin": "http://elsewhere.example"},
            )
        assert response.status_code == 403
        assert self.order_of(conn) == [framework.economics, framework.management, framework.runway]

    async def test_the_to_monitor_list_follows_the_sections(self, client, conn, framework, apple):
        economics, management, runway = framework_repo.fetch_framework(conn, apple)
        leadership = framework_repo.insert_heading(conn, management.id, "Leadership")
        tenure = framework_repo.insert_question(conn, leadership.id, "How long has the CEO been in charge?")
        revenue = economics.headings[0].questions[0]
        for question_id in (revenue.id, tenure.id):
            framework_repo.set_monitored(conn, question_id, True)
        async with client as ac:
            await self.post_order(ac, [management.id, economics.id, runway.id], apple)
            listed = monitored_list((await ac.get(f"/analyses/{apple}")).text)
        assert re.findall(r"#question-(\d+)", listed) == [str(tenure.id), str(revenue.id)]
        # Each entry says which section it is in, for the list to follow a
        # section moved on the page without a reload (static/js/monitor.js).
        assert re.findall(r'<li data-section="(\d+)"', listed) == [str(management.id), str(economics.id)]
        assert '@order-saved.window="followSectionOrder($el, $event.target)"' in listed

    def test_reordering_never_moves_another_frameworks_section(self, conn, framework, apple):
        theirs = framework_repo.fetch_sections(conn, apple)[0]
        framework_repo.reorder_sections(conn, None, [framework.economics, theirs.id])
        assert framework_repo.fetch_section(conn, theirs.id).position == theirs.position
        # Nor an analysis's order one of the template's.
        runway = framework_repo.fetch_section(conn, framework.runway)
        framework_repo.reorder_sections(conn, apple, [framework.runway])
        assert framework_repo.fetch_section(conn, framework.runway).position == runway.position


class TestAddingAndRemovingSections:
    """
    A framework's sections are added and removed on its own page - the
    template's, or an analysis's - and like their order, posted to that
    framework's address rather than by row id alone: a new section has no row
    yet, and a removed one lands back on the page it was removed from.
    """

    @pytest.fixture
    def apple(self, conn, framework):
        return analyses_repo.create(conn, "AAPL", "Apple Inc.")

    def titles(self, conn, analysis_id=None):
        return [s.title for s in framework_repo.fetch_sections(conn, analysis_id)]

    def tiles(self, body: str) -> list[int]:
        return [int(i) for i in re.findall(r'<div data-order-id="(\d+)" @pointerdown="grab\(\$el, \$event\)"', body)]

    async def test_the_grid_ends_with_a_way_to_add_one_and_every_tile_can_be_removed(self, client, framework):
        async with client as ac:
            body = (await ac.get("/analyses/framework")).text
        assert 'hx-post="http://test/analyses/framework/sections"' in body
        assert "Add section" in body
        for section_id in (framework.economics, framework.management, framework.runway):
            assert f'action="http://test/analyses/framework/sections/{section_id}/delete"' in body
        assert body.count('aria-label="Remove this section and its headings and questions"') == 3
        # The add form is not one of the tiles, so it is never dragged.
        assert self.tiles(body) == [framework.economics, framework.management, framework.runway]

    async def test_adding_a_section_to_the_template_answers_with_its_tile(self, client, conn, framework):
        async with client as ac:
            response = await ac.post("/analyses/framework/sections", data={"title": "  Capital \n Allocation "})
            page = (await ac.get("/analyses/framework")).text
        assert response.status_code == 200
        added = framework_repo.fetch_sections(conn)[-1]
        assert (added.title, added.description, added.analysis_id) == ("Capital Allocation", None, None)
        assert stored(conn, added.id).headings == ()
        tile = response.text
        assert self.tiles(tile) == [added.id]
        assert f"/analyses/sections/{added.id}/edit" in tile
        assert f'action="http://test/analyses/framework/sections/{added.id}/delete"' in tile
        # Its link, which opens it, takes the focus.
        assert re.search(rf'<a href="http://test/analyses/framework/{added.id}"[^>]*\sautofocus>', tile)
        assert "answered" not in tile
        assert self.tiles(page) == [framework.economics, framework.management, framework.runway, added.id]

    async def test_a_new_section_goes_last_even_after_reordering(self, client, conn, framework):
        async with client as ac:
            await ac.post(
                "/analyses/framework/order",
                data={"section": [str(i) for i in (framework.runway, framework.economics, framework.management)]},
            )
            await ac.post("/analyses/framework/sections", data={"title": "Risks"})
        assert self.titles(conn) == ["Growth Runway", "Business Economics", "Management", "Risks"]

    async def test_the_order_saved_afterwards_includes_it(self, client, conn, framework):
        async with client as ac:
            await ac.post("/analyses/framework/sections", data={"title": "Risks"})
            risks = framework_repo.fetch_sections(conn)[-1].id
            stale = await ac.post(
                "/analyses/framework/order",
                data={"section": [str(i) for i in (framework.runway, framework.economics, framework.management)]},
            )
            fresh = await ac.post(
                "/analyses/framework/order",
                data={"section": [str(i) for i in (risks, framework.runway, framework.economics, framework.management)]},
            )
        # A page loaded before it was added is out of step, and reloads.
        assert stale.status_code == 409
        assert fresh.status_code == 200
        assert self.titles(conn) == ["Risks", "Growth Runway", "Business Economics", "Management"]

    @pytest.mark.parametrize("title", ["   ", "x" * 256])
    async def test_a_section_with_no_name_or_too_long_a_one_is_not_added(self, client, conn, framework, title):
        async with client as ac:
            response = await ac.post("/analyses/framework/sections", data={"title": title})
        assert response.status_code == 400
        assert self.titles(conn) == ["Business Economics", "Management", "Growth Runway"]

    async def test_an_analysis_adds_a_section_of_its_own(self, client, conn, framework, apple):
        beta = analyses_repo.create(conn, None, "Beta Corp")
        template_before = shape(framework_repo.fetch_framework(conn))
        beta_before = shape(framework_repo.fetch_framework(conn, beta))
        async with client as ac:
            page = (await ac.get(f"/analyses/{apple}")).text
            response = await ac.post(f"/analyses/{apple}/sections", data={"title": "Apple-only Risks"})
        assert f'hx-post="http://test/analyses/{apple}/sections"' in page
        assert response.status_code == 200
        added = framework_repo.fetch_sections(conn, apple)[-1]
        assert (added.title, added.analysis_id) == ("Apple-only Risks", apple)
        assert re.search(rf'<a href="http://test/analyses/{apple}/{added.id}"', response.text)
        assert f'action="http://test/analyses/{apple}/sections/{added.id}/delete"' in response.text
        assert "0 answered" in response.text
        assert shape(framework_repo.fetch_framework(conn)) == template_before
        assert shape(framework_repo.fetch_framework(conn, beta)) == beta_before

    async def test_adding_to_a_missing_analysis_is_a_404(self, client, conn, framework):
        async with client as ac:
            response = await ac.post("/analyses/999999/sections", data={"title": "Risks"})
        assert response.status_code == 404
        assert self.titles(conn) == ["Business Economics", "Management", "Growth Runway"]

    async def test_a_section_added_to_the_template_reaches_only_analyses_started_afterwards(
        self, client, conn, framework, apple
    ):
        async with client as ac:
            await ac.post("/analyses/framework/sections", data={"title": "Risks"})
        later = analyses_repo.create(conn, None, "Beta Corp")
        assert self.titles(conn, apple) == ["Business Economics", "Management", "Growth Runway"]
        assert self.titles(conn, later) == ["Business Economics", "Management", "Growth Runway", "Risks"]

    async def test_removing_one_of_the_templates_sections_takes_its_headings_and_questions(
        self, client, conn, framework
    ):
        async with client as ac:
            response = await ac.post(f"/analyses/framework/sections/{framework.economics}/delete")
            page = (await ac.get("/analyses/framework")).text
            management = (await ac.get(f"/analyses/framework/{framework.management}")).text
        assert response.status_code == 303
        assert response.headers["location"] == "http://test/analyses/framework"
        assert framework_repo.fetch_section(conn, framework.economics) is None
        assert framework_repo.fetch_heading(conn, framework.figures) is None
        assert framework_repo.fetch_question(conn, framework.revenue) is None
        assert self.tiles(page) == [framework.management, framework.runway]
        # Its neighbours lead on to each other now.
        assert section_links(management) == [framework.runway]

    async def test_removing_one_of_the_templates_sections_leaves_analyses_alone(self, client, conn, framework, apple):
        analysis_before = shape(framework_repo.fetch_framework(conn, apple))
        async with client as ac:
            await ac.post(f"/analyses/framework/sections/{framework.economics}/delete")
        assert shape(framework_repo.fetch_framework(conn, apple)) == analysis_before

    async def test_removing_an_analysiss_section_takes_its_answers_and_flags_with_it(
        self, client, conn, framework, apple
    ):
        template_before = shape(framework_repo.fetch_framework(conn))
        economics = framework_repo.fetch_framework(conn, apple)[0]
        question = economics.headings[0].questions[0]
        async with client as ac:
            await ac.post(f"/analyses/questions/{question.id}/answer", data={"answer": "$2M"})
            await ac.post(f"/analyses/questions/{question.id}/monitor", data={"monitored": "true"})
            before = (await ac.get(f"/analyses/{apple}")).text
            response = await ac.post(f"/analyses/{apple}/sections/{economics.id}/delete")
            after = (await ac.get(f"/analyses/{apple}")).text
        assert "Remove this section and its headings, questions and answers" in before
        assert "1 of 3 questions answered." in before and monitored_list(before)
        assert response.status_code == 303
        assert response.headers["location"] == f"http://test/analyses/{apple}"
        assert framework_repo.fetch_question(conn, question.id) is None
        assert self.titles(conn, apple) == ["Management", "Growth Runway"]
        assert "0 of 0 questions answered." in after
        assert monitored_list(after) == ""
        assert shape(framework_repo.fetch_framework(conn)) == template_before

    async def test_a_section_is_only_removed_through_its_own_framework(self, client, conn, framework, apple):
        theirs = framework_repo.fetch_sections(conn, apple)[0].id
        beta = analyses_repo.create(conn, None, "Beta Corp")
        async with client as ac:
            template_as_analysis = await ac.post(f"/analyses/{apple}/sections/{framework.economics}/delete")
            analysis_as_template = await ac.post(f"/analyses/framework/sections/{theirs}/delete")
            under_another = await ac.post(f"/analyses/{beta}/sections/{theirs}/delete")
        assert template_as_analysis.status_code == analysis_as_template.status_code == under_another.status_code == 404
        assert framework_repo.fetch_section(conn, framework.economics) is not None
        assert framework_repo.fetch_section(conn, theirs) is not None

    async def test_removing_one_that_is_already_gone_is_not_an_error(self, client, framework, apple):
        async with client as ac:
            template = await ac.post("/analyses/framework/sections/999999/delete")
            analysis = await ac.post(f"/analyses/{apple}/sections/999999/delete")
        assert template.status_code == analysis.status_code == 303
        assert analysis.headers["location"] == f"http://test/analyses/{apple}"

    async def test_with_every_section_removed_one_can_still_be_added(self, client, conn, framework, apple):
        async with client as ac:
            for section_id in framework_repo.fetch_sections(conn, apple):
                await ac.post(f"/analyses/{apple}/sections/{section_id.id}/delete")
            body = (await ac.get(f"/analyses/{apple}")).text
        assert framework_repo.fetch_sections(conn, apple) == []
        assert "This analysis has no sections yet." in body
        assert f'hx-post="http://test/analyses/{apple}/sections"' in body
        # The note gives way to the first tile added, without a reload.
        assert "group-has-[[data-order-id]]/sections:hidden" in body

    @pytest.mark.parametrize("url", ["/analyses/framework/sections", "/analyses/framework/sections/{id}/delete"])
    async def test_a_change_from_another_site_is_refused(self, client, conn, framework, url):
        async with client as ac:
            response = await ac.post(
                url.format(id=framework.economics), data={"title": "Hijacked"},
                headers={"Origin": "http://elsewhere.example"},
            )
        assert response.status_code == 403
        assert self.titles(conn) == ["Business Economics", "Management", "Growth Runway"]

    def test_the_repository_numbers_each_framework_on_its_own(self, conn, framework, apple):
        """A section added to an analysis goes after ITS last, not the template's."""
        framework_repo.reorder_sections(conn, None, [framework.economics, framework.management, framework.runway])
        framework_repo.insert_section(conn, None, "Risks")
        added = framework_repo.insert_section(conn, apple, "Apple-only Risks")
        assert added.position == 4
        assert [s.position for s in framework_repo.fetch_sections(conn)] == [1, 2, 3, 4]


# ------------------------------------------------------------ business analyses


def shape(sections):
    """A framework with its ids left out, to compare one copy with another."""
    return [
        (s.title, s.description, s.position, [
            (h.title, h.position, [(q.text, q.prompt, q.position) for q in h.questions]) for h in s.headings
        ])
        for s in sections
    ]


def answer_box(body: str) -> dict:
    """What the first answer box on a page starts with: its `answerBox({...})`, read back from the JSON."""
    return json.loads(re.search(r"answerBox\((\{.*?\})\)'", body, re.S).group(1))


def analysis_id_from(response) -> int:
    assert response.status_code == 303, response.text[:300]
    found = re.fullmatch(r"http://test/analyses/(\d+)", response.headers["location"])
    assert found, response.headers["location"]
    return int(found.group(1))


@pytest.fixture
def apple_listed(conn):
    """A company stored in the database, so the picker can find it."""
    from app.db.repositories import companies
    from tests.fixtures.sample_data import make_company

    return companies.insert(conn, make_company(ticker="AAPL", name="Apple Inc."))


class TestStartingAnAnalysis:
    async def test_the_tab_offers_a_company_picker_and_no_analyses_yet(self, client, framework):
        async with client as ac:
            body = (await ac.get("/analyses")).text
        assert "Analyze a business" in body
        assert "analysisPicker(" in body
        assert "No businesses analyzed yet." in body

    async def test_picking_a_company_starts_its_analysis_as_a_copy_of_the_template(
        self, client, conn, framework, apple_listed
    ):
        template_before = shape(framework_repo.fetch_framework(conn))
        async with client as ac:
            response = await ac.post("/analyses", data={"ticker": "aapl", "company_name": "Apple Inc."})
        analysis_id = analysis_id_from(response)

        analysis = analyses_repo.fetch(conn, analysis_id)
        assert (analysis.ticker, analysis.company_name) == ("AAPL", "Apple Inc.")
        copy = framework_repo.fetch_framework(conn, analysis_id)
        assert shape(copy) == template_before
        assert all(section.analysis_id == analysis_id for section in copy)
        # A copy, not a move: the template is still whole, and still only itself.
        assert shape(framework_repo.fetch_framework(conn)) == template_before

    async def test_only_one_analysis_per_ticker(self, client, conn, framework, apple_listed):
        async with client as ac:
            first = analysis_id_from(await ac.post("/analyses", data={"ticker": "AAPL", "company_name": "Apple Inc."}))
            again = analysis_id_from(await ac.post("/analyses", data={"ticker": "aapl", "company_name": "Apple"}))
        assert first == again
        assert len(analyses_repo.fetch_all(conn)) == 1
        assert len(framework_repo.fetch_framework(conn, first)) == 3

    async def test_a_ticker_typed_in_full_is_that_company(self, client, conn, framework, apple_listed):
        async with client as ac:
            analysis_id = analysis_id_from(await ac.post("/analyses", data={"ticker": "", "company_name": "aapl"}))
        analysis = analyses_repo.fetch(conn, analysis_id)
        assert (analysis.ticker, analysis.company_name) == ("AAPL", "Apple Inc.")

    async def test_a_company_that_is_not_listed_is_analysed_by_name(self, client, conn, framework):
        async with client as ac:
            analysis_id = analysis_id_from(
                await ac.post("/analyses", data={"ticker": "", "company_name": "  Acme   Holdings "})
            )
        analysis = analyses_repo.fetch(conn, analysis_id)
        assert (analysis.ticker, analysis.company_name) == (None, "Acme Holdings")
        assert shape(framework_repo.fetch_framework(conn, analysis_id)) == shape(framework_repo.fetch_framework(conn))

    async def test_the_same_name_opens_the_same_analysis(self, client, conn, framework):
        async with client as ac:
            first = analysis_id_from(await ac.post("/analyses", data={"company_name": "Acme Holdings"}))
            again = analysis_id_from(await ac.post("/analyses", data={"company_name": "ACME holdings"}))
        assert first == again
        assert len(analyses_repo.fetch_all(conn)) == 1

    async def test_nothing_picked_or_typed_is_refused(self, client, conn, framework):
        async with client as ac:
            response = await ac.post("/analyses", data={"ticker": " ", "company_name": " "})
        assert response.status_code == 400
        assert "Pick a company, or type the name of one that isn&#39;t listed." in response.text
        assert analyses_repo.fetch_all(conn) == []

    async def test_the_tab_lists_every_analysis_with_its_progress(self, client, conn, framework):
        beta = analyses_repo.create(conn, None, "Beta Corp")
        apple = analyses_repo.create(conn, "AAPL", "Apple Inc.")
        async with client as ac:
            body = (await ac.get("/analyses")).text
        rows = re.findall(r'<a href="http://test/analyses/(\d+)"(.*?)</a>', body, re.S)
        assert [int(analysis_id) for analysis_id, _ in rows] == [apple, beta]  # alphabetical by company
        assert all("0 of 3 answered" in row for _, row in rows)
        assert "No businesses analyzed yet." not in body

    async def test_the_picker_knows_what_is_already_analysed(self, client, conn, framework):
        apple = analyses_repo.create(conn, "AAPL", "Apple Inc.")
        async with client as ac:
            body = (await ac.get("/analyses")).text
        assert f'"AAPL": "http://test/analyses/{apple}"' in body
        assert f'"apple inc.": "http://test/analyses/{apple}"' in body


class TestABusinessAnalysis:
    @pytest.fixture
    def apple(self, conn, framework):
        return analyses_repo.create(conn, "AAPL", "Apple Inc.")

    def first_question(self, conn, analysis_id=None):
        return framework_repo.fetch_framework(conn, analysis_id)[0].headings[0].questions[0]

    async def test_its_page_shows_the_company_and_leads_to_its_own_sections(self, client, conn, apple):
        own = [s.id for s in framework_repo.fetch_framework(conn, apple)]
        async with client as ac:
            response = await ac.get(f"/analyses/{apple}")
        assert response.status_code == 200
        assert re.search(r"<h1[^>]*>\s*Apple Inc\.\s*<span[^>]*>AAPL</span>", response.text)
        assert "0 of 3 questions answered." in response.text
        assert [int(i) for i in re.findall(rf'href="[^"]*/analyses/{apple}/(\d+)"', response.text)] == own

    async def test_its_answer_boxes_save_and_the_templates_do_not(self, client, conn, framework, apple):
        section = framework_repo.fetch_framework(conn, apple)[0]
        async with client as ac:
            business = (await ac.get(f"/analyses/{apple}/{section.id}")).text
            template = (await ac.get(f"/analyses/framework/{framework.economics}")).text
        assert business.count("answerBox(") == section.question_count
        assert "Answers save as you type." in business
        assert "answerBox(" not in template
        assert "/static/js/answers.js" in business and "/static/js/answers.js" not in template

    async def test_an_answer_is_kept_as_written_and_shown_again(self, client, conn, apple):
        question = self.first_question(conn, apple)
        section = framework_repo.fetch_framework(conn, apple)[0]
        async with client as ac:
            saved = await ac.post(
                f"/analyses/questions/{question.id}/answer", data={"answer": "  $2M\n\nUp from $1.5M <i>last</i> year  "}
            )
            page = (await ac.get(f"/analyses/{apple}/{section.id}")).text
        # Trimmed at the ends; the paragraph break inside is the writer's.
        assert framework_repo.fetch_question(conn, question.id).answer == "$2M\n\nUp from $1.5M <i>last</i> year"
        # Back in its box as written, to change; shown rendered, the HTML in it as text.
        assert answer_box(page)["value"] == "$2M\n\nUp from $1.5M <i>last</i> year"
        rendered = "<p>$2M</p>\n<p>Up from $1.5M &lt;i&gt;last&lt;/i&gt; year</p>\n"
        assert saved.status_code == 200
        assert saved.json() == {"html": rendered}
        assert rendered in page

    async def test_an_answer_pasted_as_markdown_shows_as_a_table(self, client, conn, apple):
        question = self.first_question(conn, apple)
        section = framework_repo.fetch_framework(conn, apple)[0]
        pasted = "| Year | Revenue |\n|---|---:|\n| 2024 | **$391B** |"
        async with client as ac:
            saved = (await ac.post(f"/analyses/questions/{question.id}/answer", data={"answer": pasted})).json()
            page = (await ac.get(f"/analyses/{apple}/{section.id}")).text
        assert '<td style="text-align:right"><strong>$391B</strong></td>' in saved["html"]
        assert saved["html"] in page
        assert answer_box(page)["value"] == pasted

    async def test_an_answer_shows_rendered_and_an_empty_one_as_its_box(self, client, conn, apple):
        question = self.first_question(conn, apple)
        section = framework_repo.fetch_framework(conn, apple)[0]
        async with client as ac:
            await ac.post(f"/analyses/questions/{question.id}/answer", data={"answer": "$2M"})
            page = (await ac.get(f"/analyses/{apple}/{section.id}")).text
        answered, *unanswered = re.findall(r"answerBox\(.*?</textarea>", page, re.S)
        # Before Alpine starts, so neither flashes up first: the answer, not its box...
        assert re.search(r'<div x-ref="display" :hidden="!showing"\s', answered)
        assert re.search(r'<textarea [^>]*:hidden="showing" hidden', answered)
        # ...and an unanswered question's box, ready to type in.
        assert all(re.search(r'<div x-ref="display" :hidden="!showing" hidden', box) for box in unanswered)
        assert all(re.search(r'<textarea [^>]*:hidden="showing"\s', box) for box in unanswered)

    async def test_an_emptied_answer_stores_nothing(self, client, conn, apple):
        question = self.first_question(conn, apple)
        async with client as ac:
            await ac.post(f"/analyses/questions/{question.id}/answer", data={"answer": "$2M"})
            await ac.post(f"/analyses/questions/{question.id}/answer", data={"answer": "  \n "})
        assert framework_repo.fetch_question(conn, question.id).answer is None

    async def test_the_templates_questions_take_no_answers(self, client, conn, framework):
        async with client as ac:
            response = await ac.post(f"/analyses/questions/{framework.revenue}/answer", data={"answer": "$2M"})
        assert response.status_code == 400
        assert framework_repo.fetch_question(conn, framework.revenue).answer is None

    async def test_an_answer_to_a_missing_question_is_a_404(self, client, framework):
        async with client as ac:
            response = await ac.post("/analyses/questions/999999/answer", data={"answer": "$2M"})
        assert response.status_code == 404

    async def test_answers_count_towards_its_progress(self, client, conn, apple):
        question = self.first_question(conn, apple)
        async with client as ac:
            await ac.post(f"/analyses/questions/{question.id}/answer", data={"answer": "$2M"})
            tab = (await ac.get("/analyses")).text
            page = (await ac.get(f"/analyses/{apple}")).text
        assert "1 of 3 answered" in tab
        assert "1 of 3 questions answered." in page

    async def test_reshaping_an_analysis_leaves_the_template_alone(self, client, conn, framework, apple):
        template_before = shape(framework_repo.fetch_framework(conn))
        section = framework_repo.fetch_framework(conn, apple)[0]
        heading, other = section.headings
        async with client as ac:
            await ac.post(f"/analyses/sections/{section.id}/edit", data={"title": "Unit Economics"})
            await ac.post(f"/analyses/headings/{heading.id}/edit", data={"title": "Key Figures"})
            await ac.post(f"/analyses/headings/{heading.id}/questions", data={"text": "Gross margin"})
            await ac.post(f"/analyses/questions/{heading.questions[0].id}/delete")
            await ac.post(f"/analyses/sections/{section.id}/order", data={"heading": [str(other.id), str(heading.id)]})
        copy = framework_repo.fetch_framework(conn, apple)[0]
        assert copy.title == "Unit Economics"
        assert [h.title for h in copy.headings] == ["Resilience", "Key Figures"]
        assert [q.text for q in copy.headings[1].questions] == ["Operating margin", "Gross margin"]
        assert shape(framework_repo.fetch_framework(conn)) == template_before

    async def test_changing_the_template_leaves_an_analysis_alone(self, client, conn, framework, apple):
        analysis_before = shape(framework_repo.fetch_framework(conn, apple))
        async with client as ac:
            await ac.post(f"/analyses/headings/{framework.figures}/edit", data={"title": "Key Figures"})
            await ac.post(f"/analyses/headings/{framework.figures}/questions", data={"text": "Gross margin"})
        assert shape(framework_repo.fetch_framework(conn, apple)) == analysis_before

    async def test_new_questions_and_headings_on_an_analysis_have_answer_boxes_that_save(self, client, conn, apple):
        section = framework_repo.fetch_framework(conn, apple)[0]
        async with client as ac:
            card = await ac.post(f"/analyses/sections/{section.id}/headings", data={"title": "Balance Sheet"})
            heading_id = int(re.search(r'data-order-id="(\d+)"', card.text).group(1))
            row = await ac.post(f"/analyses/headings/{heading_id}/questions", data={"text": "Net cash?"})
        assert row.status_code == 200
        assert "answerBox(" in row.text

    async def test_a_section_is_only_found_under_its_own_framework(self, client, conn, framework, apple):
        own_section = framework_repo.fetch_framework(conn, apple)[0].id
        other = analyses_repo.create(conn, None, "Beta Corp")
        async with client as ac:
            as_template = await ac.get(f"/analyses/framework/{own_section}")
            template_under_analysis = await ac.get(f"/analyses/{apple}/{framework.economics}")
            under_another = await ac.get(f"/analyses/{other}/{own_section}")
        assert as_template.status_code == template_under_analysis.status_code == under_another.status_code == 404

    async def test_an_unknown_analysis_is_a_404_with_a_way_back(self, client, framework):
        async with client as ac:
            page = await ac.get("/analyses/999999")
            section = await ac.get("/analyses/999999/1")
        assert page.status_code == section.status_code == 404
        assert "Analysis not found" in page.text
        assert re.search(r'href="[^"]*/analyses"', page.text)
        assert re.search(r'href="[^"]*/analyses"[^>]*>Back to Analyses', section.text)


class TestRemovingAnAnalysis:
    async def test_the_list_offers_to_remove_each_one(self, client, conn, framework):
        apple = analyses_repo.create(conn, "AAPL", "Apple Inc.")
        async with client as ac:
            body = (await ac.get("/analyses")).text
        assert f'action="http://test/analyses/{apple}/delete"' in body
        assert "Remove the analysis of Apple Inc., and every answer in it" in body

    async def test_removing_one_takes_its_copy_and_answers_with_it(self, client, conn, framework):
        apple = analyses_repo.create(conn, "AAPL", "Apple Inc.")
        beta = analyses_repo.create(conn, None, "Beta Corp")
        question = framework_repo.fetch_framework(conn, apple)[0].headings[0].questions[0]
        gone = [q.id for s in framework_repo.fetch_framework(conn, apple) for h in s.headings for q in h.questions]
        template_before = shape(framework_repo.fetch_framework(conn))
        beta_before = shape(framework_repo.fetch_framework(conn, beta))

        async with client as ac:
            await ac.post(f"/analyses/questions/{question.id}/answer", data={"answer": "$2M"})
            response = await ac.post(f"/analyses/{apple}/delete")
            listing = (await ac.get("/analyses")).text

        assert response.status_code == 303
        assert response.headers["location"] == "http://test/analyses"
        assert analyses_repo.fetch(conn, apple) is None
        assert framework_repo.fetch_framework(conn, apple) == []
        assert all(framework_repo.fetch_question(conn, question_id) is None for question_id in gone)
        # Everything else stands: the template, and the other analysis.
        assert shape(framework_repo.fetch_framework(conn)) == template_before
        assert shape(framework_repo.fetch_framework(conn, beta)) == beta_before
        assert "Apple Inc." not in listing and "Beta Corp" in listing

    async def test_the_ticker_is_free_again_afterwards(self, client, conn, framework, apple_listed):
        async with client as ac:
            first = analysis_id_from(await ac.post("/analyses", data={"ticker": "AAPL", "company_name": "Apple Inc."}))
            await ac.post(f"/analyses/{first}/delete")
            second = analysis_id_from(await ac.post("/analyses", data={"ticker": "AAPL", "company_name": "Apple Inc."}))
        assert second != first
        assert shape(framework_repo.fetch_framework(conn, second)) == shape(framework_repo.fetch_framework(conn))

    async def test_removing_the_last_one_empties_the_list(self, client, conn, framework):
        only = analyses_repo.create(conn, None, "Beta Corp")
        async with client as ac:
            await ac.post(f"/analyses/{only}/delete")
            body = (await ac.get("/analyses")).text
        assert analyses_repo.fetch_all(conn) == []
        assert "No businesses analyzed yet." in body

    async def test_removing_one_that_is_already_gone_is_not_an_error(self, client, framework):
        async with client as ac:
            response = await ac.post("/analyses/999999/delete")
        assert response.status_code == 303

    async def test_a_removal_from_another_site_is_refused(self, client, conn, framework):
        beta = analyses_repo.create(conn, None, "Beta Corp")
        async with client as ac:
            response = await ac.post(f"/analyses/{beta}/delete", headers={"Origin": "http://elsewhere.example"})
        assert response.status_code == 403
        assert analyses_repo.fetch(conn, beta) is not None


# ---------------------------------------------------------------------- prompts


def prompt_links(body: str) -> list[str]:
    """
    Per question, in order: the prompt link the page opens with - "enter" when
    it has no prompt, "show" when it has one. Both are in every row, and the
    server marks the one that does not apply `hidden`.
    """
    shown = []
    for ref, attributes in re.findall(r'<button type="button" x-ref="(enter|toggle)"([^>]*)>', body):
        if not re.search(r"\shidden\s", attributes + " "):
            shown.append("enter" if ref == "enter" else "show")
    return shown


def prompt_shown(body: str, prompt: str) -> bool:
    """Whether the page holds `prompt`, as written, where "Show prompt" reveals it."""
    return f'x-text="value">{escape(prompt)}</button>' in body


class TestPrompts:
    """
    Every question can carry a prompt: the question put the way an AI model
    should be asked it. Written under the question on the template and on an
    analysis alike, and - unlike an answer - saved on both, since a new
    analysis starts with a copy of the template's.
    """

    ROCE = (
        "Please calculate the average and median ROCE during the last 5 years.\n\n"
        "When calculating the ROCE, generate both cash and ex-cash figures."
    )

    @pytest.fixture
    def apple(self, conn, framework):
        return analyses_repo.create(conn, "AAPL", "Apple Inc.")

    def prompt_of(self, conn, question_id):
        return framework_repo.fetch_question(conn, question_id).prompt

    async def test_every_question_offers_to_enter_one_until_it_has_one(self, client, framework):
        async with client as ac:
            body = (await ac.get(f"/analyses/framework/{framework.economics}")).text
        assert prompt_links(body) == ["enter", "enter", "enter"]
        assert body.count("promptBox(") == 3
        assert "/static/js/prompts.js" in body

    async def test_a_prompt_is_kept_as_written_and_hidden_until_shown(self, client, conn, framework):
        async with client as ac:
            response = await ac.post(
                f"/analyses/questions/{framework.margin}/prompt", data={"prompt": f"  {self.ROCE} <b>now</b>\n "}
            )
            body = (await ac.get(f"/analyses/framework/{framework.economics}")).text
        # Trimmed at the ends; the paragraph break inside is the writer's.
        assert response.status_code == 200
        assert response.json() == {"prompt": f"{self.ROCE} <b>now</b>"}
        assert self.prompt_of(conn, framework.margin) == f"{self.ROCE} <b>now</b>"
        assert prompt_links(body) == ["enter", "show", "enter"]
        assert prompt_shown(body, f"{self.ROCE} <b>now</b>")
        # Behind the link: the prompt starts out closed.
        assert re.search(rf'<div id="prompt-{framework.margin}" hidden :hidden="!open"', body)

    async def test_an_emptied_prompt_stores_nothing(self, client, conn, framework):
        async with client as ac:
            await ac.post(f"/analyses/questions/{framework.revenue}/prompt", data={"prompt": self.ROCE})
            response = await ac.post(f"/analyses/questions/{framework.revenue}/prompt", data={"prompt": " \n "})
            body = (await ac.get(f"/analyses/framework/{framework.economics}")).text
        assert response.json() == {"prompt": ""}
        assert self.prompt_of(conn, framework.revenue) is None
        assert prompt_links(body) == ["enter", "enter", "enter"]

    async def test_the_longest_prompt_fits_even_in_four_byte_characters(self, client, conn, framework):
        """The column is TEXT: 10,000 characters at four bytes each is the most it has to hold."""
        longest = "\N{CHART WITH UPWARDS TREND}" * 10_000
        async with client as ac:
            response = await ac.post(f"/analyses/questions/{framework.revenue}/prompt", data={"prompt": longest})
        assert response.status_code == 200
        assert self.prompt_of(conn, framework.revenue) == longest

    async def test_a_prompt_that_will_not_fit_is_refused(self, client, conn, framework):
        async with client as ac:
            await ac.post(f"/analyses/questions/{framework.revenue}/prompt", data={"prompt": self.ROCE})
            response = await ac.post(
                f"/analyses/questions/{framework.revenue}/prompt", data={"prompt": "x" * 10_001}
            )
        assert response.status_code == 400
        assert response.json()["detail"] == "The prompt is too long - keep it under 10,000 characters."
        assert self.prompt_of(conn, framework.revenue) == self.ROCE

    async def test_a_prompt_for_a_missing_question_is_a_404(self, client, framework):
        async with client as ac:
            response = await ac.post("/analyses/questions/999999/prompt", data={"prompt": self.ROCE})
        assert response.status_code == 404

    async def test_a_prompt_from_another_site_is_refused(self, client, conn, framework):
        async with client as ac:
            response = await ac.post(
                f"/analyses/questions/{framework.revenue}/prompt",
                data={"prompt": "Hijacked"},
                headers={"Origin": "http://elsewhere.example"},
            )
        assert response.status_code == 403
        assert self.prompt_of(conn, framework.revenue) is None

    async def test_a_new_question_comes_with_a_link_to_enter_its_prompt(self, client, framework):
        async with client as ac:
            row = await ac.post(f"/analyses/headings/{framework.figures}/questions", data={"text": "Gross margin"})
        assert "promptBox(" in row.text
        assert prompt_links(row.text) == ["enter"]

    async def test_an_analysis_starts_with_the_templates_prompts(self, client, conn, framework, apple_listed):
        framework_repo.save_prompt(conn, framework.margin, self.ROCE)
        async with client as ac:
            analysis_id = analysis_id_from(
                await ac.post("/analyses", data={"ticker": "AAPL", "company_name": "Apple Inc."})
            )
            section = framework_repo.fetch_framework(conn, analysis_id)[0]
            body = (await ac.get(f"/analyses/{analysis_id}/{section.id}")).text
        copied = section.headings[0].questions[1]
        assert copied.id != framework.margin
        assert copied.prompt == self.ROCE
        assert shape(framework_repo.fetch_framework(conn, analysis_id)) == shape(framework_repo.fetch_framework(conn))
        # Shown and edited on the analysis the same way, saving to its own question.
        assert prompt_links(body) == ["enter", "show", "enter"]
        assert prompt_shown(body, self.ROCE)
        assert f"http://test/analyses/questions/{copied.id}/prompt" in body

    async def test_an_analysiss_prompts_are_its_own(self, client, conn, framework, apple):
        """Tailoring a prompt for one company leaves the template alone, and the other way round."""
        copy = framework_repo.fetch_framework(conn, apple)[0].headings[0].questions[0]
        async with client as ac:
            await ac.post(f"/analyses/questions/{copy.id}/prompt", data={"prompt": "Revenue in RMB, please."})
            await ac.post(f"/analyses/questions/{framework.revenue}/prompt", data={"prompt": "Revenue, please."})
        assert self.prompt_of(conn, copy.id) == "Revenue in RMB, please."
        assert self.prompt_of(conn, framework.revenue) == "Revenue, please."


# ------------------------------------------------------------------- completion


def marks(body: str, level: str) -> list[str]:
    """The status of every completion mark at `level` on the page, in document order."""
    return re.findall(rf'data-completion="{level}" data-status="([a-z-]+)"', body)


class TestCompletion:
    """
    Every question, heading and section is marked complete, in progress or
    empty. A question is complete once it has a prompt - and on a business
    analysis, an answer too; a heading once all its questions are, and a
    section once all its headings are - empty while none of them has been
    started, and in progress in between.
    """

    def completion(self, conn, section_id):
        section = stored(conn, section_id)
        return (
            section.completion,
            [heading.completion for heading in section.headings],
            [[question.completion for question in heading.questions] for heading in section.headings],
        )

    def test_nothing_prompted_is_empty_all_the_way_up(self, conn, framework):
        assert self.completion(conn, framework.economics) == (
            "empty", ["empty", "empty"], [["empty", "empty"], ["empty"]],
        )

    def test_one_prompt_puts_its_heading_and_section_in_progress(self, conn, framework):
        framework_repo.save_prompt(conn, framework.revenue, "What was revenue last year?")
        assert self.completion(conn, framework.economics) == (
            "in-progress", ["in-progress", "empty"], [["complete", "empty"], ["empty"]],
        )

    def test_a_heading_is_complete_once_all_its_questions_are(self, conn, framework):
        framework_repo.save_prompt(conn, framework.revenue, "What was revenue last year?")
        framework_repo.save_prompt(conn, framework.margin, "What was the operating margin?")
        assert self.completion(conn, framework.economics) == (
            "in-progress", ["complete", "empty"], [["complete", "complete"], ["empty"]],
        )

    def test_a_section_is_complete_once_all_its_headings_are(self, conn, framework):
        for question in (framework.revenue, framework.margin, framework.cyclical):
            framework_repo.save_prompt(conn, question, "Answer this, please.")
        assert self.completion(conn, framework.economics) == (
            "complete", ["complete", "complete"], [["complete", "complete"], ["complete"]],
        )

    def test_an_emptied_prompt_is_empty_again(self, conn, framework):
        framework_repo.save_prompt(conn, framework.cyclical, "How cyclical is demand?")
        framework_repo.save_prompt(conn, framework.cyclical, None)
        assert self.completion(conn, framework.economics)[0] == "empty"

    def test_with_nothing_under_it_there_is_nothing_complete(self, conn, framework):
        """A heading with no questions yet is empty - and so keeps its section from being complete."""
        for question in (framework.revenue, framework.margin, framework.cyclical):
            framework_repo.save_prompt(conn, question, "Answer this, please.")
        framework_repo.insert_heading(conn, framework.economics, "Moat")
        assert self.completion(conn, framework.economics) == (
            "in-progress", ["complete", "complete", "empty"], [["complete", "complete"], ["complete"], []],
        )
        assert stored(conn, framework.management).completion == "empty"

    async def test_each_tile_marks_its_section(self, client, conn, framework):
        framework_repo.save_prompt(conn, framework.revenue, "What was revenue last year?")
        async with client as ac:
            body = (await ac.get("/analyses/framework")).text
        assert marks(body, "section") == ["in-progress", "empty", "empty"]
        assert "A question is complete once it has a prompt" in body

    async def test_a_section_page_marks_the_section_its_headings_and_their_questions(
        self, client, conn, framework
    ):
        framework_repo.save_prompt(conn, framework.revenue, "What was revenue last year?")
        framework_repo.save_prompt(conn, framework.margin, "What was the operating margin?")
        async with client as ac:
            body = (await ac.get(f"/analyses/framework/{framework.economics}")).text
        assert marks(body, "section") == ["in-progress"]
        assert marks(body, "heading") == ["complete", "empty"]
        assert marks(body, "question") == ["complete", "complete", "empty"]
        # What static/js/completion.js keeps them current from, as prompts are saved.
        assert body.count("data-prompt-filled>") == 2
        assert "/static/js/completion.js" in body

    @pytest.mark.parametrize(
        ("prompt", "answer", "status"),
        [
            (None, None, "empty"),
            ("What was revenue last year?", None, "empty"),
            (None, "$2M", "in-progress"),
            ("What was revenue last year?", "$2M", "complete"),
        ],
    )
    def test_a_business_analysiss_question_needs_an_answer_as_well(self, prompt, answer, status):
        """
        Answering is the work done on a business analysis, so a question there
        is empty until it is answered - whatever its prompt - and complete once
        it has both. Answered without a prompt, it is in progress.
        """
        question = FrameworkQuestion(heading_id=1, text="Revenue", position=1, prompt=prompt, answer=answer,
                                     in_analysis=True)
        assert question.completion == status

    def test_a_new_analysis_starts_out_empty_however_complete_its_prompts(self, conn, framework):
        for question in (framework.revenue, framework.margin, framework.cyclical):
            framework_repo.save_prompt(conn, question, "Answer this, please.")
        apple = analyses_repo.create(conn, "AAPL", "Apple Inc.")
        assert stored(conn, framework.economics).completion == "complete"
        assert framework_repo.fetch_framework(conn, apple)[0].completion == "empty"

    async def test_a_business_analysis_is_marked_by_its_answers(self, client, conn, framework):
        framework_repo.save_prompt(conn, framework.revenue, "What was revenue last year?")
        framework_repo.save_prompt(conn, framework.cyclical, "How cyclical is demand?")
        apple = analyses_repo.create(conn, "AAPL", "Apple Inc.")
        section = framework_repo.fetch_framework(conn, apple)[0]
        (revenue, margin), (cyclical,) = [heading.questions for heading in section.headings]
        async with client as ac:
            await ac.post(f"/analyses/questions/{revenue.id}/answer", data={"answer": "$2M"})
            await ac.post(f"/analyses/questions/{margin.id}/answer", data={"answer": "22%"})
            tiles = (await ac.get(f"/analyses/{apple}")).text
            page = (await ac.get(f"/analyses/{apple}/{section.id}")).text
        assert marks(tiles, "section") == ["in-progress", "empty", "empty"]
        assert marks(page, "heading") == ["in-progress", "empty"]
        # Prompt and answer; an answer with no prompt; a prompt with no answer.
        assert marks(page, "question") == ["complete", "in-progress", "empty"]
        assert "A question is complete once it has a prompt and an answer" in tiles
        assert "A question is complete once it has a prompt and an answer" in page
        # The template is still marked by its prompts alone.
        assert stored(conn, framework.economics).completion == "in-progress"
        assert [h.completion for h in stored(conn, framework.economics).headings] == ["in-progress", "complete"]

    async def test_answering_every_prompted_question_completes_the_section(self, client, conn, framework):
        for question in (framework.revenue, framework.margin, framework.cyclical):
            framework_repo.save_prompt(conn, question, "Answer this, please.")
        apple = analyses_repo.create(conn, "AAPL", "Apple Inc.")
        section = framework_repo.fetch_framework(conn, apple)[0]
        questions = [question for heading in section.headings for question in heading.questions]
        async with client as ac:
            for question in questions:
                await ac.post(f"/analyses/questions/{question.id}/answer", data={"answer": "Done."})
            complete = framework_repo.fetch_framework(conn, apple)[0].completion
            # An emptied answer stores nothing, and its question is empty again.
            await ac.post(f"/analyses/questions/{questions[0].id}/answer", data={"answer": "  \n "})
        assert complete == "complete"
        again = framework_repo.fetch_framework(conn, apple)[0]
        assert again.completion == "in-progress"
        assert again.headings[0].questions[0].completion == "empty"

    async def test_the_answer_boxes_say_which_are_answered(self, client, conn, framework):
        """What static/js/completion.js keeps the marks current from, as answers are saved."""
        apple = analyses_repo.create(conn, "AAPL", "Apple Inc.")
        section = framework_repo.fetch_framework(conn, apple)[0]
        framework_repo.save_answer(conn, section.headings[0].questions[1].id, "22%")
        async with client as ac:
            page = (await ac.get(f"/analyses/{apple}/{section.id}")).text
            template = (await ac.get(f"/analyses/framework/{framework.economics}")).text
        assert re.findall(r"\sdata-answer(\sdata-answer-filled)?\s", page) == ["", " data-answer-filled", ""]
        assert "data-answer" not in template
        assert "A question is complete once it has a prompt, and a heading" in template

    async def test_a_long_answer_starts_folded_with_a_chevron_to_unfold_it(self, client, conn, framework):
        """static/js/answers.js measures what is drawn; the server's guess folds a long answer from the start."""
        apple = analyses_repo.create(conn, "AAPL", "Apple Inc.")
        section = framework_repo.fetch_framework(conn, apple)[0]
        short, long = section.headings[0].questions[:2]
        framework_repo.save_answer(conn, short.id, "22%")
        framework_repo.save_answer(conn, long.id, "**Revenue grew 9%.**\n\n" + "A sentence of support. " * 40)
        async with client as ac:
            page = (await ac.get(f"/analyses/{apple}/{section.id}")).text
        folded = re.search(rf'<div x-ref="content" id="question-{long.id}-answer"\s+class="([^"]*)"', page)
        unfolded = re.search(rf'<div x-ref="content" id="question-{short.id}-answer"\s+class="([^"]*)"', page)
        assert folded.group(1) == "answer-text answer-collapsed"
        assert unfolded.group(1) == "answer-text"
        chevrons = re.findall(r'aria-controls="question-(\d+)-answer" aria-expanded="(\w+)"', page)
        assert (str(long.id), "false") in chevrons and (str(short.id), "true") in chevrons
        # The short answer's chevron is there for when it grows, but hidden.
        assert re.search(rf'hidden\s+aria-controls="question-{short.id}-answer"', page)

    async def test_a_question_added_to_an_analysis_is_marked_by_its_rule(self, client, conn, framework):
        framework_repo.save_prompt(conn, framework.revenue, "What was revenue last year?")
        apple = analyses_repo.create(conn, "AAPL", "Apple Inc.")
        heading = framework_repo.fetch_framework(conn, apple)[0].headings[0]
        async with client as ac:
            row = await ac.post(f"/analyses/headings/{heading.id}/questions", data={"text": "Gross margin"})
        assert marks(row.text, "question") == ["empty"]
        assert re.search(r"\sdata-answer\s", row.text)
        assert framework_repo.fetch_framework(conn, apple)[0].headings[0].questions[-1].in_analysis

    async def test_a_new_heading_and_a_new_question_start_out_empty(self, client, framework):
        async with client as ac:
            card = await ac.post(f"/analyses/sections/{framework.economics}/headings", data={"title": "Moat"})
            row = await ac.post(f"/analyses/headings/{framework.figures}/questions", data={"text": "Gross margin"})
        assert marks(card.text, "heading") == ["empty"]
        assert marks(row.text, "question") == ["empty"]
        assert "data-prompt-filled>" not in row.text


# -------------------------------------------------------------- copying prompts


class TestCombinedPrompt:
    """
    A section's prompts - or one heading's - as one message for an AI model,
    addressed to the company: what its copy buttons put on the clipboard.
    """

    ROCE = (
        "Please calculate the average and median ROCE during the last 5 years.\n\n"
        "When calculating the ROCE, generate both cash and ex-cash figures."
    )

    @pytest.fixture
    def pop_mart(self, conn, framework):
        return analyses_repo.create(conn, "9992.HK", "Pop Mart")

    def section(self, conn, analysis_id):
        return framework_repo.fetch_framework(conn, analysis_id)[0]

    def test_it_names_the_company_and_asks_every_question_under_its_heading(self, conn, pop_mart):
        section = self.section(conn, pop_mart)
        framework_repo.save_prompt(conn, section.headings[0].questions[1].id, self.ROCE)
        text = combined_prompt(analyses_repo.fetch(conn, pop_mart), self.section(conn, pop_mart))
        assert text == (
            "Answer each of the following prompts for Pop Mart (ticker 9992.HK).\n"
            "Use the latest annual and interim reports, say which fiscal period each figure is from, "
            "and number your answers to match.\n"
            "\n"
            "## Business Economics\n"
            "What the business earns on its capital.\n"
            "\n"
            "### Financial Information\n"
            "\n"
            "1. Revenue (latest fiscal year)\n"
            "\n"
            # The prompt rather than the question, its second paragraph kept
            # inside the item.
            "2. Please calculate the average and median ROCE during the last 5 years.\n"
            "\n"
            "   When calculating the ROCE, generate both cash and ex-cash figures.\n"
            "\n"
            "### Resilience\n"
            "\n"
            # Numbered straight through, not from 1 under each heading.
            "3. How cyclical is demand?\n"
        )

    def test_a_company_with_no_ticker_is_named_alone(self, conn, framework):
        beta = analyses_repo.create(conn, None, "Beta Corp")
        text = combined_prompt(analyses_repo.fetch(conn, beta), self.section(conn, beta))
        assert text.startswith("Answer each of the following prompts for Beta Corp.\n")

    def test_one_prompt_is_asked_as_one(self, conn, pop_mart):
        section = self.section(conn, pop_mart)
        only = replace(section, headings=section.headings[1:])
        text = combined_prompt(analyses_repo.fetch(conn, pop_mart), only)
        assert text.startswith("Answer the following prompt for Pop Mart (ticker 9992.HK).\n")
        assert "number your answers" not in text
        assert text.endswith("### Resilience\n\n1. How cyclical is demand?\n")

    def test_a_heading_with_no_questions_is_left_out(self, conn, pop_mart):
        framework_repo.insert_heading(conn, self.section(conn, pop_mart).id, "Moat")
        text = combined_prompt(analyses_repo.fetch(conn, pop_mart), self.section(conn, pop_mart))
        assert "Moat" not in text

    def test_later_numbers_keep_their_lines_in_line(self):
        """Item 10's marker is a character wider than item 9's, and so is the indent under it."""
        heading = FrameworkHeading(section_id=1, title="Many", position=1, questions=tuple(
            FrameworkQuestion(heading_id=1, text=f"Question {n}", prompt="First line\nSecond line", position=n)
            for n in range(1, 11)
        ))
        section = FrameworkSection(title="Lots", position=1, headings=(heading,))
        text = combined_prompt(Analysis(company_name="Acme"), section)
        assert "9. First line\n   Second line\n" in text
        assert "10. First line\n    Second line\n" in text


class TestCopyingPrompts:
    @pytest.fixture
    def pop_mart(self, conn, framework):
        return analyses_repo.create(conn, "9992.HK", "Pop Mart")

    def section(self, conn, analysis_id):
        return framework_repo.fetch_framework(conn, analysis_id)[0]

    async def test_a_section_reads_as_plain_text(self, client, conn, pop_mart):
        section = self.section(conn, pop_mart)
        async with client as ac:
            response = await ac.get(f"/analyses/sections/{section.id}/prompts")
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/plain; charset=utf-8"
        assert response.text == combined_prompt(analyses_repo.fetch(conn, pop_mart), section)

    async def test_a_heading_reads_as_its_own_prompts_alone(self, client, conn, pop_mart):
        figures, resilience = self.section(conn, pop_mart).headings
        async with client as ac:
            response = await ac.get(f"/analyses/headings/{figures.id}/prompts")
        assert response.status_code == 200
        assert "## Business Economics\n" in response.text
        assert "### Financial Information\n\n1. Revenue (latest fiscal year)\n\n2. Operating margin\n" in response.text
        assert resilience.title not in response.text

    async def test_it_has_a_prompt_saved_after_the_page_was_loaded(self, client, conn, pop_mart):
        question = self.section(conn, pop_mart).headings[1].questions[0]
        async with client as ac:
            await ac.post(f"/analyses/questions/{question.id}/prompt", data={"prompt": "How cyclical, and why?"})
            response = await ac.get(f"/analyses/headings/{question.heading_id}/prompts")
        assert response.text.endswith("1. How cyclical, and why?\n")

    async def test_the_template_has_no_company_to_name(self, client, framework):
        async with client as ac:
            section = await ac.get(f"/analyses/sections/{framework.economics}/prompts")
            heading = await ac.get(f"/analyses/headings/{framework.figures}/prompts")
        assert section.status_code == heading.status_code == 400
        assert section.json()["detail"] == "The template names no company - copy its prompts from a business analysis."

    async def test_with_no_questions_there_is_nothing_to_copy(self, client, conn, pop_mart):
        empty = framework_repo.insert_heading(conn, self.section(conn, pop_mart).id, "Moat")
        runway = framework_repo.fetch_framework(conn, pop_mart)[2]
        async with client as ac:
            heading = await ac.get(f"/analyses/headings/{empty.id}/prompts")
            section = await ac.get(f"/analyses/sections/{runway.id}/prompts")
        assert heading.status_code == section.status_code == 400
        assert heading.json()["detail"] == "There are no questions here to copy yet."

    async def test_something_missing_is_a_404(self, client, framework):
        async with client as ac:
            section = await ac.get("/analyses/sections/999999/prompts")
            heading = await ac.get("/analyses/headings/999999/prompts")
        assert section.status_code == heading.status_code == 404

    async def test_an_analysis_offers_to_copy_the_section_and_each_heading(self, client, conn, pop_mart):
        section = self.section(conn, pop_mart)
        async with client as ac:
            body = (await ac.get(f"/analyses/{pop_mart}/{section.id}")).text
        assert re.findall(r'copyPrompts\("([^"]+)"\)', body) == [
            f"http://test/analyses/sections/{section.id}/prompts",
            *(f"http://test/analyses/headings/{heading.id}/prompts" for heading in section.headings),
        ]
        assert 'aria-label="Copy this section&#39;s prompts"' in body
        assert "/static/js/clipboard.js" in body and "/static/js/copy-prompts.js" in body

    async def test_the_template_offers_no_copying_of_its_prompts_at_once(self, client, framework):
        async with client as ac:
            body = (await ac.get(f"/analyses/framework/{framework.economics}")).text
        assert "copyPrompts(" not in body
        assert "/static/js/copy-prompts.js" not in body
        # Each prompt's own copy button is still there, and needs the clipboard.
        assert "/static/js/clipboard.js" in body

    async def test_a_heading_added_to_an_analysis_comes_with_its_copy_button(self, client, conn, pop_mart):
        section = self.section(conn, pop_mart)
        async with client as ac:
            card = await ac.post(f"/analyses/sections/{section.id}/headings", data={"title": "Moat"})
        heading_id = int(re.search(r'data-order-id="(\d+)"', card.text).group(1))
        assert f"/analyses/headings/{heading_id}/prompts" in card.text


# ------------------------------------------------------------------- monitoring


def monitored_list(body: str) -> str:
    """The To Monitor list on an analysis's page, or nothing when it has none."""
    found = re.search(r'<section[^>]*aria-labelledby="to-monitor".*?</section>', body, re.S)
    return found.group(0) if found else ""


class TestMonitoring:
    """
    A business analysis's questions can be marked to monitor, by the flag
    beside each one on its section page, and are listed together on the
    analysis's own page - each a link straight to the question.
    """

    @pytest.fixture
    def apple(self, conn, framework):
        return analyses_repo.create(conn, "AAPL", "Apple Inc.")

    def questions(self, conn, analysis_id):
        """Every question of the analysis, in order, with the section it is in."""
        return [
            (section, question)
            for section in framework_repo.fetch_framework(conn, analysis_id)
            for heading in section.headings
            for question in heading.questions
        ]

    def monitored_since(self, conn, question_id: int, when: datetime) -> None:
        conn.execute(
            sa.update(framework_questions).where(framework_questions.c.id == question_id).values(monitored_at=when)
        )
        conn.commit()

    async def flag(self, ac, question_id: int, monitored: bool = True, **kwargs):
        return await ac.post(
            f"/analyses/questions/{question_id}/monitor", data={"monitored": str(monitored).lower()}, **kwargs
        )

    async def test_every_question_on_an_analysis_has_a_flag_and_the_templates_do_not(
        self, client, conn, framework, apple
    ):
        section = framework_repo.fetch_framework(conn, apple)[0]
        async with client as ac:
            business = (await ac.get(f"/analyses/{apple}/{section.id}")).text
            template = (await ac.get(f"/analyses/framework/{framework.economics}")).text
        assert business.count("monitorFlag(") == section.question_count
        assert "/static/js/monitor.js" in business
        assert "monitorFlag(" not in template and "/static/js/monitor.js" not in template

    async def test_marking_a_question_and_unmarking_it(self, client, conn, apple):
        _, question = self.questions(conn, apple)[0]
        async with client as ac:
            marked = await self.flag(ac, question.id)
            assert marked.status_code == 200
            assert marked.json() == {"monitored": True}
            assert framework_repo.fetch_question(conn, question.id).monitored_at is not None
            unmarked = await self.flag(ac, question.id, monitored=False)
        assert unmarked.json() == {"monitored": False}
        assert framework_repo.fetch_question(conn, question.id).monitored_at is None

    async def test_marking_it_again_keeps_when_it_was_first_marked(self, client, conn, apple):
        _, question = self.questions(conn, apple)[0]
        self.monitored_since(conn, question.id, datetime(2026, 1, 2, 9, 30))
        async with client as ac:
            await self.flag(ac, question.id)
        assert framework_repo.fetch_question(conn, question.id).monitored_at == datetime(2026, 1, 2, 9, 30)

    async def test_each_flag_shows_whether_its_question_is_monitored(self, client, conn, apple):
        (section, first), *_ = self.questions(conn, apple)
        framework_repo.set_monitored(conn, first.id, True)
        async with client as ac:
            page = (await ac.get(f"/analyses/{apple}/{section.id}")).text
        flags = [json.loads(found) for found in re.findall(r"monitorFlag\((\{.*?\})\)'", page)]
        assert [flag["on"] for flag in flags] == [True, False, False]
        # Drawn by the server as well, so the right one shows before Alpine starts.
        assert re.findall(r'aria-label="Monitor this question"\s+aria-pressed="(\w+)"', page) == [
            "true", "false", "false",
        ]

    async def test_the_templates_questions_are_not_monitored(self, client, conn, framework):
        async with client as ac:
            response = await self.flag(ac, framework.revenue)
        assert response.status_code == 400
        assert framework_repo.fetch_question(conn, framework.revenue).monitored_at is None

    async def test_monitoring_a_missing_question_is_a_404(self, client, framework):
        async with client as ac:
            response = await self.flag(ac, 999999)
        assert response.status_code == 404

    async def test_monitoring_from_another_site_is_refused(self, client, conn, apple):
        _, question = self.questions(conn, apple)[0]
        async with client as ac:
            response = await self.flag(ac, question.id, headers={"Origin": "http://elsewhere.example"})
        assert response.status_code == 403
        assert framework_repo.fetch_question(conn, question.id).monitored_at is None

    async def test_the_analysis_lists_them_in_its_own_order_each_a_link_to_the_question(self, client, conn, apple):
        questions = self.questions(conn, apple)
        # Marked last first; listed in the order the analysis has them.
        for _, question in (questions[2], questions[0]):
            framework_repo.set_monitored(conn, question.id, True)
        async with client as ac:
            page = (await ac.get(f"/analyses/{apple}")).text
            listed = monitored_list(page)
            links = re.findall(rf'href="http://test/analyses/{apple}/(\d+)#question-(\d+)"', listed)
            arrivals = [(await ac.get(f"/analyses/{apple}/{section_id}")).text for section_id, _ in links]

        assert [(int(s), int(q)) for s, q in links] == [(questions[i][0].id, questions[i][1].id) for i in (0, 2)]
        # Each lands on its question: the text that has the id, in a row that
        # is outlined when arrived at.
        for (_, question_id), arrival in zip(links, arrivals):
            assert re.search(rf'class="monitor-arrival [^"]*">.*?id="question-{question_id}"', arrival, re.S)
        assert re.search(r'x-text="count"[^>]*>2</span>', listed)
        assert listed.count("monitorFlag(") == 2
        assert "/static/js/monitor.js" in page

    async def test_each_entry_says_where_it_is_since_when_and_how_it_was_answered(self, client, conn, apple):
        (_, revenue), (_, margin), _ = self.questions(conn, apple)
        framework_repo.save_answer(conn, revenue.id, "| Year | Revenue |\n|---|---:|\n| 2024 | **$391B** |")
        for question in (revenue, margin):
            self.monitored_since(conn, question.id, datetime(2026, 3, 5, 9, 30))
        async with client as ac:
            listed = monitored_list((await ac.get(f"/analyses/{apple}")).text)
        answered, unanswered = re.findall(r"<li .*?</li>", listed, re.S)

        assert "Business Economics" in answered and "Financial Information" in answered
        assert "Revenue (latest fiscal year)" in answered
        assert "since 5 Mar 2026" in answered
        # The start of the answer, as text: a table's cells, not the table.
        assert re.search(r"Year\s+Revenue\s+2024\s+\$391B", answered)
        assert "<table" not in answered
        assert "Operating margin" in unanswered and "Not answered yet" in unanswered

    async def test_with_nothing_monitored_the_page_says_how_to_add_some(self, client, conn, apple):
        async with client as ac:
            page = (await ac.get(f"/analyses/{apple}")).text
        assert monitored_list(page) == ""
        assert "Flag a question on its section page" in page
        assert "/static/js/monitor.js" not in page

    async def test_the_template_has_no_list(self, client, framework):
        async with client as ac:
            page = (await ac.get("/analyses/framework")).text
        assert monitored_list(page) == ""
        assert "Flag a question" not in page

    async def test_the_tab_counts_what_each_analysis_monitors(self, client, conn, apple):
        analyses_repo.create(conn, None, "Beta Corp")
        for _, question in self.questions(conn, apple)[:2]:
            framework_repo.set_monitored(conn, question.id, True)
        async with client as ac:
            body = (await ac.get("/analyses")).text
        rows = re.findall(r'<a href="http://test/analyses/\d+"(.*?)</a>', body, re.S)
        assert [a.monitored_count for a in analyses_repo.fetch_all(conn)] == [2, 0]
        # Apple's row says so; Beta Corp's, with none, says nothing about it.
        assert ["to monitor" in row for row in rows] == [True, False]
        assert "2 to monitor" in rows[0]


class TestTheVerdict:
    """
    Where a business ends up once it has been put through the framework: the
    card at the top of its own page. Two rejections, each with a reason, and
    one business worth owning, with a thesis and a price worth paying.

    The card is one piece of HTML holding every outcome, shown or hidden by the
    verdict - so these ask what is STORED, and what the card says before Alpine
    has rearranged anything.
    """

    @pytest.fixture
    def apple(self, conn, framework):
        return analyses_repo.create(conn, "AAPL", "Apple Inc.")

    @pytest.fixture
    def listed(self, conn):
        """The company behind the analysis, which is where its currency comes from."""
        from app.db.repositories import companies
        from tests.fixtures.sample_data import make_company

        return companies.insert(conn, make_company(ticker="AAPL", name="Apple Inc.", currency="USD"))

    def serve_close(self, monkeypatch, price: float, currency: str = "USD"):
        """Yahoo with one close for AAPL, and no rates: both prices are in one currency."""
        from app.services import market_prices
        from app.services.yahoo_client import PriceHistory

        async def price_history(client, symbol):
            return PriceHistory(symbol=symbol, closes={date(2026, 10, 6): price}, currency=currency)

        monkeypatch.setattr(market_prices, "price_history", price_history)

    # ------------------------------------------------------------- the picker

    async def test_an_analysis_starts_with_no_verdict_and_the_card_offers_three(self, client, conn, apple):
        async with client as ac:
            page = (await ac.get(f"/analyses/{apple}")).text
        assert analyses_repo.fetch(conn, apple).verdict is None
        assert "Not decided yet" in page
        for name in ("Red flags", "Doesn't pass", "Good business"):
            assert f">{escape(name)}</span>" in page
        assert "/static/js/verdict.js" in page

    async def test_the_template_has_no_verdict(self, client, framework):
        async with client as ac:
            page = (await ac.get("/analyses/framework")).text
        assert "Verdict" not in page and "verdictCard(" not in page

    async def test_each_outcome_is_stored_with_the_day_it_was_decided(self, client, conn, apple):
        async with client as ac:
            for verdict in ("red_flags", "fails_parameters", "good_business"):
                saved = await ac.post(f"/analyses/{apple}/verdict", data={"verdict": verdict})
                stored = analyses_repo.fetch(conn, apple)
                assert saved.status_code == 200
                assert stored.verdict == verdict
                assert stored.decided_at is not None
                # The day it was decided, as the card shows it.
                assert saved.json() == {
                    "verdict": verdict,
                    "decided": f"{stored.decided_at.day} {stored.decided_at:%b %Y}",
                }

    async def test_clearing_it_puts_the_analysis_back_to_undecided(self, client, conn, apple):
        async with client as ac:
            await ac.post(f"/analyses/{apple}/verdict", data={"verdict": "red_flags"})
            cleared = await ac.post(f"/analyses/{apple}/verdict", data={"verdict": ""})
        stored = analyses_repo.fetch(conn, apple)
        assert cleared.json() == {"verdict": "", "decided": ""}
        assert stored.verdict is None and stored.decided_at is None

    async def test_an_outcome_that_is_not_one_of_the_three_is_refused(self, client, conn, apple):
        async with client as ac:
            refused = await ac.post(f"/analyses/{apple}/verdict", data={"verdict": "maybe"})
        assert refused.status_code == 400
        assert analyses_repo.fetch(conn, apple).verdict is None

    async def test_an_analysis_that_is_gone_has_no_verdict_to_set(self, client, conn, apple):
        analyses_repo.delete(conn, apple)
        async with client as ac:
            assert (await ac.post(f"/analyses/{apple}/verdict", data={"verdict": "red_flags"})).status_code == 404
            assert (await ac.post(f"/analyses/{apple}/thesis", data={"thesis": "x"})).status_code == 404

    # --------------------------------------------------- the reason and thesis

    async def test_the_reason_and_the_thesis_save_as_written_and_come_back_rendered(self, client, conn, apple):
        flags = "- Auditor resigned\n- Receivables up twice as fast as revenue"
        async with client as ac:
            saved = await ac.post(f"/analyses/{apple}/reason", data={"reason": f"  {flags}  "})
            thesis = await ac.post(f"/analyses/{apple}/thesis", data={"thesis": "Owns the **channel**."})
        stored = analyses_repo.fetch(conn, apple)
        # Trimmed at the ends; the line breaks inside are the writer's.
        assert stored.reason == flags
        assert saved.json() == {"html": "<ul>\n<li>Auditor resigned</li>\n<li>Receivables up twice as fast as revenue</li>\n</ul>\n"}
        assert stored.thesis == "Owns the **channel**."
        assert thesis.json() == {"html": "<p>Owns the <strong>channel</strong>.</p>\n"}

    async def test_an_emptied_box_stores_nothing(self, client, conn, apple):
        async with client as ac:
            await ac.post(f"/analyses/{apple}/thesis", data={"thesis": "Worth owning."})
            await ac.post(f"/analyses/{apple}/thesis", data={"thesis": "   "})
        assert analyses_repo.fetch(conn, apple).thesis is None

    async def test_writing_longer_than_the_column_is_refused(self, client, conn, apple):
        async with client as ac:
            refused = await ac.post(f"/analyses/{apple}/thesis", data={"thesis": "x" * 20_001})
        assert refused.status_code == 400
        assert analyses_repo.fetch(conn, apple).thesis is None

    async def test_changing_the_verdict_keeps_what_was_written_for_the_others(self, client, conn, apple):
        """A business put down after a thesis was written picks it up again with it."""
        async with client as ac:
            await ac.post(f"/analyses/{apple}/verdict", data={"verdict": "good_business"})
            await ac.post(f"/analyses/{apple}/thesis", data={"thesis": "Worth owning."})
            await ac.post(f"/analyses/{apple}/eli5", data={"thesis_eli5": "A compounder."})
            await ac.post(f"/analyses/{apple}/verdict", data={"verdict": "red_flags"})
            await ac.post(f"/analyses/{apple}/reason", data={"reason": "The auditor resigned."})
            page = (await ac.get(f"/analyses/{apple}")).text
        stored = analyses_repo.fetch(conn, apple)
        assert (stored.thesis, stored.thesis_eli5) == ("Worth owning.", "A compounder.")
        assert stored.reason == "The auditor resigned."
        # Both are on the page, and the verdict decides which of them shows.
        assert "Worth owning." in page and "The auditor resigned." in page

    async def test_the_eli5_thesis_is_written_like_the_thesis(self, client, conn, apple):
        """Its line breaks kept and its Markdown rendered - not run into one line."""
        eli5 = "They sell **phones**.\nPeople keep buying the next one."
        async with client as ac:
            saved = await ac.post(f"/analyses/{apple}/eli5", data={"thesis_eli5": f"  {eli5}  "})
        assert analyses_repo.fetch(conn, apple).thesis_eli5 == eli5
        assert saved.json() == {"html": "<p>They sell <strong>phones</strong>.<br />\nPeople keep buying the next one.</p>\n"}

    async def test_the_eli5_thesis_is_held_to_the_bound_the_thesis_is(self, client, conn, apple):
        """Meant to be short, but as long as the thesis is allowed to be - well past the one line's 500."""
        async with client as ac:
            long = await ac.post(f"/analyses/{apple}/eli5", data={"thesis_eli5": "x" * 20_000})
            assert analyses_repo.fetch(conn, apple).thesis_eli5 == "x" * 20_000
            refused = await ac.post(f"/analyses/{apple}/eli5", data={"thesis_eli5": "y" * 20_001})
            emptied = await ac.post(f"/analyses/{apple}/eli5", data={"thesis_eli5": "   "})
        assert long.status_code == 200 and refused.status_code == 400
        assert emptied.status_code == 200
        assert analyses_repo.fetch(conn, apple).thesis_eli5 is None

    async def test_the_card_writes_the_eli5_thesis_in_the_answer_box(self, client, conn, apple):
        async with client as ac:
            await ac.post(f"/analyses/{apple}/eli5", data={"thesis_eli5": "They sell **phones**."})
            page = (await ac.get(f"/analyses/{apple}")).text
        assert "ELI5 thesis" in page and "In one line" not in page
        assert '"field": "thesis_eli5"' in page
        assert "They sell <strong>phones</strong>." in page

    # ------------------------------------------------- the price worth paying

    async def test_the_price_is_stored_and_measured_against_the_latest_close(
        self, client, conn, apple, listed, monkeypatch
    ):
        self.serve_close(monkeypatch, 80.0)
        async with client as ac:
            line = await ac.post(f"/analyses/{apple}/buy-below", data={"buy_below": "100"})
        assert analyses_repo.fetch(conn, apple).buy_below == 100.0
        # 80 is a fifth below the price worth paying, so the market is offering it.
        assert "At your price" in line.text and "20% below it" in line.text
        assert "Today USD" in line.text and "80.00" in line.text
        # The currency comes back for the label beside the box.
        assert '<span id="buy-currency" hx-swap-oob="true"' in line.text and ">USD</span>" in line.text

    async def test_a_price_still_above_it_is_waiting(self, client, conn, apple, listed, monkeypatch):
        self.serve_close(monkeypatch, 125.0)
        async with client as ac:
            line = await ac.post(f"/analyses/{apple}/buy-below", data={"buy_below": "100"})
        assert "Waiting" in line.text and "25% above it" in line.text
        assert "At your price" not in line.text

    async def test_the_price_can_be_cleared(self, client, conn, apple, listed, monkeypatch):
        self.serve_close(monkeypatch, 125.0)
        async with client as ac:
            await ac.post(f"/analyses/{apple}/buy-below", data={"buy_below": "100"})
            line = await ac.post(f"/analyses/{apple}/buy-below", data={"buy_below": ""})
        assert analyses_repo.fetch(conn, apple).buy_below is None
        assert "Set a price to wait for." in line.text

    async def test_a_price_that_is_not_one_is_left_unsaved_and_said_so(self, client, conn, apple, listed):
        async with client as ac:
            await ac.post(f"/analyses/{apple}/buy-below", data={"buy_below": "100"})
            for typed in ("twelve", "-5", "0", "nan"):
                line = await ac.post(f"/analyses/{apple}/buy-below", data={"buy_below": typed})
                assert "A price has to be a number more than zero." in line.text, typed
        # The one that was stored is untouched.
        assert analyses_repo.fetch(conn, apple).buy_below == 100.0

    async def test_a_price_is_read_in_the_currency_the_stock_trades_in(
        self, client, conn, apple, listed, monkeypatch
    ):
        """Yahoo quotes London in pence; a price worth paying is written in pounds."""
        self.serve_close(monkeypatch, 4000.0, currency="GBp")
        async with client as ac:
            line = await ac.post(f"/analyses/{apple}/buy-below", data={"buy_below": "50"})
        # GBp 4,000 is GBP 40 - 20% below the GBP 50 worth paying, not 20,000% above it.
        assert ">GBP</span>" in line.text and "40.00" in line.text
        assert "At your price" in line.text and "20% below it" in line.text

    async def test_without_a_price_from_yahoo_there_is_nothing_to_compare(self, client, conn, apple, listed):
        async with client as ac:
            line = await ac.get(f"/analyses/{apple}/price")
        assert "Yahoo has no price for this stock" in line.text

    async def test_an_analysis_of_a_name_alone_has_no_price_to_fetch(self, client, conn, framework):
        by_name = analyses_repo.create(conn, None, "Shein")
        async with client as ac:
            assert (await ac.get(f"/analyses/{by_name}/price")).status_code == 400
            page = (await ac.get(f"/analyses/{by_name}")).text
        # Its card says so rather than leaving a line that never fills.
        assert "no ticker, so there is no price to compare this with" in page
        assert f"/analyses/{by_name}/price" not in page

    async def test_the_line_is_fetched_when_the_page_loads_only_once_there_is_a_thesis(
        self, client, conn, apple, listed
    ):
        async with client as ac:
            undecided = (await ac.get(f"/analyses/{apple}")).text
            await ac.post(f"/analyses/{apple}/verdict", data={"verdict": "good_business"})
            decided = (await ac.get(f"/analyses/{apple}")).text
        assert 'hx-trigger="verdict-good from:body"' in undecided
        assert 'hx-trigger="load, verdict-good from:body"' in decided

    # --------------------------------------------------------- the tab's list

    async def test_the_tab_badges_each_verdict_and_shows_the_eli5_thesis(self, client, conn, apple):
        beta = analyses_repo.create(conn, None, "Beta Corp")
        async with client as ac:
            await ac.post(f"/analyses/{apple}/verdict", data={"verdict": "good_business"})
            await ac.post(f"/analyses/{apple}/eli5", data={"thesis_eli5": "A **cheap** compounder.\nSee [why](https://example.com)."})
            await ac.post(f"/analyses/{beta}/verdict", data={"verdict": "fails_parameters"})
            body = (await ac.get("/analyses")).text
        rows = re.findall(r'<a href="http://test/analyses/\d+"(.*?)</a>', body, re.S)
        # As text: its Markdown read rather than shown, and no link inside the row's own.
        assert "Good business" in rows[0] and "A cheap compounder." in rows[0] and "See why." in rows[0]
        assert "**" not in rows[0] and "example.com" not in rows[0]
        assert str(escape("Doesn't pass")) in rows[1]

    async def test_a_rejected_analysis_stops_showing_how_far_through_it_got(self, client, conn, apple):
        async with client as ac:
            undecided = (await ac.get("/analyses")).text
            await ac.post(f"/analyses/{apple}/verdict", data={"verdict": "red_flags"})
            rejected = (await ac.get("/analyses")).text
        assert "of 3 answered" in undecided
        # Put down, so the row reads back: no progress, and the words dimmed.
        assert "answered" not in rejected
        assert "opacity-60" in rejected
