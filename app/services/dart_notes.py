"""
Reading depreciation - and interest, at the end of this module - out of a DART
filing's NOTES, which the statement API omits.

`fnlttSinglAcntAll` serves the four statements and nothing else, and Korean
filers roll depreciation into a single 조정 ("adjustments") line on the cash flow
statement rather than itemising it - JVM's FY2025 조정 is 14,326,206,160 with no
breakdown, and every one of its fourteen years looks the same. That left
`depreciation_and_amortization` NULL for every DART-sourced company, which in
turn left `ebitda` NULL, and with it EV/EBITDA, Net Debt/EBITDA and the seven
consolidated-analysis columns built on D&A.

The figure IS published, in the note titled 비용의 성격별 분류 ("expenses by
nature"), which IFRS requires of any filer presenting expenses by function. That
note lives in the filing document, not the statement API, so this module reads
`document.xml` - the whole annual report as DART's own SGML-ish XML.

TWO SHAPES, because the tagging changed under the filer's feet:

- FY2025 tags the cell with a real XBRL code, `ifrs-full_DepreciationAndAmortis-
  ationExpense`, carrying its own scale in ADECIMAL and its own period and
  consolidation basis in ACONTEXT. Exact, so it is tried first.
- FY2014-FY2024 publish the same note as an untagged table: a heading naming the
  unit, then rows of `<TD>label</TD><TD>current</TD><TD>prior</TD>`. Matched on
  the label 감가상각비 및 무형자산상각비 instead.

FY2013 and earlier carry no such note at all.

Every year is CROSS-CHECKABLE, which is what makes the label matching safe: each
note prints the prior year beside the current one, so a year read from its own
filing can be compared against the same year read from the next one. Across
JVM's FY2014-FY2024 all eleven agree to the won.

UNITS ARE NOT WON. These notes are published in thousands (단위 : 천원) - taking
the printed number at face value understates D&A by a factor of 1,000 and would
put EBITDA a rounding error above EBIT rather than 14% above it. The unit is
read from the heading rather than assumed, and 백만원 (millions) is handled
because it is common in larger filers even though JVM never uses it.
"""

import logging
import re
from dataclasses import dataclass

logger = logging.getLogger(__name__)

# The note's own heading, which also carries the unit.
NOTE_HEADING = re.compile(r"비용의\s*성격별[^<]*")

# How far past the heading the note's table can be. The table itself runs about
# 4,000 characters; FY2025 separates heading from table with several spacer
# tables and needs roughly 5,000. 30,000 is slack, bounded so a filing whose note
# is missing cannot match a table from an unrelated note further down.
NOTE_WINDOW = 30_000

# 감가상각비 (depreciation) 및 무형자산상각비 (amortisation of intangibles) is the full
# label; matching the stem alone also catches filers who split or reword it.
DEPRECIATION_LABEL = "감가상각"

# The XBRL element for the same line, when the filer tags it.
DEPRECIATION_CODE = "DepreciationAndAmortisationExpense"

UNITS = {"천원": 1_000, "백만원": 1_000_000, "원": 1}
UNIT_PATTERN = re.compile(r"단위\s*:\s*(백만원|천원|원)")

# Section headings delimiting the consolidated notes. A filer with subsidiaries
# publishes both "3. 연결재무제표 주석" and "5. 재무제표 주석" and prints the note twice,
# once on each basis - JVM's FY2025 separate-accounts D&A is 3,658,163 thousand
# against 4,661,683 consolidated, a 21% difference. The statements themselves
# prefer consolidated (see CONSOLIDATED/SEPARATE in dart_client), so the note has
# to be read on the same basis or EBITDA would not match its own income statement.
CONSOLIDATED_NOTES = re.compile(r"^\d+\.연결재무제표주석$")
SEPARATE_NOTES = re.compile(r"^\d+\.재무제표주석$")
TITLE = re.compile(r"<TITLE[^>]*>([^<]{0,80})</TITLE>")

CELL = re.compile(r"<T[EDH][^>]*>(.*?)</T[EDH]>", re.S)
ROW = re.compile(r"<TR\b[^>]*>(.*?)</TR>", re.S)
TAGGED_CELL = re.compile(r"<TE([^>]*)>(.*?)</TE>", re.S)
TABLE = re.compile(r"<TABLE\b.*?</TABLE>", re.S)


def _plain(markup: str) -> str:
    """Cell text with markup, whitespace and the full-width space DART pads with removed."""
    return re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", markup)).replace("　", "")


def _attribute(attributes: str, name: str) -> str:
    match = re.search(rf'{name}="([^"]*)"', attributes)
    return match.group(1) if match else ""


def _number(markup: str) -> int | None:
    """
    A printed amount, or None.

    Negatives appear three ways across these notes - parenthesised, with a
    leading minus, and with the Korean △ - and 재고자산의 변동 is routinely negative,
    so all three have to be read rather than stripped.
    """
    text = _plain(markup)
    negative = (text.startswith("(") and text.endswith(")")) or text.startswith(("△", "-", "−"))
    digits = re.sub(r"[^\d]", "", text)
    if not digits:
        return None
    return -int(digits) if negative else int(digits)


def _consolidated_section(document: str) -> str:
    """
    The consolidated notes, or the whole document when they can't be delimited.

    A filer with no subsidiaries publishes separate accounts only, and
    `_fetch_statements` already falls back to OFS for exactly those - so falling
    back to the whole document keeps the note on the same basis as the statements
    rather than returning nothing.

    The fallback is safe for a filer that HAS both but titles its sections
    unexpectedly, too: DART orders the report 연결재무제표 → 연결재무제표 주석 →
    재무제표 → 재무제표 주석, so the consolidated note is always the earlier of the
    two and the first match wins it either way.
    """
    start = end = None
    for match in TITLE.finditer(document):
        heading = _plain(match.group(1))
        if start is None and CONSOLIDATED_NOTES.match(heading):
            start = match.start()
        elif start is not None and SEPARATE_NOTES.match(heading):
            end = match.start()
            break
    if start is None:
        return document
    return document[start : end or len(document)]


def _note_region(section: str, heading_pattern: re.Pattern = NOTE_HEADING, window: int = NOTE_WINDOW) -> tuple[str, int] | None:
    """A note - the expenses-by-nature one unless told otherwise - and its unit multiplier, or None if absent."""
    heading = heading_pattern.search(section)
    if heading is None:
        return None
    region = section[heading.start() : heading.start() + window]
    # FY2014-FY2024 name the unit in the heading sentence itself; FY2025 moves it
    # into a caption row of the table, so the whole region is searched.
    unit = UNIT_PATTERN.search(region)
    return region, UNITS[unit.group(1)] if unit else 1


def _from_xbrl(region: str, code: str = DEPRECIATION_CODE) -> int | None:
    """The tagged cell, which carries its own scale and period - FY2025 onward."""
    for match in TAGGED_CELL.finditer(region):
        attributes, value = match.group(1), match.group(2)
        if not _attribute(attributes, "ACODE").endswith(code):
            continue
        context = _attribute(attributes, "ACONTEXT")
        # CFY is the current fiscal year; the same note also tags PFY, the prior
        # year, and the separate-accounts basis. Taking the first tagged cell
        # without checking would pick up whichever DART happened to emit first.
        if not context.startswith("CFY") or "ConsolidatedMember" not in context:
            continue
        amount = _number(value)
        if amount is None:
            continue
        decimals = _attribute(attributes, "ADECIMAL")
        scale = 10 ** -int(decimals) if decimals.lstrip("-").isdigit() else 1
        return amount * scale
    return None


def _from_table(region: str, unit: int) -> int | None:
    """The untagged note table - FY2014 to FY2024."""
    table = TABLE.search(region)
    if table is None:
        return None
    for row in ROW.finditer(table.group(0)):
        cells = CELL.findall(row.group(1))
        if not cells or DEPRECIATION_LABEL not in _plain(cells[0]):
            continue
        # Column order is 당기 then 전기 (current year, then prior). The prior
        # column is deliberately ignored here: it is the same figure the previous
        # filing reports as its current year, and reading each year from its own
        # filing keeps one filing one answer.
        for cell in cells[1:]:
            amount = _number(cell)
            if amount is not None:
                return amount * unit
    return None


def depreciation_and_amortisation(document: str) -> int | None:
    """
    D&A in won from one filing's expenses-by-nature note, or None if it has none.

    `document` is the annual report as returned by DART's `document.xml`. None is
    not an error - filings before FY2014 carry no such note, and the column is
    nullable precisely so a missing one costs a cell rather than a statement.
    """
    found = _note_region(_consolidated_section(document))
    if found is None:
        return None
    region, unit = found
    # `is not None` rather than `or`: a filer that genuinely depreciated nothing
    # reports 0, and `or` would discard that and fall through to the other route.
    tagged = _from_xbrl(region)
    return tagged if tagged is not None else _from_table(region, unit)


# ------------------------------------------------------------------ interest
#
# Interest is the other figure the statement API cannot give. Its income
# statement carries only 금융비용 and 금융수익 - finance costs and finance income -
# and those are not interest: JVM's FY2025 finance costs of 3,001,213 thousand
# were 951,201 of interest and 2,047,000 of exchange-translation losses, and
# reading the total as interest put its interest cover at 11x when it was 35x.
#
# The split is in the note titled 금융수익 및 금융비용, which prints two small
# tables, income then costs, each opening with its interest line: 이자수익 and
# 이자비용. Same two shapes as depreciation, from the same filings: FY2025 tags
# the cells `dart_InterestIncomeFinanceIncome` / `dart_InterestExpenseFinanceExpense`,
# FY2024 and earlier print untagged tables in thousands. Same cross-check too:
# each note reprints the prior year, and JVM's FY2021-FY2025 agree with the
# following year's reprint to the thousand.
#
# Consolidated, as with depreciation, and it matters as much: JVM's FY2024
# separate-accounts interest expense is 784,878 thousand against 1,461,733
# consolidated, the difference being JVM Europe's borrowing.

FINANCE_NOTE_HEADING = re.compile(r"금융수익\s*및\s*금융(?:비용|원가)[^<]*")

# The two tables run under 6,000 characters; FY2025's tagged cells sit about
# 5,000 past the heading. Kept short of the next note, which in JVM's filings
# is other income, so a label cannot be matched in a note that is not this one.
FINANCE_NOTE_WINDOW = 10_000

INTEREST_EXPENSE_LABEL = "이자비용"
INTEREST_INCOME_LABEL = "이자수익"
INTEREST_EXPENSE_CODE = "InterestExpenseFinanceExpense"
INTEREST_INCOME_CODE = "InterestIncomeFinanceIncome"


@dataclass(frozen=True)
class Interest:
    """Interest expense and income in won, each None when the filing doesn't say."""

    expense: int | None = None
    income: int | None = None


def _labelled_row(region: str, unit: int, label: str) -> int | None:
    """
    The current-year amount on the first row, in any table of the region, whose
    label starts with `label`. Starts with rather than contains, so 이자비용 is
    not found inside 리스부채이자비용 (interest on lease liabilities) or a
    pension note's 순이자비용.
    """
    for table in TABLE.finditer(region):
        for row in ROW.finditer(table.group(0)):
            cells = CELL.findall(row.group(1))
            if not cells or not _plain(cells[0]).startswith(label):
                continue
            # 당기 then 전기, as in the depreciation note: the first amount is this year's.
            for cell in cells[1:]:
                amount = _number(cell)
                if amount is not None:
                    return amount * unit
    return None


def interest(document: str) -> Interest:
    """Interest expense and income from one annual report's finance note."""
    found = _note_region(_consolidated_section(document), FINANCE_NOTE_HEADING, FINANCE_NOTE_WINDOW)
    if found is None:
        return Interest()
    region, unit = found

    def read(code: str, label: str) -> int | None:
        tagged = _from_xbrl(region, code)
        return tagged if tagged is not None else _labelled_row(region, unit, label)

    return Interest(
        expense=read(INTEREST_EXPENSE_CODE, INTEREST_EXPENSE_LABEL),
        income=read(INTEREST_INCOME_CODE, INTEREST_INCOME_LABEL),
    )


@dataclass(frozen=True)
class AnnualNotes:
    """What one annual report's notes add to its statements."""

    depreciation: int | None = None
    interest: Interest = Interest()


def read_notes(document: str) -> AnnualNotes:
    return AnnualNotes(depreciation=depreciation_and_amortisation(document), interest=interest(document))
