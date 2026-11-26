"""
Valuing a portfolio: cost, market value, gain, and the USD total across
currencies. Pure functions over already-fetched data - the network side lives in
`portfolio_refresh.py`, so every number here can be tested without either.

THE TWO CURRENCIES ARE TWO DIFFERENT QUESTIONS, and this is the whole of what
makes the file worth reading:

- LOCAL asks what the STOCK did. Cost and value are both in the security's own
  trading currency, so the currency cancels out of the answer.
- USD asks what YOU made. The cost basis converts at the rate ON THE PURCHASE
  DATE and the market value at today's, so a move in the currency itself lands
  in the gain instead of cancelling.

They differ by exactly the currency's move. A Tokyo stock flat in yen while the
yen fell 20% against the dollar is a 0% local return and a -20% USD return, and
both of those are true statements about the same holding.

That is why there are two percentages here, not one. `gain_percent_local` and
`gain_percent_usd` are not two renderings of a number - they are two different
numbers, and the table labels which one it is showing.

What is NEVER converted: the purchase price per share and the last close. Those
are prices that were quoted in a particular currency on a particular day, and
restating them in dollars would report a price that was never asked or paid.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.models import DividendPayment, LotSale, PortfolioHolding, PortfolioQuote

# How old a quote may be before the page refetches it. The brief is a daily
# close, and a close only changes once a day.
QUOTE_MAX_AGE = timedelta(hours=24)


@dataclass(frozen=True, slots=True)
class HoldingValuation:
    """One lot, priced. Every derived figure is None when the input it needs is
    missing, rather than zero - a holding with no quote yet has an unknown gain,
    not a gain of nothing, and the table says so."""

    holding: PortfolioHolding
    quote: PortfolioQuote | None

    name: str | None
    currency: str | None

    # In the security's own trading currency. What the stock did.
    cost_basis: float
    market_value: float | None
    gain: float | None
    gain_percent_local: float | None

    # In USD. Cost converts at the PURCHASE-DATE rate, value at today's, so
    # these carry the currency's move as well as the stock's - what you made.
    cost_basis_usd: float | None
    market_value_usd: float | None
    gain_usd: float | None
    gain_percent_usd: float | None

    # The next ex-dividend date if the security has one scheduled, otherwise the
    # most recent past one. `dividend_is_upcoming` says which of the two you are
    # looking at, so the column can label it rather than leaving a bare date
    # that could be either.
    dividend_date: date | None
    dividend_is_upcoming: bool

    # A YEAR'S DIVIDENDS, measured backwards. See `annual_dividend_usd` below
    # for why a forward figure is not on offer.
    dividend_per_share: float | None       # local currency, trailing 365 days
    annual_dividend: float | None          # local currency, this whole holding
    annual_dividend_usd: float | None
    dividend_payments: int
    dividend_yield_on_cost: float | None

    # Dividends this LOT actually received: payments that went ex after it was
    # bought, times its shares, each at the rate on its own ex-date. Zero for a
    # lot bought after the last payment; None in USD when a qualifying payment
    # is missing its rate.
    dividends_received: float = 0.0
    dividends_received_usd: float | None = 0.0
    dividends_received_count: int = 0

    # SOLD SHARES. `cost_basis` and `market_value` above describe what is still
    # held; these describe what has left. A lot with no sales has zero here and
    # every figure above is unchanged, which is why adding selling did not move
    # any existing number.
    sales: tuple[LotSale, ...] = ()
    shares_remaining: float = 0.0
    shares_sold: float = 0.0
    proceeds: float = 0.0                  # local currency
    realised_gain: float | None = 0.0      # local
    realised_gain_usd: float | None = 0.0

    # HOLDING PERIOD of the shares still held, as of the day the lot was
    # valued: SHORT_TERM until it has been held more than a year, LONG_TERM
    # from `long_term_from` on. None once every share is sold - a lot you no
    # longer hold is not being held for any length of time.
    term: str | None = None

    @property
    def is_closed(self) -> bool:
        """Every share sold. The lot stays for its history, not for its value."""
        return self.shares_remaining <= 0 and self.shares_sold > 0

    @property
    def long_term_from(self) -> date:
        """The first day this lot counts as long-term - see `first_long_term_day`."""
        return first_long_term_day(self.holding.purchase_date)

    @property
    def has_price(self) -> bool:
        return self.market_value is not None

    @property
    def has_usd(self) -> bool:
        return self.gain_usd is not None

    @property
    def pays_dividends(self) -> bool:
        """Has a dividend history at all, whatever it paid this year."""
        return self.dividend_per_share is not None

    @property
    def currency_moved(self) -> bool:
        """
        Whether the two percentages actually disagree, to a hundredth of a
        point. True only for a foreign holding whose rate has moved since it was
        bought - the table uses this to explain the difference where there is
        one, rather than everywhere.
        """
        if self.gain_percent_local is None or self.gain_percent_usd is None:
            return False
        return round(self.gain_percent_local, 2) != round(self.gain_percent_usd, 2)


@dataclass(frozen=True, slots=True)
class PortfolioTotals:
    """
    Portfolio-wide figures, in USD because that is the only currency every
    holding can be added up in.

    THE HEADLINE FIGURE IS A TOTAL RETURN, and it is deliberately stored as its
    three parts rather than one number: price movement on what is still held
    (`gain_usd`), gain banked on what has been sold (`realised_gain_usd`), and
    dividends received along the way (`dividends_usd`). `total_return_usd` adds
    them. Kept apart because "up 12% on dividends alone" and "up 12% on price"
    are not the same portfolio, and the card shows which one you have.

    `priced_holdings` / `total_holdings` is how the page says the total is
    partial. Silently summing only what converted would show a total that is
    quietly wrong by however much is missing.
    """

    cost_basis_usd: float
    market_value_usd: float
    gain_usd: float
    gain_percent: float | None
    priced_holdings: int
    total_holdings: int

    # WHAT HAS BEEN BANKED RATHER THAN MARKED. `gain_usd` above is the price
    # movement on shares still held and nothing else; these two are the money
    # that has actually arrived - gain realised on shares sold, and every
    # dividend received since each lot was bought (including dividends on
    # shares that have since been sold, which were still earned).
    #
    # Either is None when a single contributing holding could not convert it,
    # rather than a sum that looks whole and is short by an unknown amount.
    realised_gain_usd: float | None = 0.0
    dividends_usd: float | None = 0.0

    # Cost of the shares still held PLUS the cost of the ones sold. This, not
    # the cost basis, is what the total return is measured against: selling a
    # position must not shrink the denominator and inflate the return on what
    # is left.
    invested_usd: float = 0.0
    sale_count: int = 0

    @property
    def is_complete(self) -> bool:
        return self.priced_holdings == self.total_holdings

    @property
    def total_return_usd(self) -> float | None:
        """
        Everything the portfolio has made: price movement on what is still
        held, gain realised on what has been sold, and dividends received along
        the way.

        The three are kept separate above so the card can show the composition.
        A portfolio flat on price that has collected four years of dividends
        has made money, and a single unrealised figure says it has not.
        """
        parts = [self.gain_usd, self.realised_gain_usd, self.dividends_usd]
        if any(part is None for part in parts):
            return None
        return sum(parts)

    @property
    def total_return_percent(self) -> float | None:
        return _percent(self.total_return_usd, self.invested_usd)


def is_stale(quote: PortfolioQuote | None, now: datetime | None = None) -> bool:
    """A missing quote counts as stale - it is the case that most needs fetching."""
    if quote is None or quote.fetched_at is None:
        return True
    return (now or datetime.now()) - quote.fetched_at >= QUOTE_MAX_AGE


def _percent(gain: float | None, cost: float | None) -> float | None:
    """
    A zero cost basis is a free position (a gift, a spin-off): its gain is a
    real number of dollars but an undefined percentage, so the percentage is
    left out rather than dividing by zero.
    """
    if gain is None or not cost:
        return None
    return gain / cost * 100


def shares_held_on(holding: PortfolioHolding, when: date, sales: list[LotSale]) -> float:
    """
    How many of this lot's shares were held on a given date.

    The lot's own `shares` is what was ACQUIRED and never changes; sales are
    subtracted as they happen. A sale on the date itself counts as already gone,
    which is the conservative direction: it never credits a dividend to shares
    that had been sold by the time it went ex.
    """
    return holding.shares - sum(s.shares for s in sales if s.sold_on <= when)


def entitled_shares(holding: PortfolioHolding, ex_date: date, sales: list[LotSale]) -> float:
    """
    How many of this lot's shares a dividend going ex on `ex_date` was paid on.

    TWO DATES DECIDE IT, and both matter:

    - The ex-date against the PURCHASE date: you receive a payment only if you
      owned the shares before it went ex, so a lot bought ON the ex-date gets
      nothing. Hence `<=` below and not `<` - off by one silently credits income
      that was never paid.
    - The ex-date against any SALES: a lot of 100 that sold 50 last year earned
      on 100 shares before that sale and on 50 after. Crediting today's
      remaining count for the whole history would understate it, and crediting
      the original count would overstate it. Neither is a rounding error - on a
      long-held position it is most of the income.

    Its own function because two callers need the answer and they must not
    disagree: the position table totals it per lot, and the Dividends page
    itemises it per payment.
    """
    if ex_date <= holding.purchase_date:
        return 0.0
    return max(shares_held_on(holding, ex_date, sales), 0.0)


def dividends_for_lot(
    holding: PortfolioHolding,
    payments: list[DividendPayment],
    sales: list[LotSale] | None = None,
) -> tuple[float, float | None, int]:
    """
    (local total, USD total, count) actually received by ONE lot.

    Each payment is credited on the shares `entitled_shares` says it was paid
    on. A fully-sold lot therefore keeps earning nothing from the sale onwards,
    but keeps everything it earned before, which is the point of not deleting
    it.

    The USD total is None when any qualifying payment is missing its rate,
    rather than quietly summing the subset - a partial total that looks complete
    is worse than an honest gap.
    """
    sales = sales or []
    local, usd, count = 0.0, 0.0, 0
    usd_known = True
    for payment in payments:
        entitled = entitled_shares(holding, payment.ex_date, sales)
        if entitled <= 0:
            continue
        local += payment.amount * entitled
        count += 1
        if payment.usd_rate is None:
            usd_known = False
        else:
            usd += payment.amount * entitled * payment.usd_rate
    return local, (usd if usd_known else None), count


def realised_for_sale(holding: PortfolioHolding, sale: LotSale) -> tuple[float, float | None]:
    """
    (local, USD) gain on ONE sale out of one lot.

    Proceeds convert at the rate on the SALE date and cost at the rate on the
    purchase date - the same two-rate rule the unrealised gain follows, so a
    currency move between buying and selling lands in the realised gain rather
    than cancelling out. USD is None when either rate is missing.

    Its own function because two callers need the answer and they must not
    disagree: the position table sums it per lot, and the transaction ledger
    shows it per sale.
    """
    local = sale.shares * (sale.price - holding.average_purchase_price)
    purchase_rate = holding.purchase_usd_rate
    if sale.usd_rate is None or purchase_rate is None:
        return local, None
    usd = sale.shares * sale.price * sale.usd_rate
    usd -= sale.shares * holding.average_purchase_price * purchase_rate
    return local, usd


# ------------------------------------------------------------ holding period

# Whether a lot has been held long enough for a gain on selling it to be
# LONG-TERM, which is where the tax on it changes. A position can be both at
# once, when the lots it holds fall either side of the line.
SHORT_TERM = "short"
LONG_TERM = "long"
PARTIAL_LONG_TERM = "partial"


def first_long_term_day(purchase_date: date) -> date:
    """
    The first day a lot bought on `purchase_date` has been held MORE than a
    year - the day after its first anniversary, not the anniversary itself.

    The holding period starts the day AFTER the purchase and has to pass a
    year, so a lot bought on 5 February 2024 is still short-term on 5 February
    2025 and long-term on the 6th. That is the worked example in IRS
    Publication 550, and it is the off-by-one worth getting right: a sale on
    the anniversary is taxed as short-term.

    Counted in calendar years rather than 365 days, so a leap year does not
    move the date. The one day a year cannot always land on is 29 February: a
    purchase on the 28th of a leap year starts its holding period on the 29th,
    which the next year does not have, so it goes long-term on 1 March.
    """
    starts = purchase_date + timedelta(days=1)
    try:
        return starts.replace(year=starts.year + 1)
    except ValueError:
        return date(starts.year + 1, 3, 1)


def holding_term(purchase_date: date, today: date) -> str:
    """SHORT_TERM or LONG_TERM, for a lot bought on `purchase_date`, as of `today`."""
    return LONG_TERM if today >= first_long_term_day(purchase_date) else SHORT_TERM


def value_holding(
    holding: PortfolioHolding,
    quote: PortfolioQuote | None,
    payments: list[DividendPayment] | None = None,
    sales: list[LotSale] | None = None,
    today: date | None = None,
) -> HoldingValuation:
    today = today or date.today()
    sales = sorted(sales or [], key=lambda s: s.sold_on)

    # WHAT IS STILL HELD sizes cost, value and unrealised gain - not what was
    # acquired. Selling half a lot halves its cost basis; the other half's cost
    # has moved into the realised gain and does not belong in both.
    sold = sum(s.shares for s in sales)
    remaining = holding.shares - sold

    # ---------------------------------------------------------------- local
    cost_basis = holding.average_purchase_price * remaining

    close = quote.last_close if quote else None
    market_value = close * remaining if close is not None else None
    gain = market_value - cost_basis if market_value is not None else None

    # ------------------------------------------------------------------ USD
    # TWO RATES, and which one goes where is the entire point. The cost basis
    # is converted at the rate on the day it was bought, because that is what
    # those shares cost in dollars. The market value is converted at today's,
    # because that is what they are worth in dollars now. The difference
    # therefore contains the currency's move as well as the stock's.
    #
    # Using today's rate for both - which is what this did before - would
    # cancel the currency out and report the local return wearing a dollar sign.
    purchase_rate = holding.purchase_usd_rate
    current_rate = quote.usd_rate if quote else None

    cost_basis_usd = cost_basis * purchase_rate if purchase_rate is not None else None

    # ----------------------------------------------------------- realised
    # Proceeds at the rate on the SALE date, cost at the rate on the purchase
    # date - the same rule the unrealised gain follows, so a currency move
    # between buying and selling lands in the realised gain rather than
    # vanishing. (A fee, if one is ever recorded, subtracts here and nowhere
    # else.)
    proceeds = sum(s.shares * s.price for s in sales)
    realised_gain = sum(s.shares * (s.price - holding.average_purchase_price) for s in sales)

    realised_usd: float | None = 0.0
    for sale in sales:
        _, one_usd = realised_for_sale(holding, sale)
        if one_usd is None:
            realised_usd = None
            break
        realised_usd += one_usd
    market_value_usd = (
        market_value * current_rate if market_value is not None and current_rate is not None else None
    )
    gain_usd = (
        market_value_usd - cost_basis_usd
        if market_value_usd is not None and cost_basis_usd is not None
        else None
    )

    dividend_date = (quote.next_dividend_date or quote.last_dividend_date) if quote else None
    upcoming = bool(quote and quote.next_dividend_date)

    # ------------------------------------------------------------- dividends
    # `dividend_ttm` is what was PAID over the last year, per share. It is not
    # a forecast and cannot be: a company declares one dividend at a time, so
    # no source publishes twelve months ahead. The trailing year is the
    # standard stand-in, and it is exactly what a trailing yield has always
    # been built from.
    per_share = quote.dividend_ttm if quote else None
    annual_dividend = per_share * holding.shares if per_share is not None else None

    # Converted at TODAY's rate, because that is what the next payment will be
    # worth when it arrives.
    annual_dividend_usd = (
        annual_dividend * current_rate
        if annual_dividend is not None and current_rate is not None
        else None
    )

    # YIELD ON COST, and the two rates are not a mistake. The income is today's
    # money and the outlay was the money you actually parted with, so this
    # answers "what dollar income am I getting on the dollars I put in" - which
    # is the question the column is for. A yield against today's PRICE would be
    # the market's yield, and would say nothing about your position.
    yield_on_cost = _percent(annual_dividend_usd, cost_basis_usd)

    received_local, received_usd, received_count = dividends_for_lot(holding, payments or [], sales)

    return HoldingValuation(
        holding=holding,
        quote=quote,
        name=quote.name if quote else None,
        currency=quote.currency if quote else None,
        cost_basis=cost_basis,
        market_value=market_value,
        gain=gain,
        gain_percent_local=_percent(gain, cost_basis),
        cost_basis_usd=cost_basis_usd,
        market_value_usd=market_value_usd,
        gain_usd=gain_usd,
        gain_percent_usd=_percent(gain_usd, cost_basis_usd),
        dividend_date=dividend_date,
        dividend_is_upcoming=upcoming,
        dividend_per_share=per_share,
        annual_dividend=annual_dividend,
        annual_dividend_usd=annual_dividend_usd,
        dividend_payments=(quote.dividend_ttm_payments if quote else 0),
        dividend_yield_on_cost=yield_on_cost,
        dividends_received=received_local,
        dividends_received_usd=received_usd,
        dividends_received_count=received_count,
        sales=tuple(sales),
        shares_remaining=remaining,
        shares_sold=sold,
        proceeds=proceeds,
        realised_gain=realised_gain,
        realised_gain_usd=realised_usd,
        term=holding_term(holding.purchase_date, today) if remaining > 0 else None,
    )


# ------------------------------------------------------------------ positions


@dataclass(frozen=True, slots=True)
class PositionValuation:
    """
    One TICKER, built from its lots. This is what the table shows a row for.

    A lot is still the unit of truth - it has its own price, date and FX rate,
    and dividends are credited to it individually - but nobody thinks in lots
    when they look at a portfolio. They think "what is my Toyota position worth
    and what has it made me", which is a question only the aggregate answers.

    `average_price` is the SHARE-WEIGHTED mean of the lots, not the mean of
    their prices: 100 shares at 10 and 900 at 20 averages 19, not 15.

    TOTAL RETURN is the point of the two `total_*` fields. Price appreciation
    alone understates what a dividend payer has done for you - a stock flat for
    three years while paying 5% a year returned 15%, and a gain column that says
    0% is not wrong about the price but is wrong about the position.
    """

    ticker: str
    name: str | None
    currency: str | None
    quote: PortfolioQuote | None
    lots: list[HoldingValuation]

    shares: float
    average_price: float                  # local, share-weighted across lots
    first_purchase: date
    last_purchase: date

    cost_basis: float                     # local
    market_value: float | None
    gain: float | None
    gain_percent_local: float | None

    cost_basis_usd: float | None
    market_value_usd: float | None
    gain_usd: float | None
    gain_percent_usd: float | None

    # Dividends actually received: for each lot, the payments that went ex after
    # it was bought, times that lot's shares, each at the rate on its own
    # ex-date.
    dividends_received: float | None      # local
    dividends_received_usd: float | None
    dividend_payments_received: int
    # Those dividends as a percentage of what the position cost. CUMULATIVE, not
    # annual: a 5%-a-year payer held three years reads about 15%, and the column
    # says so, because read as a yield it would look like a spectacular one.
    dividend_return_percent: float | None

    # Appreciation PLUS income. The two columns this whole aggregation exists
    # for.
    total_gain_usd: float | None
    total_gain_percent: float | None

    # WHAT HAS BEEN SOLD. `cost_basis` and everything above it describe the
    # shares still held; these describe the ones that have gone.
    shares_sold: float
    realised_gain_usd: float | None
    proceeds: float                        # local currency
    sale_count: int

    # Forward-looking, unchanged in meaning from the per-lot version.
    annual_dividend: float | None
    annual_dividend_usd: float | None
    dividend_yield_on_cost: float | None
    dividend_date: date | None
    dividend_is_upcoming: bool
    dividend_payments: int

    @property
    def lot_count(self) -> int:
        return len(self.lots)

    @property
    def open_lot_count(self) -> int:
        return sum(1 for lot in self.lots if not lot.is_closed)

    @property
    def is_closed(self) -> bool:
        """Sold out entirely. Still has realised gain and income to report."""
        return self.shares <= 0 and self.shares_sold > 0

    @property
    def term(self) -> str | None:
        """
        The position's HOLDING PERIOD: LONG_TERM when every lot it still holds
        is, SHORT_TERM when none is, PARTIAL_LONG_TERM when it is some of each.
        None once it is sold out.

        Only the lots still held count. One sold out of long ago is not being
        held for any length of time, so it cannot make a position bought last
        month partly long-term.
        """
        terms = {lot.term for lot in self.lots if lot.term is not None}
        if not terms:
            return None
        return terms.pop() if len(terms) == 1 else PARTIAL_LONG_TERM

    @property
    def long_term_shares(self) -> float:
        """How many of `shares` are in lots held more than a year."""
        return sum(lot.shares_remaining for lot in self.lots if lot.term == LONG_TERM)

    @property
    def long_term_percent(self) -> float | None:
        """
        `long_term_shares` as a share of `shares`: 0 when Short, 100 when Long,
        in between when Partial Long. What the Term column sorts on, so a
        position that is mostly long-term ranks above one that is barely so.
        """
        return _percent(self.long_term_shares, self.shares)

    @property
    def next_long_term(self) -> date | None:
        """The day the next lot still short-term turns long-term, if one is."""
        return min((lot.long_term_from for lot in self.lots if lot.term == SHORT_TERM), default=None)

    @property
    def overall_gain_usd(self) -> float | None:
        """
        EVERYTHING this position has made: unrealised price movement on what is
        still held, realised gain on what has been sold, and every dividend it
        has paid along the way.

        The number that answers "how has this position done", as opposed to
        "what is it worth now" - and the only one that stays meaningful after
        the last share is sold.
        """
        parts = [self.gain_usd, self.realised_gain_usd, self.dividends_received_usd]
        if any(p is None for p in parts):
            return None
        return sum(parts)

    @property
    def overall_gain_percent(self) -> float | None:
        """
        Against everything put in: what the remaining shares cost plus what the
        sold ones cost. Measuring against the remaining cost alone would divide
        a whole position's return by a fraction of its outlay, and a
        fully-closed position would divide by zero.
        """
        invested = self.total_invested_usd
        return _percent(self.overall_gain_usd, invested)

    @property
    def total_invested_usd(self) -> float | None:
        """Cost of the shares still held plus cost of the ones sold."""
        if self.cost_basis_usd is None:
            return None
        sold_cost = 0.0
        for lot in self.lots:
            rate = lot.holding.purchase_usd_rate
            if lot.shares_sold and rate is None:
                return None
            sold_cost += lot.shares_sold * lot.holding.average_purchase_price * (rate or 0)
        return self.cost_basis_usd + sold_cost

    @property
    def has_price(self) -> bool:
        return self.market_value is not None

    @property
    def income_share(self) -> float | None:
        """
        How much of the total return came from dividends rather than price. The
        tooltip uses it to show what the new columns added.
        """
        if not self.total_gain_usd or self.dividends_received_usd is None:
            return None
        return self.dividends_received_usd / self.total_gain_usd * 100


def value_position(
    ticker: str,
    holdings: list[PortfolioHolding],
    quote: PortfolioQuote | None,
    payments: list[DividendPayment] | None = None,
    sales: dict[int, list[LotSale]] | None = None,
    today: date | None = None,
) -> PositionValuation:
    payments = payments or []
    sales = sales or {}
    # One day for every lot, so a page rendered across midnight cannot call a
    # position's lots by two different days.
    today = today or date.today()
    lots = [value_holding(h, quote, payments, sales.get(h.id, []), today) for h in holdings]

    # REMAINING shares, not acquired: a position half sold is half a position.
    shares = sum(lot.shares_remaining for lot in lots)
    cost_basis = sum(lot.cost_basis for lot in lots)
    # Share-weighted, which for a single lot is just its own price.
    average_price = (cost_basis / shares) if shares else 0.0

    # Every lot must have converted, or the position's USD cost is incomplete.
    lot_costs_usd = [lot.cost_basis_usd for lot in lots]
    cost_basis_usd = sum(lot_costs_usd) if all(c is not None for c in lot_costs_usd) else None

    close = quote.last_close if quote else None
    market_value = close * shares if close is not None else None
    current_rate = quote.usd_rate if quote else None

    realised_values = [lot.realised_gain_usd for lot in lots]
    realised_usd = sum(realised_values) if all(v is not None for v in realised_values) else None
    market_value_usd = (
        market_value * current_rate if market_value is not None and current_rate is not None else None
    )

    gain = market_value - cost_basis if market_value is not None else None
    gain_usd = (
        market_value_usd - cost_basis_usd
        if market_value_usd is not None and cost_basis_usd is not None
        else None
    )

    # Already computed per lot; the position is their sum.
    dividends_local = sum(lot.dividends_received for lot in lots)
    dividends_usd = (
        sum(lot.dividends_received_usd for lot in lots)
        if all(lot.dividends_received_usd is not None for lot in lots)
        else None
    )
    dividend_count = sum(lot.dividends_received_count for lot in lots)

    total_gain_usd = (
        gain_usd + dividends_usd if gain_usd is not None and dividends_usd is not None else None
    )

    per_share = quote.dividend_ttm if quote else None
    annual_dividend = per_share * shares if per_share is not None else None
    annual_dividend_usd = (
        annual_dividend * current_rate
        if annual_dividend is not None and current_rate is not None
        else None
    )

    return PositionValuation(
        ticker=ticker,
        name=quote.name if quote else None,
        currency=quote.currency if quote else None,
        quote=quote,
        lots=lots,
        shares=shares,
        average_price=average_price,
        first_purchase=min(h.purchase_date for h in holdings),
        last_purchase=max(h.purchase_date for h in holdings),
        cost_basis=cost_basis,
        market_value=market_value,
        gain=gain,
        gain_percent_local=_percent(gain, cost_basis),
        cost_basis_usd=cost_basis_usd,
        market_value_usd=market_value_usd,
        gain_usd=gain_usd,
        gain_percent_usd=_percent(gain_usd, cost_basis_usd),
        dividends_received=dividends_local,
        dividends_received_usd=dividends_usd,
        dividend_payments_received=dividend_count,
        dividend_return_percent=_percent(dividends_usd, cost_basis_usd),
        total_gain_usd=total_gain_usd,
        total_gain_percent=_percent(total_gain_usd, cost_basis_usd),
        shares_sold=sum(lot.shares_sold for lot in lots),
        realised_gain_usd=realised_usd,
        proceeds=sum(lot.proceeds for lot in lots),
        sale_count=sum(len(lot.sales) for lot in lots),
        annual_dividend=annual_dividend,
        annual_dividend_usd=annual_dividend_usd,
        dividend_yield_on_cost=_percent(annual_dividend_usd, cost_basis_usd),
        dividend_date=(quote.next_dividend_date or quote.last_dividend_date) if quote else None,
        dividend_is_upcoming=bool(quote and quote.next_dividend_date),
        dividend_payments=(quote.dividend_ttm_payments if quote else 0),
    )


# ------------------------------------------------------------- realised

@dataclass(frozen=True, slots=True)
class RealisedSale:
    """
    One sale out of one lot, with what it realised and the HOLDING PERIOD it
    was sold at: long-term when the lot had been held more than a year on the
    sale date (`first_long_term_day`), which is where the tax on the gain
    changes. Fixed at the sale - unlike a lot still held, it never moves on.

    Cost converts at the purchase-date rate and proceeds at the sale-date
    rate, as in `realised_for_sale`, so the two USD figures subtract to the
    realised gain and a currency move between them lands in it.
    """

    sale: LotSale
    lot: HoldingValuation
    lot_number: int                       # its # in the position's lots table
    term: str
    cost_usd: float | None
    proceeds_usd: float | None
    realised: float                       # local
    realised_usd: float | None

    @property
    def purchase_date(self) -> date:
        return self.lot.holding.purchase_date

    @property
    def purchase_price(self) -> float:
        return self.lot.holding.average_purchase_price

    @property
    def cost(self) -> float:
        """In the security's own currency."""
        return self.sale.shares * self.purchase_price

    @property
    def days_held(self) -> int:
        return (self.sale.sold_on - self.purchase_date).days

    @property
    def realised_percent(self) -> float | None:
        return _percent(self.realised_usd, self.cost_usd)


def _sum_or_none(values) -> float | None:
    """A total of parts that all converted, or None - never a sum short by an unknown amount."""
    values = list(values)
    return None if any(v is None for v in values) else sum(values)


@dataclass(frozen=True, slots=True)
class RealisedPosition:
    """
    What one ticker's SALES made, for the table of realised gains under the
    holdings: the shares that have gone, what they cost and fetched, and
    whether they went short- or long-term. What is still held is the holdings
    table's business; `shares_held` is here only to say whether anything is.
    """

    position: PositionValuation
    sales: tuple[RealisedSale, ...]       # in the order they were sold

    @property
    def ticker(self) -> str:
        return self.position.ticker

    @property
    def name(self) -> str | None:
        return self.position.name

    @property
    def currency(self) -> str | None:
        return self.position.currency

    @property
    def shares_held(self) -> float:
        return self.position.shares

    @property
    def shares_sold(self) -> float:
        return sum(s.sale.shares for s in self.sales)

    @property
    def first_sold(self) -> date:
        return self.sales[0].sale.sold_on

    @property
    def last_sold(self) -> date:
        return self.sales[-1].sale.sold_on

    @property
    def first_purchase(self) -> date:
        """The earliest purchase any of the sold shares came from."""
        return min(s.purchase_date for s in self.sales)

    @property
    def cost(self) -> float:
        return sum(s.cost for s in self.sales)

    @property
    def proceeds(self) -> float:
        return sum(s.sale.proceeds for s in self.sales)

    @property
    def average_cost(self) -> float:
        """Per share sold, share-weighted, in the security's own currency."""
        return self.cost / self.shares_sold if self.shares_sold else 0.0

    @property
    def average_sale_price(self) -> float:
        return self.proceeds / self.shares_sold if self.shares_sold else 0.0

    @property
    def realised(self) -> float:
        return sum(s.realised for s in self.sales)

    @property
    def cost_usd(self) -> float | None:
        return _sum_or_none(s.cost_usd for s in self.sales)

    @property
    def proceeds_usd(self) -> float | None:
        return _sum_or_none(s.proceeds_usd for s in self.sales)

    @property
    def realised_usd(self) -> float | None:
        return _sum_or_none(s.realised_usd for s in self.sales)

    @property
    def realised_percent(self) -> float | None:
        return _percent(self.realised_usd, self.cost_usd)

    @property
    def long_term_shares(self) -> float:
        return sum(s.sale.shares for s in self.sales if s.term == LONG_TERM)

    @property
    def term(self) -> str:
        """LONG_TERM or SHORT_TERM when every sale was one, PARTIAL_LONG_TERM when they were some of each."""
        terms = {s.term for s in self.sales}
        return terms.pop() if len(terms) == 1 else PARTIAL_LONG_TERM

    @property
    def short_term_usd(self) -> float | None:
        return _sum_or_none(s.realised_usd for s in self.sales if s.term == SHORT_TERM)

    @property
    def long_term_usd(self) -> float | None:
        return _sum_or_none(s.realised_usd for s in self.sales if s.term == LONG_TERM)


@dataclass(frozen=True, slots=True)
class RealisedTotals:
    """The realised table's footer, split by term the way a tax return splits it."""

    cost_usd: float | None
    proceeds_usd: float | None
    realised_usd: float | None
    short_term_usd: float | None
    long_term_usd: float | None
    sale_count: int

    @property
    def realised_percent(self) -> float | None:
        return _percent(self.realised_usd, self.cost_usd)


def realise_sale(lot: HoldingValuation, lot_number: int, sale: LotSale) -> RealisedSale:
    holding = lot.holding
    local, usd = realised_for_sale(holding, sale)
    rate = holding.purchase_usd_rate
    return RealisedSale(
        sale=sale,
        lot=lot,
        lot_number=lot_number,
        term=holding_term(holding.purchase_date, sale.sold_on),
        cost_usd=sale.shares * holding.average_purchase_price * rate if rate is not None else None,
        proceeds_usd=sale.proceeds * sale.usd_rate if sale.usd_rate is not None else None,
        realised=local,
        realised_usd=usd,
    )


def realised_positions(positions: list[PositionValuation]) -> list[RealisedPosition]:
    """
    Every position anything has been sold out of, in the holdings table's
    order, each with its sales oldest first. A lot keeps the number it has in
    that table's lots, so "#2" means the same lot in both places.
    """
    realised = []
    for position in positions:
        sales = [
            realise_sale(lot, number, sale)
            for number, lot in enumerate(position.lots, start=1)
            for sale in lot.sales
        ]
        if sales:
            sales.sort(key=lambda s: (s.sale.sold_on, s.lot_number))
            realised.append(RealisedPosition(position=position, sales=tuple(sales)))
    return realised


def realised_totals(realised: list[RealisedPosition]) -> RealisedTotals:
    sales = [s for r in realised for s in r.sales]
    return RealisedTotals(
        cost_usd=_sum_or_none(s.cost_usd for s in sales),
        proceeds_usd=_sum_or_none(s.proceeds_usd for s in sales),
        realised_usd=_sum_or_none(s.realised_usd for s in sales),
        short_term_usd=_sum_or_none(s.realised_usd for s in sales if s.term == SHORT_TERM),
        long_term_usd=_sum_or_none(s.realised_usd for s in sales if s.term == LONG_TERM),
        sale_count=len(sales),
    )


def value_positions(
    holdings: list[PortfolioHolding],
    quotes: dict[str, PortfolioQuote],
    dividends: dict[str, list[DividendPayment]] | None = None,
    sales: dict[int, list[LotSale]] | None = None,
    today: date | None = None,
) -> list[PositionValuation]:
    """One row per ticker, lots grouped underneath, ordered by ticker."""
    dividends = dividends or {}
    today = today or date.today()
    by_ticker: dict[str, list[PortfolioHolding]] = {}
    for holding in holdings:
        by_ticker.setdefault(holding.ticker, []).append(holding)
    return [
        value_position(ticker, lots, quotes.get(ticker), dividends.get(ticker), sales, today)
        for ticker, lots in sorted(by_ticker.items())
    ]


def position_weights(positions: list[PositionValuation]) -> dict[str, float | None]:
    """
    What share of the portfolio each position is, as a percentage keyed by
    ticker. The table's Weight column.

    Computed here rather than on `PositionValuation` because a weight is not a
    property of a position at all: the same holding is 40% of one portfolio and
    4% of another. Only the set knows it.

    MARKET value, not cost. Weight answers "how much of my money is riding on
    this today", and a position that has tripled is a bigger part of the
    portfolio than what was paid for it suggests.

    The denominator is the value of the positions that PRICED. An unpriced
    holding is not worth zero, it is worth an unknown amount - so it weighs
    None (the column says N/A, as the value column already does) and stays out
    of the divisor. That keeps the percentages shown adding up to 100 and keeps
    each one a share of something real; the card above the table already says
    how many holdings the figures cover.
    """
    total_value = sum(p.market_value_usd for p in positions if p.market_value_usd is not None)
    return {
        p.ticker: (_percent(p.market_value_usd, total_value) if p.market_value_usd is not None else None)
        for p in positions
    }


def value_portfolio(
    holdings: list[PortfolioHolding], quotes: dict[str, PortfolioQuote]
) -> list[HoldingValuation]:
    return [value_holding(holding, quotes.get(holding.ticker)) for holding in holdings]


def total(valuations: list[HoldingValuation]) -> PortfolioTotals:
    """
    Sums only the holdings that priced AND converted, and reports how many that
    was. A holding whose quote failed contributes nothing rather than distorting
    the total with a stale or zero value.

    Four sums come out of it, not one: the cost and value of what is held, the
    unrealised gain between them, and - because those three describe a snapshot
    rather than a result - the realised gain and the dividends that make up the
    rest of the total return.
    """
    priced = [v for v in valuations if v.cost_basis_usd is not None and v.market_value_usd is not None]

    cost = sum(v.cost_basis_usd for v in priced)
    value = sum(v.market_value_usd for v in priced)
    gain = value - cost

    # Income and realised gain are summed over the SAME holdings as the cost
    # and value above, so the breakdown on the card always adds up to the total
    # return - a part measured over a different set would not reconcile.
    #
    # Either goes None on one unconvertible holding, which leaves the total
    # return as N/A while the cost, value and unrealised gain stay correct: a
    # dividend missing its rate has nothing to say about what the shares are
    # worth today, and must not blank out the numbers that do not depend on it.
    dividends = (
        sum(v.dividends_received_usd for v in priced)
        if all(v.dividends_received_usd is not None for v in priced)
        else None
    )
    realised = (
        sum(v.realised_gain_usd for v in priced)
        if all(v.realised_gain_usd is not None for v in priced)
        else None
    )

    # Sold shares cost real money too. A holding is only in `priced` if its
    # purchase rate converted, so this never meets a None rate.
    sold_cost = sum(
        v.shares_sold * v.holding.average_purchase_price * v.holding.purchase_usd_rate
        for v in priced
        if v.shares_sold
    )

    return PortfolioTotals(
        cost_basis_usd=cost,
        market_value_usd=value,
        gain_usd=gain,
        gain_percent=(gain / cost * 100) if cost else None,
        priced_holdings=len(priced),
        total_holdings=len(valuations),
        realised_gain_usd=realised,
        dividends_usd=dividends,
        invested_usd=cost + sold_cost,
        sale_count=sum(len(v.sales) for v in priced),
    )
