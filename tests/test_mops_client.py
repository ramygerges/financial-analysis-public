"""
MOPS provider: QNAP (7805.TWO) checked against its own filed figures.

QNAP is a demanding subject on purpose. It went public late in 2024, so it has
no report at all for FY2022, Q1 2024 or Q3 2024 - those periods exist only as
comparatives inside later reports - and it cut its share capital by 78% during
2024. Every rule in the provider about where a period's figures may come from
is exercised by it.

The fixture is QNAP's ten real reports as MOPS served them, trimmed to the
concepts `mops_mapping` reads (scratch: build_fixture over `.cache/mops/7805`).
Expected figures are the reports' own, quoted in the comments; derived ones are
worked from them.
"""

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pytest

from app.services import mops_mapping
from app.services.fmp_parsing import parse_balance_sheet
from app.services.ingest_diagnostics import find_shortfalls
from app.services.mops_client import MOPSClient, MOPSError, difference, filing_deadline, mops_code, par_value
from app.services.mops_xbrl import Filing, canonical_concept

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "mops_7805.json").read_text())
TODAY = date(2026, 11, 22)


def _period(key: str):
    if "/" in key:
        start, end = key.split("/")
        return (date.fromisoformat(start), date.fromisoformat(end))
    return (None, date.fromisoformat(key))


REPORTS = {
    (int(name[:4]), int(name[-1])): Filing({_period(key): facts for key, facts in periods.items()})
    for name, periods in FIXTURE["reports"].items()
}


@dataclass
class _History:
    name: str | None


class FakePrices:
    """
    Yahoo, as far as the provider uses it. QNAP's Yahoo history starts in 2025.

    No splits unless a test gives some, so the figures are the reports' own.
    """

    def __init__(self, split_history=()):
        self.asked = []
        self.split_history = split_history if isinstance(split_history, Exception) else tuple(split_history)

    async def close_on_or_before(self, symbol, when):
        self.asked.append((symbol, when))
        return 600.0 if when >= date(2025, 1, 2) else None

    async def splits(self, symbol):
        if isinstance(self.split_history, Exception):
            raise self.split_history
        return self.split_history

    async def price_history(self, symbol):
        return _History("QNAP Systems, Inc.")

    async def aclose(self):
        pass


REGISTER_ROW = {
    "SecuritiesCompanyCode": "7805",
    "CompanyName": "威聯通科技股份有限公司",
    "Symbol": "QNAP",
    "SecuritiesIndustryCode": "36",
    "ParValueOfCommonStock": "新台幣                 10.0000元",
}


def _client(tmp_path, monkeypatch, prices=None, reports=REPORTS):
    mops = MOPSClient(price_client=prices or FakePrices(), cache_dir=tmp_path, today=TODAY)
    mops.requested = []

    async def fake_filing(code, year, season):
        mops.requested.append((year, season))
        return reports.get((year, season))

    async def fake_register(url):
        return {"7805": REGISTER_ROW} if "tpex" in url and url.endswith("_O") else {}

    monkeypatch.setattr(mops, "_filing_uncached", fake_filing)
    monkeypatch.setattr(mops, "_register", fake_register)
    return mops


@pytest.fixture
async def client(tmp_path, monkeypatch):
    mops = _client(tmp_path, monkeypatch)
    yield mops
    await mops.aclose()


def by_date(rows):
    return {row["date"]: row for row in rows}


class TestAnnual:
    async def test_every_year_with_figures_is_returned(self, client):
        incomes = by_date(await client.get_income_statements("7805.TWO", "annual"))
        assert sorted(incomes) == ["2022-12-31", "2023-12-31", "2024-12-31", "2025-12-31"]

    async def test_fy2025_is_the_report_s_own_figures(self, client):
        fy2025 = by_date(await client.get_income_statements("7805.TWO", "annual"))["2025-12-31"]
        assert fy2025["revenue"] == 6_248_964_000
        assert fy2025["costOfRevenue"] == 2_709_824_000
        assert fy2025["grossProfit"] == 3_539_140_000
        assert fy2025["operatingIncome"] == 1_383_125_000
        assert fy2025["incomeBeforeTax"] == 1_581_293_000
        assert fy2025["netIncome"] == 1_352_380_000
        assert fy2025["epsdiluted"] == 44.25
        assert fy2025["researchAndDevelopmentExpenses"] == 940_648_000
        # Selling 923,873 + administrative 274,477.
        assert fy2025["sellingGeneralAndAdministrativeExpenses"] == 1_198_350_000
        assert fy2025["reportedCurrency"] == "TWD"

    async def test_fy2022_comes_from_the_fy2023_report(self, client):
        """QNAP filed no FY2022 report; its FY2023 one carries FY2022 beside it."""
        fy2022 = by_date(await client.get_income_statements("7805.TWO", "annual"))["2022-12-31"]
        assert fy2022["revenue"] == 5_651_799_000
        assert fy2022["netIncome"] == 430_192_000

    async def test_a_year_s_own_report_beats_a_later_comparative(self, client):
        """
        FY2024's operating cash flow is 1,359,072k in its own report and
        1,358,979k as restated beside FY2025. The own report is the figure as
        originally filed, which is what every other source stores.
        """
        fy2024 = by_date(await client.get_cash_flow_statements("7805.TWO", "annual"))["2024-12-31"]
        assert fy2024["operatingCashFlow"] == 1_359_072_000

    async def test_depreciation_is_itemised_so_ebitda_is_filled(self, client):
        """Depreciation 136,376k + amortisation 27,977k, from the cash flow statement."""
        fy2025 = by_date(await client.get_income_statements("7805.TWO", "annual"))["2025-12-31"]
        assert fy2025["depreciationAndAmortization"] == 164_353_000
        assert fy2025["ebitda"] == 1_383_125_000 + 164_353_000

    async def test_cash_flow_net_income_is_after_tax(self, client):
        """The statement starts from profit BEFORE tax (1,581,293k); FMP's field is net income."""
        fy2025 = by_date(await client.get_cash_flow_statements("7805.TWO", "annual"))["2025-12-31"]
        assert fy2025["netIncome"] == 1_352_380_000
        assert fy2025["depreciationAndAmortization"] == 164_353_000
        # PP&E 316,318k + intangibles 17,436k, as one negative figure.
        assert fy2025["capitalExpenditure"] == -333_754_000
        assert fy2025["freeCashFlow"] == 1_001_841_000 - 333_754_000
        assert fy2025["dividendsPaid"] == -1_200_204_000

    async def test_opening_and_closing_cash_come_from_the_balance_sheets(self, client):
        fy2025 = by_date(await client.get_cash_flow_statements("7805.TWO", "annual"))["2025-12-31"]
        assert fy2025["cashAtBeginningOfPeriod"] == 1_367_185_000
        assert fy2025["cashAtEndOfPeriod"] == 2_946_334_000

    async def test_balance_sheet_lines(self, client):
        fy2025 = by_date(await client.get_balance_sheets("7805.TWO", "annual"))["2025-12-31"]
        assert fy2025["totalAssets"] == 9_864_424_000
        assert fy2025["totalStockholdersEquity"] == 7_889_592_000
        assert fy2025["cashAndCashEquivalents"] == 2_946_334_000
        # FVTPL 116,999k + other current financial assets (time deposits) 263,392k.
        assert fy2025["shortTermInvestments"] == 380_391_000
        # Trade receivables 715,053k + from related parties 52,197k.
        assert fy2025["netReceivables"] == 767_250_000
        # Short-term borrowings 201,000k + leases 22,992k current and 36,262k non-current.
        assert fy2025["totalDebt"] == 201_000_000 + 22_992_000 + 36_262_000
        assert fy2025["commonStock"] == 331_251_000

    async def test_every_balance_sheet_reconciles(self, client):
        sheets = [
            parse_balance_sheet(raw, 0, "annual", None)
            for raw in await client.get_balance_sheets("7805.TWO", "annual")
        ]
        assert all(sheets)
        assert find_shortfalls(sheets) == []

    async def test_shares_are_the_period_end_count(self, client):
        """
        Capital over the NT$10 par. FY2024's EPS rests on ~67.6M weighted shares
        because the capital was cut mid-year; 30.0M were outstanding at the year
        end, which is what market cap needs.
        """
        incomes = by_date(await client.get_income_statements("7805.TWO", "annual"))
        assert incomes["2025-12-31"]["weightedAverageShsOutDil"] == 33_125_100
        assert incomes["2024-12-31"]["weightedAverageShsOutDil"] == 30_005_100
        assert incomes["2023-12-31"]["weightedAverageShsOutDil"] == 139_086_000 - 331

    async def test_discovery_stops_once_past_the_first_report(self, client):
        """
        FY2023 is QNAP's first annual report. Walking back four years at a time,
        the batch after it finds nothing, and nothing older is asked for - a
        decade of empty requests otherwise, on every ingest.
        """
        await client.get_income_statements("7805.TWO", "annual")
        asked = sorted(year for year, season in client.requested if season == 4)
        assert asked == [2019, 2020, 2021, 2022, 2023, 2024, 2025, 2026]

    async def test_concurrent_statements_share_one_set_of_reports(self, client):
        """Ingestion gathers all four at once; they must not each fetch the reports."""
        import asyncio

        await asyncio.gather(
            client.get_income_statements("7805.TWO", "annual"),
            client.get_balance_sheets("7805.TWO", "annual"),
            client.get_cash_flow_statements("7805.TWO", "annual"),
            client.get_key_metrics("7805.TWO", "annual"),
        )
        assert len(client.requested) == len(set(client.requested))


class TestQuarterly:
    async def test_a_printed_quarter_is_read_directly(self, client):
        q3 = by_date(await client.get_income_statements("7805.TWO", "quarter"))["2026-09-30"]
        assert q3["revenue"] == 1_758_825_000
        assert q3["netIncome"] == 292_475_000

    async def test_q4_is_the_year_less_nine_months(self, client):
        """6,248,964k for FY2025 less 4,596,426k for its first nine months."""
        q4 = by_date(await client.get_income_statements("7805.TWO", "quarter"))["2025-12-31"]
        assert q4["revenue"] == 6_248_964_000 - 4_596_426_000
        # EPS likewise - 44.25 less 30.64 - and to the cent, not 13.609999...
        assert q4["epsdiluted"] == 13.61

    async def test_a_half_year_is_never_stored_as_a_quarter(self, client):
        """
        With no Q3 2024 report, a third-party feed stored H2 2024 (2.95B) as
        "Q4 2024". Here Q3 2024 comes from the 2025 Q3 report's comparative, so
        Q4 is a real quarter, and the four add up to the year.
        """
        incomes = by_date(await client.get_income_statements("7805.TWO", "quarter"))
        quarters = [incomes[f"2024-{end}"]["revenue"] for end in ("03-31", "06-30", "09-30", "12-31")]
        assert incomes["2024-12-31"]["revenue"] == 1_574_699_000
        assert sum(quarters) == 5_906_620_000

    async def test_missing_reports_are_filled_from_the_next_year_s_comparatives(self, client):
        incomes = by_date(await client.get_income_statements("7805.TWO", "quarter"))
        assert (2024, 1) not in REPORTS and (2024, 3) not in REPORTS
        assert incomes["2024-03-31"]["revenue"] == 1_540_334_000
        assert incomes["2024-09-30"]["revenue"] == 1_376_989_000

    async def test_a_quarter_that_cannot_be_isolated_is_left_out(self, client):
        """
        2023 survives only as H1 (beside H1 2024) and the full year. There is no
        Q1 2023 to take from H1, so no 2023 quarter is invented - though the
        balance sheet at 30 June 2023 is a snapshot and is kept.
        """
        incomes = by_date(await client.get_income_statements("7805.TWO", "quarter"))
        balances = by_date(await client.get_balance_sheets("7805.TWO", "quarter"))
        assert not [when for when in incomes if when.startswith("2023")]
        assert "2023-06-30" in balances

    async def test_cash_flow_is_differenced_from_year_to_date(self, client):
        """The Q2 report's cash flow is six months; Q2 is that less Q1."""
        flows = by_date(await client.get_cash_flow_statements("7805.TWO", "quarter"))
        q2 = flows["2026-06-30"]
        assert q2["operatingCashFlow"] == 53_639_000
        assert q2["cashAtBeginningOfPeriod"] == flows["2026-03-31"]["cashAtEndOfPeriod"] == 1_460_463_000

    async def test_quarters_carry_depreciation(self, client):
        q2 = by_date(await client.get_income_statements("7805.TWO", "quarter"))["2026-06-30"]
        assert q2["depreciationAndAmortization"] == 38_164_000
        assert q2["ebitda"] == q2["operatingIncome"] + 38_164_000

    async def test_nothing_is_dated_after_today(self, client):
        balances = await client.get_balance_sheets("7805.TWO", "quarter")
        assert max(row["date"] for row in balances) == "2026-09-30"


class TestKeyMetrics:
    async def test_market_cap_is_the_close_times_period_end_shares(self, client):
        metrics = by_date(await client.get_key_metrics("7805.TWO", "annual"))
        assert metrics["2025-12-31"]["marketCap"] == pytest.approx(600.0 * 33_125_100)
        assert ("7805.TWO", date(2025, 12, 31)) in client._prices.asked

    async def test_years_before_the_price_history_have_no_market_cap(self, client):
        metrics = by_date(await client.get_key_metrics("7805.TWO", "annual"))
        assert metrics["2024-12-31"].get("marketCap") is None

    async def test_quarterly_metrics_are_quarterly(self, client):
        metrics = await client.get_key_metrics("7805.TWO", "quarter")
        assert "2026-09-30" in by_date(metrics)


# QNAP's stock dividend of two shares per ten, as Yahoo records it: a 1200:1000
# split going ex on 24 August 2026.
STOCK_DIVIDEND = ((date(2026, 8, 24), 1.2),)


@pytest.fixture
async def restated(tmp_path, monkeypatch):
    """The same reports, with Yahoo knowing of the 2026 stock dividend."""
    mops = _client(tmp_path, monkeypatch, FakePrices(STOCK_DIVIDEND))
    yield mops
    await mops.aclose()


class TestRestatedForSplits:
    """
    Everything before the stock dividend in today's shares, as FMP and Yahoo
    report it - Yahoo's FY2025 EPS for QNAP is 36.87, the 44.25 filed over 1.2.
    """

    async def test_a_count_before_the_split_is_in_today_s_shares(self, restated):
        fy2025 = by_date(await restated.get_income_statements("7805.TWO", "annual"))["2025-12-31"]
        assert fy2025["weightedAverageShsOutDil"] == 39_750_120  # 33,125,100 filed, x 1.2

    async def test_a_count_after_it_is_as_filed(self, restated):
        """397,501k NT$ of capital at NT$10 a share - the bonus shares already issued."""
        q3 = by_date(await restated.get_income_statements("7805.TWO", "quarter"))["2026-09-30"]
        assert q3["weightedAverageShsOutDil"] == 39_750_100

    async def test_eps_before_the_split_is_divided_by_it(self, restated):
        fy2025 = by_date(await restated.get_income_statements("7805.TWO", "annual"))["2025-12-31"]
        assert fy2025["epsdiluted"] == 36.88  # 44.25 / 1.2, to the cent as filed EPS is

    async def test_a_derived_quarter_subtracts_like_for_like(self, restated):
        """Q4 2025 is the annual report's EPS less the Q3 report's, both restated first."""
        q4 = by_date(await restated.get_income_statements("7805.TWO", "quarter"))["2025-12-31"]
        assert q4["epsdiluted"] == pytest.approx(13.61 / 1.2, abs=0.005)

    async def test_market_cap_meets_the_restated_close(self, restated):
        """Yahoo's close is restated for the split too, so the product is the day's market cap."""
        metrics = by_date(await restated.get_key_metrics("7805.TWO", "annual"))
        assert metrics["2025-12-31"]["marketCap"] == pytest.approx(600.0 * 39_750_120)

    async def test_a_report_approved_after_the_split_already_carries_it(self, tmp_path, monkeypatch, client):
        """
        IAS 33.64: a split between the period end and the board's approval is
        already in the EPS. The Q2 2026 report, approved on 7 August, has none
        in it; approved after the 24th, it would have.
        """
        filed = by_date(await client.get_income_statements("7805.TWO", "quarter"))["2026-06-30"]["epsdiluted"]

        reports = dict(REPORTS)
        q2 = REPORTS[(2026, 2)]
        for authorised, expected in [(date(2026, 8, 7), filed / 1.2), (date(2026, 8, 25), filed)]:
            reports[(2026, 2)] = Filing(q2.facts, authorised=authorised)
            mops = _client(tmp_path, monkeypatch, FakePrices(STOCK_DIVIDEND), reports)
            try:
                q2_eps = by_date(await mops.get_income_statements("7805.TWO", "quarter"))["2026-06-30"]["epsdiluted"]
            finally:
                await mops.aclose()
            assert q2_eps == pytest.approx(expected, abs=0.005), authorised

    async def test_the_cached_reports_are_never_restated_in_place(self, restated):
        """Annual and quarterly discovery share the parsed reports; restating twice would compound."""
        await restated.get_income_statements("7805.TWO", "annual")
        await restated.get_income_statements("7805.TWO", "quarter")
        assert REPORTS[(2025, 4)].get((date(2025, 1, 1), date(2025, 12, 31)))[canonical_concept(
            "ifrs-full:DilutedEarningsLossPerShare")] == pytest.approx(44.25)
        fy2025 = by_date(await restated.get_income_statements("7805.TWO", "annual"))["2025-12-31"]
        assert fy2025["epsdiluted"] == 36.88  # 44.25 / 1.2, to the cent as filed EPS is

    async def test_without_yahoo_the_figures_stay_as_filed(self, tmp_path, monkeypatch):
        from app.services.yahoo_client import YahooError

        mops = _client(tmp_path, monkeypatch, FakePrices(YahooError("down")))
        try:
            fy2025 = by_date(await mops.get_income_statements("7805.TWO", "annual"))["2025-12-31"]
        finally:
            await mops.aclose()
        assert (fy2025["epsdiluted"], fy2025["weightedAverageShsOutDil"]) == (44.25, 33_125_100)


class TestProfile:
    async def test_profile(self, client):
        profile = await client.get_company_profile("7805.TWO")
        assert profile["companyName"] == "QNAP Systems, Inc."
        assert (profile["exchange"], profile["exchangeShortName"]) == ("Taipei Exchange", "TWO")
        assert profile["currency"] == "TWD"
        assert profile["industry"] == "Digital and Cloud Services"

    async def test_no_cost_of_capital(self, client):
        assert await client.get_advanced_dcf("7805.TWO") == []


class TestDownloadsAndCache:
    """The transport, with MOPS replaced by a function returning its answers."""

    @pytest.fixture
    def offline(self, tmp_path, monkeypatch):
        def make(answers):
            mops = MOPSClient(price_client=FakePrices(), cache_dir=tmp_path, today=TODAY)
            mops.downloads = []

            async def fake_post(data):
                mops.downloads.append((data["year"], data["season"], data["report_id"]))
                return answers(data).encode("utf-8")

            monkeypatch.setattr(mops, "_post", fake_post)
            return mops

        return make

    REPORT = (
        '<xbrl><context id="AsOf20251231"><period><instant>2025-12-31</instant></period></context>'
        '<ifrs:Assets contextRef="AsOf20251231" unitRef="TWD">100</ifrs:Assets></xbrl>'
    )
    NOT_FOUND = "<html><h4>下載檔名或路徑不正確，請檢查!!</h4></html>"

    async def test_a_downloaded_report_is_cached_and_not_fetched_again(self, offline):
        first = offline(lambda data: self.REPORT)
        filing = await first._filing("7805", 2025, 4)
        assert filing.get((None, date(2025, 12, 31)))[canonical_concept("ifrs:Assets")] == 100
        await first.aclose()

        second = offline(lambda data: pytest.fail("should have come from the cache"))
        assert (await second._filing("7805", 2025, 4)) is not None
        assert second.downloads == []
        await second.aclose()

    async def test_individual_accounts_are_tried_when_there_are_no_consolidated_ones(self, offline):
        mops = offline(lambda data: self.REPORT if data["report_id"] == "A" else self.NOT_FOUND)
        assert (await mops._filing("1234", 2025, 4)) is not None
        assert [kind for *_, kind in mops.downloads] == ["C", "A"]
        await mops.aclose()

    async def test_an_old_miss_is_remembered_and_a_recent_one_is_not(self, offline, tmp_path):
        """
        A 2020 report that doesn't exist never will. A Q2 2026 one may simply be
        late, or amended into existence, so it is asked again next time.
        """
        mops = offline(lambda data: self.NOT_FOUND)
        assert (await mops._filing("7805", 2020, 4)) is None
        assert (await mops._filing("7805", 2026, 2)) is None
        assert (tmp_path / "7805" / "2020Q4.missing").exists()
        assert not (tmp_path / "7805" / "2026Q2.missing").exists()
        await mops.aclose()

    async def test_a_quarter_that_has_not_ended_is_never_requested(self, offline):
        mops = offline(lambda data: pytest.fail("Q4 2026 hasn't ended"))
        assert (await mops._filing("7805", 2026, 4)) is None
        await mops.aclose()

    async def test_being_blocked_is_an_error_not_a_missing_report(self, offline, tmp_path):
        """Read as "no report", a block would be cached as a permanent miss."""
        mops = offline(lambda data: "<html>FOR SECURITY REASONS, THIS PAGE CAN NOT BE ACCESSED!</html>")
        with pytest.raises(MOPSError, match="Wait a few minutes"):
            await mops._filing("7805", 2020, 4)
        assert not (tmp_path / "7805" / "2020Q4.missing").exists()
        await mops.aclose()


class TestDifference:
    def test_year_to_date_less_year_to_date_is_the_quarter(self):
        nine, six = {"ifrs-full:revenue": 9.0, "x": 3.0}, {"ifrs-full:revenue": 6.0, "x": 1.0}
        assert difference(nine, six) == {"ifrs-full:revenue": 3.0, "x": 2.0}

    def test_a_line_that_first_appears_mid_year_counts_from_zero(self):
        assert difference({"ifrs-full:revenue": 9.0, "new": 4.0}, {"ifrs-full:revenue": 6.0}) == {
            "ifrs-full:revenue": 3.0,
            "new": 4.0,
        }

    def test_refuses_when_the_earlier_period_lacks_revenue(self):
        """Otherwise the 'quarter' would be the whole year to date."""
        assert difference({"ifrs-full:revenue": 9.0}, {"x": 1.0}) is None

    def test_needs_both(self):
        assert difference(None, {"ifrs-full:revenue": 1.0}) is None


class TestOlderTaxonomy:
    """
    Pre-2019 reports name most lines differently. Figures are TSMC's (2330)
    FY2014 report, which also shows a parent and its child both tagged.
    """

    FLOW = {
        canonical_concept(name): value
        for name, value in {
            "tifrs-bsci-ci:OperatingRevenue": 762_806_465_000,
            "tifrs-bsci-ci:OperatingCosts": 385_100_646_000,
            "tifrs-bsci-ci:GrossProfitLossFromOperations": 377_705_819_000,
            "tifrs-bsci-ci:GrossProfitLossFromOperationsNet": 377_734_375_000,
            "tifrs-bsci-ci:NetOperatingIncomeLoss": 295_890_293_000,
            "ifrs:ProfitLossBeforeTax": 302_097_546_000,
            "ifrs:ProfitLoss": 263_780_869_000,
            "ifrs:ProfitLossAttributableToOwnersOfParent": 263_898_794_000,
            "ifrs:BasicEarningsLossPerShare": 10.18,
            "ifrs:DilutedEarningsLossPerShare": 10.18,
            "tifrs-SCF:DepreciationExpense": 197_645_186_000,
            "tifrs-SCF:AmortizationExpense": 2_606_349_000,
            "tifrs-SCF:AcquisitionOfPropertyPlantAndEquipment": -288_540_028_000,
            "tifrs-SCF:AcquisitionOfIntangibleAssets": -3_859_486_000,
            "tifrs-SCF:CashDividendsPaid": -77_785_851_000,
            "ifrs:CashFlowsFromUsedInOperatingActivities": 421_523_731_000,
        }.items()
    }
    BALANCE = {
        canonical_concept(name): value
        for name, value in {
            "ifrs:CashAndCashEquivalents": 358_449_029_000,
            "ifrs:CurrentAssets": 626_566_787_000,
            "ifrs:PropertyPlantAndEquipment": 818_198_801_000,
            "ifrs:NoncurrentAssets": 868_567_058_000,
            "ifrs:Assets": 1_495_133_845_000,
            "ifrs:CurrentLiabilities": 201_014_777_000,
            "ifrs:Liabilities": 449_458_098_000,
            "ifrs:ShorttermBorrowings": 36_158_520_000,
            "tifrs-bsci-ci:BondsPayable": 213_673_818_000,
            "ifrs:LongtermBorrowings": 40_000_000,
            # The child of LongtermBorrowings. Adding it too would double count.
            "tifrs-bsci-ci:LongtermBankLoans": 40_000_000,
            "tifrs-bsci-ci:CapitalStock": 259_296_624_000,
            "tifrs-bsci-ci:OrdinaryShare": 259_296_624_000,
            "ifrs:EquityAttributableToOwnersOfParent": 1_045_548_501_000,
            "ifrs:Equity": 1_045_675_747_000,
        }.items()
    }

    def test_income_statement(self):
        shares = mops_mapping.shares_outstanding(self.BALANCE, 10.0)
        depreciation = mops_mapping.depreciation_and_amortisation(self.FLOW)
        income = mops_mapping.to_income_statement(self.FLOW, date(2014, 12, 31), shares, depreciation)
        assert income["revenue"] == 762_806_465_000
        assert income["grossProfit"] == 377_734_375_000  # net of realised sales profit
        assert income["operatingIncome"] == 295_890_293_000
        assert income["netIncome"] == 263_898_794_000
        assert income["epsdiluted"] == 10.18
        assert income["weightedAverageShsOutDil"] == 25_929_662_400
        assert income["depreciationAndAmortization"] == 200_251_535_000

    def test_balance_sheet_counts_a_parent_once(self):
        balance = mops_mapping.to_balance_sheet(self.BALANCE, date(2014, 12, 31))
        assert balance["longTermDebt"] == 213_673_818_000 + 40_000_000
        assert balance["commonStock"] == 259_296_624_000
        assert balance["totalDebt"] == 36_158_520_000 + 213_713_818_000

    def test_cash_flow(self):
        flow = mops_mapping.to_cash_flow_statement(self.FLOW, date(2014, 12, 31), None)
        assert flow["capitalExpenditure"] == -(288_540_028_000 + 3_859_486_000)
        assert flow["dividendsPaid"] == -77_785_851_000
        assert flow["netIncome"] == 263_780_869_000


class TestHelpers:
    @pytest.mark.parametrize("ticker,code", [("7805.TWO", "7805"), ("2330.TW", "2330"), (" 2330.tw ", "2330"), ("6488", "6488")])
    def test_mops_keys_on_the_bare_code(self, ticker, code):
        assert mops_code(ticker) == code

    def test_rejects_something_that_is_not_a_code(self):
        with pytest.raises(MOPSError):
            mops_code("AAPL")

    @pytest.mark.parametrize("text,value", [("新台幣                 10.0000元", 10.0), ("新台幣 1.0000元", 1.0), ("", None)])
    def test_par_value_from_the_register(self, text, value):
        assert par_value(text) == value

    @pytest.mark.parametrize(
        "year,season,deadline",
        [(2025, 4, date(2026, 3, 31)), (2026, 1, date(2026, 5, 15)), (2026, 2, date(2026, 8, 14)), (2026, 3, date(2026, 11, 14))],
    )
    def test_the_filing_deadline_stands_in_for_an_unreadable_approval_date(self, year, season, deadline):
        assert filing_deadline(year, season) == deadline
