"""
Reading a MOPS filing into plain numbers: {period -> {concept -> value}}.

MOPS (公開資訊觀測站, the Taiwan stock exchange's filing system) serves each
quarterly report as one XBRL document, in one of two shapes depending on its age:

- From 2019 it is INLINE XBRL - an HTML page whose figures are wrapped in
  `<ix:nonFraction>` tags. The printed number is what is tagged, so it carries
  the statement's own presentation: thousands separators, a `scale` (3 means the
  page prints thousands of NT$), and a `sign="-"` attribute where the page
  shows a negative.
- Before that it is a plain XBRL INSTANCE - bare elements whose text is the full
  value in units, e.g. `<ifrs:Revenue ...>762806465000</ifrs:Revenue>`.

Both reduce to the same thing here, so nothing downstream knows which it read.

Only DIMENSIONLESS facts are kept. A context with an explicit or typed member is
a breakdown - one column of the statement of changes in equity, one class of
receivable in a note - and reading it as the headline figure would be wrong in
a way nothing downstream could catch.

Concept names are CANONICALISED, because the same line has been spelled several
ways across the taxonomy's vintages: the 2010 IFRS taxonomy's `ifrs:` prefix is
`ifrs-full:` from 2019, and the Taiwanese extensions shift capitalisation
(`LongTermLiabilitiesCurrentPortion` and `LongtermLiabilitiesCurrentPortion`).
`canonical_concept` lowercases and maps the prefix, so one mapping serves both.
"""

import html
import re
from dataclasses import dataclass, field
from datetime import date as Date

# (start, end) for a duration; (None, instant) for a point in time.
Period = tuple[Date | None, Date]

_CONTEXT = re.compile(
    r"<(?:xbrli:)?context\b[^>]*\bid=\"([^\"]+)\"[^>]*>(.*?)</(?:xbrli:)?context>", re.S
)
_START = re.compile(r"<(?:xbrli:)?startDate>\s*([0-9-]{10})\s*<")
_END = re.compile(r"<(?:xbrli:)?endDate>\s*([0-9-]{10})\s*<")
_INSTANT = re.compile(r"<(?:xbrli:)?instant>\s*([0-9-]{10})\s*<")
_DIMENSION = re.compile(r"explicitMember|typedMember")

_INLINE_FACT = re.compile(r"<ix:nonFraction\b([^>]*)>(.*?)</ix:nonFraction>", re.S)
_PLAIN_FACT = re.compile(r"<([A-Za-z][\w.-]*:[A-Za-z_][\w.-]*)\s([^>]*\bcontextRef=\"[^\"]+\"[^>]*)>([^<]*)</\1>")
_ATTRIBUTE = re.compile(r"([\w:-]+)=\"([^\"]*)\"")
_TAG = re.compile(r"<[^>]+>")

# The 2010 IFRS taxonomy's prefix, used by every filing before 2019.
_PREFIX_ALIASES = {"ifrs": "ifrs-full"}


def canonical_concept(name: str) -> str:
    """'ifrs:Revenue' and 'ifrs-full:Revenue' -> 'ifrs-full:revenue'."""
    prefix, _, local = (name or "").partition(":")
    if not local:
        return name.lower()
    prefix = prefix.lower()
    return f"{_PREFIX_ALIASES.get(prefix, prefix)}:{local.lower()}"


@dataclass
class Filing:
    """One report's dimensionless facts, keyed by the period they describe."""

    facts: dict[Period, dict[str, float]] = field(default_factory=dict)

    def get(self, period: Period) -> dict[str, float] | None:
        return self.facts.get(period)

    @property
    def periods(self) -> set[Period]:
        return set(self.facts)


def is_inline(document: str) -> bool:
    return "<ix:nonFraction" in document or "<ix:header" in document


def parse(document: str) -> Filing:
    """Whichever shape the filing is in, its facts by period."""
    contexts = _contexts(document)
    raw = _inline_facts(document) if is_inline(document) else _plain_facts(document)

    filing = Filing()
    for concept, context_id, value in raw:
        period = contexts.get(context_id)
        if period is None:
            continue  # dimensional, or a context the document never defined
        # First occurrence wins: a line printed in a statement and repeated in a
        # note under the same context carries the same figure, and the statement
        # comes first.
        filing.facts.setdefault(period, {}).setdefault(canonical_concept(concept), value)
    return filing


def _contexts(document: str) -> dict[str, Period]:
    """{context id -> period}, dimensionless contexts only."""
    out: dict[str, Period] = {}
    for context_id, body in _CONTEXT.findall(document):
        if _DIMENSION.search(body):
            continue
        instant = _INSTANT.search(body)
        if instant:
            out[context_id] = (None, Date.fromisoformat(instant.group(1)))
            continue
        start, end = _START.search(body), _END.search(body)
        if start and end:
            out[context_id] = (Date.fromisoformat(start.group(1)), Date.fromisoformat(end.group(1)))
    return out


def _inline_facts(document: str):
    for attributes_text, inner in _INLINE_FACT.findall(document):
        attributes = dict(_ATTRIBUTE.findall(attributes_text))
        if attributes.get("xsi:nil") == "true":
            continue
        name, context_id = attributes.get("name"), attributes.get("contextRef")
        if not name or not context_id:
            continue
        value = inline_value(
            _TAG.sub("", inner), attributes.get("format", ""), attributes.get("scale"), attributes.get("sign")
        )
        if value is not None:
            yield name, context_id, value


def inline_value(text: str, format_name: str = "", scale: str | None = None, sign: str | None = None) -> float | None:
    """
    The value an `ix:nonFraction` stands for.

    The text is what the page prints, so it has to be undone: separators
    removed, `scale` applied (the statements print thousands, scale 3), and the
    sign taken from the attribute - inline XBRL never puts a minus in the text.
    """
    text = html.unescape(text).strip()
    if not text or text in {"-", "—", "–"} or format_name.endswith("zerodash"):
        number = 0.0
    else:
        if "numcommadecimal" in format_name:  # 1.234,56
            text = text.replace(".", "").replace(" ", "").replace(",", ".")
        else:  # numdotdecimal, the only format MOPS uses: 1,234.56
            text = text.replace(",", "").replace(" ", "")
        try:
            number = float(text)
        except ValueError:
            return None
    try:
        number *= 10 ** int(scale) if scale not in (None, "") else 1
    except ValueError:
        return None
    return -number if sign == "-" else number


def _plain_facts(document: str):
    for name, attributes_text, text in _PLAIN_FACT.findall(document):
        attributes = dict(_ATTRIBUTE.findall(attributes_text))
        if "unitRef" not in attributes:
            continue  # text, not a figure
        try:
            value = float(text.strip())
        except ValueError:
            continue
        yield name, attributes["contextRef"], value
