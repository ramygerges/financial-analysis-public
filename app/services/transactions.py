"""
Every buy and every sell, as one chronological ledger.

The portfolio table answers "what do I own"; this answers "what did I do". Both
read the same two tables, from opposite ends: a position is lots summed and
netted down to a single row, a ledger is the individual events in the order they
happened, with nothing netted at all.

A BUY IS A LOT AND A SELL IS A SALE, which is why this is a merge and not a
query. They live in different tables because they carry different facts - a lot
owns a purchase-date FX rate and goes on earning dividends, a sale owns a
sale-date rate and stops them - but to the person who made them they are the
same kind of event, and a ledger that showed only one of the two would be a
record of half a decision.

`shares_after` is the running position in that ticker, recomputed forwards
through the whole ledger. It is what makes the list checkable by eye: every row
says what you were left holding, and the last row for a ticker must agree with
the portfolio table or something is wrong in one of them.

EDITING IS WHY THE VALIDATORS ARE HERE. Changing a lot's share count or either
of the two dates can contradict a fact recorded elsewhere - selling more than
was ever bought, selling before buying - and a contradiction accepted here does
not surface as an error later, it surfaces as a negative holding, or as a
dividend credited to shares nobody owned on the day it went ex. Each rule is a
pure function over the rows it constrains, so every one of them is testable
without a database or a network.
"""

from dataclasses import dataclass
from datetime import date

from app.models import LotSale, PortfolioHolding, PortfolioQuote
from app.services.portfolio import realised_for_sale

BUY = "buy"
SELL = "sell"

# Share counts are floats, so an equality check on them is really a check that
# two numbers agree to within a fraction of a share. Fractional shares are real
# (dividend reinvestment, share splits), so the tolerance has to sit well below
# any quantity anyone would actually enter.
EPSILON = 1e-9


@dataclass(frozen=True, slots=True)
class Transaction:
    """
    One event in the ledger.

    `id` is the row it came from, in whichever table `kind` names, and it is
    what the edit and remove forms post to. `holding_id` is the lot: for a buy
    that is the row itself, and for a sell it is the lot the shares left.
    """

    kind: str
    id: int
    holding_id: int

    ticker: str
    name: str | None
    currency: str | None

    on: date
    shares: float
    price: float
    usd_rate: float | None

    # Which lot, in the same numbering the portfolio table's expanded sub-table
    # uses, so "#2" means the same lot on both pages.
    lot_number: int
    lot_purchase_date: date
    lot_price: float

    # Position in this ticker immediately after this event. Recomputed here
    # rather than stored, because editing any earlier row changes every later
    # one.
    shares_after: float

    # Sells only: what the sale actually made, against the lot's own cost.
    realised: float | None = None
    realised_usd: float | None = None

    @property
    def is_buy(self) -> bool:
        return self.kind == BUY

    @property
    def value(self) -> float:
        """Cash in or out, in the security's own currency."""
        return self.shares * self.price

    @property
    def value_usd(self) -> float | None:
        """
        Converted at the rate on the day of THIS event - the purchase-date rate
        for a buy, the sale-date rate for a sell. Never today's: what a trade
        cost or returned in dollars was settled on the day it happened.
        """
        return self.value * self.usd_rate if self.usd_rate is not None else None

    @property
    def signed_shares(self) -> float:
        """Positive for a buy, negative for a sell - what the running total adds."""
        return self.shares if self.is_buy else -self.shares


@dataclass(frozen=True, slots=True)
class LedgerSummary:
    """
    Gross flows, which are not the portfolio's cost basis and must not be read
    as it: `bought_usd` counts every purchase ever made, including shares long
    since sold, and `sold_usd` is the cash that came back. The portfolio card
    nets those down to what is still held.
    """

    transactions: int
    buys: int
    sells: int
    tickers: int
    bought_usd: float | None
    sold_usd: float | None
    realised_usd: float | None


def _sum_or_none(values: list[float | None]) -> float | None:
    """None if any part is unknown - the same honest gap the totals card uses."""
    return sum(values) if all(v is not None for v in values) else None


def ledger(
    holdings: list[PortfolioHolding],
    sales: dict[int, list[LotSale]],
    quotes: dict[str, PortfolioQuote] | None = None,
) -> list[Transaction]:
    """
    Newest first, which is the order a ledger is read in.

    The running position has to be accumulated OLDEST first, so the events are
    built and walked forwards and the list is reversed at the end. Same-day ties
    put the buy before the sell: you cannot sell what you have not bought, and a
    ledger that showed the sale first would show a position going briefly
    negative on its own arithmetic.
    """
    quotes = quotes or {}

    # `fetch_all_holdings` orders by ticker then purchase date, so a lot's index
    # within its ticker is the same "#N" the portfolio sub-table prints. Derived
    # from the order rather than assumed, so an unordered caller still agrees
    # with itself.
    lot_numbers: dict[int, int] = {}
    seen: dict[str, int] = {}
    for holding in sorted(holdings, key=lambda h: (h.ticker, h.purchase_date, h.id or 0)):
        seen[holding.ticker] = seen.get(holding.ticker, 0) + 1
        lot_numbers[holding.id] = seen[holding.ticker]

    # Built as keyword sets rather than objects, because `shares_after` is not
    # knowable until every event is in date order - and a frozen dataclass
    # constructed twice to fill one field is a needless copy of all the others.
    events: list[dict] = []
    for holding in holdings:
        quote = quotes.get(holding.ticker)
        common = dict(
            holding_id=holding.id,
            ticker=holding.ticker,
            name=quote.name if quote else None,
            currency=quote.currency if quote else None,
            lot_number=lot_numbers[holding.id],
            lot_purchase_date=holding.purchase_date,
            lot_price=holding.average_purchase_price,
        )
        events.append(
            dict(
                kind=BUY,
                id=holding.id,
                on=holding.purchase_date,
                shares=holding.shares,
                price=holding.average_purchase_price,
                usd_rate=holding.purchase_usd_rate,
                **common,
            )
        )
        for sale in sales.get(holding.id, []):
            local, usd = realised_for_sale(holding, sale)
            events.append(
                dict(
                    kind=SELL,
                    id=sale.id,
                    on=sale.sold_on,
                    shares=sale.shares,
                    price=sale.price,
                    usd_rate=sale.usd_rate,
                    realised=local,
                    realised_usd=usd,
                    **common,
                )
            )

    events.sort(key=lambda e: (e["on"], 0 if e["kind"] == BUY else 1, e["id"] or 0))

    running: dict[str, float] = {}
    ordered: list[Transaction] = []
    for event in events:
        signed = event["shares"] if event["kind"] == BUY else -event["shares"]
        running[event["ticker"]] = running.get(event["ticker"], 0.0) + signed
        ordered.append(Transaction(shares_after=running[event["ticker"]], **event))

    return list(reversed(ordered))


def summarise(transactions: list[Transaction]) -> LedgerSummary:
    buys = [t for t in transactions if t.is_buy]
    sells = [t for t in transactions if not t.is_buy]
    return LedgerSummary(
        transactions=len(transactions),
        buys=len(buys),
        sells=len(sells),
        tickers=len({t.ticker for t in transactions}),
        bought_usd=_sum_or_none([t.value_usd for t in buys]),
        sold_usd=_sum_or_none([t.value_usd for t in sells]),
        realised_usd=_sum_or_none([t.realised_usd for t in sells]),
    )


# ------------------------------------------------------------------ validation


def buy_edit_error(
    holding: PortfolioHolding,
    sales: list[LotSale],
    on: date,
    shares: float,
    today: date | None = None,
) -> str | None:
    """
    Why this edit to a lot cannot be accepted, or None.

    The two rules both exist because a lot is not free-standing once it has been
    sold out of: its share count is an upper bound on everything sold from it,
    and its purchase date is a lower bound on when any of that could have
    happened.
    """
    today = today or date.today()
    if on > today:
        return "The purchase date is in the future."

    sold = sum(s.shares for s in sales)
    if sold and shares < sold - EPSILON:
        return (
            f"{sold:,.4f} shares have been sold out of this lot, so it cannot be "
            f"reduced to {shares:,.4f}. Remove or edit those sales first."
        )

    earliest = min((s.sold_on for s in sales), default=None)
    if earliest is not None and on > earliest:
        return (
            f"This lot has a sale recorded on {earliest}, which would then come "
            f"before the purchase date you have entered."
        )
    return None


def sell_edit_error(
    holding: PortfolioHolding,
    sales: list[LotSale],
    sale_id: int,
    on: date,
    shares: float,
    today: date | None = None,
) -> str | None:
    """
    Why this edit to a sale cannot be accepted, or None.

    `sale_id` is excluded from the availability sum: a sale is being AMENDED,
    so its own shares are back on the table. Counting them would make every
    edit that left the quantity alone fail against itself.
    """
    today = today or date.today()
    if on < holding.purchase_date:
        return f"A sale on {on} predates the lot, which was bought on {holding.purchase_date}."
    if on > today:
        return "The sale date is in the future."

    others = sum(s.shares for s in sales if s.id != sale_id)
    available = holding.shares - others
    if shares > available + EPSILON:
        return f"That lot has {available:,.4f} shares available to sell; you cannot sell {shares:,.4f}."
    return None
