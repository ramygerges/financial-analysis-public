"""
Explaining what an ingest dropped, and what it stored that doesn't add up.

Two failure modes made every DART mapping bug expensive to find, and neither
announced itself:

1. SILENT DROPS. A statement missing one required field is skipped whole. When
   120240.KQ was ingested the job reported "11 cash flow statements" and nothing
   else - because CASH_FLOW_REQUIRED_FIELDS asks only for a date and net income,
   while the income statements and balance sheets were failing on fields nobody
   named. The shape of that result was the entire diagnosis, and it took a
   manual fetch of the raw filing to read it.

2. SILENT SHORTFALLS. A statement can parse cleanly and still be wrong, when a
   mapped subtotal is right but the components underneath it are incomplete.
   JVM's current assets stored correctly at 226,067,032,346 while 136bn of term
   deposits went unmapped - visible only by adding up the parts and noticing
   they fell short. That went unnoticed for four commits.

Both checks are provider-agnostic. FMP payloads pass them trivially, which is
the point: the same report that explains a DART gap also catches the day FMP
changes a field name.
"""

import logging
from dataclasses import dataclass, field

from app.models import BalanceSheet
from app.services.fmp_parsing import (
    BALANCE_SHEET_REQUIRED_FIELDS,
    CASH_FLOW_REQUIRED_FIELDS,
    INCOME_STATEMENT_REQUIRED_FIELDS,
)

logger = logging.getLogger(__name__)

REQUIRED_BY_KIND = {
    "income statement": INCOME_STATEMENT_REQUIRED_FIELDS,
    "balance sheet": BALANCE_SHEET_REQUIRED_FIELDS,
    "cash flow statement": CASH_FLOW_REQUIRED_FIELDS,
}

# A residual smaller than this share of the subtotal isn't worth reporting:
# rounding, and the handful of small accounts deliberately left unmapped
# (fair-value and available-for-sale holdings, whose current and non-current
# labels are indistinguishable once normalised) land well under it.
RESIDUAL_THRESHOLD = 0.02


@dataclass
class SkippedStatement:
    kind: str
    fiscal_date: str
    missing: list[str]

    def describe(self) -> str:
        return f"{self.kind} {self.fiscal_date} dropped — missing {', '.join(self.missing)}"


@dataclass
class Shortfall:
    fiscal_date: str
    subtotal_name: str
    reported: int
    accounted: int

    @property
    def residual(self) -> int:
        return self.reported - self.accounted

    @property
    def share(self) -> float:
        return abs(self.residual) / abs(self.reported) if self.reported else 0.0

    def describe(self) -> str:
        return (
            f"{self.fiscal_date} {self.subtotal_name}: {self.reported:,} reported but only "
            f"{self.accounted:,} mapped — {self.residual:,} unaccounted ({self.share:.0%})"
        )


@dataclass
class Diagnostics:
    skipped: list[SkippedStatement] = field(default_factory=list)
    shortfalls: list[Shortfall] = field(default_factory=list)
    # {fiscal date -> descriptions of the biggest accounts nothing maps}, when
    # the provider can supply it. Populated only alongside a shortfall.
    unmapped: dict[str, list[str]] = field(default_factory=dict)

    @property
    def any(self) -> bool:
        return bool(self.skipped or self.shortfalls or self.unmapped)

    def missing_field_counts(self) -> dict[str, int]:
        """Which required fields cost the most statements, worst first."""
        counts: dict[str, int] = {}
        for skip in self.skipped:
            for name in skip.missing:
                counts[name] = counts.get(name, 0) + 1
        return dict(sorted(counts.items(), key=lambda item: -item[1]))


def missing_required(raw: dict, kind: str) -> list[str]:
    """The required fields this payload doesn't carry - the reason it'll be dropped."""
    return [name for name in REQUIRED_BY_KIND.get(kind, ()) if raw.get(name) is None]


def explain_skips(raw_rows: list[dict], parsed: list, kind: str) -> list[SkippedStatement]:
    """
    Name every statement the parser rejected, and say what it was missing.

    `parsed` is what survived, so the difference is what to explain. Matching on
    fiscal date rather than position, because the parser preserves neither
    ordering nor length.
    """
    survived = {statement.fiscal_date.isoformat() for statement in parsed}
    skips = []
    for raw in raw_rows:
        when = raw.get("date")
        if not when or when in survived:
            continue
        skips.append(SkippedStatement(kind=kind, fiscal_date=when, missing=missing_required(raw, kind) or ["unknown"]))
    return skips


# Components that should add up to each balance-sheet subtotal. Anything not
# listed here is deliberately outside the check.
BALANCE_COMPONENTS = {
    "current assets": (
        "total_current_assets",
        ("cash_and_short_term_investments", "net_receivables", "inventory", "other_current_assets"),
    ),
    "total assets": ("total_assets", ("total_current_assets", "total_non_current_assets")),
    "total liabilities": ("total_liabilities", ("total_current_liabilities", "total_non_current_liabilities")),
}


def find_shortfalls(balance_sheets: list[BalanceSheet]) -> list[Shortfall]:
    """
    Subtotals whose mapped components don't add up to them.

    A large residual means an account exists in the filing that nothing maps -
    the statement stored fine and is quietly incomplete, which is worse than a
    drop because nothing downstream can tell.
    """
    shortfalls = []
    for sheet in balance_sheets:
        for name, (subtotal_field, parts) in BALANCE_COMPONENTS.items():
            reported = getattr(sheet, subtotal_field, None)
            if not reported:
                continue
            values = [getattr(sheet, part, None) for part in parts]
            if all(value is None for value in values):
                continue
            accounted = sum(value or 0 for value in values)
            shortfall = Shortfall(sheet.fiscal_date.isoformat(), name, reported, accounted)
            if shortfall.share > RESIDUAL_THRESHOLD:
                shortfalls.append(shortfall)
    return shortfalls


def summarise(diagnostics: Diagnostics, limit: int = 5) -> list[tuple[str, str]]:
    """
    (level, message) lines for a job log or the console.

    Deliberately capped: a company whose every year fails produces one line per
    year, and the pattern is clear from the first few plus the tally.
    """
    lines: list[tuple[str, str]] = []

    if diagnostics.skipped:
        counts = diagnostics.missing_field_counts()
        worst = ", ".join(f"{name} ({count})" for name, count in list(counts.items())[:3])
        lines.append(("warning", f"{len(diagnostics.skipped)} statement(s) dropped. Missing most often: {worst}"))
        for skip in diagnostics.skipped[:limit]:
            lines.append(("warning", f"  {skip.describe()}"))
        if len(diagnostics.skipped) > limit:
            lines.append(("info", f"  …and {len(diagnostics.skipped) - limit} more"))

    if diagnostics.shortfalls:
        lines.append(
            (
                "warning",
                f"{len(diagnostics.shortfalls)} subtotal(s) don't reconcile — an account in the filing "
                "is unmapped, so the statement stored incomplete rather than failing.",
            )
        )
        for shortfall in diagnostics.shortfalls[:limit]:
            lines.append(("warning", f"  {shortfall.describe()}"))
        if len(diagnostics.shortfalls) > limit:
            lines.append(("info", f"  …and {len(diagnostics.shortfalls) - limit} more"))

    if diagnostics.unmapped:
        lines.append(("info", "Largest accounts nothing maps — likely what's missing:"))
        for when in sorted(diagnostics.unmapped, reverse=True)[:limit]:
            for description in diagnostics.unmapped[when]:
                lines.append(("info", f"  {when}  {description}"))

    return lines
