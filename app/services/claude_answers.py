"""
Claude answering a business analysis's questions straight into their answer
boxes, in place of copying a prompt into an AI model and its answer back.

One question at a time, from the button beside it, or every unanswered question
in a section or under a heading at once. A batch is ONE request rather than one
per question: Claude researches the company once - one read of an annual report
serves every question that needs it - and writes the answers one after another,
each opened by a marker naming its number, which is how the stream is split
back into the boxes they belong in (`AnswerSplitter`).

What Claude is given:

- the investor's own figures for the company (app/services/analysis_figures.py),
  which it is told to take every figure from, reading the filings only for one
  they do not have;
- each question's prompt - or the question in its own words, if it has none -
  numbered under its section and heading, as the copy buttons put them
  (app/services/combined_prompt.py);
- the web: Anthropic's search and fetch tools, which run on Anthropic's side,
  for the filings and for what no figure answers - who runs the business, what
  it sells and to whom, who it competes with.

It runs in the background, like an ingestion job: a batch takes minutes, and
leaving the page must not lose what has been paid for. Each answer is saved as
soon as the next one starts, so a batch stopped or failed halfway keeps what it
finished. The page asks how the runs are going (`AnswerRuns.status`) about once
a second while one is under way, and shows each answer as it is written.

It never overwrites anything written by hand. A batch answers only questions
that have no answer, and one question asked again replaces only the answer it
was asked over: an answer saved by hand while Claude was writing is kept, and
Claude's dropped (`AnswerRun.expected`).

In-process and in memory, like app/services/jobs.py: a single-user tool, whose
runs mean nothing once the server running them stops.
"""

import asyncio
import logging
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import lru_cache

import anthropic

from app.config import get_settings
from app.db.engine import get_engine
from app.db.repositories import framework as framework_repo
from app.models import Analysis, FrameworkSection
from app.services import markdown
from app.services.combined_prompt import company_label, numbered_prompts

logger = logging.getLogger(__name__)

ANTHROPIC_API = "https://api.anthropic.com"
# Streamed, so there is no HTTP timeout to stay under: room for a section's
# answers, a dozen or more of them, in one reply.
MAX_TOKENS = 64_000
# Anthropic's web tools run in a loop on its side that pauses after ten turns,
# to be resumed. This many times, after which what has been written is all
# there is.
MAX_CONTINUATIONS = 5
# Bounds on the research one request does, which is most of what it costs.
WEB_SEARCHES = 10
WEB_FETCHES = 8
# An annual report runs to hundreds of pages: this is plenty for the parts that
# matter, and a ceiling on what one read can cost.
FETCH_MAX_TOKENS = 100_000
# Opus 5.5's safety classifiers can decline a request outright. With this the
# API retries a declined one on a model suited to it, inside the same call.
FALLBACK_BETA = "server-side-fallback-2026-07-01"

# How long a finished run's outcome stays for the page to ask about - long
# enough to come back to a page left mid-run and see what happened.
KEEP_FINISHED = timedelta(minutes=15)
KEEP_RUNS = 50

SYSTEM_PROMPT = """\
You answer the questions in a long-term investor's analysis of a business. Every business they research \
is put through the same framework, from its economics and management to its competitive advantages and \
growth runway. Your answers go straight into their notes, one answer box per question, so write each as \
the finished answer: no preamble, no offers of further help.

Where the figures come from:
- The investor's own figures for the company are given to you with the questions. Use them for every \
figure they cover, as they appear there, and say which fiscal period each is from. They are the numbers the rest of \
the investor's notes use: don't replace one with a figure from elsewhere, and don't search for a figure \
they already have. If a filing you read anyway disagrees with one, keep the investor's and mention the \
difference in a sentence.
- Search for and read the company's filings - annual and interim reports, prospectuses, exchange \
announcements, investor-relations pages - only for figures the investor's do not have, and for what \
figures cannot answer: who runs the business, what it sells and to whom, who it competes with, what \
management has said and done.
- Prefer the company's own filings and releases to news articles and data aggregators. Link the source of \
each fact you take from the web, in Markdown, where you use it.
- If something cannot be found, say so plainly. Never present an estimate as a reported figure.

Write in Markdown. Lead with the direct answer, then what supports it, and use a table where the answer \
is a series of figures. Make each answer as long as its question needs and no longer, and keep every one \
under 2,000 words.\
"""

INSTRUCTIONS = """\
Answer {what} for {company}.

Write the answers in order, each starting on a line of its own that holds only its marker: @@ANSWER 1@@ \
before the first, @@ANSWER 2@@ before the second, and so on. Write nothing before the first marker, and \
nothing between answers but the answers themselves.\
"""

NO_FIGURES = (
    "The investor has no figures stored for this company, so take the figures from its filings, and say "
    "which fiscal period each is from."
)


class NotConfigured(Exception):
    """There is no API key to ask Claude with."""


def available() -> bool:
    return bool(get_settings().anthropic_api_key)


# --------------------------------------------------------------- the request


def build_request(analysis: Analysis, section: FrameworkSection, figures: str | None) -> dict:
    """
    The system prompt and the message asking Claude every question in
    `section` - pass it with only the questions to answer left in it. The
    figures come first and are marked for caching: the same company's next
    question, asked within minutes, reads them from the cache at a tenth of
    the price.
    """
    count = section.question_count
    what = "the following question" if count == 1 else f"each of the following {count} questions"
    content = [
        {"type": "text", "text": figures or NO_FIGURES, **({"cache_control": {"type": "ephemeral"}} if figures else {})},
        {
            "type": "text",
            "text": INSTRUCTIONS.format(what=what, company=company_label(analysis)) + "\n\n" + numbered_prompts(section),
        },
    ]
    return {"system": SYSTEM_PROMPT, "messages": [{"role": "user", "content": content}]}


def questions_in_order(section: FrameworkSection) -> list:
    """The section's questions in the order they are numbered, which is the page's."""
    return [question for heading in section.headings for question in heading.questions]


# ------------------------------------------------------- splitting the reply

MARKER = re.compile(r"@@ANSWER (\d+)@@")
# The end of what has arrived, while it could still turn out to be a marker.
PARTIAL_MARKER = re.compile(r"@(?:@(?:A(?:N(?:S(?:W(?:E(?:R(?: \d*@?)?)?)?)?)?)?)?)?$")


class AnswerSplitter:
    """
    Claude's reply split back into its answers, by the marker that opens each.

    Fed the text as it arrives, in pieces cut anywhere. A marker can arrive
    split across two pieces, or with no line break before it when the answer
    before it ended a block of text, so markers are looked for anywhere and
    the end of what has arrived is held back while it could still be the start
    of one. Anything before the first marker is dropped.
    """

    def __init__(self) -> None:
        self.current: int | None = None
        self._answers: dict[int, str] = {}
        self._pending = ""

    def feed(self, text: str) -> list[int]:
        """Takes the next piece of the reply. Returns the numbers of the answers a marker in it closed."""
        self._pending += text
        closed = []
        while match := MARKER.search(self._pending):
            self._add(self._pending[: match.start()])
            if self.current is not None:
                closed.append(self.current)
            self.current = int(match.group(1))
            self._answers.setdefault(self.current, "")
            self._pending = self._pending[match.end() :]
        held = PARTIAL_MARKER.search(self._pending)
        cut = held.start() if held else len(self._pending)
        self._add(self._pending[:cut])
        self._pending = self._pending[cut:]
        return closed

    def close(self) -> int | None:
        """The reply is over: what is held back belongs to the last answer, whose number this returns."""
        self._add(self._pending)
        self._pending = ""
        return self.current

    def answer(self, number: int) -> str:
        return self._answers.get(number, "").strip()

    def _add(self, text: str) -> None:
        if self.current is not None and text:
            self._answers[self.current] += text


# -------------------------------------------------------- talking to Claude


@dataclass
class Status:
    """What Claude is doing between answers: a search, a page read."""

    text: str


@dataclass
class Text:
    text: str


@dataclass
class Usage:
    """What a reply used - which is what it costs - added up over the requests it took."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    searches: int = 0
    pages_read: int = 0

    @classmethod
    def of(cls, usage) -> "Usage":
        """The API's own account of one request's use."""
        tools = usage.server_tool_use
        return cls(
            input_tokens=usage.input_tokens or 0,
            output_tokens=usage.output_tokens or 0,
            cache_read_tokens=usage.cache_read_input_tokens or 0,
            cache_write_tokens=usage.cache_creation_input_tokens or 0,
            searches=(tools.web_search_requests or 0) if tools else 0,
            pages_read=(tools.web_fetch_requests or 0) if tools else 0,
        )

    def add(self, other: "Usage") -> None:
        for name, value in vars(other).items():
            setattr(self, name, getattr(self, name) + value)


@dataclass
class End:
    stop_reason: str | None


@lru_cache
def _client(api_key: str) -> anthropic.AsyncAnthropic:
    """
    The key from .env, sent to Anthropic's own API. Both are given rather than
    left to the SDK, which would otherwise take them from the environment -
    where a shell Claude Code runs has an ANTHROPIC_BASE_URL of its own, and
    the investor's key would go there instead.
    """
    return anthropic.AsyncAnthropic(api_key=api_key, base_url=ANTHROPIC_API)


async def ask_claude(request: dict) -> AsyncIterator[Status | Text | Usage | End]:
    """
    Claude's reply to `request` as it arrives: its text, what it is doing in
    between, and - once it is done - what it used and why it stopped. A reply
    that pauses for the web tools to carry on is resumed, so this is one reply
    however many requests it takes.
    """
    settings = get_settings()
    if not settings.anthropic_api_key:
        raise NotConfigured
    client = _client(settings.anthropic_api_key)
    messages = list(request["messages"])
    for _ in range(MAX_CONTINUATIONS + 1):
        async with client.beta.messages.stream(
            model=settings.claude_answers_model,
            max_tokens=MAX_TOKENS,
            system=request["system"],
            messages=messages,
            tools=[
                {"type": "web_search_20260209", "name": "web_search", "max_uses": WEB_SEARCHES},
                {
                    "type": "web_fetch_20260209",
                    "name": "web_fetch",
                    "max_uses": WEB_FETCHES,
                    "max_content_tokens": FETCH_MAX_TOKENS,
                },
            ],
            output_config={"effort": settings.claude_answers_effort},
            # Caches the conversation so far, so a resumed reply re-reads it cheaply.
            cache_control={"type": "ephemeral"},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        ) as stream:
            async for event in stream:
                if event.type == "text":
                    yield Text(event.text)
                elif event.type == "content_block_stop" and event.content_block.type == "server_tool_use":
                    yield Status(describe_tool_use(event.content_block.name, event.content_block.input))
            message = await stream.get_final_message()
        if message.usage:
            yield Usage.of(message.usage)
        if message.stop_reason != "pause_turn":
            yield End(message.stop_reason)
            return
        messages.append({"role": "assistant", "content": message.content})
    yield End("pause_turn")


def describe_tool_use(name: str, tool_input) -> str:
    """A search or a page read, as the page says it is under way."""
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    if name == "web_search" and tool_input.get("query"):
        return f"Searching the web for “{tool_input['query']}”"
    if name == "web_fetch" and tool_input.get("url"):
        return f"Reading {tool_input['url']}"
    # The web tools also run code of their own, to sift what they found.
    return "Going through what it found"


# ----------------------------------------------------------------- the runs

QUEUED, WRITING, SAVED, KEPT, FAILED, STOPPED = "queued", "writing", "saved", "kept", "failed", "stopped"
RUNNING, FINISHED = "running", "finished"


@dataclass
class QuestionProgress:
    """Where one question of a run has got to."""

    question_id: int
    number: int
    state: str = QUEUED
    # The answer so far while it is being written, then as it was saved.
    text: str = ""
    html: str | None = None
    # Why there is no answer, when there is none: kept, failed or stopped.
    note: str | None = None

    @property
    def unfinished(self) -> bool:
        return self.state in (QUEUED, WRITING)


@dataclass
class AnswerRun:
    """One request to Claude: a question, or a section's or heading's unanswered questions."""

    id: str
    analysis_id: int
    # In the order they are numbered.
    questions: list[QuestionProgress]
    # The answer each question had when it was asked about - None for every one
    # in a batch, which only asks about unanswered questions. Claude's answer
    # is saved only over this, so one written by hand in the meantime is kept.
    expected: dict[int, str | None]
    state: str = RUNNING
    status: str = "Reading your figures and the questions"
    error: str | None = None
    usage: Usage = field(default_factory=Usage)
    started_at: datetime = field(default_factory=datetime.now)
    finished_at: datetime | None = None
    task: asyncio.Task | None = None

    def question(self, number: int | None) -> QuestionProgress | None:
        return next((q for q in self.questions if q.number == number), None)

    def finish(self, state: str = FINISHED, error: str | None = None) -> None:
        self.state = state
        self.error = error
        self.finished_at = datetime.now()

    def summary(self) -> dict:
        return {
            "id": self.id,
            "state": self.state,
            "status": self.status,
            "error": self.error,
            "count": len(self.questions),
            "answered": sum(1 for q in self.questions if q.state == SAVED),
            "usage": vars(self.usage),
        }


class AnswerRuns:
    """The runs under way, and the last few finished, newest last."""

    def __init__(self) -> None:
        self._runs: dict[str, AnswerRun] = {}

    def busy(self, question_ids) -> set[int]:
        """Those of `question_ids` that a run still has to answer."""
        wanted = set(question_ids)
        return {
            q.question_id
            for run in self._runs.values()
            if run.state == RUNNING
            for q in run.questions
            if q.question_id in wanted and q.unfinished
        }

    def create(self, analysis_id: int, question_ids: list[int], expected: dict[int, str | None]) -> AnswerRun:
        run = AnswerRun(
            id=uuid.uuid4().hex[:12],
            analysis_id=analysis_id,
            questions=[QuestionProgress(question_id, number) for number, question_id in enumerate(question_ids, 1)],
            expected=expected,
        )
        self._runs[run.id] = run
        self._forget_old()
        return run

    def get(self, run_id: str) -> AnswerRun | None:
        return self._runs.get(run_id)

    def status(self, analysis_id: int) -> dict:
        """
        The analysis's runs under way or lately finished, and where each of
        their questions has got to - the latest run's, for a question asked
        about more than once.
        """
        self._forget_old()
        runs = [run for run in self._runs.values() if run.analysis_id == analysis_id]
        questions = {}
        for run in runs:
            for q in run.questions:
                questions[q.question_id] = {
                    "run": run.id,
                    "state": q.state,
                    "text": q.text.strip(),
                    "html": q.html,
                    "note": q.note,
                }
        return {"runs": [run.summary() for run in runs], "questions": questions}

    def _forget_old(self) -> None:
        cutoff = datetime.now() - KEEP_FINISHED
        for run_id, run in list(self._runs.items()):
            if run.finished_at and run.finished_at < cutoff:
                del self._runs[run_id]
        while len(self._runs) > KEEP_RUNS:
            oldest = next((run_id for run_id, run in self._runs.items() if run.state != RUNNING), None)
            if oldest is None:
                break
            del self._runs[oldest]


runs = AnswerRuns()


def start(analysis: Analysis, section: FrameworkSection, figures: str | None, replacing: dict[int, str | None]) -> AnswerRun:
    """
    Starts Claude on every question in `section`, in the background, and
    hands back the run to follow it by. `replacing` is each question's answer
    as it stands, which Claude's may replace and nothing else may.
    """
    ordered = questions_in_order(section)
    run = runs.create(analysis.id, [q.id for q in ordered], {q.id: replacing.get(q.id) for q in ordered})
    request = build_request(analysis, section, figures)
    run.task = asyncio.get_running_loop().create_task(answer(run, request))
    return run


def stop(run: AnswerRun) -> None:
    if run.state == RUNNING and run.task:
        run.task.cancel()


async def answer(run: AnswerRun, request: dict) -> None:
    """
    The run itself: Claude's reply, split into its answers, each saved as soon
    as it is finished. Whatever goes wrong is said on the run, so the page can
    say it; answers already saved stay saved.
    """
    splitter = AnswerSplitter()
    stop_reason = None
    try:
        async for event in ask_claude(request):
            if isinstance(event, Text):
                for number in splitter.feed(event.text):
                    _save(run, run.question(number), splitter.answer(number))
                writing = run.question(splitter.current)
                if writing and writing.unfinished:
                    if writing.state == QUEUED:
                        writing.state = WRITING
                        run.status = (
                            "Writing the answer" if len(run.questions) == 1
                            else f"Writing answer {writing.number} of {len(run.questions)}"
                        )
                    writing.text = splitter.answer(writing.number)
            elif isinstance(event, Status):
                run.status = event.text
            elif isinstance(event, Usage):
                run.usage.add(event)
            elif isinstance(event, End):
                stop_reason = event.stop_reason
    except asyncio.CancelledError:
        # Stopped from the page. What was finished is saved; the answer being
        # written when it stopped is not, since it is not finished.
        _give_up(run, STOPPED, "Stopped before Claude answered this.")
        run.finish(STOPPED)
        return
    except NotConfigured:
        _fail(run, "Claude needs an Anthropic API key: add ANTHROPIC_API_KEY to .env and restart the app.")
        return
    except anthropic.AuthenticationError:
        _fail(run, "Anthropic did not accept the API key in .env (ANTHROPIC_API_KEY).")
        return
    except anthropic.PermissionDeniedError as error:
        _fail(run, f"Anthropic refused the request: {error.message}")
        return
    except anthropic.RateLimitError:
        _fail(run, "Claude is getting too many requests just now - try again in a minute.")
        return
    except anthropic.APIStatusError as error:
        _fail(run, f"Claude could not answer ({error.status_code}): {error.message}")
        return
    except anthropic.APIConnectionError:
        _fail(run, "Could not reach Anthropic's API - check the connection and try again.")
        return
    except Exception as error:
        # Anything else would end the task with the run still "running", and
        # the page asking after it for ever.
        logger.exception("Answering with Claude failed")
        _fail(run, f"Something went wrong answering with Claude: {error}")
        return

    last = run.question(splitter.close())
    if stop_reason == "refusal":
        _give_up(run, FAILED, "Claude declined to answer this.")
    elif stop_reason in ("max_tokens", "pause_turn"):
        # The last answer was cut off mid-way: better none than half of one.
        _give_up(run, FAILED, "Claude ran out of room before finishing this one - ask it again on its own.")
    elif last:
        _save(run, last, splitter.answer(last.number))
    _give_up(run, FAILED, "Claude's reply had no answer to this one - ask it again on its own.")
    run.finish()


def _save(run: AnswerRun, progress: QuestionProgress | None, text: str) -> None:
    """
    One answer, finished: into its box, unless the box has been written in -
    or the question removed - since Claude was asked.
    """
    if progress is None or not progress.unfinished:
        return
    if not text:
        progress.state, progress.note = FAILED, "Claude wrote nothing for this one."
        return
    with get_engine().connect() as conn:
        question = framework_repo.fetch_question(conn, progress.question_id)
        if question is None:
            progress.state, progress.note = FAILED, "This question was removed while Claude was answering it."
            return
        if (question.answer or None) != run.expected.get(progress.question_id):
            progress.state = KEPT
            progress.note = "You answered this while Claude was writing, so your answer was kept."
            return
        framework_repo.save_answer(conn, progress.question_id, text)
    progress.state, progress.text, progress.html = SAVED, text, markdown.to_html(text)


def _give_up(run: AnswerRun, state: str, note: str) -> None:
    """Every question the run has not answered yet, given up on with `note`."""
    for progress in run.questions:
        if progress.unfinished:
            progress.state, progress.note, progress.text = state, note, ""


def _fail(run: AnswerRun, error: str) -> None:
    _give_up(run, FAILED, error)
    run.finish(FAILED, error)
