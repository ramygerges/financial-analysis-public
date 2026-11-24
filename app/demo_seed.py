"""
Fill an empty database with the Docker demo's data: the made-up companies of
app/demo_data.py with their statements, a made-up portfolio of real stocks,
and a few analyses of the made-up companies worked through the framework.

Run by the demo container on every start (docker/entrypoint.sh), so it does
nothing at all unless both of these hold:

- DEMO_MODE is on, which only the demo's own settings (demo.env) turn on; and
- the database has no companies yet - a fresh one, just migrated.

So it can never write into a database that holds anything of yours: one with
a single company in it is left alone, whatever DEMO_MODE says.

`reset` puts a demo database back as the seed left it - the public demo's
visitors share one, and change it (app/public_demo.py). It empties every table
and seeds again, and refuses unless DEMO_MODE is on and every company stored is
one of the demo's made-up ones: a database with a company fetched from a real
provider is someone's own, and is left alone.

    python -m app.demo_seed              # seed an empty database
    python -m app.cli demo-reset         # put a demo database back as it was
"""

import logging
from datetime import date, datetime
from pathlib import Path

import sqlalchemy as sa

from app import demo_data
from app.config import get_settings
from app.db import migrations
from app.db.engine import get_engine
from app.db.repositories import (
    analyses,
    balance_sheets,
    cash_flow_statements,
    companies,
    financial_metrics,
    framework,
    income_statements,
    portfolio,
)
from app.db.tables import companies as companies_table
from app.db.tables import framework_questions
from app.models import LotSale, PortfolioHolding

logger = logging.getLogger(__name__)

SYMBOLS = {"USD": "$", "JPY": "¥", "HKD": "HK$", "EUR": "€"}


def money(value: float, currency: str) -> str:
    sign, value = ("-" if value < 0 else ""), abs(value)
    for size, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if value >= size:
            return f"{sign}{SYMBOLS.get(currency, '')}{value / size:,.2f}{suffix}"
    return f"{sign}{SYMBOLS.get(currency, '')}{value:,.0f}"


def pct(value: float) -> str:
    return f"{value * 100:.1f}%"


# ------------------------------------------------------------------ companies


def seed_companies(conn) -> None:
    for profile in demo_data.PROFILES:
        company = companies.insert(conn, demo_data.simulate(profile.ticker).company)
        rows = demo_data.simulate(profile.ticker, company.id)
        for statements in (rows.annual, rows.interim):
            income_statements.bulk_insert_new(conn, [s[0] for s in statements])
            balance_sheets.bulk_insert_new(conn, [s[1] for s in statements])
            cash_flow_statements.bulk_insert_new(conn, [s[2] for s in statements])
            financial_metrics.bulk_insert_new(conn, [s[3] for s in statements])
    print(f"Seeded {len(demo_data.PROFILES)} made-up companies.")


# ------------------------------------------------------------------ portfolio


def seed_portfolio(conn) -> None:
    for lot in demo_data.PORTFOLIO:
        # A dollar stock's rate is 1 on any day. The others' are looked up from
        # Yahoo by the portfolio page's first refresh, as for a lot you enter.
        usd = lot.ticker.isalpha()
        holding = portfolio.insert_holding(
            conn,
            PortfolioHolding(
                ticker=lot.ticker, purchase_date=lot.bought, average_purchase_price=lot.price,
                shares=lot.shares, purchase_usd_rate=1.0 if usd else None,
            ),
        )
        for sold_on, shares, price in lot.sales:
            portfolio.insert_sale(
                conn, LotSale(holding_id=holding.id, sold_on=sold_on, shares=shares, price=price, usd_rate=1.0 if usd else None)
            )
    print(f"Seeded {len(demo_data.PORTFOLIO)} portfolio lots.")


# ------------------------------------------------------------------- analyses


class Figures:
    """A demo company's figures, from the same rows the database now holds."""

    def __init__(self, ticker: str):
        self.profile = demo_data.PROFILES_BY_TICKER[ticker]
        self.currency = self.profile.currency
        self.years = demo_data.simulate(ticker).annual
        self.price = list(demo_data.price_history(ticker).closes.values())[-1]

    def year(self, offset: int = -1):
        return self.years[offset]

    def roce(self, offset: int = -1) -> float:
        income, balance, _, _ = self.years[offset]
        return income.operating_income / (balance.total_assets - balance.total_current_liabilities)

    def roce_table(self) -> str:
        rows = [f"| {i.fiscal_date.year} | {pct(self.roce(k))} | {pct(i.operating_income_ratio)} |" for k, (i, *_) in enumerate(self.years)]
        return "| Year | ROCE | Operating margin |\n| --- | ---: | ---: |\n" + "\n".join(rows)

    def m(self, value: float) -> str:
        return money(value, self.currency)

    def net_cash(self, offset: int = -1) -> float:
        balance = self.years[offset][1]
        return balance.cash_and_short_term_investments - balance.total_debt

    def cagr(self, field: str, start: int = 0, end: int = -1) -> float:
        first, last = getattr(self.years[start][0], field), getattr(self.years[end][0], field)
        span = self.years[end][0].fiscal_date.year - self.years[start][0].fiscal_date.year
        return (last / first) ** (1 / span) - 1


def _answer(conn, analysis_id: int, answers: dict[str, str], monitored: dict[str, date] | None = None) -> None:
    by_text = {
        question.text: question.id
        for section in framework.fetch_framework(conn, analysis_id)
        for heading in section.headings
        for question in heading.questions
    }
    for text, answer in answers.items():
        framework.save_answer(conn, by_text[text], answer.strip())
    for text, since in (monitored or {}).items():
        conn.execute(
            sa.update(framework_questions)
            .where(framework_questions.c.id == by_text[text])
            .values(monitored_at=datetime.combine(since, datetime.min.time()))
        )
    conn.commit()


def _start(conn, ticker: str) -> int:
    return analyses.create(conn, ticker, demo_data.PROFILES_BY_TICKER[ticker].name)


def cobalt(conn) -> None:
    f = Figures("CBLT")
    income, balance, cash_flow, _ = f.year()
    first = f.year(0)[0]
    analysis_id = _start(conn, "CBLT")
    _answer(
        conn,
        analysis_id,
        {
            "Revenue (latest fiscal year)": f"""
**{f.m(income.revenue)}** in {income.fiscal_date.year}, up from {f.m(first.revenue)} in {first.fiscal_date.year} -
**{pct(f.cagr('revenue'))} a year** compounded. Growth has slowed every year since 2016, as it should at this size,
but is still in the high teens.""",
            "Operating margin": f"""
**{pct(income.operating_income_ratio)}**, from a loss of {pct(-first.operating_income_ratio)} of revenue in {first.fiscal_date.year}.
Gross margin has held near 80% throughout, so nearly all of the improvement is operating leverage: sales and
R&D growing slower than revenue.""",
            "Free cash flow (latest fiscal year)": f"""
**{f.m(cash_flow.free_cash_flow)}**, or {pct(cash_flow.free_cash_flow / income.revenue)} of revenue.

Stock-based compensation was {f.m(cash_flow.stock_based_compensation)} of that - a real cost, paid in shares
rather than cash. Free cash flow *less* SBC is {f.m(cash_flow.free_cash_flow - cash_flow.stock_based_compensation)}.""",
            "Net cash or net debt": f"""
Net cash of **{f.m(f.net_cash())}** - {f.m(balance.cash_and_short_term_investments)} of cash and short-term investments,
and no debt at all. The listing in 2014 raised more than the business has ever needed.""",
            "Return on capital employed, and its trend over the last 10 years": f"""
Negative until 2018, and climbing ever since - the mark of a business whose costs are mostly fixed.

{f.roce_table()}

The latest year's {pct(f.roce())} is held down by the cash pile counted in capital employed. On operating
assets alone the return is far higher.""",
            "How much capital does the business need to operate, and to grow?": """
Very little. Capex runs at about 3% of revenue - laptops, offices and some servers; the hosting itself is rented.
Customers pay annually in advance, so working capital is close to nil and *falls* as the business grows.""",
            "Is the share count rising or falling?": f"""
Rising, about 2% a year, from {f.year(0)[0].weighted_average_shs_out_dil / 1e6:.0f}M diluted shares in 2015 to
{income.weighted_average_shs_out_dil / 1e6:.0f}M - all of it stock-based compensation. There have been no buybacks.
**Watch this:** dilution is the price of the margin story.""",
            "Describe the main products or services": """
- **Dispatch** - schedules field-service crews (HVAC, elevators, utilities) against jobs, skills and traffic
- **Fleet** - tracks vans and parts stock
- **Pay** - invoicing and payment collection at the job site, launched 2023""",
            "Who are the customers?": """
About 14,000 field-service companies, from 20-van plumbers to national elevator maintainers. No customer is
more than 2% of revenue.""",
            "Why do customers choose this over the alternatives?": """
It is the one product built for the job rather than a CRM bent into shape, and it schedules better: customers
report 1-2 more jobs per technician per week.""",
            "List the main competitors and the market share of each": """
| Competitor | Share (est.) | Note |
| --- | ---: | --- |
| Cobalt Cloud | 18% | |
| Generic CRM add-ons | 35% | Cheaper, weaker scheduling |
| Spreadsheets and paper | 30% | The real competitor in small firms |
| Two venture-funded start-ups | 10% | Pricing aggressively since 2025 |

**Watching:** the start-ups' pricing.""",
            "Which advantages apply - brand, network effects, switching costs, cost advantage, scale, patents or licences - and what is the evidence for each?": """
**Switching costs**, chiefly: a customer's jobs, history, price books and technician schedules all live in it,
and moving means retraining every dispatcher. Net revenue retention has been above 110% every year since 2018.""",
            "How does the business get paid: one-off sales, subscriptions, transaction fees, licensing?": """
Subscriptions per technician per month, billed annually; plus a small fee on payments taken through **Pay**.""",
            "What share of revenue is recurring?": "About 94%. The rest is onboarding and training.",
            "How much of each extra dollar of revenue reaches operating profit?": """
About 40 cents over the last five years - which is why the margin keeps rising while growth slows.""",
            "How large is the addressable market, and what share does the business hold?": """
Roughly 2.5 million field technicians in North America and Europe; Cobalt is used by about 9% of them.""",
            "Realistic revenue and earnings growth over the next 5-10 years": """
Revenue 12-15% a year for five years, then high single digits. With margins drifting toward 30%,
operating income 15-18% a year.""",
        },
        monitored={
            "Is the share count rising or falling?": date(2026, 3, 2),
            "List the main competitors and the market share of each": date(2026, 8, 17),
        },
    )
    analyses.set_verdict(conn, analysis_id, "good_business")
    analyses.save_thesis_eli5(
        conn,
        analysis_id,
        "Plumbers and repair companies use Cobalt to decide which worker goes to which job. Once they start, "
        "they never stop, and each year they add more workers to it.",
    )
    analyses.save_thesis(
        conn,
        analysis_id,
        f"""
A subscription business with high switching costs, a long runway and almost no capital needs.

1. **Revenue compounds:** {pct(f.cagr('revenue', -6))} a year over the last five years, with retention above 110%.
2. **Margins expand:** about 40 cents of each new dollar reaches operating profit.
3. **The balance sheet is a fortress:** {f.m(f.net_cash())} of net cash, no debt.

What would break it: a price war started by the venture-funded start-ups, or dilution running faster than 3% a year.
""",
    )
    # Below today's price, so the page says how far above it the market still is.
    analyses.save_buy_below(conn, analysis_id, round(f.price * 0.8))


def brightwater(conn) -> None:
    f = Figures("BWTR")
    income, balance, cash_flow, _ = f.year()
    analysis_id = _start(conn, "BWTR")
    _answer(
        conn,
        analysis_id,
        {
            "Revenue (latest fiscal year)": f"**{f.m(income.revenue)}**, {pct(f.cagr('revenue'))} a year since 2015.",
            "Operating margin": f"**{pct(income.operating_income_ratio)}** - a ten-year high, after 8% in 2020.",
            "Free cash flow (latest fiscal year)": f"**{f.m(cash_flow.free_cash_flow)}**.",
            "Net cash or net debt": f"Net cash of **{f.m(f.net_cash())}**, after paying down the 2015 debt.",
            "Return on capital employed, and its trend over the last 10 years": f.roce_table(),
            "How did revenue and margins hold up in the last downturn?": """
Revenue fell 14% in 2020 and operating margin to 8% - but it never lost money, and both were back above 2019's
level by 2022.""",
            "How cyclical is demand?": """
Moderately. Utilities' maintenance spending is steady; the process-plant half orders new equipment with the cycle.""",
        },
    )
    analyses.set_verdict(conn, analysis_id, "good_business")
    analyses.save_thesis_eli5(
        conn,
        analysis_id,
        "Cities need pumps to move water, and pumps wear out. Brightwater makes them, fixes them, and charges fairly for both.",
    )
    analyses.save_thesis(
        conn,
        analysis_id,
        "A cyclical industrial bought at a cyclical multiple, with half its revenue from replacement parts and service "
        "that does not wait for the cycle. Pays a growing dividend and buys back about 2% of its shares a year.",
    )
    # Above today's price: the page says it is at your price.
    analyses.save_buy_below(conn, analysis_id, round(f.price * 1.08))


def silverline(conn) -> None:
    f = Figures("SLVM")
    analysis_id = _start(conn, "SLVM")
    dso = [(i.fiscal_date.year, b.net_receivables / i.revenue * 365) for i, b, *_ in f.years]
    table = "| Year | Days to collect |\n| --- | ---: |\n" + "\n".join(f"| {y} | {d:.0f} |" for y, d in dso)
    income, balance, *_ = f.year()
    margin = {i.fiscal_date.year: i.operating_income_ratio for i, *_ in f.years}
    _answer(
        conn,
        analysis_id,
        {
            "Revenue (latest fiscal year)": f"**{f.m(income.revenue)}** - much of the growth since 2020 bought.",
            "Net cash or net debt": f"Net {'cash' if f.net_cash() >= 0 else 'debt'} of **{f.m(abs(f.net_cash()))}**, "
            f"after borrowing to pay for the 2021 acquisition. Goodwill is {f.m(balance.goodwill)}.",
            "Have acquisitions earned back what was paid for them?": f"""
Not yet. Operating margin fell from {pct(margin[2020])} in 2020 to {pct(margin[2022])} the year after the deal,
and is back only to {pct(income.operating_income_ratio)}.""",
            "Do customers pay upfront or on credit?": f"""
On credit - and on longer and longer credit since the acquisition:

{table}

Hospitals have not become slower payers. Either the acquired business sells on very different terms, or revenue is
being recognised ahead of the cash.""",
        },
    )
    analyses.set_verdict(conn, analysis_id, "red_flags")
    analyses.save_reason(
        conn,
        analysis_id,
        f"""
- **Receivables are growing far faster than revenue.** Days to collect have gone from {dso[5][1]:.0f} in 2020 to {dso[-1][1]:.0f}.
- **Goodwill** from the 2021 deal is {f.m(balance.goodwill)}, {pct(balance.goodwill / balance.total_assets)} of everything it owns.
- Management's bonus is paid on *revenue* growth, which is exactly what stretching payment terms buys.
""",
    )


def northgate(conn) -> None:
    f = Figures("NGFR")
    analysis_id = _start(conn, "NGFR")
    _answer(
        conn,
        analysis_id,
        {
            "Return on capital employed, and its trend over the last 10 years": f.roce_table(),
            "Is the share count rising or falling?": f"""
Falling fast: from {f.year(0)[0].weighted_average_shs_out_dil / 1e6:.0f}M diluted shares to
{f.year()[0].weighted_average_shs_out_dil / 1e6:.0f}M, nearly all of it bought back since 2021.""",
            "How cyclical is demand?": "Very. Freight volumes follow industrial production, and 2023 fell 6%.",
        },
    )
    analyses.set_verdict(conn, analysis_id, "fails_parameters")
    analyses.save_reason(
        conn,
        analysis_id,
        f"""
- **Return on capital employed** under 15% in {sum(f.roce(k) < 0.15 for k in range(len(f.years)))} of the last {len(f.years)} years - {pct(f.roce())} in the latest.
- An operating margin of {pct(f.year()[0].operating_income_ratio)} leaves little room in a downturn.

The buybacks are well judged, but they cannot turn a mediocre business into a good one.
""",
    )


def kaizen(conn) -> None:
    f = Figures("487A.T")
    income, balance, *_ = f.year()
    analysis_id = _start(conn, "487A.T")
    _answer(
        conn,
        analysis_id,
        {
            "Revenue (latest fiscal year)": f"**{f.m(income.revenue)}**.",
            "Operating margin": f"**{pct(income.operating_income_ratio)}** - steady, never below "
            f"{pct(min(i.operating_income_ratio for i, *_ in f.years))} in the last ten years.",
            "Net cash or net debt": f"""
Net cash of **{f.m(f.net_cash())}** - more than the whole company's market value. Has never borrowed.""",
            "Is the business founder-led or family-controlled?": "Family-controlled: the founder's grandson is CEO, and the family owns 31%.",
        },
    )


def seed_analyses(conn) -> None:
    for build in (cobalt, brightwater, silverline, northgate, kaizen):
        build(conn)
    print("Seeded 5 analyses.")


def seed(conn) -> None:
    seed_companies(conn)
    seed_portfolio(conn)
    seed_analyses(conn)


def main() -> None:
    settings = get_settings()
    if not settings.demo_mode:
        raise SystemExit("Refusing to seed: DEMO_MODE is off. This script only fills the Docker demo's database.")

    with get_engine().connect() as conn:
        if conn.execute(sa.select(sa.func.count()).select_from(companies_table)).scalar():
            print("The database already has companies; leaving it as it is.")
            return
        seed(conn)
    print(f"Demo data ready in {settings.db_name}.")


# The one table a reset keeps: which migrations the schema has had.
KEPT_TABLES = {"schema_migrations"}


# The migration that writes the framework template's sections, headings and
# questions (app/db/migrations.py runs it on a fresh database).
TEMPLATE_MIGRATION = "006_add_analysis_framework.sql"


def _template_inserts() -> list[str]:
    path = Path(__file__).resolve().parent.parent / "migrations" / TEMPLATE_MIGRATION
    return [
        statement
        for statement in migrations.split_statements(path.read_text(encoding="utf-8"))
        if statement.lstrip().upper().startswith("INSERT INTO FRAMEWORK_")
    ]


class ResetRefused(Exception):
    """The database isn't the demo's to reset."""


def reset(conn) -> None:
    """
    Empty every table but the migrations ledger, and seed again: the demo as
    a fresh start leaves it. Refused - with nothing touched - unless DEMO_MODE
    is on and the only companies stored are the demo's made-up ones.
    """
    if not get_settings().demo_mode:
        raise ResetRefused("DEMO_MODE is off, so this isn't the demo's database.")
    real = conn.execute(
        sa.select(sa.func.count())
        .select_from(companies_table)
        .where(
            sa.or_(
                companies_table.c.data_source.is_(None),
                companies_table.c.data_source != demo_data.DEMO_SOURCE,
            )
        )
    ).scalar()
    if real:
        raise ResetRefused(
            f"{real} stored compan{'y was' if real == 1 else 'ies were'} fetched from a real provider, "
            "so this database is someone's own."
        )

    tables = [t for t in sa.inspect(conn).get_table_names() if t not in KEPT_TABLES]
    conn.execute(sa.text("SET FOREIGN_KEY_CHECKS = 0"))
    try:
        for table in tables:
            conn.execute(sa.text(f"TRUNCATE TABLE `{table}`"))
    finally:
        conn.execute(sa.text("SET FOREIGN_KEY_CHECKS = 1"))
    # The framework template is the one thing a fresh database has before the
    # seed runs: migration 006 writes it. Written again from there, so the
    # template a visitor changed goes back too, and the seed's analyses copy it.
    for statement in _template_inserts():
        conn.execute(sa.text(statement))
    conn.commit()
    seed(conn)
    logger.info("The demo database is back as the seed left it (%d tables emptied).", len(tables))


if __name__ == "__main__":
    main()
