"""
A section's prompts - or one heading's - as a single message to paste into
ChatGPT or another AI model, addressed to the company being analysed.

The framework's prompts never name a company: they are written once on the
template and copied into every analysis, so "calculate the ROCE over the last
5 years" has to be told whose. The message says so once, at the top, then asks
each prompt in turn under the section and headings the page shows, numbered
straight through so the answers come back numbered to match.

A question with no prompt yet is asked in its own words rather than left out,
so nothing on the page is silently missing from what is pasted. A heading with
no questions has nothing to ask and is left out.

A prompt can run to paragraphs. Its lines after the first are indented to sit
under its number, and a blank line separates one prompt from the next, so each
stays one item of the list however long it is.
"""

from app.models import Analysis, FrameworkSection

# What the message opens with. `{company}` is the company's name, and its
# ticker when it has one.
INTRODUCTION = (
    "Answer each of the following prompts for {company}.\n"
    "Use the latest annual and interim reports, say which fiscal period each figure is from, "
    "and number your answers to match."
)
# The same for a single prompt, which has nothing to number.
INTRODUCTION_FOR_ONE = (
    "Answer the following prompt for {company}.\n"
    "Use the latest annual and interim reports, and say which fiscal period each figure is from."
)


def company_label(analysis: Analysis) -> str:
    """The company as the message names it: "Pop Mart (ticker 9992.HK)", or its name alone without a ticker."""
    if analysis.ticker:
        return f"{analysis.company_name} (ticker {analysis.ticker})"
    return analysis.company_name


def combined_prompt(analysis: Analysis, section: FrameworkSection) -> str:
    """
    Every question under the section's headings, as one message. To copy a
    single heading, pass the section with only that heading in it.
    """
    introduction = INTRODUCTION_FOR_ONE if section.question_count == 1 else INTRODUCTION
    return introduction.format(company=company_label(analysis)) + "\n\n" + numbered_prompts(section)


def numbered_prompts(section: FrameworkSection) -> str:
    """
    The message without its introduction: the section, its headings, and the
    prompt of every question under them, numbered straight through from 1 in
    the order the page shows them. Claude is asked the same way
    (app/services/claude_answers.py), with an introduction of its own.
    """
    blocks = [f"## {section.title}\n{section.description}" if section.description else f"## {section.title}"]
    number = 0
    for heading in section.headings:
        if not heading.questions:
            continue
        blocks.append(f"### {heading.title}")
        for question in heading.questions:
            number += 1
            blocks.append(_numbered(number, question.prompt or question.text))
    return "\n\n".join(blocks) + "\n"


def _numbered(number: int, text: str) -> str:
    """The text as item `number` of a list, its later lines indented to match."""
    marker = f"{number}. "
    first, *rest = [line.rstrip() for line in text.strip().splitlines()]
    indent = " " * len(marker)
    return "\n".join([marker + first, *(indent + line if line else "" for line in rest)])
