"""
Reading financial statements out of a filing PDF.

A spike, not a provider. It exists because Hong Kong has no structured feed -
HKEXnews publishes PDFs and nothing else - so if FMP's legacy endpoints are
retired and Yahoo's four-year window isn't enough, this is the remaining path.

DISCOVERY IS NOT BLOCKED, contrary to an earlier note here. HKEXnews serves its
search page and its PDFs without a bot challenge; the 404 that suggested
otherwise came from guessing at a JSON endpoint that does not exist. The search
is an ordinary JSF form POST to /search/titlesearch.xhtml which returns
server-rendered HTML, and the result rows carry direct links such as
/listedco/listconews/sehk/2026/0317/2026031700566.pdf ("Annual Report 2025").
Those PDFs fetch with plain curl - 200 application/pdf, no cookies needed.

What is unfinished is only the form POST itself: JSF wants its exact component
ids and a ViewState token, and a first pass at the field set returned an empty
page. That is ordinary web automation, not an access-control problem.

The encouraging part is that the extraction is clean. A HK annual report lays
its statements out as `label [note] current comparative`, and pdfplumber
preserves that line structure, the thousands separators, and the parentheses
that mark negatives. Validated against Lever Style (1346.HK): the interim
report's comparative column reproduces Yahoo's figures for 31 December 2025 to
the dollar.

Three things make this harder than DART, and they are why it stays a spike:

1. NO TAGS. DART gives `ifrs-full_Revenue`; a PDF gives the words "Cost of sales
   and services", which vary by company and by auditor. The label map below
   covers what Lever Style writes and nothing guarantees the next filer agrees.
2. UNITS ARE IN THE HEADER, NOT THE ROW. "US$" means units; "HK$'000" means
   thousands. Reading the wrong one is a 1000x error that still looks plausible.
3. NOTE REFERENCES SIT BETWEEN THE LABEL AND THE NUMBERS. "Revenue 4 113,158,996"
   has three numeric tokens and only two are figures.

KNOWN UNSOLVED: labels that WRAP across lines. Lever Style's interim writes
"NET CASH FROM (USED IN) OPERATING / ACTIVITIES" over two lines, so the label and
its figures never appear on the same line and no line-based rule can join them.
Its annual report writes the same total on one line. Joining lines heuristically
risks pairing a label with the wrong row's numbers, which is the failure mode
this module most needs to avoid - so the field is left missing and visible.
"""

import logging
import re
from datetime import date as Date

logger = logging.getLogger(__name__)

# Headings that start each statement, as they actually appear in HK filings.
# "Condensed" prefixes the interim versions.
STATEMENT_HEADINGS = {
    "income": (
        r"CONSOLIDATED STATEMENT OF PROFIT OR LOSS",
        r"CONSOLIDATED INCOME STATEMENT",
    ),
    "balance": (r"CONSOLIDATED STATEMENT OF FINANCIAL POSITION", r"CONSOLIDATED BALANCE SHEET"),
    "cash": (r"CONSOLIDATED STATEMENT OF CASH FLOWS",),
}

# Multiplier implied by the column header. Order matters: the '000 variants must
# be tested before the bare currency, or "HK$'000" matches "HK$" and reads as units.
UNIT_PATTERNS = (
    (re.compile(r"(HK|US|RMB|CNY|SGD)?\$?[''`]?000", re.I), 1_000),
    (re.compile(r"\bMILLION", re.I), 1_000_000),
    (re.compile(r"(HK|US|RMB|CNY|SGD)\$", re.I), 1),
)

CURRENCY_PATTERN = re.compile(r"\b(HK|US|RMB|CNY|SGD|GBP|EUR|JPY|KRW)\$?", re.I)
# Filings write "US$" and "HK$"; the database stores ISO codes.
CURRENCY_CODES = {"US": "USD", "HK": "HKD", "RMB": "CNY", "SG": "SGD", "SGD": "SGD", "CNY": "CNY"}

# A figure: 1,234,567 or (1,234,567) or 1234567, optionally with decimals.
NUMBER = re.compile(r"\(?-?[\d,]+(?:\.\d+)?\)?")

# An em dash, en dash or hyphen standing alone means nil.
NIL = {"–", "—", "-", "‒"}

# Label (lowercased, punctuation-stripped) -> FMP key. Deliberately exact rather
# than fuzzy: a near-match that lands on the wrong line is worse than a miss,
# because a miss is visible and a wrong line is not.
INCOME_LABELS = {
    "revenue": "revenue",
    "turnover": "revenue",
    "cost of sales": "costOfRevenue",
    "cost of sales and services": "costOfRevenue",
    "gross profit": "grossProfit",
    "operating profit": "operatingIncome",
    "profit from operations": "operatingIncome",
    "profit before tax": "incomeBeforeTax",
    "profit before taxation": "incomeBeforeTax",
    "income tax expenses": "incomeTaxExpense",
    "income tax expense": "incomeTaxExpense",
    "profit for the period": "netIncome",
    "profit for the year": "netIncome",
    "finance costs": "interestExpense",
    "selling and distribution expenses": "sellingAndMarketingExpenses",
    "administrative expenses": "generalAndAdministrativeExpenses",
    "basic and diluted earnings per share": "epsdiluted",
    "diluted earnings per share": "epsdiluted",
    "basic earnings per share": "epsdiluted",
    "basic and diluted": "epsdiluted",
    "diluted": "epsdiluted",
}

BALANCE_LABELS = {
    "total non-current assets": "totalNonCurrentAssets",
    "total current assets": "totalCurrentAssets",
    "total assets": "totalAssets",
    "total current liabilities": "totalCurrentLiabilities",
    "total non-current liabilities": "totalNonCurrentLiabilities",
    "total liabilities": "totalLiabilities",
    "total equity": "totalEquity",
    "plant and equipment": "propertyPlantEquipmentNet",
    "property, plant and equipment": "propertyPlantEquipmentNet",
    "intangible assets": "intangibleAssets",
    "inventories": "inventory",
    "trade receivables": "netReceivables",
    "trade payables": "accountPayables",
    "bank balances and cash": "cashAndCashEquivalents",
    "cash and cash equivalents": "cashAndCashEquivalents",
    "share capital": "commonStock",
    "retained profits": "retainedEarnings",
    "retained earnings": "retainedEarnings",
}

# Every one of these variants is a line some filer actually writes. Three
# spellings of the same operating-cash-flow total appear here because Lever
# Style uses a fourth ("net cash FLOWS from..."), which the first draft missed -
# a fair illustration of what mapping free text costs per company.
CASH_LABELS = {
    "net cash from operating activities": "operatingCashFlow",
    "net cash flows from operating activities": "operatingCashFlow",
    "net cash generated from operating activities": "operatingCashFlow",
    "net cash used in operating activities": "operatingCashFlow",
    "net cash flows used in investing activities": "netCashUsedForInvestingActivites",
    "net cash used in investing activities": "netCashUsedForInvestingActivites",
    "net cash flows used in financing activities": "netCashUsedProvidedByFinancingActivities",
    "net cash used in financing activities": "netCashUsedProvidedByFinancingActivities",
    "purchase of plant and equipment": "capitalExpenditure",
    "purchases of plant and equipment": "capitalExpenditure",
    "dividend paid": "dividendsPaid",
    "dividends paid": "dividendsPaid",
    "cash and cash equivalents at beginning of year": "cashAtBeginningOfPeriod",
    "cash and cash equivalents at beginning of period": "cashAtBeginningOfPeriod",
}

# Depreciation arrives split across asset classes and has to be summed - unlike
# every other field here, first-occurrence-wins would take only the first line.
DEPRECIATION_LABELS = {
    "depreciation of plant and equipment",
    "depreciation of right-of-use assets",
    "depreciation of property, plant and equipment",
    "amortisation of intangible assets",
}

LABELS_BY_STATEMENT = {"income": INCOME_LABELS, "balance": BALANCE_LABELS, "cash": CASH_LABELS}

# A filing brackets every expense, so the parser reads them negative. FMP stores
# income-statement expenses POSITIVE - its costOfRevenue for 1346.HK FY2025 is
# 143,143,540, not -143,143,540 - so they are flipped to match. Getting this
# wrong does not fail: it silently inverts gross profit ratios and makes a
# PDF-sourced company incomparable to every other one in the database.
INCOME_POSITIVE = {
    "costOfRevenue",
    "operatingExpenses",
    "interestExpense",
    "incomeTaxExpense",
    "sellingAndMarketingExpenses",
    "generalAndAdministrativeExpenses",
    "sellingGeneralAndAdministrativeExpenses",
    "researchAndDevelopmentExpenses",
}

# Cash flow keeps the filing's own signs, because FMP does too: capex and
# dividends paid are negative there, and depreciation is positive.

# Ratios FMP publishes and the schema requires - `gross_profit_ratio` is NOT
# NULL, so an income statement without it fails to insert rather than storing
# incomplete.
INCOME_RATIOS = (
    ("grossProfitRatio", "grossProfit"),
    ("operatingIncomeRatio", "operatingIncome"),
    ("netIncomeRatio", "netIncome"),
    ("incomeBeforeTaxRatio", "incomeBeforeTax"),
)


# HK filings write "Profit/(Loss) for the period" whenever either column could
# be negative, and plain "Profit for the period" when neither is. Same line, and
# which spelling appears depends on that year's result - so the slash form is
# normalised away rather than added to the map as a separate entry.
PROFIT_SLASH = re.compile(r"\b(profit|loss)\s*/\s*\((loss|profit)\)", re.I)


def normalize_label(text: str) -> str:
    """Lowercase, collapse whitespace, drop trailing note markers and punctuation."""
    text = re.sub(r"\s+", " ", (text or "").strip().lower())
    text = PROFIT_SLASH.sub("profit", text)
    text = re.sub(r"[.:;]+$", "", text)
    return text.strip()


def parse_amount(token: str) -> float | None:
    """
    One figure. Parentheses mean negative, a lone dash means nil.

    Accounting PDFs never sign a negative with a minus - they bracket it - so
    treating "(81,544,410)" as positive would flip a cost into income.
    """
    token = (token or "").strip()
    if token in NIL:
        return 0.0
    negative = token.startswith("(") and token.endswith(")")
    cleaned = token.strip("()").replace(",", "").replace("$", "")
    if not cleaned or cleaned in NIL:
        return None
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return -value if negative else value


def detect_units(header_text: str) -> int:
    """Multiplier from the column header - 'HK$'000' is thousands, 'US$' is units."""
    for pattern, multiplier in UNIT_PATTERNS:
        if pattern.search(header_text or ""):
            return multiplier
    return 1


def detect_currency(header_text: str) -> str | None:
    match = CURRENCY_PATTERN.search(header_text or "")
    if not match:
        return None
    code = match.group(1).upper()
    return CURRENCY_CODES.get(code, code)


def split_row(line: str, columns: int = 2) -> tuple[str, list[float]]:
    """
    Split "Revenue 4 113,158,996 91,400,662" into ("Revenue", [113158996, 91400662]).

    Takes the LAST `columns` figures rather than the first, which is what
    separates the periods from the note reference sitting between them and the
    label. A note number is indistinguishable from a small figure by shape - only
    by position.
    """
    tokens = NUMBER.findall(line) + [t for t in line.split() if t in NIL]
    if not tokens:
        return normalize_label(line), []

    # Where the numeric run begins, so the label is everything before it.
    trailing = line
    values: list[float] = []
    for token in reversed(line.split()):
        parsed = parse_amount(token)
        if parsed is None:
            break
        values.insert(0, parsed)
        trailing = trailing[: trailing.rfind(token)]

    label = normalize_label(trailing)
    # Drop a trailing note reference that got swept into the numbers.
    if len(values) > columns:
        values = values[-columns:]
    return label, values


def parse_statement(text: str, statement: str, columns: int = 2) -> dict:
    """
    {FMP key -> value} for the CURRENT period of one statement page.

    Only the first of the period columns is kept. The comparative is genuinely
    useful for cross-checking - it is how this parser was validated against
    Yahoo - but storing it would duplicate a row the previous filing already
    supplies, at the risk of a restated figure quietly overwriting the original.
    """
    labels = LABELS_BY_STATEMENT[statement]
    multiplier = detect_units(text[:600])
    out: dict[str, float] = {}

    for line in text.split("\n"):
        label, values = split_row(line, columns)
        key = labels.get(label)
        if key is None or not values:
            continue
        if key in out:
            continue  # first occurrence wins; totals repeat in later sections
        out[key] = values[0] * multiplier

    if statement == "cash":
        depreciation = sum(
            values[0] * multiplier
            for line in text.split("\n")
            for label, values in [split_row(line, columns)]
            if label in DEPRECIATION_LABELS and values
        )
        if depreciation:
            out["depreciationAndAmortization"] = depreciation

    if out.get("operatingCashFlow") is not None:
        out["freeCashFlow"] = out["operatingCashFlow"] + (out.get("capitalExpenditure") or 0)

    if statement == "income":
        for key in INCOME_POSITIVE & out.keys():
            out[key] = abs(out[key])
        _derive_operating(out)
        _derive_ratios(out)

    return out


def _derive_ratios(out: dict) -> None:
    """Margins as a fraction of revenue, the way FMP publishes them."""
    revenue = out.get("revenue")
    if not revenue:
        return
    for ratio, source in INCOME_RATIOS:
        if out.get(ratio) is None and out.get(source) is not None:
            out[ratio] = out[source] / revenue


def _derive_operating(out: dict) -> None:
    """
    Operating expenses and operating income, which HK filings often don't print.

    Lever Style's statements run gross profit -> individual expense lines ->
    profit before tax, with no operating subtotal at all, so both required fields
    would be missing and every income statement dropped.

    Built as gross profit less selling and administrative expenses, which is the
    standard construction and reconciles with profit before tax once finance
    costs and other income are added back. A data vendor may draw the line
    slightly differently - Yahoo puts Lever Style's FY2025 operating income about
    2% higher by folding in other income - so this is consistent rather than
    identical to any particular vendor.
    """
    selling = abs(out.get("sellingAndMarketingExpenses") or 0)
    admin = abs(out.get("generalAndAdministrativeExpenses") or 0)
    if not (selling or admin):
        return

    if out.get("operatingExpenses") is None:
        out["operatingExpenses"] = selling + admin
    if out.get("operatingIncome") is None and out.get("grossProfit") is not None:
        out["operatingIncome"] = out["grossProfit"] - out["operatingExpenses"]


# How far into a page the heading may appear. A statement's title is the first
# thing on its page; a mention this far down is a contents entry or a
# cross-reference in the notes, both of which would otherwise match.
HEADING_WINDOW = 160

# A real statement page is dense with figures. A contents page has page numbers.
MIN_FIGURES = 15


def find_statement_pages(pages_text: list[str], statement: str) -> list[int]:
    """
    Pages that ARE the statement, rather than pages that mention it.

    Two filters, both learned from real filings. The heading must appear near the
    top, because a table of contents lists every heading and the notes reference
    them repeatedly. And the page must carry a good many figures, because a
    contents entry carries only a page number.

    Whitespace is normalised across newlines first: Lever Style's annual report
    breaks "Consolidated Statement of Financial Position" across two lines, and
    its interim report does not - so matching the raw text finds one and not the
    other.
    """
    found = []
    for index, text in enumerate(pages_text):
        flattened = re.sub(r"\s+", " ", (text or "")).upper()
        if not any(re.search(pattern, flattened[:HEADING_WINDOW]) for pattern in STATEMENT_HEADINGS[statement]):
            continue
        if len(NUMBER.findall(text or "")) < MIN_FIGURES:
            continue
        found.append(index)
    return found


def extract(pages_text: list[str], statement: str, columns: int = 2) -> dict:
    """Merge every page of one statement - they routinely run across two."""
    merged: dict[str, float] = {}
    for index in find_statement_pages(pages_text, statement):
        for key, value in parse_statement(pages_text[index], statement, columns).items():
            merged.setdefault(key, value)
    return merged


# "– Diluted US2.51 cents US2.70 cents" - the value carries a currency prefix
# and a unit suffix, so neither NUMBER nor the label map reaches it. Earnings per
# share is the only figure in these statements quoted this way, and it is a
# required field, so it gets its own rule.
EPS_LINE = re.compile(
    r"^[\s\-–—]*(?P<basis>diluted|basic)\b[^\d\-–—]*(?P<currency>[A-Z]{0,3}\$?)\s*"
    r"\(?(?P<value>[\d.,]+)\)?\s*(?P<unit>cents?|c\b)?",
    re.I,
)


def extract_eps(pages_text: list[str]) -> float | None:
    """
    Diluted earnings per share, in whole currency units.

    HK filings quote it in CENTS ("US2.51 cents"), so it is divided by 100 -
    2.51 cents is 0.0251, which is what every per-share figure downstream
    expects. Diluted is preferred over basic; a filer reporting only one line
    ("Basic and diluted") reaches this through the basic branch.
    """
    best = None
    for text in pages_text:
        for line in (text or "").split("\n"):
            match = EPS_LINE.match(line.strip())
            if not match:
                continue
            value = parse_amount(match.group("value"))
            if value is None:
                continue
            if match.group("unit"):
                value /= 100
            if match.group("basis").lower() == "diluted":
                return value
            best = value if best is None else best
    return best


def period_end(text: str) -> Date | None:
    """The period end from a heading like 'At 30 June 2026' or 'for the year ended 31 December 2025'."""
    match = re.search(r"(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{4})", text or "", re.I)
    if not match:
        return None
    months = "january february march april may june july august september october november december".split()
    day, month, year = int(match.group(1)), months.index(match.group(2).lower()) + 1, int(match.group(3))
    try:
        return Date(year, month, day)
    except ValueError:
        return None
