"""
DART -> FMP-shaped mapping, against real 054950.KQ (JVM) filings.

The fixture is three actual annual reports rather than a synthetic payload,
chosen to span the variation that broke earlier drafts of this mapping:

- 2024 tags accounts `ifrs-full_*`; 2016 tags the same accounts `ifrs_*`. Before
  `canonical_account` collapsed the two, 2016 matched 1 of 13 key account ids.
- Roughly half of all rows carry the literal id `-표준계정코드 미사용-`, and WHICH half
  changes by year: 2016 tags 자본금 non-standard where 2020 gives it a real id.
- Labels carry an optional "(손실)" suffix - the cash flow's net income is
  당기순이익 in 2024 and 당기순이익(손실) in 2016, the same line either way.

The assertion that matters most is the last one in each group: that the output
survives `fmp_parsing`, because a dict that fails the required-field gate is
silently dropped by ingestion rather than raising.
"""

import json
from datetime import date
from pathlib import Path

import pytest

from app.services.dart_mapping import (
    canonical_account,
    normalize_label,
    to_balance_sheet,
    to_cash_flow_statement,
    to_income_statement,
)
from app.services.fmp_parsing import parse_balance_sheet, parse_cash_flow_statement, parse_income_statement

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "dart_jvm_054950.json").read_text())
YEARS = sorted(int(year) for year in FIXTURE["years"])
SHARES = 11_517_968


def rows_for(year: int) -> list[dict]:
    return FIXTURE["years"][str(year)]


def fiscal(year: int) -> date:
    return date(year, 12, 31)


class TestCanonicalAccount:
    @pytest.mark.parametrize(
        "account_id,expected",
        [
            ("ifrs-full_Revenue", "Revenue"),
            ("ifrs_Revenue", "Revenue"),
            ("dart_OperatingIncomeLoss", "dart_OperatingIncomeLoss"),
            ("-표준계정코드 미사용-", "-표준계정코드 미사용-"),
            (None, ""),
        ],
    )
    def test_collapses_taxonomy_vintages(self, account_id, expected):
        assert canonical_account(account_id) == expected

    def test_both_vintages_of_the_same_account_agree(self):
        """The specific failure this exists to prevent: 2016 matching almost nothing."""
        assert canonical_account("ifrs_Assets") == canonical_account("ifrs-full_Assets")


class TestNormalizeLabel:
    @pytest.mark.parametrize(
        "label,expected",
        [
            ("당기순이익", "당기순이익"),
            ("당기순이익(손실)", "당기순이익"),
            ("영업이익(손실)", "영업이익"),
            ("지배기업의 소유주에게 귀속되는 당기순이익(손실)", "지배기업의소유주에게귀속되는당기순이익"),
            (None, ""),
        ],
    )
    def test_strips_the_optional_loss_suffix(self, label, expected):
        assert normalize_label(label) == expected


@pytest.mark.parametrize("year", YEARS)
class TestIncomeStatement:
    def test_maps_the_headline_figures(self, year):
        result = to_income_statement(rows_for(year), fiscal(year), SHARES)
        for field in ("revenue", "costOfRevenue", "grossProfit", "operatingIncome", "netIncome"):
            assert result.get(field) is not None, f"{field} missing for {year}"

    def test_derives_operating_expenses(self, year):
        """Never reported directly; gross profit less operating income is exact."""
        result = to_income_statement(rows_for(year), fiscal(year), SHARES)
        assert result["operatingExpenses"] == result["grossProfit"] - result["operatingIncome"]

    def test_supplies_the_share_count_the_statement_lacks(self, year):
        """
        DART's income statement carries no share count at all. It comes from
        stockTotqySttus, and without it every statement fails the required-field
        gate on `weightedAverageShsOutDil` and is skipped.
        """
        assert to_income_statement(rows_for(year), fiscal(year), SHARES)["weightedAverageShsOutDil"] == SHARES

    def test_falls_back_to_basic_eps(self, year):
        """Korean filers usually report one combined 'basic and diluted' line."""
        assert to_income_statement(rows_for(year), fiscal(year), SHARES).get("epsdiluted") is not None

    def test_survives_the_real_parser(self, year):
        parsed = parse_income_statement(to_income_statement(rows_for(year), fiscal(year), SHARES), 1, "annual")
        assert parsed is not None, f"income statement for {year} would be silently dropped"
        assert parsed.currency == "KRW"


@pytest.mark.parametrize("year", YEARS)
class TestBalanceSheet:
    def test_term_deposits_are_found_in_every_vintage(self, year):
        """JVM has held term deposits in every year on file; a NULL means a missed tag."""
        assert to_balance_sheet(rows_for(year), fiscal(year)).get("shortTermInvestments") is not None

    def test_maps_every_required_field(self, year):
        result = to_balance_sheet(rows_for(year), fiscal(year))
        for field in (
            "totalAssets",
            "totalCurrentAssets",
            "totalNonCurrentAssets",
            "propertyPlantEquipmentNet",
            "totalLiabilities",
            "totalCurrentLiabilities",
            "commonStock",
            "totalStockholdersEquity",
        ):
            assert result.get(field) is not None, f"{field} missing for {year}"

    def test_balance_sheet_balances(self, year):
        """Cheap integrity check that the mapping picked the right lines."""
        result = to_balance_sheet(rows_for(year), fiscal(year))
        assert result["totalAssets"] == pytest.approx(
            result["totalLiabilities"] + result["totalEquity"], rel=0.001
        )

    def test_current_and_non_current_assets_sum_to_total(self, year):
        result = to_balance_sheet(rows_for(year), fiscal(year))
        assert result["totalCurrentAssets"] + result["totalNonCurrentAssets"] == pytest.approx(
            result["totalAssets"], rel=0.001
        )

    def test_total_debt_is_populated_in_every_vintage(self, year):
        """
        Short-term borrowings carry three different account ids across these
        three filings. A NULL here silently blanks Enterprise Value and DE Ratio
        rather than failing, which is exactly the kind of gap worth pinning.
        """
        assert to_balance_sheet(rows_for(year), fiscal(year)).get("totalDebt") is not None

    def test_survives_the_real_parser(self, year):
        parsed = parse_balance_sheet(to_balance_sheet(rows_for(year), fiscal(year)), 1, "annual", None)
        assert parsed is not None, f"balance sheet for {year} would be silently dropped"


@pytest.mark.parametrize("year", YEARS)
class TestCashFlowStatement:
    def test_finds_net_income_despite_the_non_standard_code(self, year):
        """
        Net income on the cash flow statement is tagged `-표준계정코드 미사용-` in every
        year, so it can only be matched on its Korean label - and that label
        gains a "(손실)" suffix in older filings.
        """
        assert to_cash_flow_statement(rows_for(year), fiscal(year)).get("netIncome") is not None

    def test_assembles_capex_as_a_negative_figure(self, year):
        """DART reports positive outflows across two lines; FMP's convention is one negative."""
        assert to_cash_flow_statement(rows_for(year), fiscal(year))["capitalExpenditure"] < 0

    def test_free_cash_flow_is_operating_cash_flow_less_capex(self, year):
        """This is what keeps the DCF working without depreciation."""
        result = to_cash_flow_statement(rows_for(year), fiscal(year))
        assert result["freeCashFlow"] == result["operatingCashFlow"] + result["capitalExpenditure"]
        assert result["freeCashFlow"] < result["operatingCashFlow"]

    def test_depreciation_is_deliberately_absent(self, year):
        """
        Korean filers roll it into a single 조정 ("adjustments") line, so there is
        genuinely nothing to map. The column is nullable for this reason and the
        seven columns that need it report N/A rather than treating it as zero.
        """
        assert to_cash_flow_statement(rows_for(year), fiscal(year)).get("depreciationAndAmortization") is None

    def test_dividends_are_negative(self, year):
        result = to_cash_flow_statement(rows_for(year), fiscal(year))
        if result.get("dividendsPaid") is not None:
            assert result["dividendsPaid"] <= 0

    def test_survives_the_real_parser(self, year):
        parsed = parse_cash_flow_statement(to_cash_flow_statement(rows_for(year), fiscal(year)), 1, "annual")
        assert parsed is not None, f"cash flow statement for {year} would be silently dropped"
        assert parsed.depreciation_and_amortization is None


def test_amounts_parse_across_formatting_variants():
    """DART sends strings: thousands separators, '-' for nil, parentheses for negatives."""
    rows = [
        {"sj_div": "BS", "account_id": "ifrs-full_Assets", "account_nm": "자산총계", "thstrm_amount": "1,234,567"},
        {"sj_div": "BS", "account_id": "ifrs-full_Liabilities", "account_nm": "부채총계", "thstrm_amount": "(500)"},
        {"sj_div": "BS", "account_id": "ifrs-full_Goodwill", "account_nm": "영업권", "thstrm_amount": "-"},
    ]
    result = to_balance_sheet(rows, date(2024, 12, 31))
    assert result["totalAssets"] == 1_234_567
    assert result["totalLiabilities"] == -500
    assert result.get("goodwill") is None


class TestLiquidAssets:
    """
    단기금융상품 (short-term deposits) is a separate account from cash, and for a
    cash-rich Korean filer it is usually the larger of the two: JVM held
    136,000,000,000 KRW there at Q2 2026 against 15,436,600,653 of actual cash.
    Leaving it unmapped understated liquid assets roughly tenfold and skewed
    "Cash & Invest", "Net Cash per Share" and both ex-cash ROCE variants.
    """

    def rows(self):
        return [
            {"sj_div": "BS", "account_id": "ifrs-full_CashAndCashEquivalents", "account_nm": "현금및현금성자산",
             "thstrm_amount": "15436600653"},
            {"sj_div": "BS", "account_id": "ifrs-full_ShorttermDepositsNotClassifiedAsCashEquivalents",
             "account_nm": "단기금융상품", "thstrm_amount": "136000000000"},
            {"sj_div": "BS", "account_id": "ifrs-full_CurrentAssets", "account_nm": "유동자산",
             "thstrm_amount": "226067032346"},
        ]

    def test_term_deposits_map_to_short_term_investments(self):
        assert to_balance_sheet(self.rows(), date(2026, 6, 30))["shortTermInvestments"] == 136_000_000_000

    def test_cash_and_equivalents_stays_cash_alone(self):
        """
        The two must not be conflated: enterprise value and net debt net off cash
        only, so folding deposits in here would misprice EV.
        """
        assert to_balance_sheet(self.rows(), date(2026, 6, 30))["cashAndCashEquivalents"] == 15_436_600_653

    def test_the_combined_figure_sums_both(self):
        result = to_balance_sheet(self.rows(), date(2026, 6, 30))
        assert result["cashAndShortTermInvestments"] == 151_436_600_653

    @pytest.mark.parametrize(
        "account_id,account_nm",
        [
            # The same line, tagged three different ways across JVM's own filings.
            ("ifrs-full_ShorttermDepositsNotClassifiedAsCashEquivalents", "단기금융상품"),
            ("dart_ShortTermDepositsNotClassifiedAsCashEquivalents", "단기금융상품"),
            ("-표준계정코드 미사용-", "단기금융상품"),
        ],
    )
    def test_every_tagging_variant_maps_to_the_same_field(self, account_id, account_nm):
        """
        Recent filings use the ifrs-full id, 2020 uses a dart_ one with different
        capitalisation, and 2016 carries no standard code at all. Mapping only the
        newest left eight of JVM's eleven annual balance sheets with no deposits.
        """
        rows = [{"sj_div": "BS", "account_id": account_id, "account_nm": account_nm,
                 "thstrm_amount": "31400000000"}]
        assert to_balance_sheet(rows, date(2020, 12, 31))["shortTermInvestments"] == 31_400_000_000

    def test_cash_alone_still_works_when_there_are_no_deposits(self):
        rows = [r for r in self.rows() if "Shortterm" not in r["account_id"]]
        result = to_balance_sheet(rows, date(2026, 6, 30))
        assert result["cashAndShortTermInvestments"] == 15_436_600_653
        assert result.get("shortTermInvestments") is None


class TestSingleStatementFilers:
    """
    Not every Korean filer separates profit and loss from other comprehensive
    income. Those publishing one 포괄손익계산서 have NO `IS` section at all - revenue,
    cost of sales and operating income all sit under `CIS`.

    120240.KQ files this way. Reading only `IS` left its income statements
    carrying nothing but net income, so all eleven years were dropped by the
    required-field gate - while its cash flow statements, which need only a date
    and net income, sailed through. The visible symptom was an ingest reporting
    11 cash flow statements and no income statements or balance sheets at all.
    """

    def cis_rows(self):
        return [
            {"sj_div": "CIS", "account_id": "ifrs-full_Revenue", "account_nm": "매출액",
             "thstrm_amount": "108081231529"},
            {"sj_div": "CIS", "account_id": "ifrs-full_CostOfSales", "account_nm": "매출원가",
             "thstrm_amount": "85508052781"},
            {"sj_div": "CIS", "account_id": "ifrs-full_GrossProfit", "account_nm": "매출총이익",
             "thstrm_amount": "22573178748"},
            {"sj_div": "CIS", "account_id": "dart_OperatingIncomeLoss", "account_nm": "영업이익",
             "thstrm_amount": "11182354393"},
            {"sj_div": "CIS", "account_id": "ifrs-full_ProfitLoss", "account_nm": "당기순이익",
             "thstrm_amount": "13549080816"},
            {"sj_div": "CIS", "account_id": "ifrs-full_BasicEarningsLossPerShare", "account_nm": "주당이익",
             "thstrm_amount": "1889"},
        ]

    def test_reads_the_income_statement_out_of_the_cis_section(self):
        result = to_income_statement(self.cis_rows(), date(2025, 12, 31), 7_173_191)
        assert result["revenue"] == 108_081_231_529
        assert result["operatingIncome"] == 11_182_354_393
        assert result["epsdiluted"] == 1_889

    def test_the_result_survives_the_required_field_gate(self):
        """The whole point - otherwise ingestion drops the statement silently."""
        parsed = parse_income_statement(
            to_income_statement(self.cis_rows(), date(2025, 12, 31), 7_173_191), 1, "annual"
        )
        assert parsed is not None

    def test_an_is_section_still_takes_precedence(self):
        """A filer with both must not have its income statement overwritten by CIS."""
        rows = self.cis_rows() + [
            {"sj_div": "IS", "account_id": "ifrs-full_Revenue", "account_nm": "매출액", "thstrm_amount": "999"}
        ]
        assert to_income_statement(rows, date(2025, 12, 31), 100)["revenue"] == 999


class TestEquityWithoutNonControllingInterests:
    """
    A filer with no subsidiaries has no "attributable to owners of parent" line,
    because there are no non-controlling interests to separate out - total equity
    IS shareholders' equity. Without a fallback the balance sheet fails
    BALANCE_SHEET_REQUIRED_FIELDS and is dropped whole.
    """

    def rows(self, *extra):
        base = [
            {"sj_div": "BS", "account_id": "ifrs-full_Equity", "account_nm": "자본총계",
             "thstrm_amount": "183636363420"},
        ]
        return base + list(extra)

    def test_total_equity_stands_in_for_shareholders_equity(self):
        assert to_balance_sheet(self.rows(), date(2025, 12, 31))["totalStockholdersEquity"] == 183_636_363_420

    def test_non_controlling_interests_are_excluded_when_present(self):
        rows = self.rows(
            {"sj_div": "BS", "account_id": "ifrs-full_NoncontrollingInterests", "account_nm": "비지배지분",
             "thstrm_amount": "3636363420"}
        )
        assert to_balance_sheet(rows, date(2025, 12, 31))["totalStockholdersEquity"] == 180_000_000_000

    def test_an_explicit_parent_equity_line_wins(self):
        rows = self.rows(
            {"sj_div": "BS", "account_id": "ifrs-full_EquityAttributableToOwnersOfParent",
             "account_nm": "지배기업 소유주지분", "thstrm_amount": "170000000000"}
        )
        assert to_balance_sheet(rows, date(2025, 12, 31))["totalStockholdersEquity"] == 170_000_000_000


class TestInterestIsNotFinanceCosts:
    """
    금융비용 / 금융수익 - finance costs and income - hold exchange losses and gains
    as well as interest. JVM's FY2024 finance costs were 2,775,679 thousand, of
    which 1,461,733 was interest. Stored as interest, they put its interest
    cover at 11x; interest itself comes from the notes (`test_dart_notes`).
    """

    @pytest.mark.parametrize("year", [2016, 2020, 2024])
    def test_finance_totals_are_not_stored_as_interest(self, year):
        result = to_income_statement(rows_for(year), fiscal(year), 1)
        assert "interestExpense" not in result
        assert "interestIncome" not in result

    def test_interest_itemised_on_the_statement_is_mapped(self):
        rows = [
            {"sj_div": "IS", "account_id": "ifrs-full_Revenue", "account_nm": "매출액", "thstrm_amount": "1,000"},
            {"sj_div": "IS", "account_id": "ifrs-full_FinanceCosts", "account_nm": "금융비용", "thstrm_amount": "300"},
            {"sj_div": "IS", "account_id": "-표준계정코드 미사용-", "account_nm": "이자비용", "thstrm_amount": "95"},
            {"sj_div": "IS", "account_id": "-표준계정코드 미사용-", "account_nm": "이자수익", "thstrm_amount": "394"},
        ]
        result = to_income_statement(rows, fiscal(2025), 1)
        assert (result["interestExpense"], result["interestIncome"]) == (95, 394)


class TestDividendsPaid:
    """
    JVM tags the line with its standard code only from FY2024; before that it is
    배당금의 지급 with no code, or - FY2016 - 중간배당, its interim dividend. Read
    by code alone, every year before FY2024 stored no dividends at all.
    """

    @pytest.mark.parametrize(
        "year, expected",
        [(2024, -4_607_187_200), (2020, -2_335_274_800), (2016, -1_247_009_100)],
    )
    def test_whatever_the_line_is_called(self, year, expected):
        assert to_cash_flow_statement(rows_for(year), fiscal(year))["dividendsPaid"] == expected

    def test_dividends_received_are_not_paid(self):
        # FY2016 also carries 배당금수취, 28,417,000 received; it is not in the figure.
        assert to_cash_flow_statement(rows_for(2016), fiscal(2016))["dividendsPaid"] == -1_247_009_100

    def test_an_interim_and_a_final_dividend_add_up(self):
        rows = [
            {"sj_div": "CF", "account_id": "-표준계정코드 미사용-", "account_nm": "중간배당", "thstrm_amount": "-100"},
            {"sj_div": "CF", "account_id": "-표준계정코드 미사용-", "account_nm": "배당금의 지급", "thstrm_amount": "-250"},
        ]
        assert to_cash_flow_statement(rows, fiscal(2025))["dividendsPaid"] == -350

    def test_a_coded_line_is_counted_once(self):
        rows = [
            {
                "sj_div": "CF",
                "account_id": "ifrs-full_DividendsPaidClassifiedAsFinancingActivities",
                "account_nm": "배당금의 지급",
                "thstrm_amount": "4,607,187,200",
            }
        ]
        assert to_cash_flow_statement(rows, fiscal(2024))["dividendsPaid"] == -4_607_187_200

    def test_no_dividend_line_is_no_figure(self):
        rows = [{"sj_div": "CF", "account_id": "-표준계정코드 미사용-", "account_nm": "당기순이익", "thstrm_amount": "5"}]
        assert "dividendsPaid" not in to_cash_flow_statement(rows, fiscal(2025))
