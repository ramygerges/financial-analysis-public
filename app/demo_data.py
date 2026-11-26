"""
The made-up companies the Docker demo ships with, and the prices that go with them.

Nothing here is real. Each company is a handful of parameters - how fast it
grows, what margins it earns, how much cash and debt it carries, what the
market pays for it - and `simulate` keeps its books from them a quarter at a
time, from the start of 2015 to the latest quarter end:

- **The statements are a set of books, not independent random numbers.** Every
  change in an asset is paid for in cash or carried by a liability or equity,
  so each balance sheet balances, and cash at one period's end is the next
  one's start. A year's flows are its four quarters', a half year's its two.
- **The prices are made from the statements.** At each quarter end the market
  pays a multiple of the trailing year's operating income for the business,
  plus its net cash; between quarter ends the price wanders there day by day.
  So the market cap stored for a fiscal date is that day's close times the
  diluted share count, and Consolidated Analysis' year-end comparisons meet
  the same price the market cap was built from.

Seeded, so the same companies come out every time: `app/demo_seed.py`
writes the statements once, and `price_history` rebuilds the prices on demand -
read only while `DEMO_MODE` is on, in place of Yahoo, which has never heard of
these tickers (services/portfolio_refresh.py).
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from functools import lru_cache

from app.config import get_settings
from app.models import BalanceSheet, CashFlowStatement, Company, FinancialMetrics, IncomeStatement
from app.services.derived_metrics import derive
from app.services.yahoo_client import PriceHistory

# What `companies.data_source` says for these, so nothing mistakes them for
# a provider's: Consolidated Analysis' Update has nowhere to fetch them from.
DEMO_SOURCE = "demo"

FIRST_YEAR = 2015
# The latest quarter end the books are kept to: what the companies would have
# reported by the demo's own date, a stable snapshot rather than "today".
LAST_QUARTER_END = date(2026, 9, 30)
# Quarterly (or half-yearly) statements are written from here on - five years
# or so is what a quarterly view needs, and the annual ones go back to 2015.
FIRST_INTERIM_YEAR = 2021

QUARTER_ENDS = ((3, 31), (6, 30), (9, 30), (12, 31))
# How a year's revenue falls across its quarters.
SEASONALITY = (0.24, 0.25, 0.25, 0.26)


Param = float | tuple[float, ...]


def _at(value: Param, year: int) -> float:
    """A parameter's value in `year`: a constant, or one entry a year from FIRST_YEAR, the last one carried on."""
    if isinstance(value, tuple):
        return value[min(year - FIRST_YEAR, len(value) - 1)]
    return value


@dataclass(frozen=True)
class Profile:
    """
    One company's character. Money is in `currency`'s major unit; rates are
    fractions a year. A tuple is a path, one value a year from 2015.
    """

    ticker: str
    name: str
    industry: str
    exchange: str  # short name, as FMP has it: NYSE, NASDAQ, JPX, HKSE, XETRA
    exchange_name: str
    currency: str
    description: str
    employees: int
    revenue: float  # 2015's
    growth: Param  # revenue growth, from 2016
    gross_margin: Param
    op_margin: Param
    shares: float  # diluted, at the start of 2015
    ev_oi: float  # what the market pays for a year's operating income, over time
    rnd: float = 0.0  # R&D, as a share of revenue
    sbc: float = 0.01  # stock-based compensation, as a share of revenue
    capex: Param = 0.04  # as a share of revenue
    ppe: float = 0.35  # starting PP&E, as a share of revenue
    depreciation: float = 0.11  # a year's, as a share of PP&E
    cash: float = 0.15  # starting cash, as a share of revenue
    min_cash: float = 0.05  # borrowed up to when spending would take cash under it
    sti: float = 0.3  # the share of cash in short-term investments
    debt: float = 0.2  # starting debt, as a share of revenue
    debt_target: Param = 0.2  # debt above this share of revenue is paid down
    rate: float = 0.05  # interest on debt
    dso: Param = 45.0
    dio: float = 50.0
    dpo: float = 40.0
    goodwill: float = 0.1  # starting goodwill, as a share of revenue
    payout: Param = 0.0  # dividends, as a share of the quarter's profit
    share_change: Param = 0.0  # a year's: negative is buybacks, positive dilution
    tax: float = 0.22
    wacc: float = 0.09
    # When the operating income is small, the market values the business on
    # this margin of its revenue instead: a loss-maker is still worth something.
    floor_margin: float = 0.03
    # How much of its net cash the market counts. Below 1, a cash pile it
    # discounts - which is how a market cap ends up under the company's cash.
    cash_credit: float = 1.0
    volatility: float = 0.016  # of the daily close
    acquisition: tuple[int, int, float] | None = None  # (year, quarter 1-4, size as a share of revenue)
    halves: bool = False  # reports half years rather than quarters, as many Hong Kong companies do
    seed: int = 0


@dataclass
class Period:
    """One reporting period's figures, before they become statement rows."""

    start: date
    end: date
    revenue: float = 0.0
    cogs: float = 0.0
    rnd: float = 0.0
    sga: float = 0.0
    operating_income: float = 0.0
    depreciation: float = 0.0
    interest_expense: float = 0.0
    interest_income: float = 0.0
    tax: float = 0.0
    net_income: float = 0.0
    sbc: float = 0.0
    d_receivables: float = 0.0
    d_inventory: float = 0.0
    d_payables: float = 0.0
    capex: float = 0.0
    acquisitions: float = 0.0
    debt_issued: float = 0.0
    debt_repaid: float = 0.0
    dividends: float = 0.0
    buybacks: float = 0.0
    cash_start: float = 0.0
    share_counts: list[float] = field(default_factory=list)  # each quarter's diluted average
    balance: dict = field(default_factory=dict)  # at `end`
    price: float = 0.0  # the close on `end`

    def add(self, other: Period) -> None:
        for name in (
            "revenue", "cogs", "rnd", "sga", "operating_income", "depreciation", "interest_expense",
            "interest_income", "tax", "net_income", "sbc", "d_receivables", "d_inventory", "d_payables",
            "capex", "acquisitions", "debt_issued", "debt_repaid", "dividends", "buybacks",
        ):
            setattr(self, name, getattr(self, name) + getattr(other, name))
        self.share_counts += other.share_counts
        self.end, self.balance, self.price = other.end, other.balance, other.price

    @property
    def diluted_shares(self) -> float:
        return sum(self.share_counts) / len(self.share_counts)


@dataclass
class DemoCompany:
    company: Company
    annual: list[tuple[IncomeStatement, BalanceSheet, CashFlowStatement, FinancialMetrics]]
    interim: list[tuple[IncomeStatement, BalanceSheet, CashFlowStatement, FinancialMetrics]]
    anchors: list[tuple[date, float]]  # each quarter end's close, the first on 31 March 2015


# ----------------------------------------------------------------- the books


def _quarter_ends() -> list[date]:
    ends = []
    for year in range(FIRST_YEAR, LAST_QUARTER_END.year + 1):
        for month, day in QUARTER_ENDS:
            end = date(year, month, day)
            if end <= LAST_QUARTER_END:
                ends.append(end)
    return ends


def _last_weekday(on: date) -> date:
    while on.weekday() >= 5:
        on -= timedelta(days=1)
    return on


def _quarters(profile: Profile) -> list[Period]:
    """Keep the books a quarter at a time. Each Period is one quarter, its balance sheet at its end."""
    rng = random.Random(profile.seed)
    r = profile.revenue
    gm = _at(profile.gross_margin, FIRST_YEAR)
    cogs_year = r * (1 - gm)

    # The opening balance sheet, at the start of 2015. Equity is what is left.
    cash = r * profile.cash
    receivables = r * _at(profile.dso, FIRST_YEAR) / 365
    inventory = cogs_year * profile.dio / 365
    payables = cogs_year * profile.dpo / 365
    ppe = r * profile.ppe
    goodwill = r * profile.goodwill
    intangibles = r * profile.goodwill * 0.3
    other_ca, other_nca = r * 0.03, r * 0.05
    other_cl, other_ncl = r * 0.05, r * 0.03
    debt = r * profile.debt
    assets = cash + receivables + inventory + other_ca + ppe + goodwill + intangibles + other_nca
    liabilities = payables + debt + other_cl + other_ncl
    equity = assets - liabilities
    retained = equity * 0.55
    common = equity - retained

    shares = profile.shares
    multiple = profile.ev_oi
    year_revenue = r
    history: list[Period] = []
    start = date(FIRST_YEAR, 1, 1)

    for end in _quarter_ends():
        year, q = end.year, (end.month - 1) // 3
        if q == 0 and year > FIRST_YEAR:
            year_revenue *= 1 + _at(profile.growth, year) + rng.gauss(0, 0.01)
        p = Period(start=start, end=end, cash_start=cash)

        p.revenue = year_revenue * SEASONALITY[q] * (1 + rng.gauss(0, 0.012))
        margin = _at(profile.gross_margin, year) + rng.gauss(0, 0.004)
        p.cogs = p.revenue * (1 - margin)
        p.operating_income = p.revenue * (_at(profile.op_margin, year) + rng.gauss(0, 0.006))
        opex = p.revenue - p.cogs - p.operating_income
        p.rnd = min(p.revenue * profile.rnd, max(opex, 0))
        p.sga = opex - p.rnd

        amortisation = intangibles * 0.1 / 4
        p.depreciation = ppe * profile.depreciation / 4 + amortisation
        p.interest_expense = debt * profile.rate / 4
        p.interest_income = cash * 0.02 / 4
        pretax = p.operating_income - p.interest_expense + p.interest_income
        p.tax = max(pretax, 0) * profile.tax
        p.net_income = pretax - p.tax
        p.sbc = p.revenue * profile.sbc

        new_receivables = p.revenue * 4 * _at(profile.dso, year) / 365
        new_inventory = p.cogs * 4 * profile.dio / 365
        new_payables = p.cogs * 4 * profile.dpo / 365
        p.d_receivables, p.d_inventory, p.d_payables = (
            new_receivables - receivables, new_inventory - inventory, new_payables - payables,
        )
        receivables, inventory, payables = new_receivables, new_inventory, new_payables
        operating_cash = p.net_income + p.depreciation + p.sbc - p.d_receivables - p.d_inventory + p.d_payables

        p.capex = p.revenue * _at(profile.capex, year)
        ppe += p.capex - (p.depreciation - amortisation)
        intangibles -= amortisation

        if profile.acquisition and (year, q + 1) == profile.acquisition[:2]:
            p.acquisitions = year_revenue * profile.acquisition[2]
            goodwill += p.acquisitions * 0.7
            intangibles += p.acquisitions * 0.3
            p.debt_issued += p.acquisitions  # paid for with borrowing

        # The price the quarter's buybacks are paid at: last quarter's close.
        last_price = history[-1].price if history else None
        new_shares = shares * (1 + _at(profile.share_change, year) / 4 + rng.gauss(0, 0.001))
        if new_shares < shares and last_price:
            p.buybacks = (shares - new_shares) * last_price
        p.share_counts = [(shares + new_shares) / 2]
        shares = new_shares

        p.dividends = max(p.net_income, 0) * _at(profile.payout, year)
        target = year_revenue * _at(profile.debt_target, year)
        if debt + p.debt_issued > target:
            p.debt_repaid = min(debt + p.debt_issued - target, (debt + p.debt_issued) * 0.06)

        cash += operating_cash - p.capex - p.acquisitions + p.debt_issued - p.debt_repaid - p.dividends - p.buybacks
        floor = year_revenue * profile.min_cash
        if cash < floor:  # borrowed rather than run dry
            p.debt_issued += floor - cash
            cash = floor
        debt += p.debt_issued - p.debt_repaid

        retained += p.net_income - p.dividends - p.buybacks
        common += p.sbc
        p.balance = dict(
            cash=cash, receivables=receivables, inventory=inventory, other_ca=other_ca, ppe=ppe,
            goodwill=goodwill, intangibles=intangibles, other_nca=other_nca, payables=payables,
            debt=debt, other_cl=other_cl, other_ncl=other_ncl, retained=retained, common=common,
        )

        # What the market pays: a multiple of the last year's operating income -
        # or of a floor margin on its revenue, for a business earning little - plus
        # the net cash it counts. The multiple drifts, and is pulled back to its usual.
        recent = [*history[-3:], p]
        ttm_oi = sum(x.operating_income for x in recent) * 4 / len(recent)
        ttm_revenue = sum(x.revenue for x in recent) * 4 / len(recent)
        multiple *= math.exp(0.25 * math.log(profile.ev_oi / multiple) + rng.gauss(0, 0.07))
        enterprise_value = multiple * max(ttm_oi, profile.floor_margin * ttm_revenue)
        net_cash = cash - debt
        market_cap = enterprise_value + net_cash * (profile.cash_credit if net_cash > 0 else 1)
        market_cap = max(market_cap, 0.1 * enterprise_value)
        p.price = market_cap / p.share_counts[0]

        history.append(p)
        start = end + timedelta(days=1)

    return history


def _periods(quarters: list[Period], per_period: int) -> list[Period]:
    """Quarters run together: four to a year, two to a half."""
    grouped = []
    for i in range(0, len(quarters) - per_period + 1, per_period):
        group = quarters[i : i + per_period]
        if group[-1].end.month not in (12,) and per_period == 4:
            continue
        total = Period(start=group[0].start, end=group[0].end, cash_start=group[0].cash_start)
        for q in group:
            total.add(q)
        grouped.append(total)
    return grouped


def _statements(profile: Profile, company_id: int, period_name: str, p: Period):
    b = p.balance
    currency = profile.currency
    shares = p.diluted_shares
    gross = p.revenue - p.cogs
    opex = gross - p.operating_income
    pretax = p.operating_income - p.interest_expense + p.interest_income
    cash = b["cash"]
    equivalents, investments = cash * (1 - profile.sti), cash * profile.sti
    short_debt, long_debt = b["debt"] * 0.12, b["debt"] * 0.88
    current_assets = cash + b["receivables"] + b["inventory"] + b["other_ca"]
    non_current_assets = b["ppe"] + b["goodwill"] + b["intangibles"] + b["other_nca"]
    current_liabilities = b["payables"] + short_debt + b["other_cl"]
    non_current_liabilities = long_debt + b["other_ncl"]
    equity = b["retained"] + b["common"]
    total_assets = current_assets + non_current_assets
    total_liabilities = current_liabilities + non_current_liabilities
    assert abs(total_assets - total_liabilities - equity) < 1e-3 * max(total_assets, 1), profile.ticker

    i = int
    income = IncomeStatement(
        company_id=company_id, currency=currency, period=period_name, fiscal_date=p.end,
        revenue=i(p.revenue), cost_of_revenue=i(p.cogs), gross_profit=i(gross),
        gross_profit_ratio=round(gross / p.revenue, 2),
        research_and_development_expenses=i(p.rnd) or None,
        selling_general_and_administrative_expenses=i(p.sga),
        operating_expenses=i(opex), cost_and_expenses=i(p.cogs + opex),
        interest_income=i(p.interest_income), interest_expense=i(p.interest_expense),
        depreciation_and_amortization=i(p.depreciation),
        ebitda=i(p.operating_income + p.depreciation),
        ebitda_ratio=round((p.operating_income + p.depreciation) / p.revenue, 2),
        operating_income=i(p.operating_income), operating_income_ratio=round(p.operating_income / p.revenue, 2),
        total_other_income_expenses_net=i(p.interest_income - p.interest_expense),
        income_before_tax=i(pretax), income_before_tax_ratio=round(pretax / p.revenue, 2),
        income_tax_expense=i(p.tax), net_income=i(p.net_income), net_income_ratio=round(p.net_income / p.revenue, 2),
        eps_diluted=round(p.net_income / shares, 2), weighted_average_shs_out_dil=i(shares),
    )
    balance = BalanceSheet(
        company_id=company_id, currency=currency, period=period_name, fiscal_date=p.end,
        cash_and_cash_equivalents=i(equivalents), short_term_investments=i(investments),
        cash_and_short_term_investments=i(cash), net_receivables=i(b["receivables"]),
        inventory=i(b["inventory"]), other_current_assets=i(b["other_ca"]),
        total_current_assets=i(current_assets), property_plant_equipment_net=i(b["ppe"]),
        goodwill=i(b["goodwill"]), intangible_assets=i(b["intangibles"]),
        goodwill_and_intangible_assets=i(b["goodwill"] + b["intangibles"]),
        other_non_current_assets=i(b["other_nca"]), total_non_current_assets=i(non_current_assets),
        total_assets=i(total_assets), account_payables=i(b["payables"]), short_term_debt=i(short_debt),
        other_current_liabilities=i(b["other_cl"]), total_current_liabilities=i(current_liabilities),
        long_term_debt=i(long_debt), other_non_current_liabilities=i(b["other_ncl"]),
        total_non_current_liabilities=i(non_current_liabilities), total_liabilities=i(total_liabilities),
        common_stock=i(b["common"]), retained_earnings=i(b["retained"]),
        total_stockholders_equity=i(equity), total_equity=i(equity),
        total_liabilities_and_stockholders_equity=i(total_assets), total_liabilities_and_total_equity=i(total_assets),
        total_debt=i(b["debt"]), net_debt=i(b["debt"] - equivalents), wacc=profile.wacc,
    )
    operating = p.net_income + p.depreciation + p.sbc - p.d_receivables - p.d_inventory + p.d_payables
    investing = -p.capex - p.acquisitions
    financing = p.debt_issued - p.debt_repaid - p.dividends - p.buybacks
    cash_flow = CashFlowStatement(
        company_id=company_id, currency=currency, period=period_name, fiscal_date=p.end,
        net_income=i(p.net_income), depreciation_and_amortization=i(p.depreciation),
        stock_based_compensation=i(p.sbc),
        change_in_working_capital=i(-p.d_receivables - p.d_inventory + p.d_payables),
        accounts_receivables=i(-p.d_receivables), inventory=i(-p.d_inventory), accounts_payables=i(p.d_payables),
        net_cash_provided_by_operating_activities=i(operating), operating_cash_flow=i(operating),
        investments_in_property_plant_and_equipment=i(-p.capex), capital_expenditure=i(-p.capex),
        acquisitions_net=i(-p.acquisitions), net_cash_used_for_investing_activites=i(investing),
        debt_repayment=i(-p.debt_repaid), other_financing_activites=i(p.debt_issued),
        common_stock_repurchased=i(-p.buybacks), dividends_paid=i(-p.dividends),
        net_cash_used_provided_by_financing_activities=i(financing),
        net_change_in_cash=i(cash - p.cash_start), cash_at_beginning_of_period=i(p.cash_start),
        cash_at_end_of_period=i(cash), free_cash_flow=i(operating - p.capex),
    )
    # The market cap is the period-end close times the diluted shares the
    # limit prices divide by, so the two meet on the same price.
    metrics = derive(company_id, period_name, p.end, income, balance, cash_flow, market_cap=i(p.price * shares))
    metrics = replace(metrics, dividend_yield=p.dividends / (p.price * shares) if p.price else None)
    return income, balance, cash_flow, metrics


@lru_cache(maxsize=None)
def simulate(ticker: str, company_id: int = 0) -> DemoCompany:
    """One company's rows, keyed to `company_id` - 0 until it has one."""
    profile = PROFILES_BY_TICKER[ticker]
    quarters = _quarters(profile)
    annual = [_statements(profile, company_id, "annual", p) for p in _periods(quarters, 4)]
    interim_periods = _periods(quarters, 2) if profile.halves else quarters
    interim = [
        _statements(profile, company_id, "quarter", p) for p in interim_periods if p.end.year >= FIRST_INTERIM_YEAR
    ]
    last = quarters[-1]
    company = Company(
        name=profile.name,
        ticker=profile.ticker,
        stock_exchange=profile.exchange_name,
        stock_exchange_short_name=profile.exchange,
        market_cap=int(last.price * last.diluted_shares),
        currency=profile.currency,
        industry=profile.industry,
        description=profile.description,
        full_time_employees=profile.employees,
        seen=False,
        data_source=DEMO_SOURCE,
    )
    anchors = [(_last_weekday(q.end), q.price) for q in quarters]
    return DemoCompany(company=company, annual=annual, interim=interim, anchors=anchors)


# ---------------------------------------------------------------- the prices


def is_demo_ticker(symbol: str) -> bool:
    """Whether `symbol`'s prices come from here - only ever while DEMO_MODE is on."""
    return get_settings().demo_mode and symbol.strip().upper() in PROFILES_BY_TICKER


def _weekdays(start: date, end: date) -> list[date]:
    """Weekdays after `start`, up to and including `end`."""
    days, day = [], start + timedelta(days=1)
    while day <= end:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


@lru_cache(maxsize=256)
def _closes(ticker: str, today: date) -> dict[date, float]:
    """
    Every weekday's close from the first quarter end to `today`. Between two
    quarter ends the price wanders from one close to the next - a random walk
    pinned at both ends - and after the last it wanders on, unpinned. Seeded
    by the ticker alone, so a day's close is the same whichever day it is
    asked for.
    """
    profile = PROFILES_BY_TICKER[ticker]
    anchors = simulate(ticker).anchors
    rng = random.Random(profile.seed * 7919 + 1)
    sigma = profile.volatility
    closes = {anchors[0][0]: anchors[0][1]}

    for (d0, p0), (d1, p1) in zip(anchors, anchors[1:]):
        days = _weekdays(d0, d1)
        walk, steps = 0.0, []
        for _ in days:
            walk += rng.gauss(0, sigma)
            steps.append(walk)
        n = len(days)
        for k, (day, w) in enumerate(zip(days, steps), start=1):
            bridge = w - (k / n) * steps[-1]
            closes[day] = p0 * math.exp((k / n) * math.log(p1 / p0) + bridge)

    price = anchors[-1][1]
    for day in _weekdays(anchors[-1][0], today):
        price *= math.exp(rng.gauss(0.0002, sigma))
        closes[day] = price

    places = 0 if profile.currency == "JPY" else 2
    return {day: round(close, places) for day, close in closes.items() if day <= today}


def price_history(symbol: str, today: date | None = None) -> PriceHistory | None:
    """A demo company's closes, as Yahoo's would come back - or None for any other symbol."""
    ticker = symbol.strip().upper()
    profile = PROFILES_BY_TICKER.get(ticker)
    if profile is None:
        return None
    return PriceHistory(
        symbol=ticker, closes=_closes(ticker, today or date.today()), name=profile.name, currency=profile.currency
    )


# -------------------------------------------------------------- the portfolio


@dataclass(frozen=True)
class DemoLot:
    """
    A made-up purchase of a real stock, so My Portfolio, Dividends and vs S&P 500
    have live prices to work with. Each price is Yahoo's close that day, looked
    up once when this list was written, so the returns are the ones the market
    actually gave. Sales are (date, shares, that day's close).
    """

    ticker: str
    bought: date
    shares: float
    price: float
    sales: tuple[tuple[date, float, float], ...] = ()


PORTFOLIO = (
    DemoLot("KO", date(2018, 8, 1), 80, 46.39),
    DemoLot("AAPL", date(2019, 2, 11), 50, 42.36),
    # Sold from both MSFT lots on one day: long-term out of this one,
    # short-term out of the 2026 one - so the realised table shows both terms.
    DemoLot("MSFT", date(2020, 3, 23), 15, 135.98, sales=((date(2026, 9, 30), 5, 512.90),)),
    DemoLot("JNJ", date(2021, 1, 4), 30, 156.50),
    DemoLot("META", date(2021, 5, 3), 10, 322.58, sales=((date(2024, 2, 2), 10, 474.99),)),
    DemoLot("NESN.SW", date(2021, 9, 1), 25, 115.88),
    DemoLot("AAPL", date(2022, 6, 16), 20, 130.06),
    DemoLot("NVDA", date(2022, 10, 13), 100, 11.96, sales=((date(2024, 6, 18), 40, 135.58),)),
    DemoLot("COST", date(2023, 5, 10), 6, 499.66),
    DemoLot("MSFT", date(2026, 2, 2), 5, 423.37, sales=((date(2026, 9, 30), 2, 512.90),)),
    DemoLot("AMZN", date(2026, 4, 15), 10, 248.50),
)


# -------------------------------------------------------------- the companies

FICTIONAL = "A fictional company, made up for the demo of this app."

# Seven with a story to tell, each something a page here is built to find.
STORIES = (
    Profile(
        ticker="BWTR", name="Brightwater Industrial", industry="Specialty Industrial Machinery",
        exchange="NYSE", exchange_name="New York Stock Exchange", currency="USD", employees=9_400,
        description=f"{FICTIONAL} Pumps, valves and compressors for water utilities and process plants: "
        "a cyclical business that the 2020 downturn hit hard and that came back with better margins.",
        revenue=1.8e9,
        growth=(0, 0.04, 0.06, 0.07, 0.02, -0.14, 0.16, 0.09, 0.05, 0.03, 0.04, 0.05),
        gross_margin=0.34,
        op_margin=(0.11, 0.12, 0.13, 0.13, 0.11, 0.08, 0.12, 0.14, 0.15, 0.15, 0.155, 0.16),
        shares=40e6, ev_oi=8.5, capex=0.035, debt=0.35, debt_target=0.25, payout=0.35,
        share_change=-0.02, dso=62, dio=85, wacc=0.088, seed=11,
    ),
    Profile(
        ticker="CBLT", name="Cobalt Cloud Systems", industry="Software - Application",
        exchange="NASDAQ", exchange_name="NASDAQ Global Select", currency="USD", employees=4_100,
        description=f"{FICTIONAL} Subscription software that schedules field-service crews. "
        "Grew from losses to a quarter of revenue in operating profit, on the cash raised at its listing.",
        revenue=220e6,
        growth=(0, 0.38, 0.35, 0.32, 0.30, 0.28, 0.26, 0.22, 0.20, 0.18, 0.17, 0.16),
        gross_margin=(0.74, 0.75, 0.76, 0.77, 0.78, 0.78, 0.79, 0.79, 0.80, 0.80, 0.80, 0.81),
        op_margin=(-0.12, -0.06, -0.01, 0.03, 0.07, 0.11, 0.14, 0.17, 0.20, 0.23, 0.25, 0.26),
        shares=90e6, ev_oi=34, rnd=0.22, sbc=0.09, capex=0.03, ppe=0.12, cash=1.2, debt=0.0,
        debt_target=0.0, share_change=0.02, dso=60, dio=0, dpo=25, goodwill=0.05, floor_margin=0.08,
        volatility=0.024, wacc=0.1, seed=23,
    ),
    Profile(
        ticker="MDWB", name="Meadowbrook Foods", industry="Packaged Foods",
        exchange="NYSE", exchange_name="New York Stock Exchange", currency="USD", employees=21_000,
        description=f"{FICTIONAL} Breakfast cereals, soups and frozen meals sold through grocers. "
        "Slow, steady growth, most of its profit paid out, and margins squeezed in the 2022 cost spike.",
        revenue=4.2e9,
        growth=(0, 0.03, 0.02, 0.03, 0.03, 0.05, 0.03, 0.07, 0.05, 0.02, 0.03, 0.03),
        gross_margin=(0.33, 0.33, 0.33, 0.33, 0.33, 0.34, 0.33, 0.30, 0.31, 0.32, 0.33, 0.33),
        op_margin=(0.15, 0.15, 0.15, 0.15, 0.15, 0.16, 0.15, 0.125, 0.135, 0.145, 0.15, 0.15),
        shares=160e6, ev_oi=14, capex=0.035, debt=0.6, debt_target=0.55, payout=0.65,
        share_change=-0.01, dso=30, dio=60, dpo=55, goodwill=0.4, volatility=0.011, wacc=0.075, seed=37,
    ),
    Profile(
        ticker="NGFR", name="Northgate Freight", industry="Integrated Freight & Logistics",
        exchange="NASDAQ", exchange_name="NASDAQ Global Market", currency="USD", employees=12_500,
        description=f"{FICTIONAL} Trucking and warehousing. Lost money until a new management team "
        "cut its unprofitable routes in 2018, then spent most of what it earned buying back its shares.",
        revenue=950e6,
        growth=(0, 0.02, 0.01, -0.03, 0.04, 0.12, 0.22, 0.08, -0.06, 0.03, 0.05, 0.06),
        gross_margin=0.21,
        op_margin=(-0.04, -0.03, -0.02, 0.01, 0.03, 0.05, 0.08, 0.10, 0.07, 0.07, 0.08, 0.08),
        shares=60e6, ev_oi=8, capex=0.05, ppe=0.6, depreciation=0.09, debt=0.3, debt_target=0.25,
        share_change=(0, 0, 0, 0, 0, 0, -0.06, -0.07, -0.07, -0.06, -0.06, -0.05),
        dso=40, dio=5, dpo=30, floor_margin=0.02, volatility=0.02, wacc=0.095, seed=41,
    ),
    Profile(
        ticker="SLVM", name="Silverline Medical", industry="Medical Devices",
        exchange="NYSE", exchange_name="New York Stock Exchange", currency="USD", employees=6_800,
        description=f"{FICTIONAL} Orthopaedic implants and surgical tools. Bought a larger rival in 2021 "
        "with borrowed money; its customers have been taking longer and longer to pay since.",
        revenue=640e6,
        growth=(0, 0.09, 0.09, 0.08, 0.09, 0.04, 0.10, 0.31, 0.07, 0.06, 0.05, 0.05),
        gross_margin=0.64, rnd=0.07,
        op_margin=(0.21, 0.21, 0.22, 0.22, 0.21, 0.19, 0.18, 0.15, 0.16, 0.17, 0.17, 0.18),
        shares=50e6, ev_oi=21, capex=0.05, debt=0.15, debt_target=(0.15, 0.15, 0.15, 0.15, 0.15, 0.15, 0.9, 0.8, 0.75, 0.7, 0.65, 0.6),
        payout=0.15, acquisition=(2021, 3, 0.85), dso=(55, 55, 56, 56, 57, 58, 62, 70, 76, 81, 86, 90),
        dio=150, dpo=45, goodwill=0.2, wacc=0.085, seed=53,
    ),
    Profile(
        ticker="487A.T", name="Kaizen Precision", industry="Electronic Components",
        exchange="JPX", exchange_name="Tokyo", currency="JPY", employees=3_300,
        description=f"{FICTIONAL} Ceramic capacitors and sensors for car makers. Profitable every year, "
        "and sitting on more cash than the market says the whole company is worth.",
        revenue=48e9,
        growth=(0, 0.03, 0.05, 0.02, -0.02, -0.06, 0.08, 0.04, 0.01, 0.03, 0.02, 0.03),
        gross_margin=0.27, op_margin=(0.085, 0.09, 0.095, 0.09, 0.08, 0.07, 0.09, 0.095, 0.09, 0.09, 0.095, 0.09),
        shares=20e6, ev_oi=2.5, rnd=0.04, capex=0.04, cash=0.9, debt=0.0, debt_target=0.0, payout=0.3,
        cash_credit=0.55, dso=75, dio=90, dpo=50, goodwill=0.0, volatility=0.012, wacc=0.06, seed=67,
    ),
    Profile(
        ticker="2839.HK", name="Jade Bay Textiles", industry="Apparel Manufacturing",
        exchange="HKSE", exchange_name="HKSE", currency="HKD", employees=27_000,
        description=f"{FICTIONAL} Makes knitwear and outerwear for European and American brands in "
        "factories across southern China and Vietnam. Reports half years, and pays out most of what it earns.",
        revenue=5.2e9,
        growth=(0, 0.05, 0.04, 0.06, -0.03, -0.18, 0.21, 0.09, -0.04, 0.07, 0.05, 0.04),
        gross_margin=0.24, op_margin=(0.085, 0.09, 0.09, 0.095, 0.08, 0.04, 0.08, 0.09, 0.08, 0.09, 0.095, 0.095),
        shares=800e6, ev_oi=5.5, capex=0.03, cash=0.35, debt=0.1, debt_target=0.1, payout=0.6,
        dso=55, dio=70, dpo=60, goodwill=0.02, volatility=0.017, halves=True, wacc=0.1, seed=79,
    ),
)


# The rest fill out the screener: made from a few lines per industry, each
# company its own mix of growth, margins and price.
_INDUSTRIES = {
    # industry: (gross margin, operating margin, capex, growth, EV/OI)
    "Software - Application": (0.74, 0.16, 0.03, 0.14, 24),
    "Semiconductors": (0.55, 0.22, 0.08, 0.10, 17),
    "Specialty Industrial Machinery": (0.35, 0.13, 0.04, 0.05, 12),
    "Packaged Foods": (0.33, 0.14, 0.035, 0.03, 14),
    "Integrated Freight & Logistics": (0.21, 0.07, 0.05, 0.05, 10),
    "Medical Devices": (0.62, 0.19, 0.05, 0.08, 20),
    "Specialty Retail": (0.38, 0.08, 0.04, 0.05, 10),
    "Auto Parts": (0.20, 0.07, 0.05, 0.03, 7),
    "Building Materials": (0.28, 0.14, 0.07, 0.04, 11),
    "Specialty Chemicals": (0.32, 0.13, 0.06, 0.03, 10),
    "Electronic Components": (0.30, 0.11, 0.05, 0.06, 9),
    "Apparel Manufacturing": (0.30, 0.10, 0.03, 0.04, 8),
}
_FIRST = (
    "Alder", "Ashgrove", "Bayview", "Bramble", "Cedarline", "Coldwater", "Driftwood", "Dunmore",
    "Elmstead", "Fairhaven", "Foxglove", "Glenrock", "Granite Peak", "Hollis", "Ironbridge", "Juniper",
    "Keystone Ridge", "Larkspur", "Mariner", "Nimbus", "Oakhurst", "Pinecrest", "Quarry Lane", "Redfern",
    "Sablewood", "Tidewater", "Upland", "Westbrook", "Yarrow", "Zephyr",
)
_NOUN = {
    "Software - Application": ("Software", "Analytics", "Systems"),
    "Semiconductors": ("Semiconductor", "Microdevices", "Silicon"),
    "Specialty Industrial Machinery": ("Machinery", "Engineering", "Industries"),
    "Packaged Foods": ("Foods", "Brands", "Provisions"),
    "Integrated Freight & Logistics": ("Logistics", "Freight", "Transport"),
    "Medical Devices": ("Medical", "Surgical", "Biosystems"),
    "Specialty Retail": ("Outfitters", "Retail", "Stores"),
    "Auto Parts": ("Automotive", "Components", "Drivetrain"),
    "Building Materials": ("Materials", "Building Products", "Aggregates"),
    "Specialty Chemicals": ("Chemicals", "Coatings", "Polymers"),
    "Electronic Components": ("Electronics", "Circuits", "Connectors"),
    "Apparel Manufacturing": ("Apparel", "Garments", "Knitting"),
}
_MARKETS = (
    # (exchange short name, exchange, currency, revenue per dollar, a 2015 share price's range)
    ("NYSE", "New York Stock Exchange", "USD", 1.0, (15, 90)),
    ("NASDAQ", "NASDAQ Global Select", "USD", 1.0, (15, 90)),
    ("JPX", "Tokyo", "JPY", 150.0, (800, 6000)),
    ("HKSE", "HKSE", "HKD", 7.8, (2, 40)),
    ("XETRA", "XETRA", "EUR", 0.9, (15, 90)),
)
# Mostly American, as most of what anyone screens is.
_MARKET_WEIGHTS = (0.32, 0.30, 0.13, 0.12, 0.13)


def _ticker(rng: random.Random, name: str, exchange: str, taken: set[str]) -> str:
    while True:
        if exchange == "JPX":
            ticker = f"{rng.randint(1300, 9900)}.T"
        elif exchange == "HKSE":
            ticker = f"{rng.randint(1000, 9999)}.HK"
        else:
            letters = "".join(word[0] for word in name.split()) + "".join(c for c in name.upper() if c.isalpha())[1:]
            ticker = (letters[:2] + "".join(rng.choice(letters) for _ in range(2))).upper()
            ticker = f"{ticker[:3]}.DE" if exchange == "XETRA" else ticker
        if ticker not in taken:
            taken.add(ticker)
            return ticker


def _fillers(count: int = 30) -> tuple[Profile, ...]:
    rng = random.Random(2026)
    # The portfolio's real tickers too: one of these taking a name like META
    # would hand that holding made-up prices.
    taken = {profile.ticker for profile in STORIES} | {lot.ticker for lot in PORTFOLIO}
    industries = list(_INDUSTRIES)
    made = []
    for i, first in enumerate(rng.sample(_FIRST, count)):
        industry = industries[i % len(industries)]
        gm, om, capex, growth, ev_oi = _INDUSTRIES[industry]
        exchange, exchange_name, currency, scale, prices = rng.choices(_MARKETS, _MARKET_WEIGHTS)[0]
        name = f"{first} {rng.choice(_NOUN[industry])}"
        revenue = 10 ** rng.uniform(8.0, 9.5) * scale
        om = max(om * rng.uniform(0.4, 1.5), 0.02)
        g = growth * rng.uniform(0.2, 1.3)
        ev_oi = ev_oi * rng.uniform(0.5, 1.6)
        cash, debt = rng.uniform(0.05, 0.6), rng.uniform(0.0, 0.6)
        # As many shares as make 2015's price land in the market's usual range.
        market_cap = max(ev_oi * om * revenue + (cash - debt) * revenue, 0.3 * revenue)
        shares = market_cap / rng.uniform(*prices)
        path = tuple(g + rng.gauss(0, 0.04) for _ in range(12))
        margins = tuple(max(om + rng.gauss(0, 0.015) + 0.002 * k, 0.005) for k in range(12))
        made.append(
            Profile(
                ticker=_ticker(rng, name, exchange, taken), name=name, industry=industry,
                exchange=exchange, exchange_name=exchange_name, currency=currency,
                employees=int(revenue / scale / rng.uniform(180_000, 450_000)),
                description=FICTIONAL,
                revenue=revenue, growth=path, gross_margin=gm + rng.gauss(0, 0.03), op_margin=margins,
                shares=shares, ev_oi=ev_oi, capex=capex,
                cash=cash, debt=debt, debt_target=rng.uniform(0.0, 0.5),
                payout=rng.choice((0.0, 0.0, 0.2, 0.35, 0.5)), share_change=rng.choice((0.0, -0.02, -0.04, 0.01, 0.02)),
                dso=rng.uniform(30, 75), dio=rng.uniform(20, 110), dpo=rng.uniform(25, 60),
                rnd=0.12 if industry in ("Software - Application", "Semiconductors") else 0.0,
                sbc=rng.uniform(0.005, 0.04), volatility=rng.uniform(0.012, 0.026),
                halves=exchange == "HKSE", wacc=round(rng.uniform(0.07, 0.11), 3),
                seed=1000 + i,
            )
        )
    return tuple(made)


PROFILES: tuple[Profile, ...] = (*STORIES, *_fillers())
PROFILES_BY_TICKER = {profile.ticker: profile for profile in PROFILES}
