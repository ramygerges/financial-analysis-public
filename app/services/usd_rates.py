"""
What one unit of a company's reporting currency was worth in US dollars on a
given day - how the Company Screener puts every market cap into dollars, so a
company reporting in yen and one reporting in dollars are sorted and filtered
by the same yardstick.

A stored market cap is in the currency the company REPORTS in - the price is
converted into it when the statements are ingested, so it can sit beside the
balance sheet (see YahooClient._market_cap) - and it is the market cap on the
fiscal date: that day's close times the shares. So it is converted at the rate
on that day too, the last one on or before it. Today's rate would put a year-old
market cap into today's dollars, which is neither what it was then nor what
it is now.

Yahoo's rates, through market_prices.exchange_rate and the six-hour cache it
shares with Compare Stocks: one request per currency serves every fiscal date
in it, and only the first screener search after a restart waits on them.
A currency Yahoo has no rate for, or a request that fails, leaves that
currency's market caps without a dollar figure rather than failing the page.
"""

import asyncio
import logging
from collections import defaultdict
from datetime import date as Date

import httpx

from app.config import get_settings
from app.services import market_prices
from app.services.yahoo_client import YahooClient

logger = logging.getLogger(__name__)

USD = "USD"


async def usd_rates(client: YahooClient, pairs) -> dict[tuple[str, Date], float | None]:
    """
    {(currency, day): dollars per unit of currency on that day} for each
    (currency, day) in `pairs` - None where Yahoo has no rate. Dollars need no
    rate and are left out.

    Currencies are looked up side by side; each one's days one after another,
    since its first lookup fetches the whole series and the rest read it from
    the cache.
    """
    days_by_currency: dict[str, set[Date]] = defaultdict(set)
    for currency, day in pairs:
        if currency and currency != USD and day is not None:
            days_by_currency[currency].add(day)

    async def one_currency(currency: str, days: set[Date]) -> dict[tuple[str, Date], float | None]:
        found: dict[tuple[str, Date], float | None] = {}
        for day in sorted(days):
            try:
                found[(currency, day)] = await market_prices.exchange_rate(client, currency, USD, day)
            except httpx.HTTPError as exc:
                logger.warning("No %s->USD rate for %s: %s", currency, day, exc)
                found[(currency, day)] = None
        return found

    results = await asyncio.gather(*(one_currency(c, d) for c, d in sorted(days_by_currency.items())))
    return {key: rate for result in results for key, rate in result.items()}


async def fetch_usd_rates(pairs) -> dict[tuple[str, Date], float | None]:
    """`usd_rates` with a Yahoo client of its own, for a page or the CLI."""
    settings = get_settings()
    async with YahooClient(timeout=settings.yahoo_timeout_seconds, concurrency=settings.fmp_concurrency) as client:
        return await usd_rates(client, pairs)
