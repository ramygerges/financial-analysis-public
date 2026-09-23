"""
A stock's prices - today's, and what it closed at on past fiscal year ends -
and the exchange rates that carry them into the currencies its statements
report in: the network half of comparing a value worked out from the
statements with what the market charged for it. The arithmetic is in
services/price_gap.py.

Yahoo, through the six-hour caches Compare Stocks and the benchmark already
fill (services/portfolio_refresh.py), so it spends no FMP quota and a page
recomputing as its inputs change asks Yahoo once. One request serves every
price: the whole daily history comes back at once, today's price is its last
close - during trading hours, the current price - and a year end's is the last
close on or before it. The currency is the one Yahoo quotes the stock in,
which is the one it TRADES in.

Every failure is a None rather than an exception: a stock Yahoo will not price
still has its values, only without a comparison, and the page says so.
"""

import logging
import math
from datetime import date as Date
from datetime import timedelta

import httpx

from app.config import get_settings
from app.services import portfolio_refresh
from app.services.price_gap import Close, PriceBasis, close_on_or_before, convert, in_major_units, rounded_price, same_price
from app.services.yahoo_client import PriceHistory, YahooClient

logger = logging.getLogger(__name__)

USD = "USD"

# How far before a fiscal year end the last close may be and still be that
# year's close. Long enough for a weekend and the longest holidays - Lunar New
# Year closes Hong Kong for three days - and short enough that a stock not yet
# listed, or suspended, has none rather than one from months before.
YEAR_END_WINDOW = timedelta(days=10)


async def price_history(client: YahooClient, symbol: str) -> PriceHistory | None:
    """Every daily close Yahoo holds for `symbol`, with its currency - or None when it has none."""
    history = await portfolio_refresh.fetch_price_history(client, symbol)
    return history if history is not None and history.closes else None


async def _rate_on(client: YahooClient, pair: str, day: Date | None) -> float | None:
    closes = await portfolio_refresh.fetch_history(client, pair)
    found = close_on_or_before(closes, day, YEAR_END_WINDOW if day else None)
    return found[1] if found else None


async def exchange_rate(
    client: YahooClient, from_currency: str, to_currency: str, on: Date | None = None
) -> float | None:
    """
    Units of `to_currency` per unit of `from_currency`: the latest rate, or with
    `on`, the rate that day - the last one on or before it.

    Through the dollar when Yahoo has no direct pair - it prices most crosses,
    but not every one, and HKD to USD to MOP is the same rate as HKD to MOP
    would be. Both currencies must be major units: see `in_major_units`.
    """
    if not from_currency or not to_currency:
        return None
    if from_currency == to_currency:
        return 1.0
    direct = await _rate_on(client, f"{from_currency}{to_currency}=X", on)
    if direct or USD in (from_currency, to_currency):
        return direct or None
    to_dollars = await _rate_on(client, f"{from_currency}{USD}=X", on)
    from_dollars = await _rate_on(client, f"{USD}{to_currency}=X", on)
    return to_dollars * from_dollars if to_dollars and from_dollars else None


async def _rates(client: YahooClient, major: str | None, value_currencies, on: Date | None = None) -> dict:
    return {
        wanted: await exchange_rate(client, major, wanted, on)
        for wanted in sorted({c for c in value_currencies if c and c != major})
    }


async def price_basis(
    client: YahooClient,
    symbol: str,
    *,
    typed: float | None,
    fallback_currency: str | None,
    value_currencies,
    typed_currency: str | None = None,
    year_ends=(),
) -> PriceBasis:
    """
    What to compare `symbol`'s values with: the price typed in, or else Yahoo's
    latest - either way in the currency Yahoo quotes it in - and a rate into each
    of `value_currencies`, the currencies the values are in. With `year_ends`,
    also what it closed at on each of those days, with the rates that day.

    `typed` is in the quoted currency unless `typed_currency` says otherwise -
    a price typed in the statements' currency, to sit beside the limit prices.
    It is brought into the quoted currency at today's rate first, so everything
    after works in one currency. The box shows Yahoo's price in that currency
    rounded (`rounded_price`), so that is how it is recognised coming back. `fallback_currency` is the currency to assume
    for the quoted one when Yahoo cannot say - the one stored with the company.

    A typed price equal to Yahoo's latest is Yahoo's: the box is filled with
    that price, rounded, and sending it back is not typing one in.
    """
    history = await price_history(client, symbol)
    latest = close_on_or_before(history.closes, None) if history else None
    currency = (history.currency if history else None) or fallback_currency
    major = in_major_units(1.0, currency)[1]

    notice = None
    if typed is not None and not (math.isfinite(typed) and typed > 0):
        typed, notice = None, "A price has to be more than zero."
    elsewhere = typed is not None and typed_currency not in (None, currency)

    wanted = {*value_currencies, typed_currency} if elsewhere else set(value_currencies)
    rates = await _rates(client, major, wanted) if latest or typed is not None else {}
    if elsewhere:
        factor = convert(1.0, currency, rates, typed_currency)
        if not factor:
            typed, notice = None, f"Yahoo has no {major} to {typed_currency} rate, so a price in {typed_currency} can't be used."
        elif latest and rounded_price(typed) == rounded_price(latest[1] * factor):
            # Yahoo's, as the box shows it in that currency - rounded, so compared rounded.
            typed = None
        else:
            typed = typed / factor
    if typed is not None and same_price(typed, latest[1] if latest else None):
        typed = None

    price = typed if typed is not None else (None if notice or latest is None else latest[1])

    closes: dict[Date, Close | None] = {}
    for year_end in year_ends:
        found = close_on_or_before(history.closes, year_end, YEAR_END_WINDOW) if history else None
        closes[year_end] = (
            Close(day=found[0], price=found[1], currency=currency, rates=await _rates(client, major, value_currencies, found[0]))
            if found
            else None
        )

    return PriceBasis(
        price=price,
        currency=currency,
        typed=typed is not None,
        latest=latest[1] if latest else None,
        latest_date=latest[0] if latest else None,
        rates=rates,
        notice=notice,
        closes=closes,
    )


async def fetch_price_basis(
    symbol: str,
    *,
    typed: float | None,
    fallback_currency: str | None,
    value_currencies,
    typed_currency: str | None = None,
    year_ends=(),
) -> PriceBasis:
    """
    `price_basis` for a page: with a Yahoo client of its own, and Yahoo being
    unreachable turned into a notice on the page rather than an error page -
    the values are still worth reading without a comparison.
    """
    settings = get_settings()
    try:
        async with YahooClient(timeout=settings.yahoo_timeout_seconds, concurrency=settings.fmp_concurrency) as client:
            return await price_basis(
                client,
                symbol,
                typed=typed,
                fallback_currency=fallback_currency,
                value_currencies=value_currencies,
                typed_currency=typed_currency,
                year_ends=year_ends,
            )
    except httpx.HTTPError as exc:
        logger.warning("Today's price for %s failed: %s", symbol, exc)
        return PriceBasis(
            price=None, currency=fallback_currency, notice="Could not reach Yahoo for today's price. Try again in a moment."
        )
