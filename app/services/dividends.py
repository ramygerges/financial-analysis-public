"""
Every dividend the portfolio has paid you, itemised and grouped by ticker.

My Portfolio already shows what each position has received in total. This is
the same money one payment at a time - the amount per share, the shares you held
when it went ex, and what the two came to - so that total can be traced back to
the payments that make it up rather than taken on trust.

NOTHING HERE IS ENTERED, which is why it is a page of its own and not more rows
in the transaction ledger. A buy or a sell is something you did, and the ledger
is where it gets corrected. A dividend is derived: the ticker's per-share history
times the shares your lots held on each ex-date. The only way to change one is
to correct the trades it is computed from, and a ledger row that could be
neither edited nor removed would be the odd one out on a page built for
correction.

THE SAME ENTITLEMENT RULE AS THE PORTFOLIO TABLE, not a copy of it. Both call
`portfolio.entitled_shares`, so a ticker's total here and its dividend column
there cannot drift apart.

Two things the figures are not, because the history they come from does not
carry them: they are GROSS, before any tax withheld at source, and they are
dated by EX-date - the date that decides entitlement - not by the day the cash
arrived, which is usually a few weeks later. A December ex-date can be January
money on a broker statement.
"""

from dataclasses import dataclass
from datetime import date, timedelta

from app.models import DividendPayment, LotSale, PortfolioHolding, PortfolioQuote
from app.services.portfolio import entitled_shares, shares_held_on
from app.services.transactions import EPSILON
from app.services.yahoo_client import DIVIDEND_WINDOW_DAYS


@dataclass(frozen=True, slots=True)
class DividendReceipt:
    """
    One payment, as it reached you.

    `shares` is summed across every lot that was entitled to it, so a ticker
    bought in three lots still gets one row per payment: the payment is the
    event, and the lots only decide how many shares it landed on.
    """

    ex_date: date
    per_share: float          # as declared, in the security's own currency
    shares: float
    usd_rate: float | None    # USD per unit of that currency, on the ex-date

    @property
    def amount(self) -> float:
        return self.per_share * self.shares

    @property
    def amount_usd(self) -> float | None:
        """
        At the rate on the EX-DATE, never today's - a dividend from 2023 was
        worth 2023 dollars, the same rule the portfolio table follows.
        """
        return self.amount * self.usd_rate if self.usd_rate is not None else None


@dataclass(frozen=True, slots=True)
class TickerDividends:
    """One ticker's payments to you, newest first."""

    ticker: str
    name: str | None
    currency: str | None
    receipts: tuple[DividendReceipt, ...]

    # Every share sold. Still listed: what it paid before the sale was still
    # earned, which is the reason a sale never deletes the lot it came from.
    is_closed: bool = False

    @property
    def count(self) -> int:
        return len(self.receipts)

    @property
    def total(self) -> float:
        """In the security's own currency."""
        return sum(r.amount for r in self.receipts)

    @property
    def total_usd(self) -> float | None:
        """None if any payment is missing its rate - an honest gap, not a short sum."""
        return _sum_or_none([r.amount_usd for r in self.receipts])

    @property
    def first_ex_date(self) -> date:
        return self.receipts[-1].ex_date

    @property
    def last_ex_date(self) -> date:
        return self.receipts[0].ex_date


@dataclass(frozen=True, slots=True)
class DividendSummary:
    """
    The whole portfolio's dividend income, in USD - the only currency every
    ticker's payments can be added up in.
    """

    total_usd: float | None
    trailing_year_usd: float | None
    payments: int
    tickers: int
    first_ex_date: date | None

    # (year, USD) oldest first, with a zero for a year in which nothing went ex
    # rather than a gap: "nothing in 2024" is itself worth being able to see.
    by_year: tuple[tuple[int, float | None], ...]


def _sum_or_none(values: list[float | None]) -> float | None:
    return sum(values) if all(v is not None for v in values) else None


def received(
    holdings: list[PortfolioHolding],
    sales: dict[int, list[LotSale]],
    dividends: dict[str, list[DividendPayment]],
    quotes: dict[str, PortfolioQuote] | None = None,
) -> list[TickerDividends]:
    """
    Every ticker that has paid you something, the largest total first.

    A payment is kept only if at least one lot was entitled to it. A ticker's
    stored history goes back as far as Yahoo's does, and most of it usually
    predates your first purchase.

    Ordered by USD total, because the question a breakdown answers is where the
    income comes from. A ticker whose total cannot be converted sorts after
    every one that can, rather than being guessed into place.
    """
    quotes = quotes or {}
    lots_by_ticker: dict[str, list[PortfolioHolding]] = {}
    for holding in holdings:
        lots_by_ticker.setdefault(holding.ticker, []).append(holding)

    tickers: list[TickerDividends] = []
    for ticker, lots in lots_by_ticker.items():
        receipts = []
        for payment in dividends.get(ticker, []):
            shares = sum(
                entitled_shares(lot, payment.ex_date, sales.get(lot.id, [])) for lot in lots
            )
            if shares <= EPSILON:
                continue
            receipts.append(
                DividendReceipt(
                    ex_date=payment.ex_date,
                    per_share=payment.amount,
                    shares=shares,
                    usd_rate=payment.usd_rate,
                )
            )
        if not receipts:
            continue

        quote = quotes.get(ticker)
        remaining = sum(shares_held_on(lot, date.max, sales.get(lot.id, [])) for lot in lots)
        tickers.append(
            TickerDividends(
                ticker=ticker,
                name=quote.name if quote else None,
                currency=quote.currency if quote else None,
                receipts=tuple(sorted(receipts, key=lambda r: r.ex_date, reverse=True)),
                is_closed=remaining <= EPSILON,
            )
        )

    tickers.sort(key=lambda t: (t.total_usd is None, -(t.total_usd or 0.0), t.ticker))
    return tickers


def summarise(tickers: list[TickerDividends], today: date | None = None) -> DividendSummary:
    """
    Portfolio-wide totals. The trailing year is the same 365 days the quote's
    own trailing dividend uses, so "last 12 months" means one thing everywhere.
    """
    today = today or date.today()
    receipts = [r for t in tickers for r in t.receipts]
    window_start = today - timedelta(days=DIVIDEND_WINDOW_DAYS)

    usd_by_year: dict[int, list[float | None]] = {}
    for receipt in receipts:
        usd_by_year.setdefault(receipt.ex_date.year, []).append(receipt.amount_usd)

    # Through the current year even when it has paid nothing yet, so the last
    # entry is always this year's running total rather than whichever year
    # happened to pay last.
    years = range(0)
    if usd_by_year:
        years = range(min(usd_by_year), max(max(usd_by_year), today.year) + 1)

    return DividendSummary(
        total_usd=_sum_or_none([r.amount_usd for r in receipts]),
        trailing_year_usd=_sum_or_none(
            [r.amount_usd for r in receipts if window_start <= r.ex_date <= today]
        ),
        payments=len(receipts),
        tickers=len(tickers),
        first_ex_date=min((r.ex_date for r in receipts), default=None),
        by_year=tuple((year, _sum_or_none(usd_by_year.get(year, []))) for year in years),
    )


def income_shares(tickers: list[TickerDividends]) -> dict[str, float | None]:
    """
    Each ticker's share of all the dividends received, as a percentage.

    Of the income that CONVERTED, for the same reason `position_weights` only
    divides by what priced: a total in an unknown number of dollars is not zero
    dollars. It reads None and stays out of the divisor, so the shares that are
    shown still add up to 100.
    """
    known = sum(t.total_usd for t in tickers if t.total_usd is not None)
    return {
        t.ticker: (t.total_usd / known * 100 if t.total_usd is not None and known else None)
        for t in tickers
    }


def not_yet_paid(holdings: list[PortfolioHolding], tickers: list[TickerDividends]) -> list[str]:
    """
    Tickers you hold, or have held, with nothing to show here - either they pay
    no dividend, or none has gone ex since you bought. Named on the page so an
    absence reads as a fact rather than as something missed.
    """
    paying = {t.ticker for t in tickers}
    return sorted({h.ticker for h in holdings} - paying)
