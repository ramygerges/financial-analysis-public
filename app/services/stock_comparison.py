"""
Several securities side by side: how far each one's price moved over the same
window, every line starting from zero.

Pure functions over already-fetched histories - the network side lives in
`portfolio_refresh.py`, as it does for the benchmark, so every figure here can
be tested without it.

A PERCENTAGE HERE IS A PRICE CHANGE: the last close in the window over the
close it is measured from, minus one, in the security's own currency. Yahoo's
closes are split-adjusted - a four-for-one split is not a 75% fall - but not
dividend-adjusted, so a stock that pays its earnings out is understated against
one that keeps them. That is the figure a quote page shows, and since every
ticker is measured the same way, the lines are comparable with each other.

THE WINDOW OPENS ON THE LAST CLOSE ON OR BEFORE THE START DATE, not the first
one after it. Year to date is measured from the previous year's final close -
January 1st is a holiday everywhere, and the first session of the year belongs
to the year - and the same rule gives a start date on a weekend its obvious
meaning.

A TICKER WITH NO PRICE THAT FAR BACK is measured from its first close instead,
and flagged. Leaving it out would hide a ticker that was asked for; treating
the stretch before it as flat would invent a return of zero for months it did
not trade. Its line starts from zero where its prices do, and the page says
when. If NONE of the tickers reach back to the start date, the window itself
opens on the earliest close there is: months where every line is empty have
nothing to say.

ONE CALENDAR FOR EVERY LINE. Markets do not share holidays, so the chart's days
are every day any of the tickers traded, and each series is carried forward
over the days its own market was shut - a close is the price until the next one.
"""

from dataclasses import dataclass
from datetime import date

from app.services.benchmark import align, downsample
from app.services.yahoo_client import PriceHistory


@dataclass(frozen=True, slots=True)
class Performance:
    """One ticker's move over the window, and the two closes it is built from."""

    symbol: str
    name: str | None
    currency: str | None
    base_day: date
    base_close: float
    last_day: date
    last_close: float
    # True when the history does not reach back to the start of the window, so
    # the move runs from the first close there is - `base_day` - instead.
    starts_late: bool = False

    @property
    def percent(self) -> float:
        return (self.last_close / self.base_close - 1) * 100


@dataclass(frozen=True, slots=True)
class Comparison:
    """Every ticker's figure, the series the chart draws, and what could not be placed."""

    # The window as asked for, and as drawn. `start` is only ever later than
    # `requested_start`, and only when no ticker had a price that early. `end` is
    # the last day anything traded, which is today's date only on a trading day.
    requested_start: date
    start: date
    end: date

    # In the order the tickers were asked for, which the page's colours follow.
    performances: tuple[Performance, ...]
    # Tickers Yahoo has prices for, just none inside this window.
    missing: tuple[str, ...]

    # The chart: its days and each ticker's cumulative % on them, None before a
    # late ticker's first close. Thinned for drawing; the figures above are not.
    days: tuple[date, ...]
    series: dict[str, tuple[float | None, ...]]

    @property
    def ranked(self) -> tuple[Performance, ...]:
        """Best first - the order the list beside the chart is read in."""
        return tuple(sorted(self.performances, key=lambda p: p.percent, reverse=True))

    @property
    def start_moved(self) -> bool:
        return self.start > self.requested_start


def compare(histories: list[PriceHistory], start: date, end: date) -> Comparison:
    """
    Each ticker's move from `start` to `end`, and the daily series behind it.

    `histories` in the order the tickers were asked for. A ticker is placed only
    if it has at least one close inside the window; the others come back in
    `missing` rather than as a flat line at zero.
    """
    placed: list[tuple[PriceHistory, dict[date, float]]] = []
    missing: list[str] = []
    for history in histories:
        # A close of zero is a hole in Yahoo's data, not a price, and as the base
        # it would divide by zero.
        closes = {day: close for day, close in history.closes.items() if day <= end and close > 0}
        if any(day >= start for day in closes):
            placed.append((history, closes))
        else:
            missing.append(history.symbol)

    if not placed:
        return Comparison(
            requested_start=start,
            start=start,
            end=end,
            performances=(),
            missing=tuple(missing),
            days=(),
            series={},
        )

    opening = start
    if not any(min(closes) <= start for _, closes in placed):
        opening = min(min(closes) for _, closes in placed)

    # `opening` itself is on the axis even when nothing traded that day, so every
    # line that reaches back to it leaves zero together.
    days = sorted({day for _, closes in placed for day in closes if day >= opening} | {opening})

    performances: list[Performance] = []
    series: dict[str, list[float | None]] = {}
    for history, closes in placed:
        earlier = [day for day in closes if day <= opening]
        base_day = max(earlier) if earlier else min(closes)
        base = closes[base_day]
        last_day = max(closes)
        performances.append(
            Performance(
                symbol=history.symbol,
                name=history.name,
                currency=history.currency,
                base_day=base_day,
                base_close=base,
                last_day=last_day,
                last_close=closes[last_day],
                starts_late=not earlier,
            )
        )
        series[history.symbol] = [
            None if close is None else (close / base - 1) * 100 for close in align(closes, days)
        ]

    # Thinning must not drop the day a late ticker's line begins, or its line
    # would appear to start somewhere other than zero.
    kept = sorted(
        set(downsample(list(range(len(days)))))
        | {days.index(performance.base_day) for performance in performances if performance.starts_late}
    )
    return Comparison(
        requested_start=start,
        start=opening,
        end=days[-1],
        performances=tuple(performances),
        missing=tuple(missing),
        days=tuple(days[i] for i in kept),
        series={symbol: tuple(values[i] for i in kept) for symbol, values in series.items()},
    )
