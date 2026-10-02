"""
An analysis's answers as the page shows them: Markdown, rendered.

Answers are mostly pasted from ChatGPT or another AI model, whose copy button
gives Markdown - tables, bold, lists, headings. They are stored as pasted and
rendered here, both when the page is drawn (the `markdown` filter in
app/templating.py) and when an answer box saves (app/routers/analyses.py), so
the box can show what it just saved.

CommonMark plus the two things models lean on that it leaves out: tables and
~~strikethrough~~. A line break is kept where it was typed, as it was in the
plain box answers were shown in before, rather than run into the line above.

What comes out is put into the page as it is, so nothing pasted can add markup
of its own: HTML in an answer is shown as text, links to `javascript:` and the
like are left as text, and images are not loaded - an image in pasted text
would otherwise be fetched from wherever it points every time the page opens.
Links open in a new tab, rather than leaving the analysis.
"""

from markdown_it import MarkdownIt
from markupsafe import Markup


def _link_open(renderer, tokens, idx, options, env):
    tokens[idx].attrSet("target", "_blank")
    tokens[idx].attrSet("rel", "noopener noreferrer")
    return renderer.renderToken(tokens, idx, options, env)


# A table wider than the answer scrolls sideways inside its own box rather than
# stretching the page. A box around the table, rather than the table itself
# made to scroll, which would cost it its table semantics in some screen readers.
def _table_open(renderer, tokens, idx, options, env):
    return '<div class="answer-table">' + renderer.renderToken(tokens, idx, options, env)


def _table_close(renderer, tokens, idx, options, env):
    return renderer.renderToken(tokens, idx, options, env) + "</div>"


_parser = (
    MarkdownIt("commonmark", {"html": False, "breaks": True})
    .enable(["table", "strikethrough"])
    .disable("image")
)
_parser.add_render_rule("link_open", _link_open)
_parser.add_render_rule("table_open", _table_open)
_parser.add_render_rule("table_close", _table_close)


def to_html(text: str | None) -> Markup:
    """The text rendered, or nothing for no text."""
    return Markup(_parser.render(text)) if text else Markup("")
