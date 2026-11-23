"""
A company's own figures, the ones Consolidated Analysis shows for it, as the
part of the message Claude answers an analysis's questions from
(app/services/claude_answers.py).

The investor's numbers come first. Claude is told to take every figure it needs
from these and to read the filings only for one they do not have, so an
answer's revenue, margins and returns are the ones the rest of the app shows
rather than another source's - and the filings are read for what only they
hold: who runs the business, its customers, its competitors.

The rows are Consolidated Analysis's Financials view - the income statement,
balance sheet, cash flow and returns on capital - hidden rows included: hiding
a row is about what the table shows, not whether a figure is the investor's.
The Valuation view is left out. Its limit prices and multiples measure a price,
which no question in the framework asks about, and they move every day.

The figures are as the table shows them - rounded, in K, M and B, in the
currency the statements were reported in - for the last ten years, and the last
four interim periods when any are stored, since the latest balance sheet is
often an interim one. A metric with nothing in any period is left out rather
than sent as a row of N/A.

Some of the investor's metrics are their own, so the message says how those
are worked out: "Ramy FCF D&A" means nothing to anyone else, and Claude asked
for net cash should arrive at the figure the app would.
"""

from sqlalchemy.engine import Connection

from app.db.repositories import balance_sheets, cash_flow_statements, companies, financial_metrics, income_statements
from app.services.consolidated_analysis import VIEWS, build_consolidated_rows

ANNUAL_YEARS = 10
INTERIM_PERIODS = 4

# The Financials view's rows, in its order: its income statement, balance
# sheet, cash flow and returns on capital, one after another.
METRICS = tuple(metric for group in VIEWS["statements"] for metric in group.metrics)

# How the metrics that are the investor's own, or named their own way, are
# worked out - each as the table works it out (app/services/consolidated_analysis.py).
DEFINITIONS = (
    ("Cash & Invest", "cash and short-term investments"),
    ("Cap Empl", "capital employed: total assets less current liabilities"),
    ("Working Capital", "current assets less current liabilities"),
    ("Shares Outstanding", "the weighted average diluted share count"),
    ("Ramy FCF D&A", "operating cash flow less depreciation and amortisation"),
    ("Ramy FCF Capex", "operating cash flow less capital expenditure"),
    ("ROCE", "operating income over capital employed"),
    ("ROCE (ex cash)", "operating income over capital employed less cash and short-term investments"),
    (
        "FCFROCE D&A & capex",
        "operating cash flow less the average of D&A and capex, over capital employed",
    ),
    ("FCFROCE D&A & capex (ex cash)", "the same, over capital employed less cash and short-term investments"),
    ("ROA", "return on tangible assets"),
)
NET_CASH = (
    "Net cash, where it is asked for, is Cash & Invest less Short Term Debt and Long Term Debt "
    "(a negative figure is net debt): borrowing only, not payables or other liabilities."
)


def stored_figures(conn: Connection, ticker: str | None) -> str | None:
    """
    The company's figures as Markdown, or None when the analysis has no ticker
    or nothing is stored for it - in which case Claude takes its figures from
    the filings.
    """
    company = companies.fetch_from_ticker(conn, ticker) if ticker else None
    if company is None:
        return None

    annual_statements = _statements(conn, company.id, "annual")
    interim_statements = _statements(conn, company.id, "quarter")
    annual = build_consolidated_rows(*annual_statements)[-ANNUAL_YEARS:]
    interim = build_consolidated_rows(*interim_statements)[-INTERIM_PERIODS:]
    if not annual and not interim:
        return None

    # The latest income statement's, which most of the figures come from.
    incomes = annual_statements[0] or interim_statements[0]
    currency = incomes[-1].currency if incomes else company.currency

    lines = [
        f"# {company.name}: the investor's own figures",
        "",
        "Worked out from the statements stored in the investor's app, as its Consolidated Analysis table shows them. "
        + (f"Amounts are in {currency}, as reported, " if currency else "Amounts are in the currency reported, ")
        + "rounded, with K, M, B and T for thousands, millions, billions and trillions. N/A is a figure the "
        "stored statements do not have.",
        "",
        "How some of them are worked out:",
        *(f"- {metric}: {meaning}" for metric, meaning in DEFINITIONS),
        f"- {NET_CASH}",
    ]
    if company.industry or company.description:
        lines += ["", "## The company"]
        if company.industry:
            lines.append(f"Industry: {company.industry}")
        if company.description:
            lines.append(company.description.strip())
    if annual:
        lines += ["", "## Fiscal years", "", *_table(annual)]
    if interim:
        lines += [
            "",
            "## Latest interim periods",
            "",
            "Each column is one interim period, by its end date. Flows (revenue, cash flow) are the period's own; "
            "the returns on capital are annualised.",
            "",
            *_table(interim),
        ]
    return "\n".join(lines) + "\n"


def _statements(conn: Connection, company_id: int, period: str) -> tuple[list, list, list, list]:
    """The four statement lists, in the order `build_consolidated_rows` takes them."""
    return (
        income_statements.fetch_all_for_company_and_period(conn, company_id, period),
        balance_sheets.fetch_all_for_company_and_period(conn, company_id, period),
        cash_flow_statements.fetch_all_for_company_and_period(conn, company_id, period),
        financial_metrics.fetch_all_for_company_and_period(conn, company_id, period),
    )


def _table(rows: list[dict]) -> list[str]:
    """The rows as a Markdown table, a metric a row and a fiscal date a column, as the app's table has them."""
    lines = [
        "| Metric | " + " | ".join(row["Fiscal Date"] for row in rows) + " |",
        "| --- |" + " ---: |" * len(rows),
    ]
    for metric in METRICS:
        values = [str(row.get(metric, "N/A")) for row in rows]
        if any(value != "N/A" for value in values):
            lines.append(f"| {metric} | " + " | ".join(values) + " |")
    return lines
