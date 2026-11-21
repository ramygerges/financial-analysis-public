"""
The Docker demo's made-up companies (app/demo_data.py): that their books are
books - balanced, carried from one period to the next, a year the sum of its
quarters - that their prices meet their market caps, and that none of it
reaches the app unless DEMO_MODE is on.
"""

import importlib.util
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import demo_data
from app.services import portfolio_refresh, providers
from app.services.provider import ProviderError


@pytest.fixture
def demo_mode(monkeypatch):
    monkeypatch.setattr(demo_data, "get_settings", lambda: SimpleNamespace(demo_mode=True))


@pytest.mark.parametrize("ticker", list(demo_data.PROFILES_BY_TICKER))
def test_every_balance_sheet_balances_and_cash_carries(ticker):
    company = demo_data.simulate(ticker)
    for rows in (company.annual, company.interim):
        previous_cash = None
        for _, balance, cash_flow, _ in rows:
            # Within the few units each line loses to whole-number rounding.
            assert abs(balance.total_assets - balance.total_liabilities - balance.total_stockholders_equity) <= 5
            if previous_cash is not None:
                assert cash_flow.cash_at_beginning_of_period == previous_cash
            assert cash_flow.cash_at_end_of_period == balance.cash_and_short_term_investments
            previous_cash = cash_flow.cash_at_end_of_period


def test_a_years_flows_are_its_quarters():
    company = demo_data.simulate("CBLT")
    for income, *_ in company.annual:
        quarters = [i for i, *_ in company.interim if i.fiscal_date.year == income.fiscal_date.year]
        if len(quarters) == 4:
            assert abs(sum(q.revenue for q in quarters) - income.revenue) <= 4
            assert abs(sum(q.operating_income for q in quarters) - income.operating_income) <= 4


def test_annual_runs_2015_to_2025_and_quarters_to_the_last_quarter_end():
    company = demo_data.simulate("BWTR")
    assert [i.fiscal_date for i, *_ in company.annual] == [date(year, 12, 31) for year in range(2015, 2026)]
    assert company.interim[0][0].fiscal_date == date(2021, 3, 31)
    assert company.interim[-1][0].fiscal_date == demo_data.LAST_QUARTER_END


def test_a_half_year_reporter_reports_halves():
    dates = [i.fiscal_date for i, *_ in demo_data.simulate("2839.HK").interim]
    assert {(d.month, d.day) for d in dates} == {(6, 30), (12, 31)}
    assert dates[-1] == date(2026, 6, 30)


def test_the_year_end_close_is_the_market_cap_over_diluted_shares(demo_mode):
    company = demo_data.simulate("MDWB")
    closes = demo_data.price_history("MDWB", date(2026, 11, 20)).closes
    for income, _, _, metrics in company.annual:
        day = income.fiscal_date
        while day not in closes:  # a year end on a weekend: the Friday before
            day -= timedelta(days=1)
        assert closes[day] == pytest.approx(metrics.market_cap / income.weighted_average_shs_out_dil, abs=0.01)


def test_a_days_close_is_the_same_whichever_day_it_is_asked_for():
    earlier = demo_data.price_history("NGFR", date(2026, 11, 2)).closes
    later = demo_data.price_history("NGFR", date(2026, 11, 20)).closes
    assert max(earlier) == date(2026, 11, 2)
    assert all(later[day] == close for day, close in earlier.items())


def test_the_price_is_in_the_companys_own_currency():
    history = demo_data.price_history("487A.T", date(2026, 11, 20))
    assert history.currency == "JPY"
    assert all(close == int(close) for close in history.closes.values())


def test_tickers_are_unique_and_never_the_portfolios():
    tickers = [profile.ticker for profile in demo_data.PROFILES]
    assert len(tickers) == len(set(tickers))
    assert not set(tickers) & {lot.ticker for lot in demo_data.PORTFOLIO}


class RecordingClient:
    def __init__(self):
        self.asked = []

    async def price_history(self, symbol):
        self.asked.append(symbol)
        return demo_data.PriceHistory(symbol=symbol, closes={date(2026, 1, 2): 1.0})


async def test_without_demo_mode_prices_come_from_yahoo_as_ever():
    client = RecordingClient()
    portfolio_refresh._price_history_cache.pop("CBLT", None)
    await portfolio_refresh.fetch_price_history(client, "CBLT")
    portfolio_refresh._price_history_cache.pop("CBLT", None)
    assert client.asked == ["CBLT"]
    assert not demo_data.is_demo_ticker("CBLT")


async def test_in_demo_mode_a_demo_companys_prices_are_made_up(demo_mode):
    client = RecordingClient()
    history = await portfolio_refresh.fetch_price_history(client, "cblt")
    assert client.asked == []
    assert history.name == "Cobalt Cloud Systems"
    # A real ticker still goes to Yahoo.
    await portfolio_refresh.fetch_price_history(client, "ZZZZ-NOT-DEMO")
    portfolio_refresh._price_history_cache.pop("ZZZZ-NOT-DEMO", None)
    assert client.asked == ["ZZZZ-NOT-DEMO"]


def test_no_fmp_key_says_how_to_set_one(monkeypatch):
    monkeypatch.setattr(providers, "get_settings", lambda: SimpleNamespace(financial_modeling_prep_api_key=None))
    with pytest.raises(ProviderError, match="FINANCIAL_MODELING_PREP_API_KEY"):
        providers.fmp_api_key()


def test_the_seed_refuses_without_demo_mode(monkeypatch):
    path = Path(__file__).resolve().parent.parent / "scripts" / "seed_demo.py"
    spec = importlib.util.spec_from_file_location("seed_demo", path)
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    monkeypatch.setattr(seed, "get_settings", lambda: SimpleNamespace(demo_mode=False))
    with pytest.raises(SystemExit, match="DEMO_MODE is off"):
        seed.main()
