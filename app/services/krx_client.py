"""
Korean closing prices, for the market data DART doesn't publish.

DART is a filings repository: it serves statements and nothing else - no price,
no market cap. But `derived_metrics` needs a market capitalisation to compute
PE, EV, book multiples and the Limit Price columns, so a DART-only company would
still leave 16 of consolidated analysis's 54 columns blank. This closes that.

Why not pykrx, the usual choice here: its market-cap and fundamental endpoints
go through KRX's data portal, which now requires KRX_ID/KRX_PW credentials and
returns an empty frame without them. Only its OHLCV path still works
unauthenticated, and that path is a thin wrapper over the Naver chart endpoint
used below. Taking pykrx for it would add pandas and numpy - about 90MB - to a
project that has neither, to fetch one number per year. So we call the same
endpoint directly with the httpx/tenacity setup `FMPClient` already uses.

Two limits worth knowing:

- The endpoint caps at 3000 daily rows however many are requested, which is
  roughly 12 years. That is comparable to the 14 years FMP serves for the
  Korean companies it does cover, so it isn't the binding constraint on history.
- Prices are SPLIT- AND DIVIDEND-ADJUSTED. For a company with capital actions,
  an adjusted close multiplied by a historical share count is not exactly the
  market capitalisation that was observable at the time. FMP's own figures are
  no cleaner - across 036540's 14 years theirs are the fiscal-year-end close in
  six, the next trading day's close in three, and reconcile to neither in the
  rest - so this trades an inconsistent error for a documented one.
"""

import asyncio
import logging
import re
from datetime import date as Date

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.services.provider import ProviderError

logger = logging.getLogger(__name__)

CHART_URL = "https://fchart.stock.naver.com/sise.nhn"

# The endpoint truncates here regardless of what we ask for; requesting more
# just wastes bytes. ~3000 trading days is ~12 years.
MAX_DAILY_ROWS = 3000

# <item data="20241230|18600|19250|18590|19060|35919" />
#             date    |open |high |low  |close|volume
_ITEM = re.compile(r'data="(\d{8})\|(\d+)\|(\d+)\|(\d+)\|(\d+)\|(\d+)"')


class KRXError(ProviderError):
    """A price lookup failed in a way that isn't worth retrying."""


def naver_symbol(ticker: str) -> str:
    """
    '054950.KQ' -> '054950'.

    Naver keys on the bare six-digit KRX code; the .KQ/.KS suffix is Yahoo's
    convention, which FMP also happens to use, so it's what we store.
    """
    return ticker.strip().upper().split(".")[0]


class KRXPriceClient:
    """
    Daily closes for KRX-listed tickers.

    One request returns a ticker's whole available history, so results are
    cached per instance: ingesting ten years of statements for a company costs
    one price request, not ten.
    """

    def __init__(self, timeout: float = 15.0, concurrency: int = 5):
        self._semaphore = asyncio.Semaphore(concurrency)
        self._cache: dict[str, dict[Date, int]] = {}
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            limits=httpx.Limits(max_connections=concurrency * 2, max_keepalive_connections=concurrency),
        )

    async def __aenter__(self) -> "KRXPriceClient":
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    @retry(
        retry=retry_if_exception_type(httpx.TransportError),
        wait=wait_exponential(multiplier=1, min=1, max=20),
        stop=stop_after_attempt(4),
        reraise=True,
    )
    async def _fetch(self, symbol: str) -> str:
        async with self._semaphore:
            response = await self._client.get(
                CHART_URL,
                params={"symbol": symbol, "timeframe": "day", "count": MAX_DAILY_ROWS, "requestType": "0"},
            )
        if response.status_code != 200:
            raise KRXError(f"{response.status_code} from the Naver chart endpoint for {symbol}")
        # The document declares EUC-KR and carries Korean company names. We only
        # read the numeric attributes, so undecodable bytes in the name are
        # replaced rather than raising.
        return response.content.decode("euc-kr", errors="replace")

    async def daily_closes(self, ticker: str) -> dict[Date, int]:
        """{trading day -> closing price} for a ticker's whole available history."""
        symbol = naver_symbol(ticker)
        if symbol in self._cache:
            return self._cache[symbol]

        matches = _ITEM.findall(await self._fetch(symbol))
        if not matches:
            raise KRXError(f"No price history returned for '{ticker}' (symbol {symbol})")

        closes = {
            Date(int(raw[:4]), int(raw[4:6]), int(raw[6:8])): int(close) for raw, _o, _h, _l, close, _v in matches
        }
        logger.info("Fetched %d daily closes for %s (%s..%s)", len(closes), symbol, min(closes), max(closes))
        self._cache[symbol] = closes
        return closes

    async def close_on_or_before(self, ticker: str, target: Date) -> int | None:
        """
        The last close at or before `target`, or None if history doesn't reach back that far.

        Korean fiscal years end 31 December, which is never a KRX trading day, so
        an exact-date lookup would always miss. Looking backwards rather than
        forwards is deliberate: it uses a price that had actually printed by the
        time the period closed.
        """
        closes = await self.daily_closes(ticker)
        candidates = [day for day in closes if day <= target]
        if not candidates:
            return None
        return closes[max(candidates)]
