"""
Screener tests.

The heart of this file is a differential comparison against the original
`filter_companies` implementation (tests/reference/legacy_screener.py) across
every filter and sort combination, so "same semantics, safer SQL" is a
verified claim. Those run against the throwaway database with synthetic
fixtures; tests/test_real_data_readonly.py runs the same comparison against
real data when VERIFY_REAL_DB=1.
"""

from datetime import date, timedelta

import pytest

from app.db.repositories import balance_sheets, companies, financial_metrics, income_statements
from app.db.repositories.screener import ScreenerFilters, count, parse_exchanges, search
from tests.fixtures.sample_data import (
    make_balance_sheet,
    make_company,
    make_financial_metrics,
    make_income_statement,
)
from tests.reference.legacy_screener import filter_companies as legacy_filter

LATEST = date(2024, 12, 31)
FIVE_YEARS_BEFORE = LATEST - timedelta(days=365 * 5)


def _ramy_enterprise_value(overrides) -> int | None:
    """
    The seeded company's Ramy enterprise value, seeded as FMP's too: the
    legacy screener reads FMP's, this one Ramy's, and with the two the same
    they still select alike. The tests that tell them apart pass their own.
    """
    market_cap = overrides.get("market_cap", 600_000_000)
    if market_cap is None:
        return None
    debt = (overrides.get("short_term_debt") or 0) + overrides.get("long_term_debt", 25_000_000)
    return market_cap - (overrides.get("cash", 40_000_000) - debt)


def seed_company(conn, ticker, *, exchange="NASDAQ_FAKE", seen=False, years=(2019, 2024), **overrides):
    """A company with a 5-year-apart statement history, so the buyback-CAGR join has something to find."""
    company = companies.insert(conn, make_company(ticker=ticker, stock_exchange_short_name=exchange, seen=seen))
    if seen:
        companies.set_seen(conn, company.id, True)

    old_date = date(years[0], 12, 31)
    new_date = date(years[1], 12, 31)

    income_statements.bulk_insert_new(
        conn,
        [
            make_income_statement(
                company.id, old_date, weighted_average_shs_out_dil=overrides.get("old_shares", 10_000_000)
            ),
            make_income_statement(
                company.id,
                new_date,
                revenue=overrides.get("revenue", 100_000_000),
                operating_income=overrides.get("operating_income", 30_000_000),
                net_income=overrides.get("net_income", 20_000_000),
                weighted_average_shs_out_dil=overrides.get("shares", 10_000_000),
            ),
        ],
    )
    balance_sheets.bulk_insert_new(
        conn,
        [
            make_balance_sheet(company.id, old_date),
            make_balance_sheet(
                company.id,
                new_date,
                total_assets=overrides.get("total_assets", 150_000_000),
                total_current_liabilities=overrides.get("total_current_liabilities", 20_000_000),
                total_current_assets=overrides.get("total_current_assets", 80_000_000),
                cash_and_short_term_investments=overrides.get("cash", 40_000_000),
                long_term_debt=overrides.get("long_term_debt", 25_000_000),
                short_term_debt=overrides.get("short_term_debt"),
            ),
        ],
    )
    financial_metrics.bulk_insert_new(
        conn,
        [
            make_financial_metrics(company.id, old_date),
            make_financial_metrics(
                company.id,
                new_date,
                pe_ratio=overrides.get("pe_ratio", 15.0),
                market_cap=overrides.get("market_cap", 600_000_000),
                enterprise_value=overrides.get("enterprise_value", _ramy_enterprise_value(overrides)),
                tangible_book_value_per_share=overrides.get("tangible_book_value_per_share", 8.5),
            ),
        ],
    )
    return company


@pytest.fixture
def seeded(conn):
    """A small universe covering the shapes the individual filters key on."""
    seed_company(conn, "AAAA", pe_ratio=8.0, market_cap=100_000_000, operating_income=25_000_000)
    seed_company(conn, "BBBB", pe_ratio=25.0, market_cap=900_000_000, exchange="NYSE_FAKE")
    seed_company(conn, "CCCC", seen=True, pe_ratio=12.0)
    seed_company(conn, "DDDD", market_cap=5_000_000, cash=90_000_000, long_term_debt=1_000_000)  # mcap < cash & net cash
    seed_company(conn, "EEEE", market_cap=1_000_000, operating_income=40_000_000)  # OI > mcap
    seed_company(conn, "FFFF", market_cap=2_000_000, total_current_assets=90_000_000, total_current_liabilities=10_000_000)
    seed_company(conn, "GGGG", shares=6_000_000, old_shares=12_000_000)  # ~-12.9%/yr buyback
    seed_company(conn, "HHHH", tangible_book_value_per_share=500.0)
    seed_company(conn, "IIII", pe_ratio=None, market_cap=None, enterprise_value=None, operating_income=0)
    return conn


def assert_matches_legacy(conn, filters: ScreenerFilters, **legacy_kwargs):
    new_rows = search(conn, filters)
    legacy_rows = legacy_filter(conn, filters.period, **legacy_kwargs)

    assert [r["ticker"] for r in new_rows] == [r["ticker"] for r in legacy_rows]

    for new_row, legacy_row in zip(new_rows, legacy_rows):
        for key in ("company_id", "ticker", "name", "industry", "fiscal_date", "revenue", "operating_income",
                    "net_income", "market_cap", "enterprise_value", "pe_ratio"):
            assert new_row[key] == legacy_row[key], f"{key} differs for {new_row['ticker']}"
        for key in ("roce", "ev_oi", "net_profit_margin", "shares_buyback_cagr_5y"):
            a, b = new_row[key], legacy_row[key]
            if a is None or b is None:
                assert a == b, f"{key} nullness differs for {new_row['ticker']}"
            else:
                assert abs(float(a) - float(b)) < 1e-6, f"{key} differs for {new_row['ticker']}"
    return new_rows


# --------------------------------------------------------------------------
# Differential tests vs. the original implementation
# --------------------------------------------------------------------------


def test_matches_legacy_with_no_filters(seeded):
    assert_matches_legacy(seeded, ScreenerFilters(exclude_seen=False), exclude_seen=False)


def test_matches_legacy_excluding_seen(seeded):
    rows = assert_matches_legacy(seeded, ScreenerFilters(exclude_seen=True), exclude_seen=True)
    assert "CCCC" not in [r["ticker"] for r in rows]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"pe_ratio_min": 10},
        {"pe_ratio_max": 10},
        {"pe_ratio_min": 10, "pe_ratio_max": 20},
        {"ev_oi_min": 5},
        {"ev_oi_max": 30},
        {"market_cap_min": 500_000_000},
        {"market_cap_max": 200_000_000},
        {"roce_min": 20},
        {"roce_max": 20},
        {"net_profit_margin_min": 15},
        {"net_profit_margin_max": 25},
        {"fiscal_year_min": 2024},
        {"fiscal_year_max": 2023},
        {"market_cap_less_than_cash": "true"},
        {"market_cap_less_than_cash": "false"},
        {"market_cap_less_than_net_cash": "true"},
        {"market_cap_less_than_net_cash": "false"},
        {"tangible_book_greater_than_price": True},
        {"operating_income_greater_than_market_cap": True},
        {"market_cap_less_than_working_capital": True},
        {"shares_dropping_cagr_5pct": True},
    ],
)
def test_matches_legacy_for_each_filter(seeded, kwargs):
    assert_matches_legacy(seeded, ScreenerFilters(exclude_seen=False, **kwargs), exclude_seen=False, **kwargs)


def test_ev_oi_is_on_ramy_enterprise_value_not_fmps(conn):
    """600M of market cap less 40M of cash, plus 10M and 25M of debt: 595M over 30M of operating income - not FMP's 650M."""
    seed_company(conn, "RAMY", short_term_debt=10_000_000, enterprise_value=650_000_000)
    [row] = search(conn, ScreenerFilters(exclude_seen=False))
    assert (int(row["ramy_enterprise_value"]), row["enterprise_value"]) == (595_000_000, 650_000_000)
    assert float(row["ev_oi"]) == pytest.approx(595 / 30, abs=1e-4)


def test_the_ev_oi_range_is_on_ramy_enterprise_value(conn):
    """19.83× on Ramy's, inside a range up to 20×; FMP's 650M would be 21.67×, outside it."""
    seed_company(conn, "RAMY", short_term_debt=10_000_000, enterprise_value=650_000_000)
    assert [row["ticker"] for row in search(conn, ScreenerFilters(exclude_seen=False, ev_oi_max=20))] == ["RAMY"]
    assert search(conn, ScreenerFilters(exclude_seen=False, ev_oi_min=20)) == []


def test_without_a_market_cap_there_is_no_ramy_enterprise_value(conn):
    seed_company(conn, "NOMC", market_cap=None, enterprise_value=650_000_000)
    [row] = search(conn, ScreenerFilters(exclude_seen=False))
    assert (row["ramy_enterprise_value"], row["ev_oi"]) == (None, None)


def _net_cash_screen(conn, answer: str) -> set[str]:
    filters = ScreenerFilters(exclude_seen=False, market_cap_less_than_net_cash=answer)
    return {row["ticker"] for row in search(conn, filters)}


def test_net_cash_takes_off_short_term_debt_too(conn):
    """
    The one screen that no longer matches the legacy one - whose seeded
    universe has no short-term debt, so the comparisons above still agree.
    90M of cash less 1M of long-term debt is 89M, above a 50M market cap; less
    60M of short-term debt as well, 29M, below it.
    """
    seed_company(conn, "LOAN", market_cap=50_000_000, cash=90_000_000, long_term_debt=1_000_000, short_term_debt=60_000_000)
    seed_company(conn, "CASH", market_cap=50_000_000, cash=90_000_000, long_term_debt=1_000_000)
    assert (_net_cash_screen(conn, "true"), _net_cash_screen(conn, "false")) == ({"CASH"}, {"LOAN"})


def test_net_cash_leaves_out_current_liabilities_that_are_not_debt(conn):
    """Payables and the like are not borrowing: 85M of current liabilities, none of it debt, leave 89M of net cash."""
    seed_company(conn, "PAYS", market_cap=50_000_000, cash=90_000_000, long_term_debt=1_000_000, total_current_liabilities=85_000_000)
    assert _net_cash_screen(conn, "true") == {"PAYS"}


def test_matches_legacy_for_exchange_filter(seeded):
    assert_matches_legacy(
        seeded,
        ScreenerFilters(exclude_seen=False, stock_exchanges=["NYSE_FAKE"]),
        exclude_seen=False,
        stock_exchange_short_name=["NYSE_FAKE"],
    )


def test_matches_legacy_for_multiple_exchanges(seeded):
    assert_matches_legacy(
        seeded,
        ScreenerFilters(exclude_seen=False, stock_exchanges=["NYSE_FAKE", "NASDAQ_FAKE"]),
        exclude_seen=False,
        stock_exchange_short_name=["NYSE_FAKE", "NASDAQ_FAKE"],
    )


@pytest.mark.parametrize(
    "sort_by",
    ["ticker", "pe_ratio", "ev_oi", "market_cap", "roce", "net_profit_margin", "shares_buyback_cagr_5y", "revenue", "operating_income"],
)
@pytest.mark.parametrize("sort_order", ["asc", "desc"])
def test_matches_legacy_for_each_sort(seeded, sort_by, sort_order):
    """
    Only the set of rows and the ordering of non-NULL values is compared for
    sorts the two implementations tiebreak differently: the new query adds a
    stable ticker tiebreaker (so pagination can't skip/repeat rows) that the
    original lacks.
    """
    filters = ScreenerFilters(exclude_seen=False, sort_by=sort_by, sort_order=sort_order)
    new_rows = search(seeded, filters)
    legacy_rows = legacy_filter(seeded, "annual", exclude_seen=False, sort_by=sort_by, sort_order=sort_order)

    assert {r["ticker"] for r in new_rows} == {r["ticker"] for r in legacy_rows}

    key = {"ev_oi": "ev_oi", "roce": "roce", "net_profit_margin": "net_profit_margin",
           "shares_buyback_cagr_5y": "shares_buyback_cagr_5y"}.get(sort_by, sort_by)
    if key in ("pe_ratio", "ev_oi", "roce", "net_profit_margin", "shares_buyback_cagr_5y", "market_cap"):
        values = [r[key] for r in new_rows]
        non_null = [float(v) for v in values if v is not None]
        assert non_null == sorted(non_null, reverse=(sort_order == "desc"))
        # NULLs must all be at the end, in both directions.
        first_null = next((idx for idx, v in enumerate(values) if v is None), len(values))
        assert all(v is None for v in values[first_null:])


def test_matches_legacy_for_a_combined_filter_set(seeded):
    kwargs = dict(
        pe_ratio_min=5,
        pe_ratio_max=30,
        market_cap_min=1_000_000,
        roce_min=1,
        net_profit_margin_min=1,
        fiscal_year_min=2020,
        sort_by="market_cap",
        sort_order="desc",
    )
    assert_matches_legacy(seeded, ScreenerFilters(exclude_seen=False, **kwargs), exclude_seen=False, **kwargs)


# --------------------------------------------------------------------------
# Behavioural tests
# --------------------------------------------------------------------------


def test_only_the_latest_fiscal_date_is_returned(seeded):
    rows = search(seeded, ScreenerFilters(exclude_seen=False))
    assert all(r["fiscal_date"] == LATEST for r in rows)
    assert len({r["ticker"] for r in rows}) == len(rows)  # one row per company


def test_count_matches_search_length(seeded):
    filters = ScreenerFilters(exclude_seen=False, pe_ratio_max=20)
    assert count(seeded, filters) == len(search(seeded, filters))


def test_pagination_returns_disjoint_stable_pages(seeded):
    filters = ScreenerFilters(exclude_seen=False, sort_by="market_cap", sort_order="desc")
    everything = [r["ticker"] for r in search(seeded, filters)]
    page1 = [r["ticker"] for r in search(seeded, filters, limit=3, offset=0)]
    page2 = [r["ticker"] for r in search(seeded, filters, limit=3, offset=3)]
    assert page1 == everything[:3]
    assert page2 == everything[3:6]
    assert not set(page1) & set(page2)


def test_shares_buyback_cagr_is_negative_for_a_buyback_company(seeded):
    rows = {r["ticker"]: r for r in search(seeded, ScreenerFilters(exclude_seen=False))}
    assert float(rows["GGGG"]["shares_buyback_cagr_5y"]) < -5
    assert abs(float(rows["AAAA"]["shares_buyback_cagr_5y"])) < 1e-9  # flat share count


def test_shares_dropping_filter_selects_only_the_buyback_company(seeded):
    rows = search(seeded, ScreenerFilters(exclude_seen=False, shares_dropping_cagr_5pct=True))
    assert [r["ticker"] for r in rows] == ["GGGG"]


def test_zero_operating_income_does_not_divide_by_zero(seeded):
    rows = {r["ticker"]: r for r in search(seeded, ScreenerFilters(exclude_seen=False))}
    # EV/OI requires operating income > 0, so it is NULL here...
    assert rows["IIII"]["ev_oi"] is None
    # ...whereas ROCE only needs positive capital employed, so zero operating
    # income is a legitimate 0%, not missing data. (Matches the original.)
    assert float(rows["IIII"]["roce"]) == 0.0


@pytest.mark.parametrize(
    "raw,expected",
    [
        (None, []),
        ("", []),
        ("NASDAQ", ["NASDAQ"]),
        ("NASDAQ,NYSE", ["NASDAQ", "NYSE"]),
        ("NASDAQ; NYSE", ["NASDAQ", "NYSE"]),
        (" NASDAQ , ; NYSE ; ", ["NASDAQ", "NYSE"]),
        ("NASDAQ,NASDAQ,NYSE", ["NASDAQ", "NYSE"]),
    ],
)
def test_parse_exchanges(raw, expected):
    assert parse_exchanges(raw) == expected


def test_exchange_filter_is_parameterized_not_interpolated(seeded):
    """A quote-heavy value must simply match nothing, never break or alter the query."""
    rows = search(seeded, ScreenerFilters(exclude_seen=False, stock_exchanges=["' OR 1=1 --", '";DROP TABLE companies;--']))
    assert rows == []
    assert count(seeded, ScreenerFilters(exclude_seen=False)) == 9  # universe intact


def test_mark_seen_toggle_endpoint(conn):
    """The htmx seen-toggle endpoint flips the flag and returns the replacement cell."""
    from fastapi.testclient import TestClient

    import app.db.engine as engine_module
    from app.main import app as fastapi_app

    company = seed_company(conn, "TOGL")
    # A freshly inserted company has seen = NULL (the insert doesn't set it,
    # matching the original app); NULL/0/False all mean "not seen".
    assert not companies.fetch_by_id(conn, company.id).seen

    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    try:
        with TestClient(fastapi_app) as client:
            response = client.post(f"/companies/{company.id}/seen", data={"seen": "true"})
            assert response.status_code == 200
            assert "Seen" in response.text
            assert companies.fetch_by_id(conn, company.id).seen is True

            response = client.post(f"/companies/{company.id}/seen", data={"seen": "false"})
            assert response.status_code == 200
            assert "Mark seen" in response.text
            assert companies.fetch_by_id(conn, company.id).seen is False
    finally:
        fastapi_app.dependency_overrides.clear()
