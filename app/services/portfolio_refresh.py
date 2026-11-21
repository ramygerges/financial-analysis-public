"""
Fetching the market data the portfolio is valued at.

Yahoo rather than FMP, for three reasons that all point the same way: it is the
only client here that already knows how to get a daily close and an FX rate, its
chart endpoint carries the trading currency and the dividend history in the same
payload as the closes, and it needs no API key - so a refresh never spends FMP
quota that bulk ingestion wants.

WHY THERE IS NO SCHEDULER. "Every 24 hours" is enforced by `fetched_at` and
checked when the page is viewed, not by a timer. A background loop would only
run while the server happens to be up, would fire at whatever time it was last
restarted, and would still need this same staleness check for the first load
after a restart - so the check is the mechanism, and the loop would be decoration
on top of it. What you get instead: open the page and anything over a day old is
refetched before you read it, and the "Refresh prices" button forces it early.
"""

import asyncio
import logging
from datetime import date, datetime, timedelta

from app import demo_data
from app.models import DividendPayment, PortfolioQuote
from app.services.yahoo_client import PriceHistory, YahooClient, YahooError

logger = logging.getLogger(__name__)

USD = "USD"


async def fetch_quote(client: YahooClient, ticker: str, today: date | None = None) -> PortfolioQuote:
    """
    One ticker's snapshot plus its USD rate.

    A failure is returned, not raised: one delisted or mistyped ticker must not
    take the whole refresh down with it, so the error lands on that row and the
    rest of the portfolio still prices.
    """
    today = today or date.today()
    try:
        snapshot = await client.market_snapshot(ticker)
    except YahooError as exc:
        logger.warning("Portfolio refresh failed for %s: %s", ticker, exc)
        return PortfolioQuote(ticker=ticker, fetched_at=datetime.now(), error=str(exc)[:255])

    return _quote_from(ticker, snapshot, await _usd_rate(client, snapshot.currency, ticker, today))


async def _usd_rate(client: YahooClient, currency: str | None, ticker: str, when: date) -> float | None:
    """
    1.0 for a USD security, and no request - `fx_rate` short-circuits a matching
    pair. A missing rate is not an error for the row: the local figures are
    still correct, only the USD columns are unavailable.
    """
    if not currency:
        return None
    rate = await client.fx_rate(currency, USD, when)
    if rate is None:
        logger.warning("No %s->USD rate for %s; its USD columns will read N/A", currency, ticker)
    return rate


def _quote_from(ticker: str, snapshot, usd_rate: float | None) -> PortfolioQuote:
    return PortfolioQuote(
        ticker=ticker,
        fetched_at=datetime.now(),
        name=snapshot.name,
        currency=snapshot.currency,
        last_close=snapshot.close,
        last_close_date=snapshot.close_date,
        usd_rate=usd_rate,
        next_dividend_date=snapshot.next_dividend_date,
        last_dividend_date=snapshot.last_dividend_date,
        dividend_ttm=snapshot.dividend_ttm,
        dividend_ttm_payments=snapshot.dividend_ttm_payments,
        next_dividend_amount=snapshot.next_dividend_amount,
        error=None if snapshot.close is not None else "Yahoo returned no closing price for this symbol.",
    )


async def fetch_quote_and_dividends(
    client: YahooClient, ticker: str, today: date | None = None
) -> tuple[PortfolioQuote, list[DividendPayment]]:
    """
    A refresh for one ticker: the quote, and every dividend it has paid.

    ONE snapshot serves both. Calling `fetch_quote` and then asking for the
    snapshot again would double the chart requests for no gain - the payload
    already carries the whole history alongside the price.
    """
    today = today or date.today()
    try:
        snapshot = await client.market_snapshot(ticker)
    except YahooError as exc:
        logger.warning("Portfolio refresh failed for %s: %s", ticker, exc)
        return PortfolioQuote(ticker=ticker, fetched_at=datetime.now(), error=str(exc)[:255]), []

    usd_rate = await _usd_rate(client, snapshot.currency, ticker, today)
    quote = _quote_from(ticker, snapshot, usd_rate)
    payments = await fetch_dividend_history(client, ticker, snapshot.currency, snapshot.dividend_history)
    return quote, payments


async def fetch_quotes(client: YahooClient, tickers: list[str]) -> list[PortfolioQuote]:
    """
    All the tickers at once. `YahooClient` already bounds its own concurrency
    with a semaphore, so this fans out without needing a second limit here.
    """
    if not tickers:
        return []
    return list(await asyncio.gather(*(fetch_quote(client, ticker) for ticker in tickers)))


async def fetch_all(
    client: YahooClient, tickers: list[str]
) -> list[tuple[PortfolioQuote, list[DividendPayment]]]:
    """Quotes and dividend histories for every ticker, concurrently."""
    if not tickers:
        return []
    return list(await asyncio.gather(*(fetch_quote_and_dividends(client, t) for t in tickers)))


async def fetch_purchase_rate(client: YahooClient, currency: str | None, when: date) -> float | None:
    """
    USD per 1 unit of `currency` on the day a lot was bought.

    A historical fact: fetched once per lot and never revised. `fx_rate` looks
    BACKWARDS from the date, so a purchase on a weekend or a holiday takes the
    previous trading day's close rather than failing - and it short-circuits a
    USD holding to 1.0 with no request at all.

    None when the currency is unknown or Yahoo has no series reaching back that
    far. The lot's local figures are unaffected; only its USD column reads N/A.
    """
    if not currency:
        return None
    try:
        return await client.fx_rate(currency, USD, when)
    except YahooError as exc:
        logger.warning("No %s->USD rate for %s: %s", currency, when, exc)
        return None


async def backfill_purchase_rates(client: YahooClient, holdings, currency_of) -> dict[int, float | None]:
    """
    Look up the purchase-date rate for every lot that has not got one.

    `currency_of` maps a ticker to its trading currency - from the quotes just
    refreshed, since a lot added before this existed has no record of what
    currency it was bought in. A lot whose ticker still has no quote is skipped
    rather than recorded as unknown, so a transient Yahoo failure does not
    freeze it at N/A forever.
    """
    rates: dict[int, float | None] = {}
    for holding in holdings:
        currency = currency_of(holding.ticker)
        if not currency:
            continue
        rates[holding.id] = await fetch_purchase_rate(client, currency, holding.purchase_date)
    return rates


async def fetch_dividend_history(
    client: YahooClient, ticker: str, currency: str | None, history
) -> list[DividendPayment]:
    """
    One ticker's payments, each with the USD rate on its own ex-date.

    Cheap despite looking expensive: `fx_rate` pulls a currency's whole daily
    series on the first call and caches it on the client, so a security with
    twenty years of dividends costs ONE request for the pair and then twenty
    in-memory lookups. A USD security short-circuits to 1.0 with no request at
    all.
    """
    payments = []
    for ex_date, amount in history:
        rate = None
        if currency:
            try:
                rate = await client.fx_rate(currency, USD, ex_date)
            except YahooError:
                # A payment older than the FX series. Its local amount is still
                # correct; only its USD contribution is unknown.
                logger.warning("No %s->USD rate for %s on %s", currency, ticker, ex_date)
        payments.append(
            DividendPayment(ticker=ticker, ex_date=ex_date, amount=amount, usd_rate=rate)
        )
    return payments


async def resolve_ticker(client: YahooClient, ticker: str) -> PortfolioQuote:
    """
    Look a ticker up when it is first added, so a typo is caught at entry rather
    than surfacing as a permanently empty row. Same call as a refresh - the
    holding starts life with a priced quote already stored.
    """
    return await fetch_quote(client, ticker)


# ------------------------------------------------------------ price histories
#
# The benchmark page needs a full daily series per holding, not a single close,
# and it needs the same series again every time the start date is changed. A
# process-level cache makes the second and later loads free: a daily close for
# a day that has already ended is not going to be revised, and the only part of
# the series that changes is the end of it.
#
# Keyed by symbol, with the whole series replaced on a refetch rather than
# extended - Yahoo splits and dividend-adjusts its history retroactively, so an
# older cached prefix is not necessarily still the right answer.
#
# Compare Stocks asks the same of any symbol at all, and also needs a name and a
# currency to label each line with. That is a second cache, of PriceHistory
# rather than bare closes, under the same six-hour rule.

HISTORY_MAX_AGE = timedelta(hours=6)

_history_cache: dict[str, tuple[datetime, dict[date, float]]] = {}
_price_history_cache: dict[str, tuple[datetime, PriceHistory]] = {}


def clear_history_cache() -> None:
    """Drop every cached series. For tests, and for a forced refresh."""
    _history_cache.clear()
    _price_history_cache.clear()


async def fetch_history(
    client: YahooClient, symbol: str, now: datetime | None = None
) -> dict[date, float]:
    """
    Every daily close Yahoo holds for one symbol, {day -> close}.

    An empty dict for a symbol Yahoo will not serve, rather than an exception:
    one dead ticker in a portfolio must leave the other holdings comparable, and
    the caller names what it could not price instead of failing the page.
    """
    symbol = symbol.strip().upper()
    cached = _history_cache.get(symbol)
    if cached and (now or datetime.now()) - cached[0] < HISTORY_MAX_AGE:
        return cached[1]

    try:
        closes = await client.daily_closes(symbol)
    except YahooError as exc:
        logger.warning("No Yahoo price history for %s: %s", symbol, exc)
        return {}

    _history_cache[symbol] = (now or datetime.now(), closes)
    return closes


async def fetch_histories(client: YahooClient, symbols: list[str]) -> dict[str, dict[date, float]]:
    """
    Several symbols at once. `YahooClient` bounds its own concurrency with a
    semaphore, so this fans out without needing a second limit here.
    """
    unique = sorted({s.strip().upper() for s in symbols if s and s.strip()})
    if not unique:
        return {}
    series = await asyncio.gather(*(fetch_history(client, symbol) for symbol in unique))
    return dict(zip(unique, series))


async def fetch_price_history(
    client: YahooClient, symbol: str, now: datetime | None = None
) -> PriceHistory | None:
    """
    One symbol's closes with its name and currency, from the six-hour cache.

    None for a symbol Yahoo will not serve - most often a mistyped ticker, which
    the caller names on the page rather than failing everything else over it.
    """
    symbol = symbol.strip().upper()
    # The Docker demo's made-up companies, which Yahoo has never heard of: their
    # prices are made from their own statements instead (app/demo_data.py).
    if demo_data.is_demo_ticker(symbol):
        return demo_data.price_history(symbol, (now or datetime.now()).date())

    cached = _price_history_cache.get(symbol)
    if cached and (now or datetime.now()) - cached[0] < HISTORY_MAX_AGE:
        return cached[1]

    try:
        history = await client.price_history(symbol)
    except YahooError as exc:
        logger.warning("No Yahoo price history for %s: %s", symbol, exc)
        return None

    _price_history_cache[symbol] = (now or datetime.now(), history)
    return history


async def fetch_price_histories(
    client: YahooClient, symbols: list[str]
) -> dict[str, PriceHistory | None]:
    """Several at once; `YahooClient`'s semaphore bounds the fan-out."""
    unique = sorted({s.strip().upper() for s in symbols if s and s.strip()})
    if not unique:
        return {}
    histories = await asyncio.gather(*(fetch_price_history(client, symbol) for symbol in unique))
    return dict(zip(unique, histories))


async def fetch_fx_histories(
    client: YahooClient, currencies: list[str]
) -> dict[str, dict[date, float]]:
    """
    A daily USD rate per currency, {currency -> {day -> USD per unit}}.

    USD is filled in as a flat 1.0 without a request - there is no USDUSD=X pair
    and asking for one would be a guaranteed failure on every dollar portfolio.
    """
    wanted = sorted({c.strip().upper() for c in currencies if c and c.strip() and c.strip().upper() != USD})
    if not wanted:
        return {}
    series = await asyncio.gather(*(fetch_history(client, f"{c}{USD}=X") for c in wanted))
    return {currency: closes for currency, closes in zip(wanted, series) if closes}
