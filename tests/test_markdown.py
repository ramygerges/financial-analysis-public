"""
An analysis's answers rendered from Markdown (app/services/markdown.py): what
ChatGPT's copy button gives - tables, bold, lists - comes out as HTML, and
nothing pasted can add markup of its own to the page.

A pure function, so no database and no network.
"""

from markupsafe import Markup

from app.services.markdown import to_html

CHATGPT_ANSWER = """Apple's revenue over the last two fiscal years:

| Metric | FY2023 | FY2024 |
|---|---|---|
| Revenue | $383.3B | $391.0B |
| Operating margin | 29.8% | 31.5% |

**Takeaway:** margins widened while revenue grew ~2%.
- Services drove most of it
- iPhone was flat"""


class TestWhatAModelPastes:
    def test_a_table_is_a_table_in_a_box_of_its_own(self):
        html = to_html(CHATGPT_ANSWER)
        assert '<div class="answer-table"><table>' in html
        assert "<th>FY2024</th>" in html
        assert "<td>Operating margin</td>\n<td>29.8%</td>" in html
        assert "</table>\n</div>" in html

    def test_a_columns_alignment_is_kept(self):
        assert '<td style="text-align:right">$391.0B</td>' in to_html("| FY2024 |\n|---:|\n| $391.0B |")

    def test_bold_lists_and_struck_text_are_formatted(self):
        html = to_html(CHATGPT_ANSWER + "\n\n~~$380B~~")
        assert "<strong>Takeaway:</strong>" in html
        assert "<ul>\n<li>Services drove most of it</li>\n<li>iPhone was flat</li>\n</ul>" in html
        assert "<s>$380B</s>" in html

    def test_a_line_break_stays_where_it_was_typed(self):
        assert to_html("Revenue $2M\nUp from $1.5M") == "<p>Revenue $2M<br />\nUp from $1.5M</p>\n"

    def test_plain_text_is_just_a_paragraph(self):
        assert to_html("$2M") == "<p>$2M</p>\n"

    def test_no_answer_is_nothing(self):
        assert to_html(None) == to_html("") == ""

    def test_it_is_marked_safe_to_put_into_the_page(self):
        assert isinstance(to_html("$2M"), Markup)


class TestNothingPastedAddsMarkup:
    def test_html_is_shown_as_text(self):
        html = to_html('<script>alert(1)</script> <b onclick="x()">bold</b>')
        assert "<script>" not in html and "<b " not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html

    def test_a_javascript_link_is_left_as_text(self):
        html = to_html("[click](javascript:alert(1))")
        assert "<a" not in html
        assert "[click](javascript:alert(1))" in html

    def test_an_image_is_not_loaded(self):
        assert "<img" not in to_html("![chart](https://example.com/chart.png)")

    def test_a_link_opens_in_a_new_tab(self):
        assert to_html("[10-K](https://www.sec.gov/)") == (
            '<p><a href="https://www.sec.gov/" target="_blank" rel="noopener noreferrer">10-K</a></p>\n'
        )
