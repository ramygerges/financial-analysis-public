"""
Reading depreciation out of a DART filing's notes, against real 054950.KQ reports.

The fixture is four actual annual reports, trimmed to their notes sections. Each
covers a shape that broke a draft of this extractor:

- 2025 tags the cell `ifrs-full_DepreciationAndAmortisationExpense`, with its
  scale in ADECIMAL and its period and basis in ACONTEXT.
- 2024 and 2016 publish the same note as an UNTAGGED table, so the only handle is
  the Korean label.
- 2013 has no such note at all, which must read as None rather than as zero.

Both the consolidated and the separate notes are kept in every fixture document,
because they print different numbers - JVM's FY2025 separate D&A is 3,658,163
thousand against 4,661,683 consolidated. A fixture with one of them could not
tell a correct extractor from one that takes whichever it finds first.

The unit assertions matter as much as the values: these notes are printed in
thousands, and a version that returned the printed number put EBITDA 0.01% above
EBIT instead of 14%, which looks plausible enough to ship.
"""

import json
import zipfile
from datetime import date
from io import BytesIO
from pathlib import Path

import httpx
import pytest
import respx

from app.services.dart_client import DARTClient, DARTError
from app.services.dart_mapping import apply_depreciation, apply_interest
from app.services.dart_notes import (
    FINANCE_NOTE_HEADING,
    FINANCE_NOTE_WINDOW,
    INTEREST_EXPENSE_CODE,
    Interest,
    _consolidated_section,
    _from_xbrl,
    _note_region,
    depreciation_and_amortisation,
    interest,
    read_notes,
)

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "dart_jvm_notes_054950.json").read_text())


def document(year: int) -> str:
    return FIXTURE["documents"][str(year)]


# Every one of these was confirmed twice: once from its own filing's 당기 column,
# and once from the following year's filing, which reprints it as 전기.
CONSOLIDATED_DA = {2016: 6_299_617_000, 2024: 4_516_706_000, 2025: 4_661_683_000}


class TestExtraction:
    @pytest.mark.parametrize("year, expected", sorted(CONSOLIDATED_DA.items()))
    def test_reads_consolidated_depreciation(self, year, expected):
        assert depreciation_and_amortisation(document(year)) == expected

    def test_returns_none_when_the_filing_has_no_such_note(self):
        # FY2013 predates the note. None, not 0 - a zero would claim this company
        # depreciated nothing that year and would silently equate EBITDA to EBIT.
        assert depreciation_and_amortisation(document(2013)) is None

    def test_scales_out_of_the_notes_thousands(self):
        # The FY2024 note prints 4,516,706 under "(단위 : 천원)".
        assert "4,516,706" in document(2024)
        assert depreciation_and_amortisation(document(2024)) == 4_516_706_000

    def test_prefers_consolidated_over_separate_accounts(self):
        # Both figures are present in the FY2025 document; the separate-accounts
        # one is 3,658,163 thousand and must not be what comes back.
        assert "3,658,163" in document(2025)
        assert depreciation_and_amortisation(document(2025)) == 4_661_683_000

    def test_ignores_the_prior_year_column(self):
        # The FY2025 note prints FY2024's 4,516,706 beside its own figure.
        assert "4,516,706" in document(2025)
        assert depreciation_and_amortisation(document(2025)) != 4_516_706_000

    def test_survives_a_document_that_is_not_a_filing(self):
        assert depreciation_and_amortisation("") is None
        assert depreciation_and_amortisation("<DOCUMENT>nothing here</DOCUMENT>") is None


class TestApplyDepreciation:
    """`apply_depreciation` is what turns the extracted figure into FMP's shape."""

    def test_sets_depreciation_and_the_ebitda_it_unlocks(self):
        # JVM FY2025 as stored: operating income 33,276,260,919 on revenue
        # 173,129,219,712. EBIT + disclosed D&A is the ~37.94bn the filing implies.
        payload = {"revenue": 173_129_219_712, "operatingIncome": 33_276_260_919}
        out = apply_depreciation(payload, 4_661_683_000)

        assert out["depreciationAndAmortization"] == 4_661_683_000
        assert out["ebitda"] == 37_937_943_919
        assert out["ebitdaratio"] == pytest.approx(0.2191, abs=1e-4)

    def test_leaves_the_payload_alone_when_there_is_no_figure(self):
        # Unknown depreciation must not become zero, which would assert EBITDA
        # equals EBIT and be indistinguishable from a real answer downstream.
        payload = {"revenue": 100, "operatingIncome": 10}
        out = apply_depreciation(payload, None)

        assert "depreciationAndAmortization" not in out
        assert "ebitda" not in out

    def test_sets_depreciation_without_ebitda_on_a_cash_flow_statement(self):
        # Cash flow payloads carry no operating income. D&A still belongs on them:
        # consolidated analysis reads it from there, not from the income statement.
        out = apply_depreciation({"netIncome": 5}, 4_661_683_000)

        assert out["depreciationAndAmortization"] == 4_661_683_000
        assert "ebitda" not in out

    def test_skips_the_margin_when_revenue_is_zero(self):
        out = apply_depreciation({"revenue": 0, "operatingIncome": -100}, 50)

        assert out["ebitda"] == -50
        assert "ebitdaratio" not in out


class TestParsesThroughToTheModel:
    """
    The whole composition, on real rows: statement -> mapping -> note -> model.

    This is the assertion that matters most, for the same reason it is in
    `test_dart_mapping`: a payload that fails `fmp_parsing`'s required-field gate
    is DROPPED by ingestion with a log line, not raised. A depreciation figure
    that broke the gate would silently cost the whole statement, not one column.
    """

    def test_income_statement_carries_depreciation_and_ebitda(self):
        from app.services.dart_mapping import to_income_statement
        from app.services.fmp_parsing import parse_income_statement

        statements = json.loads(
            (Path(__file__).parent / "fixtures" / "dart_jvm_054950.json").read_text()
        )
        payload = to_income_statement(statements["years"]["2024"], date(2024, 12, 31), 11_517_968)
        payload = apply_depreciation(payload, CONSOLIDATED_DA[2024])
        parsed = parse_income_statement(payload, company_id=1, period="annual")

        assert parsed is not None
        assert parsed.depreciation_and_amortization == 4_516_706_000
        assert parsed.ebitda == parsed.operating_income + 4_516_706_000

    def test_cash_flow_statement_carries_depreciation(self):
        from app.services.dart_mapping import to_cash_flow_statement
        from app.services.fmp_parsing import parse_cash_flow_statement

        statements = json.loads(
            (Path(__file__).parent / "fixtures" / "dart_jvm_054950.json").read_text()
        )
        payload = to_cash_flow_statement(statements["years"]["2024"], date(2024, 12, 31))
        payload = apply_depreciation(payload, CONSOLIDATED_DA[2024])
        parsed = parse_cash_flow_statement(payload, company_id=1, period="annual")

        assert parsed is not None
        assert parsed.depreciation_and_amortization == 4_516_706_000


class TestFetchingTheDocument:
    """
    Selecting the right member out of DART's ZIP.

    Worth its own tests because getting this wrong is INVISIBLE: a filing whose
    document cannot be read loses its depreciation and nothing else, so the year
    simply comes back without D&A alongside ten that worked.
    """

    @staticmethod
    def _archive(*members: tuple[str, str]) -> bytes:
        buffer = BytesIO()
        with zipfile.ZipFile(buffer, "w") as zf:
            for name, content in members:
                zf.writestr(name, content.encode("utf-8"))
        return buffer.getvalue()

    def _client(self, tmp_path):
        return DARTClient("test-key", cache_path=tmp_path / "corpcode.zip")

    def _mock(self, receipt: str, content: bytes):
        return respx.get("https://opendart.fss.or.kr/api/document.xml").mock(
            return_value=httpx.Response(200, content=content)
        )

    @respx.mock
    async def test_reads_the_main_document(self, tmp_path):
        content = self._archive(("20250321001593.xml", "<DOC>main</DOC>"))
        self._mock("20250321001593", content)
        async with self._client(tmp_path) as dart:
            assert await dart._fetch_document("20250321001593") == "<DOC>main</DOC>"

    @respx.mock
    async def test_reads_a_correction_whose_member_has_a_leading_slash(self, tmp_path):
        # JVM's amended FY2015 report is served as "/20160512003744.xml". Matching
        # the name exactly dropped every [기재정정] year on the floor.
        content = self._archive(("/20160512003744.xml", "<DOC>amended</DOC>"))
        self._mock("20160512003744", content)
        async with self._client(tmp_path) as dart:
            assert await dart._fetch_document("20160512003744") == "<DOC>amended</DOC>"

    @respx.mock
    async def test_ignores_the_auditors_attachments(self, tmp_path):
        # The _00760/_00761 members are the auditor's own files and repeat the
        # note on a different basis, so taking the first member is not safe.
        content = self._archive(
            ("20250321001593_00760.xml", "<DOC>attachment</DOC>"),
            ("20250321001593.xml", "<DOC>main</DOC>"),
        )
        self._mock("20250321001593", content)
        async with self._client(tmp_path) as dart:
            assert await dart._fetch_document("20250321001593") == "<DOC>main</DOC>"

    @respx.mock
    async def test_raises_when_dart_serves_an_error_instead_of_a_zip(self, tmp_path):
        self._mock("20250321001593", b'<result><status>020</status></result>')
        async with self._client(tmp_path) as dart:
            with pytest.raises(DARTError, match="served no document"):
                await dart._fetch_document("20250321001593")


# ------------------------------------------------------------------ interest
#
# The statement API has finance costs and finance income, which hold exchange
# losses and gains as well as interest; interest itself is in the finance note.
# This fixture trims three real annual reports to that note, consolidated and
# separate: 2025 tags its cells, 2021 and 2024 print untagged tables.

FINANCE_FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "dart_jvm_finance_notes_054950.json").read_text())

# (expense, income) in won, each confirmed twice: from its own filing's 당기
# column and from the next filing's reprint of it as 전기. FY2025's are the
# tagged cells, and match note 26 of its audit report.
CONSOLIDATED_INTEREST = {
    2021: (169_326_000, 966_049_000),
    2024: (1_461_733_000, 4_227_367_000),
    2025: (951_201_000, 3_944_173_000),
}


def finance_document(year: int) -> str:
    return FINANCE_FIXTURE["documents"][str(year)]


class TestInterest:
    @pytest.mark.parametrize("year, expected", sorted(CONSOLIDATED_INTEREST.items()))
    def test_reads_consolidated_interest(self, year, expected):
        assert interest(finance_document(year)) == Interest(*expected)

    def test_is_not_the_finance_cost_total(self):
        # What the income statement says, and what used to be stored as interest:
        # FY2025's 3,001,213 thousand of finance costs is 951,201 of interest plus
        # 2,047,000 of exchange-translation losses.
        assert "3,001,213" in finance_document(2025)
        assert interest(finance_document(2025)).expense == 951_201_000

    def test_reads_the_tagged_cells_first(self):
        # FY2025 tags them; the untagged route would find the same figure, so
        # check the tag itself is what answered.
        region, _ = _note_region(_consolidated_section(finance_document(2025)), FINANCE_NOTE_HEADING, FINANCE_NOTE_WINDOW)
        assert _from_xbrl(region, INTEREST_EXPENSE_CODE) == 951_201_000

    def test_prefers_consolidated_over_separate_accounts(self):
        # JVM Europe's borrowing is the difference: the separate accounts show
        # 784,878 thousand of interest expense for FY2024.
        assert "784,878" in finance_document(2024)
        assert interest(finance_document(2024)).expense == 1_461_733_000

    def test_ignores_the_prior_year_column(self):
        # The FY2024 note prints FY2023's 1,266,478 beside its own figure.
        assert "1,266,478" in finance_document(2024)
        assert interest(finance_document(2024)).expense != 1_266_478_000

    def test_a_filing_without_the_note_says_nothing(self):
        # FY2013's trimmed filing, from the depreciation fixture, has no finance note.
        assert interest(document(2013)) == Interest()
        assert interest("") == Interest()

    def test_lease_and_pension_interest_lines_are_not_interest_expense(self):
        note = (
            '<TITLE>3. 연결재무제표 주석</TITLE>금융수익 및 금융비용 (단위 : 천원)'
            "<TABLE><TR><TD>리스부채이자비용</TD><TD>64,683</TD></TR>"
            "<TR><TD>순이자비용</TD><TD>11,000</TD></TR>"
            "<TR><TD>이자비용</TD><TD>951,201</TD><TD>1,461,733</TD></TR></TABLE>"
        )
        assert interest(note).expense == 951_201_000

    def test_read_notes_carries_both_figures(self):
        assert read_notes(finance_document(2024)).interest.expense == 1_461_733_000


class TestApplyInterest:
    def test_sets_interest_from_the_note(self):
        out = apply_interest({"operatingIncome": 33_276_260_919}, Interest(951_201_000, 3_944_173_000))
        assert (out["interestExpense"], out["interestIncome"]) == (951_201_000, 3_944_173_000)

    def test_an_itemised_statement_line_wins(self):
        # The face of the statement and the note are the same figure; the
        # statement was mapped first and stays.
        out = apply_interest({"interestExpense": 900}, Interest(951_201_000, None))
        assert out["interestExpense"] == 900

    def test_unknown_interest_stays_unknown(self):
        # No note, or a quarter: NULL, never zero and never the finance-cost total.
        assert "interestExpense" not in apply_interest({"revenue": 1}, None)
        assert "interestExpense" not in apply_interest({"revenue": 1}, Interest())

    def test_survives_the_real_parser(self):
        from app.services.dart_mapping import to_income_statement
        from app.services.fmp_parsing import parse_income_statement

        statements = json.loads((Path(__file__).parent / "fixtures" / "dart_jvm_054950.json").read_text())
        payload = to_income_statement(statements["years"]["2024"], date(2024, 12, 31), 11_517_968)
        payload = apply_interest(payload, Interest(*CONSOLIDATED_INTEREST[2024]))
        parsed = parse_income_statement(payload, company_id=1, period="annual")

        assert parsed is not None
        assert parsed.interest_expense == 1_461_733_000
