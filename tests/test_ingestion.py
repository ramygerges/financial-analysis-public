"""
Ingestion tests. Every FMP call is mocked with respx - no network, and writes
only ever land in the throwaway test database.
"""

import httpx
import pytest
import respx

from app.db.repositories import balance_sheets, companies, income_statements
from app.services.fmp_client import FMPClient, FMPError
from app.services.fmp_parsing import wacc_by_year
from app.services.ingestion import discover_new_tickers, ingest_ticker

API_KEY = "test-key"
TICKER = "TSTX"

PROFILE = {
    "symbol": TICKER,
    "companyName": "Testonic Widgets Inc",
    "exchange": "Test Stock Exchange",
    "exchangeShortName": "TSTX_EX",
    "mktCap": 1_000_000_000,
    "currency": "USD",
    "industry": "Widgets",
    "description": "Fictional.",
    "fullTimeEmployees": "500",
}


def income_row(date, **overrides):
    row = {
        "date": date, "reportedCurrency": "USD", "revenue": 100_000_000, "costOfRevenue": 40_000_000,
        "grossProfit": 60_000_000, "grossProfitRatio": 0.6, "operatingExpenses": 30_000_000,
        "operatingIncome": 30_000_000, "operatingIncomeRatio": 0.3, "netIncome": 20_000_000,
        "netIncomeRatio": 0.2, "epsdiluted": 2.0, "weightedAverageShsOutDil": 10_000_000,
    }
    row.update(overrides)
    return row


def balance_row(date, **overrides):
    row = {
        "date": date, "reportedCurrency": "USD", "totalCurrentAssets": 80_000_000,
        "propertyPlantEquipmentNet": 50_000_000, "totalNonCurrentAssets": 70_000_000,
        "totalAssets": 150_000_000, "totalCurrentLiabilities": 20_000_000, "totalLiabilities": 50_000_000,
        "commonStock": 1_000_000, "totalStockholdersEquity": 100_000_000,
        "cashAndShortTermInvestments": 40_000_000, "goodwill": 5_000_000,
    }
    row.update(overrides)
    return row


def cash_flow_row(date, **overrides):
    row = {
        "date": date, "reportedCurrency": "USD", "netIncome": 20_000_000,
        "depreciationAndAmortization": 5_000_000, "operatingCashFlow": 28_000_000,
        "capitalExpenditure": -6_000_000, "freeCashFlow": 22_000_000,
    }
    row.update(overrides)
    return row


def metrics_row(date, **overrides):
    row = {"date": date, "marketCap": 600_000_000, "enterpriseValue": 650_000_000, "peRatio": 15.0, "roe": 0.2}
    row.update(overrides)
    return row


def mock_fmp(
    profile=PROFILE,
    income=None,
    balance=None,
    cash_flow=None,
    metrics=None,
    dcf=None,
    screener=None,
):
    """
    Route every FMP endpoint to canned JSON. The profile response echoes back
    whichever ticker was requested, so multi-ticker tests don't all collide on
    the same UNIQUE(ticker, exchange) row.
    """

    def profile_response(request):
        if not profile:
            return httpx.Response(200, json=[])
        requested = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=[dict(profile, symbol=requested)])

    respx.get(url__regex=r".*/api/v3/profile/.*").mock(side_effect=profile_response)
    respx.get(url__regex=r".*/api/v3/income-statement/.*").mock(
        return_value=httpx.Response(200, json=income or [])
    )
    respx.get(url__regex=r".*/api/v3/balance-sheet-statement/.*").mock(
        return_value=httpx.Response(200, json=balance or [])
    )
    respx.get(url__regex=r".*/api/v3/cash-flow-statement/.*").mock(
        return_value=httpx.Response(200, json=cash_flow or [])
    )
    respx.get(url__regex=r".*/api/v3/key-metrics/.*").mock(
        return_value=httpx.Response(200, json=metrics or [])
    )
    respx.get(url__regex=r".*/api/v3/stock-screener.*").mock(
        return_value=httpx.Response(200, json=screener or [])
    )
    return respx.get(url__regex=r".*/api/v4/advanced_discounted_cash_flow.*").mock(
        return_value=httpx.Response(200, json=dcf or [])
    )


@respx.mock
async def test_ingest_creates_company_and_all_statement_types(conn):
    mock_fmp(
        income=[income_row("2023-12-31"), income_row("2024-12-31")],
        balance=[balance_row("2023-12-31"), balance_row("2024-12-31")],
        cash_flow=[cash_flow_row("2023-12-31"), cash_flow_row("2024-12-31")],
        metrics=[metrics_row("2023-12-31"), metrics_row("2024-12-31")],
        dcf=[{"year": "2023", "wacc": 0.081}, {"year": "2024", "wacc": 0.092}],
    )

    async with FMPClient(API_KEY) as client:
        result = await ingest_ticker(conn, client, TICKER, "annual")

    assert result.ok, result.error
    assert result.company_created is True
    assert (result.income_statements, result.balance_sheets, result.cash_flow_statements, result.financial_metrics) == (2, 2, 2, 2)

    company = companies.fetch_from_ticker(conn, TICKER)
    assert company is not None
    assert len(income_statements.fetch_all_for_company_and_period(conn, company.id, "annual")) == 2

    # WACC is matched to each statement's own fiscal year.
    stored = {b.fiscal_date.year: b.wacc for b in balance_sheets.fetch_all_for_company(conn, company.id)}
    assert stored[2023] == pytest.approx(0.08, abs=0.01)  # DECIMAL(20,2) rounds on the way in
    assert stored[2024] == pytest.approx(0.09, abs=0.01)


@respx.mock
async def test_advanced_dcf_is_fetched_once_per_company_not_per_statement(conn):
    """The original re-downloaded the whole DCF history for every backfilled year."""
    dates = [f"{year}-12-31" for year in range(2015, 2025)]  # 10 balance sheets
    dcf_route = mock_fmp(
        income=[income_row(d) for d in dates],
        balance=[balance_row(d) for d in dates],
        cash_flow=[cash_flow_row(d) for d in dates],
        metrics=[metrics_row(d) for d in dates],
        dcf=[{"year": str(y), "wacc": 0.08} for y in range(2015, 2025)],
    )

    async with FMPClient(API_KEY) as client:
        result = await ingest_ticker(conn, client, TICKER, "annual")

    assert result.balance_sheets == 10
    assert dcf_route.call_count == 1


@respx.mock
async def test_ingest_is_idempotent_and_only_inserts_new_dates(conn):
    first = [income_row("2023-12-31")]
    mock_fmp(income=first, balance=[balance_row("2023-12-31")], cash_flow=[cash_flow_row("2023-12-31")], metrics=[metrics_row("2023-12-31")])

    async with FMPClient(API_KEY) as client:
        first_result = await ingest_ticker(conn, client, TICKER, "annual")
        assert first_result.income_statements == 1

        # Re-running with the same data inserts nothing...
        second_result = await ingest_ticker(conn, client, TICKER, "annual")
        assert second_result.total_inserted == 0
        assert second_result.company_created is False

    respx.reset()
    mock_fmp(
        income=[income_row("2023-12-31"), income_row("2024-12-31")],
        balance=[balance_row("2023-12-31")],
        cash_flow=[cash_flow_row("2023-12-31")],
        metrics=[metrics_row("2023-12-31")],
    )
    async with FMPClient(API_KEY) as client:
        third_result = await ingest_ticker(conn, client, TICKER, "annual")

    # ...but a genuinely new fiscal date is picked up.
    assert third_result.income_statements == 1
    assert third_result.balance_sheets == 0

    company = companies.fetch_from_ticker(conn, TICKER)
    assert len(income_statements.fetch_all_for_company(conn, company.id)) == 2


@respx.mock
async def test_unknown_ticker_reports_an_error_and_writes_nothing(conn):
    mock_fmp(profile=None)

    async with FMPClient(API_KEY) as client:
        result = await ingest_ticker(conn, client, "NOPE", "annual")

    assert not result.ok
    assert "No company profile" in result.error
    assert companies.fetch_from_ticker(conn, "NOPE") is None


@respx.mock
async def test_statements_missing_required_fields_are_skipped_not_fatal(conn):
    mock_fmp(
        income=[income_row("2023-12-31"), income_row("2024-12-31", revenue=None)],
        balance=[balance_row("2023-12-31", totalAssets=None)],
        cash_flow=[cash_flow_row("2023-12-31")],
        metrics=[metrics_row("2023-12-31")],
    )

    async with FMPClient(API_KEY) as client:
        result = await ingest_ticker(conn, client, TICKER, "annual")

    assert result.ok
    assert result.income_statements == 1  # the null-revenue row was skipped
    assert result.balance_sheets == 0
    assert result.cash_flow_statements == 1


@respx.mock
async def test_period_is_passed_through_and_kept_separate(conn):
    mock_fmp(
        income=[income_row("2024-09-30")],
        balance=[balance_row("2024-09-30")],
        cash_flow=[cash_flow_row("2024-09-30")],
        metrics=[metrics_row("2024-09-30")],
    )

    async with FMPClient(API_KEY) as client:
        await ingest_ticker(conn, client, TICKER, "quarter")

    company = companies.fetch_from_ticker(conn, TICKER)
    assert len(income_statements.fetch_all_for_company_and_period(conn, company.id, "quarter")) == 1
    assert len(income_statements.fetch_all_for_company_and_period(conn, company.id, "annual")) == 0


@respx.mock
async def test_create_missing_company_false_refuses_to_create(conn):
    mock_fmp(income=[income_row("2023-12-31")])

    async with FMPClient(API_KEY) as client:
        result = await ingest_ticker(conn, client, "GHOST", "annual", create_missing_company=False)

    assert not result.ok
    assert "not in the database" in result.error


@respx.mock
async def test_discover_new_tickers_excludes_existing_etfs_and_funds(conn):
    companies.insert(conn, __import__("tests.fixtures.sample_data", fromlist=["make_company"]).make_company(ticker="OLD1"))
    mock_fmp(
        screener=[
            {"symbol": "OLD1"},
            {"symbol": "NEW1"},
            {"symbol": "NEW2"},
            {"symbol": "ETF1", "isEtf": True},
            {"symbol": "FUND1", "isFund": True},
            {"noSymbol": True},
        ]
    )

    async with FMPClient(API_KEY) as client:
        tickers, breakdown = await discover_new_tickers(conn, client)

    assert tickers == ["NEW1", "NEW2"]
    assert breakdown == {"total_screened": 6, "already_tracked": 1, "skipped_etf_fund": 2, "new_tickers": 2}


# --------------------------------------------------------------------------
# FMP client behaviour
# --------------------------------------------------------------------------


@respx.mock
async def test_client_retries_on_rate_limit_then_succeeds():
    route = respx.get(url__regex=r".*/api/v3/profile/.*").mock(
        side_effect=[
            httpx.Response(429, text="slow down"),
            httpx.Response(200, json=[PROFILE]),
        ]
    )

    async with FMPClient(API_KEY) as client:
        profile = await client.get_company_profile(TICKER)

    assert profile["symbol"] == TICKER
    assert route.call_count == 2


@respx.mock
async def test_client_raises_on_unauthorized_without_retrying():
    route = respx.get(url__regex=r".*/api/v3/profile/.*").mock(return_value=httpx.Response(401, text="bad key"))

    async with FMPClient(API_KEY) as client:
        with pytest.raises(FMPError):
            await client.get_company_profile(TICKER)

    assert route.call_count == 1


@respx.mock
async def test_client_surfaces_fmp_error_message_payloads():
    respx.get(url__regex=r".*/api/v3/income-statement/.*").mock(
        return_value=httpx.Response(200, json={"Error Message": "Limit reached"})
    )

    async with FMPClient(API_KEY) as client:
        with pytest.raises(FMPError, match="Limit reached"):
            await client.get_income_statements(TICKER, "annual")


@respx.mock
async def test_client_sends_the_api_key_and_period():
    route = respx.get(url__regex=r".*/api/v3/income-statement/.*").mock(return_value=httpx.Response(200, json=[]))

    async with FMPClient(API_KEY) as client:
        await client.get_income_statements(TICKER, "quarter")

    request_url = route.calls[0].request.url
    assert request_url.params["apikey"] == API_KEY
    assert request_url.params["period"] == "quarter"


def test_wacc_by_year_indexes_and_skips_unparseable_rows():
    assert wacc_by_year(
        [
            {"year": "2023", "wacc": 0.08},
            {"year": 2024, "wacc": "0.09"},
            {"year": None, "wacc": 0.1},
            {"year": "2025", "wacc": None},
            {"year": "notayear", "wacc": 0.11},
        ]
    ) == {2023: 0.08, 2024: 0.09}


def _mock_two_years():
    dates = ["2023-12-31", "2024-12-31"]
    return mock_fmp(
        income=[income_row(d) for d in dates],
        balance=[balance_row(d) for d in dates],
        cash_flow=[cash_flow_row(d) for d in dates],
        metrics=[metrics_row(d) for d in dates],
        dcf=[{"year": "2023", "wacc": 0.08}, {"year": "2024", "wacc": 0.09}],
    )


@respx.mock
async def test_replace_existing_refetches_rows_already_stored(conn):
    """
    Normal ingestion inserts only fiscal dates it doesn't have, so a corrected
    mapping never reaches a row that already exists. `replace_existing` is what
    makes a re-ingest after a mapping fix actually change anything.
    """
    _mock_two_years()
    async with FMPClient(API_KEY) as client:
        first = await ingest_ticker(conn, client, TICKER, "annual")
        again = await ingest_ticker(conn, client, TICKER, "annual")
        forced = await ingest_ticker(conn, client, TICKER, "annual", replace_existing=True)

    assert first.total_inserted > 0
    assert again.total_inserted == 0, "a second plain run should be a no-op"
    assert forced.total_inserted == first.total_inserted
    assert forced.replaced > 0


@respx.mock
async def test_replace_existing_leaves_the_other_period_alone(conn):
    """
    The regression this exists to prevent: deleting a company's rows outright and
    re-running one period silently empties the other. JVM lost its quarterly
    balance sheets and metrics exactly that way while keeping its annual ones.
    """
    _mock_two_years()
    async with FMPClient(API_KEY) as client:
        await ingest_ticker(conn, client, TICKER, "annual")
        await ingest_ticker(conn, client, TICKER, "quarter")
        company = companies.fetch_from_ticker(conn, TICKER)
        before = len(income_statements.fetch_all_for_company_and_period(conn, company.id, "quarter"))

        await ingest_ticker(conn, client, TICKER, "annual", replace_existing=True)

    after = len(income_statements.fetch_all_for_company_and_period(conn, company.id, "quarter"))
    assert before > 0
    assert after == before, "replacing the annual period must not touch quarterly rows"


@respx.mock
async def test_a_normal_run_reports_nothing_replaced(conn):
    _mock_two_years()
    async with FMPClient(API_KEY) as client:
        result = await ingest_ticker(conn, client, TICKER, "annual")
    assert result.replaced == 0
