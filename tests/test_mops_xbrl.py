"""
Reading MOPS reports: both shapes MOPS serves, reduced to the same facts.

The documents here are cut down by hand from real ones - the concept names,
context ids and figures are QNAP's (7805) FY2025 report and TSMC's (2330)
FY2014 one - so the parser is checked against the markup MOPS actually emits.
"""

from datetime import date

import pytest

from app.services.mops_xbrl import _numeral, authorisation_date, canonical_concept, inline_value, is_inline, parse

INLINE = """<html xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"><body>
<ix:header><ix:resources>
<xbrli:context id="AsOf20251231">
  <xbrli:entity><xbrli:identifier scheme="http://www.twse.com.tw">7805</xbrli:identifier></xbrli:entity>
  <xbrli:period><xbrli:instant>2025-12-31</xbrli:instant></xbrli:period>
</xbrli:context>
<xbrli:context id="From20250101To20251231">
  <xbrli:entity><xbrli:identifier scheme="http://www.twse.com.tw">7805</xbrli:identifier></xbrli:entity>
  <xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-12-31</xbrli:endDate></xbrli:period>
</xbrli:context>
<xbrli:context id="From20250101To20251231_OrdinaryShareMember">
  <xbrli:entity><xbrli:identifier scheme="http://www.twse.com.tw">7805</xbrli:identifier></xbrli:entity>
  <xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-12-31</xbrli:endDate></xbrli:period>
  <xbrli:scenario><xbrldi:explicitMember dimension="ifrs-full:ComponentsOfEquityAxis">tifrs-es:OrdinaryShareMember</xbrldi:explicitMember></xbrli:scenario>
</xbrli:context>
</ix:resources></ix:header>
<table><tr><td>1100</td><td class="amt"><pre><ix:nonFraction name="ifrs-full:CashAndCashEquivalents" contextRef="AsOf20251231" format="ixt:numdotdecimal" scale="3" decimals="-3" unitRef="TWD">2,946,334</ix:nonFraction> </pre></td></tr>
<tr><td>4000</td><td><ix:nonFraction name="ifrs-full:Revenue" contextRef="From20250101To20251231" format="ixt:numdotdecimal" scale="3" decimals="-3" unitRef="TWD">6,248,964</ix:nonFraction></td></tr>
<tr><td>B02700</td><td><ix:nonFraction name="ifrs-full:PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities" contextRef="From20250101To20251231" format="ixt:numdotdecimal" scale="3" sign="-" decimals="-3" unitRef="TWD">316,318</ix:nonFraction></td></tr>
<tr><td>9850</td><td><ix:nonFraction name="ifrs-full:DilutedEarningsLossPerShare" contextRef="From20250101To20251231" format="ixt:numdotdecimal" scale="0" decimals="2" unitRef="TWD_per_shares">44.25</ix:nonFraction></td></tr>
<tr><td>8200</td><td><ix:nonFraction name="ifrs-full:ProfitLoss" contextRef="From20250101To20251231_OrdinaryShareMember" format="ixt:numdotdecimal" scale="3" decimals="-3" unitRef="TWD">0</ix:nonFraction></td></tr>
<tr><td>8200</td><td><ix:nonFraction name="ifrs-full:ProfitLoss" contextRef="From20250101To20251231" format="ixt:numdotdecimal" scale="3" decimals="-3" unitRef="TWD">1,352,380</ix:nonFraction></td></tr>
</table>
<ix:nonNumeric name="tifrs-notes:DateAndProceduresOfAuthorisationForIssueOfFinancialStatements" contextRef="From20250101To20251231" escape="true"><p>本合併財務報告已於民國一一五年三月九日經董事會通過發布。</p></ix:nonNumeric>
</body></html>"""

PLAIN = """<?xml version="1.0" encoding="UTF-8"?>
<xbrl xmlns="http://www.xbrl.org/2003/instance" xmlns:ifrs="http://xbrl.iasb.org/taxonomy/2010-04-30/ifrs">
<context id="AsOf20141231"><entity><identifier scheme="http://www.twse.com.tw">2330</identifier></entity>
  <period><instant>2014-12-31</instant></period></context>
<context id="From20140101To20141231"><entity><identifier scheme="http://www.twse.com.tw">2330</identifier></entity>
  <period><startDate>2014-01-01</startDate><endDate>2014-12-31</endDate></period></context>
<context id="From20140101To20141231_UnappropriatedRetainedEarningsAccumulatedDeficitMember"><entity><identifier scheme="http://www.twse.com.tw">2330</identifier></entity>
  <period><startDate>2014-01-01</startDate><endDate>2014-12-31</endDate></period>
  <scenario><xbrldi:explicitMember dimension="ifrs:ComponentsOfEquityAxis">tifrs-es:UnappropriatedRetainedEarningsAccumulatedDeficitMember</xbrldi:explicitMember></scenario></context>
<ifrs:CashAndCashEquivalents contextRef="AsOf20141231" decimals="-3" unitRef="TWD">358449029000</ifrs:CashAndCashEquivalents>
<tifrs-bsci-ci:OperatingRevenue contextRef="From20140101To20141231" decimals="-3" unitRef="TWD">762806465000</tifrs-bsci-ci:OperatingRevenue>
<ifrs:ProfitLoss contextRef="From20140101To20141231_UnappropriatedRetainedEarningsAccumulatedDeficitMember" decimals="-3" unitRef="TWD">263898794000</ifrs:ProfitLoss>
<ifrs:ProfitLoss contextRef="From20140101To20141231" decimals="-3" unitRef="TWD">263780869000</ifrs:ProfitLoss>
<tifrs-SCF:AcquisitionOfPropertyPlantAndEquipment contextRef="From20140101To20141231" decimals="-3" unitRef="TWD">-288540028000</tifrs-SCF:AcquisitionOfPropertyPlantAndEquipment>
<ifrs:BasicEarningsLossPerShare contextRef="From20140101To20141231" decimals="2" unitRef="TWD">10.18</ifrs:BasicEarningsLossPerShare>
<tifrs-notes:CPAFirm contextRef="AsOf20141231">Deloitte</tifrs-notes:CPAFirm>
<tifrs-notes:DateAndProceduresOfAuthorisationForIssueOfFinancialStatements contextRef="From20140101To20141231"><![CDATA[二、通過財務報告之日期及程序
　　　　本合併財務報告業已於104年2月10日經本公司董事會核准並通過發
　　布。
]]></tifrs-notes:DateAndProceduresOfAuthorisationForIssueOfFinancialStatements>
</xbrl>"""

YEAR_2025 = (date(2025, 1, 1), date(2025, 12, 31))
END_2025 = (None, date(2025, 12, 31))
YEAR_2014 = (date(2014, 1, 1), date(2014, 12, 31))
END_2014 = (None, date(2014, 12, 31))


class TestCanonicalConcept:
    def test_the_2010_prefix_is_the_same_taxonomy(self):
        """Every pre-2019 filing writes `ifrs:`; from 2019 it is `ifrs-full:`."""
        assert canonical_concept("ifrs:Revenue") == canonical_concept("ifrs-full:Revenue") == "ifrs-full:revenue"

    def test_capitalisation_drift_is_absorbed(self):
        """Taiwan's extensions spell the same line two ways across vintages."""
        assert canonical_concept("tifrs-bsci-ci:LongTermLiabilitiesCurrentPortion") == canonical_concept(
            "tifrs-bsci-ci:LongtermLiabilitiesCurrentPortion"
        )

    def test_taiwanese_prefixes_stay_distinct_from_ifrs(self):
        """tifrs-SCF:ProfitLossBeforeTax is the cash flow's line, not the income statement's."""
        assert canonical_concept("tifrs-SCF:ProfitLossBeforeTax") != canonical_concept("ifrs-full:ProfitLossBeforeTax")


class TestInlineValue:
    def test_scale_three_means_thousands(self):
        assert inline_value("2,946,334", "ixt:numdotdecimal", "3") == 2_946_334_000

    def test_the_sign_is_an_attribute_never_text(self):
        """Inline XBRL prints 316,318 and marks it negative with sign="-"."""
        assert inline_value("316,318", "ixt:numdotdecimal", "3", "-") == -316_318_000

    def test_per_share_figures_keep_their_decimals(self):
        assert inline_value("44.25", "ixt:numdotdecimal", "0") == pytest.approx(44.25)

    @pytest.mark.parametrize("text", ["-", "—", ""])
    def test_a_dash_is_zero(self, text):
        assert inline_value(text, "ixt:numdotdecimal", "3") == 0

    def test_unreadable_text_is_skipped_rather_than_guessed(self):
        assert inline_value("n/a", "ixt:numdotdecimal", "3") is None


class TestParse:
    def test_recognises_which_shape_it_was_given(self):
        assert is_inline(INLINE)
        assert not is_inline(PLAIN)

    def test_inline_report(self):
        filing = parse(INLINE)
        assert filing.get(END_2025)["ifrs-full:cashandcashequivalents"] == 2_946_334_000
        year = filing.get(YEAR_2025)
        assert year["ifrs-full:revenue"] == 6_248_964_000
        assert year["ifrs-full:purchaseofpropertyplantandequipmentclassifiedasinvestingactivities"] == -316_318_000
        assert year["ifrs-full:dilutedearningslosspershare"] == pytest.approx(44.25)

    def test_plain_instance(self):
        filing = parse(PLAIN)
        assert filing.get(END_2014)["ifrs-full:cashandcashequivalents"] == 358_449_029_000
        year = filing.get(YEAR_2014)
        assert year["tifrs-bsci-ci:operatingrevenue"] == 762_806_465_000
        assert year["tifrs-scf:acquisitionofpropertyplantandequipment"] == -288_540_028_000
        assert year["ifrs-full:basicearningslosspershare"] == pytest.approx(10.18)

    @pytest.mark.parametrize("document,period,expected", [(INLINE, YEAR_2025, 1_352_380_000), (PLAIN, YEAR_2014, 263_780_869_000)])
    def test_a_dimensional_breakdown_never_stands_in_for_the_headline(self, document, period, expected):
        """
        Both documents tag ProfitLoss twice: once for the company, once for one
        column of the equity statement - listed FIRST, so a parser that ignored
        dimensions and kept the first figure would store the column's.
        """
        assert parse(document).get(period)["ifrs-full:profitloss"] == expected

    def test_text_facts_are_not_figures(self):
        assert not any("cpafirm" in concept for facts in parse(PLAIN).facts.values() for concept in facts)


class TestAuthorisationDate:
    """When the board approved the statements - the date their EPS is restated up to."""

    def test_inline_writes_the_year_in_chinese_numerals(self):
        """QNAP's FY2025 report: 民國一一五年三月九日 is 9 March 2026."""
        assert parse(INLINE).authorised == date(2026, 3, 9)

    def test_plain_instances_write_it_in_digits(self):
        """TSMC's FY2014 report: 104年2月10日 is 10 February 2015."""
        assert parse(PLAIN).authorised == date(2015, 2, 10)

    def test_a_report_without_the_note_has_none(self):
        assert authorisation_date("<xbrl></xbrl>") is None

    def test_a_note_without_a_date_has_none(self):
        note = (
            '<tifrs-notes:DateAndProceduresOfAuthorisationForIssueOfFinancialStatements contextRef="x">'
            "經董事會通過發布</tifrs-notes:DateAndProceduresOfAuthorisationForIssueOfFinancialStatements>"
        )
        assert authorisation_date(note) is None

    @pytest.mark.parametrize(
        "text,number",
        [("一一五", 115), ("一百一十五", 115), ("二十五", 25), ("十", 10), ("十一", 11), ("三十一", 31), ("１１５", 115), ("104", 104)],
    )
    def test_numerals(self, text, number):
        assert _numeral(text) == number
