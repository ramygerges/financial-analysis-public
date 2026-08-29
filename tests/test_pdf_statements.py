"""
PDF statement parsing, exercised on the line shapes real HK filings use.

The module takes extracted TEXT rather than a PDF, so it needs no pdfplumber and
no committed binary - the caller does the extraction. That also makes every rule
below testable against the exact strings Lever Style's reports produce.

Validated end to end separately: parsed against Lever Style's FY2025 annual
report, all twelve comparable fields matched Yahoo and FMP exactly.
"""

from datetime import date

import pytest

from app.services.pdf_statements import (
    detect_currency,
    detect_units,
    extract,
    find_statement_pages,
    normalize_label,
    parse_amount,
    parse_statement,
    period_end,
    split_row,
)

# Real lines from Lever Style's FY2025 annual report.
INCOME_PAGE = """Consolidated Statement of Profit or Loss and
Other Comprehensive Income
For the year ended 31 December 2025
2025 2024
NOTES US$ US$
Revenue 4 200,156,359 222,929,009
Cost of sales (143,143,540) (161,286,161)
Gross profit 57,012,819 61,642,848
Selling and distribution expenses (20,352,876) (19,469,015)
Profit before tax 6 19,363,458 20,921,981
Income tax expenses 7 (3,492,467) (3,777,151)
Profit for the year 15,870,991 17,144,830
"""


class TestParseAmount:
    @pytest.mark.parametrize(
        "token,expected",
        [("1,234,567", 1234567.0), ("200,156,359", 200156359.0), ("0.0251", 0.0251), ("15", 15.0)],
    )
    def test_reads_ordinary_figures(self, token, expected):
        assert parse_amount(token) == expected

    @pytest.mark.parametrize("token", ["(143,143,540)", "(1,234)"])
    def test_parentheses_mean_negative(self, token):
        """
        Accounting PDFs never sign with a minus. Reading "(143,143,540)" as
        positive would turn a cost into income and still look plausible.
        """
        assert parse_amount(token) < 0

    @pytest.mark.parametrize("token", ["–", "—", "-"])
    def test_a_lone_dash_is_nil(self, token):
        assert parse_amount(token) == 0.0

    @pytest.mark.parametrize("token", ["", "Revenue", "NOTES", "abc"])
    def test_non_numeric_tokens_are_rejected(self, token):
        assert parse_amount(token) is None


class TestDetectUnits:
    def test_bare_currency_means_units(self):
        assert detect_units("NOTES US$ US$") == 1

    @pytest.mark.parametrize("header", ["HK$'000", "HK$’000", "US$'000"])
    def test_thousands_are_recognised(self, header):
        """A 1000x error that still looks plausible is the worst kind."""
        assert detect_units(header) == 1_000

    def test_thousands_win_over_the_bare_currency(self):
        """Order matters: "HK$'000" contains "HK$" and must not read as units."""
        assert detect_units("For the year ended 31 December 2025 HK$'000") == 1_000

    def test_millions_are_recognised(self):
        assert detect_units("Amounts in HK$ million") == 1_000_000


class TestDetectCurrency:
    @pytest.mark.parametrize("header,expected", [("NOTES US$ US$", "USD"), ("HK$'000", "HKD"), ("RMB'000", "CNY")])
    def test_returns_iso_codes(self, header, expected):
        """Filings write US$ and HK$; the database stores ISO codes."""
        assert detect_currency(header) == expected

    def test_returns_none_when_absent(self):
        assert detect_currency("For the year ended 31 December 2025") is None


class TestSplitRow:
    def test_separates_a_note_reference_from_the_figures(self):
        """
        "Revenue 4 200,156,359 222,929,009" has three numeric tokens; only two
        are figures. A note number is indistinguishable by shape, only by
        position, so the LAST two win.
        """
        label, values = split_row("Revenue 4 200,156,359 222,929,009")
        assert label == "revenue"
        assert values == [200156359.0, 222929009.0]

    def test_works_without_a_note_reference(self):
        label, values = split_row("Gross profit 57,012,819 61,642,848")
        assert label == "gross profit"
        assert values == [57012819.0, 61642848.0]

    def test_keeps_negatives_negative(self):
        label, values = split_row("Cost of sales (143,143,540) (161,286,161)")
        assert label == "cost of sales"
        assert values[0] == -143143540.0

    def test_a_heading_row_yields_no_figures(self):
        assert split_row("CASH FLOWS FROM OPERATING ACTIVITIES")[1] == []


class TestParseStatement:
    def test_maps_the_headline_income_lines(self):
        parsed = parse_statement(INCOME_PAGE, "income")
        assert parsed["revenue"] == 200_156_359
        assert parsed["grossProfit"] == 57_012_819
        assert parsed["netIncome"] == 15_870_991

    def test_takes_the_current_period_not_the_comparative(self):
        """The comparative belongs to the previous filing, which already has it."""
        assert parse_statement(INCOME_PAGE, "income")["revenue"] != 222_929_009

    def test_income_statement_expenses_are_stored_positive(self):
        """
        The filing brackets them, so the parser reads them negative - but FMP
        stores costOfRevenue positive (143,143,540 for this very year), and a
        PDF-sourced company must be comparable to an FMP-sourced one. The sign
        error would not fail; it would invert every margin.
        """
        parsed = parse_statement(INCOME_PAGE, "income")
        assert parsed["costOfRevenue"] == 143_143_540
        assert parsed["incomeTaxExpense"] == 3_492_467
        assert parsed["sellingAndMarketingExpenses"] == 20_352_876

    def test_the_parenthetical_sign_is_still_read_correctly(self):
        """Flipping the stored sign must not mean the brackets were ignored."""
        from app.services.pdf_statements import split_row

        assert split_row("Cost of sales (143,143,540) (161,286,161)")[1][0] < 0

    def test_margins_are_derived_from_revenue(self):
        """
        `gross_profit_ratio` is NOT NULL in the schema, so an income statement
        without it raises IntegrityError on insert rather than storing partially.
        """
        parsed = parse_statement(INCOME_PAGE, "income")
        assert parsed["grossProfitRatio"] == pytest.approx(57_012_819 / 200_156_359)
        assert parsed["netIncomeRatio"] == pytest.approx(15_870_991 / 200_156_359)
        assert parsed["incomeBeforeTaxRatio"] == pytest.approx(19_363_458 / 200_156_359)

    def test_every_field_the_schema_requires_is_present(self):
        """The insert that failed: revenue and gross profit alone are not enough."""
        from app.services.fmp_parsing import INCOME_STATEMENT_REQUIRED_FIELDS

        parsed = parse_statement(INCOME_PAGE, "income")
        parsed["date"] = "2025-12-31"
        missing = [f for f in INCOME_STATEMENT_REQUIRED_FIELDS if parsed.get(f) is None]
        # epsdiluted and the share count come from elsewhere in the document.
        assert set(missing) <= {"epsdiluted", "weightedAverageShsOutDil"}
        assert parsed.get("grossProfitRatio") is not None

    def test_zero_revenue_does_not_divide(self):
        page = INCOME_PAGE.replace("200,156,359 222,929,009", "0 0")
        assert parse_statement(page, "income").get("grossProfitRatio") is None

    def test_thousands_headers_scale_the_figures(self):
        page = INCOME_PAGE.replace("NOTES US$ US$", "NOTES HK$'000 HK$'000")
        assert parse_statement(page, "income")["revenue"] == 200_156_359 * 1_000


class TestFindStatementPages:
    def test_finds_the_statement_page(self):
        assert find_statement_pages([INCOME_PAGE], "income") == [0]

    def test_ignores_a_contents_entry(self):
        """A contents page names every statement and carries only page numbers."""
        contents = "CONTENTS\nConsolidated Statement of Profit or Loss 93\nConsolidated Statement of Cash Flows 98\n"
        assert find_statement_pages([contents], "income") == []

    def test_matches_a_heading_broken_across_lines(self):
        """
        Lever Style's annual report wraps "Consolidated Statement of / Financial
        Position" over two lines and its interim does not - matching raw text
        found one and silently missed the other.
        """
        page = "Consolidated Statement of\nFinancial Position\n31 December 2025\n" + "\n".join(
            f"Item {n} {n},000,000 {n},100,000" for n in range(1, 9)
        )
        assert find_statement_pages([page], "balance") == [0]

    def test_ignores_a_mention_far_down_the_page(self):
        """A note cross-referencing a statement is not that statement."""
        page = "Notes to the financial statements\n" + ("filler line\n" * 40) + "Consolidated Statement of Cash Flows"
        assert find_statement_pages([page], "cash") == []


class TestExtract:
    def test_merges_pages_of_one_statement(self):
        """Statements routinely run across two pages."""
        second = INCOME_PAGE.replace("Revenue 4 200,156,359 222,929,009", "Profit for the year 999 111")
        merged = extract([INCOME_PAGE, second], "income")
        assert merged["revenue"] == 200_156_359

    def test_the_first_page_wins_on_a_repeated_total(self):
        later = INCOME_PAGE.replace("200,156,359", "1")
        assert extract([INCOME_PAGE, later], "income")["revenue"] == 200_156_359


class TestPeriodEnd:
    @pytest.mark.parametrize(
        "text,expected",
        [
            ("For the year ended 31 December 2025", date(2025, 12, 31)),
            ("At 30 June 2026", date(2026, 6, 30)),
            ("For the six months ended 30 June 2026", date(2026, 6, 30)),
        ],
    )
    def test_reads_the_period_end(self, text, expected):
        assert period_end(text) == expected

    def test_returns_none_when_absent(self):
        assert period_end("Consolidated Statement of Financial Position") is None


def test_labels_are_normalised_for_matching():
    assert normalize_label("  Profit before tax:  ") == "profit before tax"
    assert normalize_label("Total  current   assets") == "total current assets"
