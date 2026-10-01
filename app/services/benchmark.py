"""
The portfolio against the S&P 500, from a chosen date to today.

Pure functions over already-fetched price series - the network side lives in
`portfolio_refresh.py`, so every number here can be tested without it.

WHY THIS IS NOT (value_now / value_then - 1). That formula answers the question
correctly only for a basket bought once and never touched, and a portfolio is
not that: buying more shares raises today's value without the holdings having
performed, and selling lowers it without them having fallen. Measured that way,
a portfolio that did nothing but receive a deposit beats the index.

So the comparison is a TIME-WEIGHTED return: the day is the unit, each day's
return is measured against the capital actually at work that day, and the days
are chained together. A deposit changes the capital at work, not the return -
which is exactly what makes the result comparable to an index, because an index
is itself a time-weighted return with no deposits to remove.

    r(day) = (V + income + out - V_prev - in) / (V_prev + in)

`V_prev` is yesterday's closing value, `in` is money spent on shares today, `out`
is what sales brought in, and `income` is dividends that went ex today. Chaining
(1 + r) over every day gives the figure the page shows.

MONEY IN AND MONEY OUT ARE TIMED DIFFERENTLY IN THE DENOMINATOR, and the
asymmetry is not a fudge - it is what each one did. Shares bought today are in
tonight's value, so the money that bought them was at work today and belongs in
the capital the day is measured against. Shares sold today are NOT in tonight's
value, but they were there this morning: the capital at work was the full
`V_prev`, and the sale is subtracted from the result rather than from the base.

Timing a withdrawal like a contribution is the version that looks tidier and
breaks: selling a position out entirely leaves `V_prev + flow` at the difference
between the sale price and that day's close - a few dollars - and dividing the
day's movement by it reports the portfolio as down 100%.

THE FIRST DAY IS MEASURED FROM WHAT YOU PAID, not from the previous close,
because on the day a position opens there is no previous close to measure from:
`V_prev` is zero and `in` is the cost, so the day's return is the move from
your fill to that evening's close. On any later start date the portfolio
already has a closing value behind it, the first day's return is zero, and both
lines leave the origin together.

LIKE FOR LIKE, OR THE COMPARISON IS RIGGED. `^GSPC` - what everyone means by
"the S&P 500" - is a PRICE index: it excludes dividends. Comparing it against a
portfolio return that includes them hands the portfolio the S&P's yield, about
two points a year, for free. So the two modes here move both sides together:
total return puts dividends into the portfolio and benchmarks against
`^SP500TR`, price-only leaves them out of both.

WHAT CANNOT BE PRICED IS NAMED, NOT ASSUMED. A holding whose history Yahoo will
not serve is dropped from the value series AND from the flows - keeping its
purchases while losing its prices would report a portfolio that pays for shares
it never receives - and its ticker is returned in `missing` so the page can say
whose numbers are not in the total.

A SELECTION IS A PORTFOLIO. Comparing some of your positions - or one - is the
same arithmetic over fewer lots, so `compare` measures whichever holdings it is
handed and the page decides which. `compare_positions` runs it once per
position, each over its own days.

SOLD OUT IS THE END OF THE WINDOW. When nothing is held at the last close, the
comparison ends on the last day any capital was at work - the day the last
share was sold. Run on to today, the index would go on compounding through
months the holdings sat out, and the gap between the lines would be that
stretch of calendar rather than anything either side did: the head start the
start date is clamped against, handed over at the other end instead.
"""

from dataclasses import dataclass, replace
from datetime import date

from app.models import DividendPayment, LotSale, PortfolioHolding
from app.services.portfolio import shares_held_on

# What "the S&P 500" means, in the two forms that exist. The price index is the
# one quoted on the news; the total-return index is the same basket with
# dividends reinvested, and is the only fair opponent for a portfolio return
# that counts its own dividends.
SP500_PRICE = "^GSPC"
SP500_TOTAL_RETURN = "^SP500TR"

BENCHMARK_NAMES = {
    SP500_PRICE: "S&P 500",
    SP500_TOTAL_RETURN: "S&P 500 (total return)",
}

# Points sent to the chart. The arithmetic always runs over every day; this only
# thins what is drawn, because twenty years of daily closes is a megabyte of
# JSON to render a line a few hundred pixels wide. The last point is always
# kept, so the end of the line is the real figure and not a sample near it.
MAX_CHART_POINTS = 750

USD = "USD"


@dataclass(frozen=True, slots=True)
class Point:
    """One day on the chart. Both percentages are measured from the start date."""

    day: date
    portfolio_percent: float
    benchmark_percent: float
    portfolio_value_usd: float


@dataclass(frozen=True, slots=True)
class Comparison:
    """
    The whole answer: two percentages, the series behind them, and what the
    figures are built from.

    `portfolio_percent` and `benchmark_percent` are both time-weighted returns
    over the same days, so subtracting one from the other is meaningful - that
    subtraction is `difference`, and it is the number the page is really for.
    """

    start: date
    end: date
    # True when dividends are counted on BOTH sides - the portfolio's received
    # income, and the benchmark's total-return index.
    total_return: bool
    benchmark_symbol: str
    benchmark_name: str

    portfolio_percent: float | None
    benchmark_percent: float | None
    points: tuple[Point, ...]

    # What the portfolio was worth at each end of the window, in USD. The value
    # at the start is zero when the window opens at inception.
    start_value_usd: float
    end_value_usd: float

    # Money in and out over the window, and income received. These are what the
    # time-weighted return deliberately removes; they are reported so the page
    # can show that the value moved for reasons other than performance.
    contributions_usd: float
    withdrawals_usd: float
    dividends_usd: float

    # Tickers left out because they could not be priced over this window, and
    # the ones that are in. Both, because "3 of 11 holdings" needs the two.
    missing: tuple[str, ...] = ()
    included: tuple[str, ...] = ()

    # The day the last share was sold, when nothing was left at the end of the
    # window - and so the day `end` was brought back to. None while anything is
    # still held. See the module docstring.
    sold_out_on: date | None = None

    @property
    def difference(self) -> float | None:
        """
        Percentage points ahead of (or behind) the index. The subtraction of two
        percentages, not a ratio - "beat the S&P by 4 points" is how the answer
        is read, and a ratio of two returns is not a number anyone quotes.
        """
        if self.portfolio_percent is None or self.benchmark_percent is None:
            return None
        return self.portfolio_percent - self.benchmark_percent

    @property
    def ahead(self) -> bool | None:
        difference = self.difference
        return None if difference is None else difference >= 0

    @property
    def is_complete(self) -> bool:
        return not self.missing

    @property
    def days(self) -> int:
        return (self.end - self.start).days

    @property
    def years(self) -> float:
        return self.days / 365.25

    @property
    def portfolio_annualised(self) -> float | None:
        return _annualise(self.portfolio_percent, self.years)

    @property
    def benchmark_annualised(self) -> float | None:
        return _annualise(self.benchmark_percent, self.years)


def _annualise(percent: float | None, years: float) -> float | None:
    """
    The constant yearly rate that compounds to the same total.

    Left out below one year rather than extrapolated: annualising four months of
    a good run produces a number that is arithmetically correct and reads as a
    forecast, and nothing here is forecasting anything.
    """
    if percent is None or years < 1:
        return None
    growth = 1 + percent / 100
    if growth <= 0:
        return -100.0
    return (growth ** (1 / years) - 1) * 100


# ------------------------------------------------------------------- aligning


def align(series: dict[date, float], days: list[date]) -> list[float | None]:
    """
    One value per day in `days`, each the last quoted price at or before that
    day - a forward fill, which is what a closing price means on a day the
    market did not open.

    Walks the two sorted lists once instead of searching the series per day. A
    portfolio of twenty holdings over twenty years is a million lookups done the
    obvious way, and this is the same answer in a single pass.

    Leading None means the series does not reach back that far - a security that
    had not listed yet, or an FX pair Yahoo has no history for. It is not zero,
    and the caller must not treat it as a price.
    """
    ordered = sorted(series.items())
    values: list[float | None] = []
    index, last = 0, None
    for day in days:
        while index < len(ordered) and ordered[index][0] <= day:
            last = ordered[index][1]
            index += 1
        values.append(last)
    return values


def axis(benchmark_closes: dict[date, float], start: date, end: date, extra: set[date]) -> list[date]:
    """
    The days the comparison is computed over: the benchmark's own trading days,
    plus any day a transaction happened on.

    THE BENCHMARK SETS THE CALENDAR because it is the thing being compared
    against, and because markets do not share holidays - a Tokyo holding trades
    on days Wall Street is shut and vice versa. A holding's move on a day off the
    axis is not lost, it lands in the next day on the axis, which is what a
    forward-filled close does by itself.

    Transaction days are unioned in even when the benchmark was closed, because
    a purchase that happened on a US holiday still happened: dropping the day
    would drop its cash flow and leave the shares appearing from nowhere.
    """
    days = {day for day in benchmark_closes if start <= day <= end}
    days |= {day for day in extra if start <= day <= end}
    days.add(start)
    return sorted(days)


def downsample(points: list[Point], limit: int = MAX_CHART_POINTS) -> tuple[Point, ...]:
    """Evenly thin a series for drawing, always keeping the first and last."""
    if len(points) <= limit:
        return tuple(points)
    step = (len(points) - 1) / (limit - 1)
    kept = {round(i * step) for i in range(limit)}
    kept.add(len(points) - 1)
    return tuple(points[i] for i in sorted(kept))


# ------------------------------------------------------------------- holdings


def shares_on(holding: PortfolioHolding, day: date, sales: list[LotSale]) -> float:
    """
    This lot's shares at the CLOSE of `day`: none before it was bought, and none
    that had been sold by then.

    `shares_held_on` already subtracts the sales; the purchase date is the part
    it does not check, because everywhere else it is called the lot is known to
    exist. Here it is not - the whole point is to price a portfolio on a day
    before some of it was bought.
    """
    if holding.purchase_date > day:
        return 0.0
    return max(0.0, shares_held_on(holding, day, sales))


def _lot_usd_rate(
    holding: PortfolioHolding, fx: dict[str, dict[date, float]], currency: str | None
) -> float | None:
    """
    The rate a lot's cost converts at: the one recorded on the lot if it has it,
    otherwise the rate on its purchase date from the daily series.

    The stored rate wins because it is the historical fact this application
    already values the holding with. Deriving a second, slightly different rate
    here would make this page disagree with the portfolio table about what the
    same purchase cost.
    """
    if holding.purchase_usd_rate is not None:
        return holding.purchase_usd_rate
    if not currency or currency == USD:
        return 1.0
    series = fx.get(currency)
    if not series:
        return None
    candidates = [day for day in series if day <= holding.purchase_date]
    return series[max(candidates)] if candidates else None


def _sale_usd_rate(
    sale: LotSale, fx: dict[str, dict[date, float]], currency: str | None
) -> float | None:
    if sale.usd_rate is not None:
        return sale.usd_rate
    if not currency or currency == USD:
        return 1.0
    series = fx.get(currency)
    if not series:
        return None
    candidates = [day for day in series if day <= sale.sold_on]
    return series[max(candidates)] if candidates else None


def priceable(
    holdings: list[PortfolioHolding],
    closes: dict[str, dict[date, float]],
    fx: dict[str, dict[date, float]],
    currencies: dict[str, str | None],
    start: date,
) -> tuple[list[PortfolioHolding], list[str]]:
    """
    Split the holdings into the ones this window can value and the ones it
    cannot, by ticker.

    A ticker is unusable when Yahoo served no price history, when its history
    does not reach the window, or when its currency has no rate to convert by.
    All three leave the same hole, and a hole cannot be filled with a zero: a
    holding that could not be priced is worth an unknown amount, and a
    time-weighted return computed as though it were worth nothing is not a
    smaller version of the right answer, it is a wrong one.
    """
    usable, missing = [], []
    for holding in holdings:
        ticker = holding.ticker
        history = closes.get(ticker)
        if not history or max(history) < start:
            missing.append(ticker)
            continue
        currency = currencies.get(ticker)
        if currency and currency != USD and not fx.get(currency):
            missing.append(ticker)
            continue
        if _lot_usd_rate(holding, fx, currency) is None:
            missing.append(ticker)
            continue
        usable.append(holding)
    return usable, sorted(set(missing))


# ------------------------------------------------------------------- compare


def compare(
    holdings: list[PortfolioHolding],
    sales: dict[int, list[LotSale]],
    dividends: dict[str, list[DividendPayment]],
    closes: dict[str, dict[date, float]],
    fx: dict[str, dict[date, float]],
    currencies: dict[str, str | None],
    benchmark_closes: dict[date, float],
    start: date,
    end: date,
    *,
    total_return: bool = True,
    benchmark_symbol: str = SP500_TOTAL_RETURN,
    benchmark_name: str | None = None,
) -> Comparison:
    """
    Both returns over the same days, and the series behind them.

    `closes` is {ticker -> {day -> close}} in the security's own currency, `fx`
    is {currency -> {day -> USD per unit}}, and `currencies` says which currency
    each ticker trades in. Everything is converted to USD before it is added up,
    because USD is the only currency every holding has in common.
    """
    benchmark_name = benchmark_name or BENCHMARK_NAMES.get(benchmark_symbol, benchmark_symbol)
    empty = Comparison(
        start=start,
        end=end,
        total_return=total_return,
        benchmark_symbol=benchmark_symbol,
        benchmark_name=benchmark_name,
        portfolio_percent=None,
        benchmark_percent=None,
        points=(),
        start_value_usd=0.0,
        end_value_usd=0.0,
        contributions_usd=0.0,
        withdrawals_usd=0.0,
        dividends_usd=0.0,
    )

    usable, missing = priceable(holdings, closes, fx, currencies, start)
    if not usable or not benchmark_closes:
        return replace(empty, missing=tuple(missing))

    sales_for = {h.id: sorted(sales.get(h.id, []), key=lambda s: s.sold_on) for h in usable}

    # Transaction days are unioned into the axis so a trade on a day the
    # benchmark was shut still lands on the day it happened.
    trades = {h.purchase_date for h in usable}
    trades |= {s.sold_on for rows in sales_for.values() for s in rows}
    days = axis(benchmark_closes, start, end, trades)
    if not days:
        return replace(empty, missing=tuple(missing))

    tickers = sorted({h.ticker for h in usable})
    prices = {ticker: align(closes.get(ticker, {}), days) for ticker in tickers}
    rates = {
        ticker: (
            [1.0] * len(days)
            if (currencies.get(ticker) or USD) == USD
            else align(fx.get(currencies[ticker], {}), days)
        )
        for ticker in tickers
    }
    benchmark = align(benchmark_closes, days)

    bought, sold, income = _daily_flows(
        usable, sales_for, dividends, currencies, fx, days, total_return
    )

    # The capital already at work when the window opens: shares held STRICTLY
    # before the start date, priced at the start date's close. Zero when the
    # window opens at inception, which is what makes the first day's return the
    # move from the purchase price - see the module docstring.
    opening = _value(usable, sales_for, prices, rates, days, 0, before=True)
    previous = opening

    growth = 1.0
    started = False
    # The last day any capital was at work, which is where a sold-out
    # selection's comparison ends.
    last_active = 0
    base = next((value for value in benchmark if value is not None), None)
    points: list[Point] = []
    value = previous
    dividends_total = 0.0

    for index, day in enumerate(days):
        value = _value(usable, sales_for, prices, rates, days, index)
        spent, proceeds, earned = bought[index], sold[index], income[index]
        dividends_total += earned

        # Capital at work today: what was here at yesterday's close, plus what
        # was spent on shares today - and NOT less what was sold, which was at
        # work this morning whatever happened to it since. See the module
        # docstring: taking the sale off the base is what turns selling out
        # into a 100% loss.
        #
        # Nothing at work means no return to record and, crucially, no break in
        # the chain - a portfolio sold down to nothing and rebuilt later resumes
        # where it left off.
        invested = previous + spent
        if invested > 1e-9:
            growth *= 1 + (value + earned + proceeds - previous - spent) / invested
            started = True
            last_active = index

        previous = value

        level = benchmark[index]
        points.append(
            Point(
                day=day,
                portfolio_percent=(growth - 1) * 100,
                benchmark_percent=((level / base - 1) * 100) if level and base else 0.0,
                portfolio_value_usd=value,
            )
        )

    contributions = sum(bought)
    withdrawals = sum(sold)

    # Nothing held at the last close: the window ends on the day the last share
    # went, and the index is read on that day too - see the module docstring.
    # The days cut off carry no flows and no income, since there was nothing
    # left to buy with, sell or be paid on, so the totals above stand.
    sold_out_on = None
    if started and value <= 1e-9:
        sold_out_on = days[last_active]
        points = points[: last_active + 1]

    return Comparison(
        start=days[0],
        end=points[-1].day,
        total_return=total_return,
        benchmark_symbol=benchmark_symbol,
        benchmark_name=benchmark_name,
        portfolio_percent=((growth - 1) * 100) if started else None,
        benchmark_percent=points[-1].benchmark_percent if points else None,
        points=downsample(points),
        start_value_usd=opening,
        end_value_usd=value,
        contributions_usd=contributions,
        withdrawals_usd=withdrawals,
        dividends_usd=dividends_total,
        missing=tuple(missing),
        included=tuple(tickers),
        sold_out_on=sold_out_on,
    )


def compare_positions(
    holdings: list[PortfolioHolding],
    sales: dict[int, list[LotSale]],
    dividends: dict[str, list[DividendPayment]],
    closes: dict[str, dict[date, float]],
    fx: dict[str, dict[date, float]],
    currencies: dict[str, str | None],
    benchmark_closes: dict[date, float],
    start: date | None,
    end: date,
    *,
    total_return: bool = True,
    benchmark_symbol: str = SP500_TOTAL_RETURN,
) -> dict[str, Comparison]:
    """
    Every position on its own against the index, keyed by ticker.

    EACH OVER ITS OWN DAYS: from the later of `start` and the position's first
    purchase - its first purchase when `start` is None - to the end of the
    window, or to the day it was sold out. Measured from a common start, a
    position bought last spring would be set against the index's run from
    before it was held, the head start the whole portfolio's start date is
    clamped against, only one row at a time. So the index's figure is not the
    same on every row: each is the index over exactly that position's days.
    """
    by_ticker: dict[str, list[PortfolioHolding]] = {}
    for holding in holdings:
        by_ticker.setdefault(holding.ticker, []).append(holding)

    results = {}
    for ticker, lots in sorted(by_ticker.items()):
        opened = inception(lots)
        results[ticker] = compare(
            holdings=lots,
            sales=sales,
            dividends=dividends,
            closes=closes,
            fx=fx,
            currencies=currencies,
            benchmark_closes=benchmark_closes,
            start=max(start, opened) if start else opened,
            end=end,
            total_return=total_return,
            benchmark_symbol=benchmark_symbol,
        )
    return results


def _value(
    holdings: list[PortfolioHolding],
    sales_for: dict[int, list[LotSale]],
    prices: dict[str, list[float | None]],
    rates: dict[str, list[float | None]],
    days: list[date],
    index: int,
    *,
    before: bool = False,
) -> float:
    """
    What the holdings were worth in USD at the close of `days[index]`.

    `before=True` counts only the shares held STRICTLY before that day, which is
    what the opening baseline needs: the capital that was already at work when
    the window opened, as opposed to what a purchase that morning added to it.
    """
    day = days[index]
    total = 0.0
    for holding in holdings:
        rows = sales_for.get(holding.id, [])
        if before:
            if holding.purchase_date >= day:
                continue
            shares = max(0.0, holding.shares - sum(s.shares for s in rows if s.sold_on < day))
        else:
            shares = shares_on(holding, day, rows)
        if shares <= 0:
            continue
        price = prices[holding.ticker][index]
        rate = rates[holding.ticker][index]
        if price is None or rate is None:
            continue
        total += shares * price * rate
    return total


def _daily_flows(
    holdings: list[PortfolioHolding],
    sales_for: dict[int, list[LotSale]],
    dividends: dict[str, list[DividendPayment]],
    currencies: dict[str, str | None],
    fx: dict[str, dict[date, float]],
    days: list[date],
    total_return: bool,
) -> tuple[list[float], list[float], list[float]]:
    """
    Per day: money spent on shares, money sale proceeds brought in, and
    dividends received.

    THREE LISTS AND NOT ONE NET FIGURE. Buying and selling are kept apart
    because the day's return times them differently - a purchase joins the
    capital being measured, a sale does not leave it (see the module docstring)
    - and netting them first would throw away the distinction on any day that
    had both.

    DIVIDENDS ARE NOT A FLOW AT ALL. A purchase is external money and must be
    removed from the return or it would read as performance. A dividend is what
    the holdings EARNED and must be left in, or a portfolio that pays its return
    out as income would appear to have made nothing.

    A flow or a payment landing on a day the market was shut is carried to the
    next day on the axis - it must not be dropped, and there is no earlier day
    to put it on.
    """
    position = {day: index for index, day in enumerate(days)}
    first, last = days[0], days[-1]
    later = sorted(days)

    def slot(day: date) -> int | None:
        """The axis day a dated event belongs to, or None if outside the window."""
        if day > last:
            return None
        if day <= first:
            return 0
        if day in position:
            return position[day]
        following = next((d for d in later if d > day), None)
        return position[following] if following else None

    bought = [0.0] * len(days)
    sold = [0.0] * len(days)
    income = [0.0] * len(days)

    for holding in holdings:
        currency = currencies.get(holding.ticker)
        rate = _lot_usd_rate(holding, fx, currency) or 0.0

        # A lot bought BEFORE the window is not a flow inside it - its cost is
        # already in the opening value, and counting it again would report money
        # arriving on a day nothing arrived.
        if holding.purchase_date >= first:
            index = slot(holding.purchase_date)
            if index is not None:
                bought[index] += holding.shares * holding.average_purchase_price * rate

        for sale in sales_for.get(holding.id, []):
            index = slot(sale.sold_on)
            if index is None or sale.sold_on < first:
                continue
            sale_rate = _sale_usd_rate(sale, fx, currency) or 0.0
            sold[index] += sale.shares * sale.price * sale_rate

        if not total_return:
            continue

        for payment in dividends.get(holding.ticker, []) or []:
            if payment.ex_date <= holding.purchase_date or payment.ex_date < first:
                continue
            index = slot(payment.ex_date)
            if index is None:
                continue
            entitled = shares_held_on(holding, payment.ex_date, sales_for.get(holding.id, []))
            if entitled <= 0:
                continue
            payment_rate = payment.usd_rate
            if payment_rate is None:
                currency_name = currency or USD
                payment_rate = 1.0 if currency_name == USD else None
            if payment_rate is None:
                continue
            income[index] += payment.amount * entitled * payment_rate

    return bought, sold, income


def inception(holdings: list[PortfolioHolding]) -> date | None:
    """
    The day the portfolio started: the earliest purchase on record. None for an
    empty portfolio, which is the page's "nothing to compare yet" case.
    """
    return min((h.purchase_date for h in holdings), default=None)
