"""
Async client for the Financial Modeling Prep API.

Differences from the original `financial_modeling_prep_api.py`, all of which
close real gaps rather than change behaviour:
- Explicit timeouts. The original had none, so a stalled connection could hang
  a request indefinitely.
- Status checks on every endpoint. The original called `.json()` without
  checking the status code on most of them, so a 401/429 fed error-shaped JSON
  straight into the ingestion path.
- Retry with exponential backoff on 429/5xx and transport errors.
- Async, so bulk ingestion can fan out concurrently instead of serially.
"""

import asyncio
import logging
from typing import Any

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.services.provider import ProviderError

logger = logging.getLogger(__name__)

BASE_V3 = "https://financialmodelingprep.com/api/v3"
BASE_V4 = "https://financialmodelingprep.com/api/v4"


class FMPError(ProviderError):
    """A request to FMP failed in a way that isn't worth retrying."""


class FMPRateLimited(RuntimeError):
    """429 or 5xx - worth retrying with backoff."""


class FMPClient:
    def __init__(self, api_key: str, timeout: float = 15.0, concurrency: int = 5):
        self._api_key = api_key
        self._semaphore = asyncio.Semaphore(concurrency)
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            limits=httpx.Limits(max_connections=concurrency * 2, max_keepalive_connections=concurrency),
        )

    async def __aenter__(self) -> "FMPClient":
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    @retry(
        retry=retry_if_exception_type((FMPRateLimited, httpx.TransportError)),
        wait=wait_exponential(multiplier=1, min=1, max=20),
        stop=stop_after_attempt(4),
        reraise=True,
    )
    async def _get(self, url: str, params: dict[str, Any]) -> Any:
        params = {"apikey": self._api_key, **params}
        async with self._semaphore:
            response = await self._client.get(url, params=params)

        if response.status_code == 429 or response.status_code >= 500:
            raise FMPRateLimited(f"{response.status_code} from {url}")
        if response.status_code != 200:
            raise FMPError(f"{response.status_code} from {url}: {response.text[:200]}")

        try:
            return response.json()
        except ValueError as exc:
            raise FMPError(f"Non-JSON response from {url}") from exc

    @staticmethod
    def _as_list(payload: Any) -> list[dict]:
        """FMP returns [] for unknown tickers and {'Error Message': ...} on some failures."""
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        if isinstance(payload, dict) and "Error Message" in payload:
            raise FMPError(str(payload["Error Message"]))
        return []

    async def get_company_profile(self, ticker: str) -> dict | None:
        payload = self._as_list(await self._get(f"{BASE_V3}/profile/{ticker}", {}))
        return payload[0] if payload else None

    async def get_income_statements(self, ticker: str, period: str) -> list[dict]:
        return self._as_list(await self._get(f"{BASE_V3}/income-statement/{ticker}", {"period": period}))

    async def get_balance_sheets(self, ticker: str, period: str) -> list[dict]:
        return self._as_list(await self._get(f"{BASE_V3}/balance-sheet-statement/{ticker}", {"period": period}))

    async def get_cash_flow_statements(self, ticker: str, period: str) -> list[dict]:
        return self._as_list(await self._get(f"{BASE_V3}/cash-flow-statement/{ticker}", {"period": period}))

    async def get_key_metrics(self, ticker: str, period: str) -> list[dict]:
        return self._as_list(await self._get(f"{BASE_V3}/key-metrics/{ticker}", {"period": period}))

    async def get_advanced_dcf(self, ticker: str) -> list[dict]:
        return self._as_list(await self._get(f"{BASE_V4}/advanced_discounted_cash_flow", {"symbol": ticker}))

    async def screen_stocks(
        self,
        country: str | None = None,
        market_cap_lower_limit: int | None = None,
        market_cap_upper_limit: int | None = None,
        limit: int | None = None,
    ) -> list[dict]:
        params: dict[str, Any] = {"isActivelyTrading": "true"}
        if country:
            params["country"] = country
        if market_cap_lower_limit is not None:
            params["marketCapMoreThan"] = market_cap_lower_limit
        if market_cap_upper_limit is not None:
            params["marketCapLowerThan"] = market_cap_upper_limit
        if limit is not None:
            params["limit"] = limit
        return self._as_list(await self._get(f"{BASE_V3}/stock-screener", params))
