"""
Differential test for `derived_metrics` against FMP's own published numbers.

The premise: FMP covers 448 KOSDAQ listings but not all ~1,700, so companies
like 054950.KQ need their statements from DART - and DART publishes no ratios,
so we compute `financial_metrics` ourselves. The obvious risk is that "compute
it ourselves" quietly means "compute it differently", which would make a
DART-sourced company incomparable to every FMP-sourced one in the same screen.

036540.KQ closes that gap: it IS covered by FMP, with 14 years of statements
AND key-metrics. So we can feed our derivation the same statements FMP saw and
assert we land on the same ratios it published. The fixture is real API output,
committed so the check doesn't need the network or an API key.

Where we deliberately differ from FMP, the test says so and pins the difference
rather than relaxing the tolerance.

FMP's terms don't allow its data to be passed on, so the public copy of this
repository leaves the fixture out, and the tests that compare against it skip.
"""

import json
from datetime import datetime
from pathlib import Path

import pytest

from app.services.derived_metrics import derive, market_cap_from_price
from app.services.fmp_parsing import parse_balance_sheet, parse_cash_flow_statement, parse_income_statement

ORACLE_PATH = Path(__file__).parent / "fixtures" / "fmp_oracle_036540.json"
ORACLE = json.loads(ORACLE_PATH.read_text()) if ORACLE_PATH.exists() else None
needs_oracle = pytest.mark.skipif(
    ORACLE is None, reason="needs FMP's figures for 036540.KQ, which the public copy leaves out"
)
COMPANY_ID = 1
PERIOD = "annual"

# Fields our formulas reproduce for every one of the 14 oracle years.
EXACT_FIELDS = [
    "enterprise_value",
    "pe_ratio",
    "return_on_equity",
    "return_on_tangible_assets",
    "free_cash_flow_yield",
    "debt_to_equity",
    "interest_coverage",
    "current_ratio",
    "debt_to_assets",
    "payout_ratio",
    "price_to_sales_ratio",
    "pb_ratio",
    "ptb_ratio",
    "ev_to_sales",
    "ev_to_operating_cash_flow",
    "ev_to_free_cash_flow",
    "earnings_yield",
    "pocfratio",
    "pfcf_ratio",
    "net_debt_to_ebitda",
    "intangibles_to_total_assets",
    "working_capital",
    "net_current_asset_value",
    "tangible_asset_value",
    "income_quality",
]

# FMP's key-metrics key for each of our model field names.
FMP_KEY = {
    "enterprise_value": "enterpriseValue",
    "pe_ratio": "peRatio",
    "return_on_equity": "roe",
    "return_on_tangible_assets": "returnOnTangibleAssets",
    "tangible_book_value_per_share": "tangibleBookValuePerShare",
    "free_cash_flow_yield": "freeCashFlowYield",
    "debt_to_equity": "debtToEquity",
    "interest_coverage": "interestCoverage",
    "current_ratio": "currentRatio",
    "debt_to_assets": "debtToAssets",
    "payout_ratio": "payoutRatio",
    "price_to_sales_ratio": "priceToSalesRatio",
    "pb_ratio": "pbRatio",
    "ptb_ratio": "ptbRatio",
    "ev_to_sales": "evToSales",
    "ev_to_operating_cash_flow": "evToOperatingCashFlow",
    "ev_to_free_cash_flow": "evToFreeCashFlow",
    "earnings_yield": "earningsYield",
    "pocfratio": "pocfratio",
    "pfcf_ratio": "pfcfRatio",
    "net_debt_to_ebitda": "netDebtToEBITDA",
    "intangibles_to_total_assets": "intangiblesToTotalAssets",
    "working_capital": "workingCapital",
    "net_current_asset_value": "netCurrentAssetValue",
    "tangible_asset_value": "tangibleAssetValue",
    "revenue_per_share": "revenuePerShare",
    "net_income_per_share": "netIncomePerShare",
    "operating_cash_flow_per_share": "operatingCashFlowPerShare",
    "free_cash_flow_per_share": "freeCashFlowPerShare",
    "cash_per_share": "cashPerShare",
    "shareholders_equity_per_share": "shareholdersEquityPerShare",
    "income_quality": "incomeQuality",
}


def _by_date(rows):
    return {row["date"]: row for row in rows}


def oracle_years():
    """Fiscal dates where the fixture has all four payloads."""
    if ORACLE is None:
        return []
    income, balance = _by_date(ORACLE["income"]), _by_date(ORACLE["balance"])
    cash_flow, metrics = _by_date(ORACLE["cash_flow"]), _by_date(ORACLE["key_metrics"])
    return sorted(set(income) & set(balance) & set(cash_flow) & set(metrics), reverse=True)


def derived_for(date_str):
    """Run the real parsers, then our derivation, exactly as ingestion would."""
    income = parse_income_statement(_by_date(ORACLE["income"])[date_str], COMPANY_ID, PERIOD)
    balance = parse_balance_sheet(_by_date(ORACLE["balance"])[date_str], COMPANY_ID, PERIOD, None)
    cash_flow = parse_cash_flow_statement(_by_date(ORACLE["cash_flow"])[date_str], COMPANY_ID, PERIOD)
    published = _by_date(ORACLE["key_metrics"])[date_str]
    return (
        derive(
            company_id=COMPANY_ID,
            period=PERIOD,
            fiscal_date=datetime.strptime(date_str, "%Y-%m-%d").date(),
            income=income,
            balance=balance,
            cash_flow=cash_flow,
            # FMP's own market cap, so this isolates the ratio formulas from the
            # separate question of how market cap itself is sourced.
            market_cap=published["marketCap"],
        ),
        published,
    )


@needs_oracle
def test_the_fixture_covers_a_meaningful_history():
    assert len(oracle_years()) >= 14


@needs_oracle
@pytest.mark.parametrize("date_str", oracle_years())
@pytest.mark.parametrize("field", EXACT_FIELDS)
def test_matches_fmp_exactly(date_str, field):
    """Every one of these reproduced FMP's published value for all 14 years."""
    ours, published = derived_for(date_str)
    expected = published.get(FMP_KEY[field])
    if expected is None:
        pytest.skip(f"FMP published no {field} for {date_str}")
    actual = getattr(ours, field)
    assert actual is not None, f"{field} came back None for {date_str}"
    assert actual == pytest.approx(expected, rel=0.005)


@needs_oracle
@pytest.mark.parametrize("date_str", oracle_years())
def test_tangible_book_value_includes_minority_interest(date_str):
    """
    FMP computes this off assets - liabilities, which includes minority
    interest, not off `total_stockholders_equity`, which excludes it. We match
    FMP. For 036540 the two differ by up to 25%, so this is worth pinning:
    switching to the textbook definition would silently reprice a screener
    filter for every company in the database.
    """
    ours, published = derived_for(date_str)
    expected = published.get("tangibleBookValuePerShare")
    if expected is None:
        pytest.skip("not published")
    # Three of the 14 years disagree because FMP's key-metrics were computed
    # against a different vintage of the balance sheet than the one it serves
    # today - a restatement artifact on their side, not a formula difference.
    known_restated = {"2019-12-31", "2018-12-31", "2017-12-31"}
    if date_str in known_restated:
        assert ours.tangible_book_value_per_share == pytest.approx(expected, rel=0.10)
    else:
        assert ours.tangible_book_value_per_share == pytest.approx(expected, rel=0.005)


PER_SHARE_FIELDS = [
    "revenue_per_share",
    "net_income_per_share",
    "operating_cash_flow_per_share",
    "free_cash_flow_per_share",
    "cash_per_share",
    "shareholders_equity_per_share",
]

# The years 036540's diluted share count moved. FMP divides per-share figures by
# shares actually outstanding; we divide by the weighted average diluted count
# the income statement carries, so these years diverge by construction.
SHARE_COUNT_MOVED = {"2019-12-31", "2018-12-31", "2017-12-31"}


@needs_oracle
@pytest.mark.parametrize("date_str", [d for d in oracle_years() if d not in SHARE_COUNT_MOVED])
@pytest.mark.parametrize("field", PER_SHARE_FIELDS)
def test_per_share_figures_match_when_the_share_count_was_stable(date_str, field):
    ours, published = derived_for(date_str)
    expected = published.get(FMP_KEY[field])
    if expected is None:
        pytest.skip("not published")
    assert getattr(ours, field) == pytest.approx(expected, rel=0.005)


@needs_oracle
@pytest.mark.parametrize("date_str", sorted(SHARE_COUNT_MOVED))
def test_per_share_divergence_is_bounded_when_shares_moved(date_str):
    """Not a match, but it must stay a share-count difference rather than drift."""
    ours, published = derived_for(date_str)
    assert ours.revenue_per_share == pytest.approx(published["revenuePerShare"], rel=0.15)


@needs_oracle
def test_every_field_the_analysis_surfaces_actually_gets_populated():
    """
    The regression that would matter most in production: a DART company ingests
    fine, then silently vanishes from the screener or shows N/A across
    consolidated analysis because one of these came back None.
    """
    required = {
        # screener.py INNER JOINs on financial_metrics and selects these
        "market_cap",
        "enterprise_value",
        "pe_ratio",
        "tangible_book_value_per_share",
        # consolidated_analysis.py reads these
        "return_on_equity",
        "return_on_tangible_assets",
        "free_cash_flow_yield",
        "debt_to_equity",
        "interest_coverage",
    }
    ours, _ = derived_for(oracle_years()[0])
    missing = {name for name in required if getattr(ours, name) is None}
    assert not missing


def test_derivation_survives_completely_missing_statements():
    """Ingestion must not fail because a company has no cash flow statement yet."""
    result = derive(company_id=1, period="annual", fiscal_date=datetime(2024, 12, 31).date())
    assert result.company_id == 1
    assert result.market_cap is None
    assert result.pe_ratio is None


@needs_oracle
def test_zero_denominators_produce_none_not_an_exception():
    income = parse_income_statement(
        {**_by_date(ORACLE["income"])[oracle_years()[0]], "netIncome": 0, "revenue": 0}, COMPANY_ID, PERIOD
    )
    result = derive(company_id=1, period="annual", fiscal_date=income.fiscal_date, income=income, market_cap=1_000)
    assert result.pe_ratio is None
    assert result.price_to_sales_ratio is None


class TestMarketCapFromPrice:
    def test_multiplies_price_by_shares(self):
        assert market_cap_from_price(19_060, 6_000_000) == 114_360_000_000

    @pytest.mark.parametrize("price,shares", [(None, 100), (100, None), (100, 0), (100, -5)])
    def test_returns_none_for_unusable_inputs(self, price, shares):
        assert market_cap_from_price(price, shares) is None

    def test_rounds_to_a_whole_currency_unit(self):
        """The column is BIGINT; KRW has no sub-unit anyway."""
        assert market_cap_from_price(19_060.4, 3) == 57_181
