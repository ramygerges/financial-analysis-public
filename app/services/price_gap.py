"""
How far today's price sits below a value worked out from the statements - one
of Consolidated Analysis' limit prices, or a DCF value per share - as the
percentage that makes a stock "20% undervalued".

MEASURED AGAINST THE VALUE, not the price: (value - price) / value. A stock
whose limit price is 100 is 20% undervalued at 80, its price 20% below the
limit, and 20% overvalued at 120, its price 20% above it. It is the discount to
intrinsic value that value investors quote, and it stays on one scale either
way: a cheaper stock can never read as more than 100% undervalued, where the
alternative - upside, measured against the price - runs to infinity on the
cheap side and bunches up on the dear one.

A value of zero or less has no percentage. A negative limit price - eight years
of negative free cash flow - is no price at all, and dividing by it would call
the stock hundreds of percent undervalued.

WHICH PRICE. The latest year's values are compared with today's price. An
earlier year's are compared with what the stock closed at on that year's
fiscal year end (`Close`): its figures were what the market had to go on then,
and today's price would judge them by what came after. Yahoo's closes are
adjusted for later splits, and so are the share counts the providers report
for past years, so the two meet on the same footing: FMP and Yahoo restate
theirs, and MOPS and HKEXnews restate the filings' to match
(services/splits.py). DART's counts stay as filed, beside KRX closes that are
adjusted - the trade-off services/krx_client.py documents. A stored row is in
the shares of the day it was fetched, so a split since needs a re-fetch.

CURRENCIES FIRST. A value comes from the statements, in the currency the company
REPORTS in; a price is quoted in the currency it TRADES in. Pop Mart reports in
CNY and trades in HKD; Lever Style reports in USD and trades in HKD, at about
eight to the dollar. Comparing the two unconverted fails silently, by exactly
the exchange rate, so the price is converted into each value's own currency
before the two meet.

And first of all, MINOR UNITS: Yahoo quotes London in pence (GBp), Johannesburg
in cents (ZAc) and Tel Aviv in agorot (ILA). A price in pence is a hundred times
the same price in pounds, and Yahoo's own GBpGBP=X "rate" is a flat 1.0 - so
these are turned into the major currency here, and never looked up as a rate.

Nothing here touches the network: services/market_prices.py fetches the price
and the rates, and hands them over as a `PriceBasis`.
"""

import math
from dataclasses import dataclass, field
from datetime import date as Date
from datetime import timedelta

# Quoted currency -> (the currency it is a fraction of, how many to one).
MINOR_UNITS = {
    "GBp": ("GBP", 100),
    "GBX": ("GBP", 100),
    "ZAc": ("ZAR", 100),
    "ZAC": ("ZAR", 100),
    "ILA": ("ILS", 100),
}


def in_major_units(amount: float, currency: str | None) -> tuple[float, str | None]:
    """GBp 3,836 -> GBP 38.36. Anything not quoted in a minor unit comes back as it was."""
    if currency in MINOR_UNITS:
        major, per_major = MINOR_UNITS[currency]
        return amount / per_major, major
    return amount, currency


def gap(value: float | None, price: float | None) -> float | None:
    """
    How far `price` is below `value`, as a percentage of `value`: 20.0 is 20%
    undervalued, -20.0 is 20% overvalued. None when either is missing, or when
    there is nothing to measure against - a value or a price of zero or less.
    """
    if value is None or price is None or value <= 0 or price <= 0:
        return None
    return (value - price) / value * 100


def describe(percent: float | None) -> str:
    """20.4 -> "20% undervalued", -35.2 -> "35% overvalued", None -> ""."""
    if percent is None:
        return ""
    return f"{abs(percent):,.0f}% {'undervalued' if percent >= 0 else 'overvalued'}"


def same_price(a: float | None, b: float | None) -> bool:
    """
    Whether two prices are one: a box holding Yahoo's price, rounded for show,
    is still Yahoo's price rather than one typed in.
    """
    return a is not None and b is not None and math.isclose(a, b, rel_tol=1e-6)


def plain_number(value: float | None, significant: int = 7) -> str | None:
    """
    A price as a person would type it: no exponent, no trailing zeros, and no
    float noise - Yahoo's 155.10000610351562 is 155.1. Seven significant digits
    is what the closes it sends actually hold.
    """
    if value is None or not math.isfinite(value):
        return None
    if value == 0:
        return "0"
    decimals = max(0, significant - 1 - math.floor(math.log10(abs(value))))
    text = f"{round(value, decimals):.{decimals}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def close_on_or_before(
    closes: dict[Date, float], day: Date | None, within: timedelta | None = None
) -> tuple[Date, float] | None:
    """
    (day, close) for the last close on or before `day` - the latest of all when
    `day` is None - or None when there is none. With `within`, a close further
    back than that is none either: a stock that last traded months before a
    year end did not close that year at that price.
    """
    days = [when for when in closes if day is None or when <= day]
    if not days:
        return None
    last = max(days)
    if day is not None and within is not None and day - last > within:
        return None
    return last, closes[last]


def convert(amount: float | None, currency: str | None, rates: dict[str, float | None], into: str | None) -> float | None:
    """
    `amount`, quoted in `currency`, in `into` instead: into its major unit first,
    then at `rates[into]` - units of `into` per unit of that major currency. None
    when there is no amount, or no rate into `into`.
    """
    if amount is None or into is None:
        return None
    amount, major = in_major_units(amount, currency)
    if into == major:
        return amount
    rate = rates.get(into)
    return amount * rate if rate else None


def rounded_price(value: float | None) -> str | None:
    """
    A price worked out rather than quoted - converted into another currency -
    as the price box shows it: to the cent from 1 up, and to four significant
    figures under it, where a cent can be most of the price. USD 0.1695, not
    0.1695391; CNY 132.28, not 132.2847.
    """
    if value is None or not math.isfinite(value):
        return None
    return plain_number(round(value, 2)) if abs(value) >= 1 else plain_number(value, 4)


@dataclass(frozen=True, slots=True)
class Close:
    """
    What a stock closed at on the last trading day of a fiscal year, and the
    rates into its values' currencies ON THAT DAY - a past price converted at
    today's rate would be neither then nor now.
    """

    day: Date
    # As quoted, in `currency` - the currency the stock trades in.
    price: float
    currency: str | None
    rates: dict[str, float | None] = field(default_factory=dict)

    def in_currency(self, currency: str | None) -> float | None:
        return convert(self.price, self.currency, self.rates, currency)

    def gap(self, value: float | None, currency: str | None) -> float | None:
        return gap(value, self.in_currency(currency))


@dataclass(frozen=True, slots=True)
class PriceBasis:
    """
    The price values are compared with, and what it takes to bring it into
    their currencies.
    """

    # As quoted or typed, in `currency`. None when there is no price at all -
    # Yahoo had none and nothing was typed, or what was typed was not a price.
    price: float | None
    # The currency the stock TRADES in, as quoted: GBp, not GBP.
    currency: str | None
    # The price was typed in, rather than Yahoo's latest.
    typed: bool = False
    # Yahoo's latest, in `currency`, and the day it is from - shown beside a
    # typed price, so it is clear what that price replaced.
    latest: float | None = None
    latest_date: Date | None = None
    # Value currency -> units of it per unit of the price's MAJOR currency. A
    # currency missing here, or mapped to None, has no rate: its values cannot
    # be compared with this price.
    rates: dict[str, float | None] = field(default_factory=dict)
    # Why there is no price, when the reason is worth saying.
    notice: str | None = None
    # Fiscal year end -> the close an earlier year's values are compared with,
    # or None when the stock did not close near that day.
    closes: dict[Date, Close | None] = field(default_factory=dict)

    @property
    def major_currency(self) -> str | None:
        return in_major_units(1.0, self.currency)[1]

    def factor(self, currency: str | None) -> float | None:
        """
        What one unit of the price's currency is worth in `currency`: 0.01 GBP
        for a penny, 0.1275 USD for a Hong Kong dollar. None without a rate.
        """
        return convert(1.0, self.currency, self.rates, currency)

    def in_currency(self, currency: str | None) -> float | None:
        """The price in `currency`, or None when there is no price, or no rate into it."""
        return convert(self.price, self.currency, self.rates, currency)

    def gap(self, value: float | None, currency: str | None) -> float | None:
        """`gap` for a value in `currency`: the price is converted into it first."""
        return gap(value, self.in_currency(currency))
