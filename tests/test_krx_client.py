"""
KRX price client tests. The Naver endpoint is mocked with respx - no network.

The response body below is the real shape, EUC-KR declaration and all, trimmed
from an actual 054950 (JVM) request. Its closes are the genuine ones for those
dates, so the fiscal-year-end lookups here assert against real numbers.
"""

from datetime import date

import httpx
import pytest
import respx

from app.services.krx_client import CHART_URL, KRXError, KRXPriceClient, naver_symbol

# Real closes for 054950; 2024-12-31 and 2025-01-01 are holidays, so the last
# trading day of 2024 is the 30th - the case `close_on_or_before` exists for.
BODY = """<?xml version="1.0" encoding="EUC-KR" ?>
<protocol>
    <chartdata symbol="054950" name="\xc1\xa6\xc0\xcc\xba\xea\xc0\xcc\xbf\xa5" count="5" timeframe="day" precision="0" origintime="20060607">
        <item data="20241226|19300|19500|19160|19220|23344" />
        <item data="20241227|19220|19220|18590|18710|28394" />
        <item data="20241230|18600|19250|18590|19060|35919" />
        <item data="20250102|19100|19500|18900|19400|21000" />
        <item data="20250103|19400|19600|19200|19550|18000" />
    </chartdata>
</protocol>
"""


def mock_chart(body: str = BODY, status: int = 200):
    return respx.get(CHART_URL).mock(return_value=httpx.Response(status, content=body.encode("euc-kr", "replace")))


class TestNaverSymbol:
    @pytest.mark.parametrize(
        "ticker,expected",
        [("054950.KQ", "054950"), ("005930.KS", "005930"), ("054950", "054950"), (" 054950.kq ", "054950")],
    )
    def test_strips_the_exchange_suffix(self, ticker, expected):
        """We store Yahoo/FMP-style symbols; Naver keys on the bare KRX code."""
        assert naver_symbol(ticker) == expected


@respx.mock
async def test_parses_daily_closes():
    mock_chart()
    async with KRXPriceClient() as client:
        closes = await client.daily_closes("054950.KQ")

    assert closes[date(2024, 12, 30)] == 19_060
    assert closes[date(2024, 12, 26)] == 19_220
    assert len(closes) == 5


@respx.mock
async def test_close_on_or_before_skips_back_over_the_new_year_holiday():
    """
    The case this method exists for: Korean fiscal years end 31 December, which
    is never a trading day, so an exact-date lookup always misses.
    """
    mock_chart()
    async with KRXPriceClient() as client:
        assert await client.close_on_or_before("054950.KQ", date(2024, 12, 31)) == 19_060


@respx.mock
async def test_close_on_or_before_never_looks_forward():
    """
    Dating a fiscal year's market cap from a price that printed after the year
    ended would be a subtle look-ahead bias, so a target before all known
    history returns None rather than the earliest close.
    """
    mock_chart()
    async with KRXPriceClient() as client:
        assert await client.close_on_or_before("054950.KQ", date(2020, 12, 31)) is None


@respx.mock
async def test_close_on_an_exact_trading_day_is_that_day():
    mock_chart()
    async with KRXPriceClient() as client:
        assert await client.close_on_or_before("054950.KQ", date(2024, 12, 27)) == 18_710


@respx.mock
async def test_history_is_fetched_once_per_ticker():
    """Ten years of statements must cost one price request, not ten."""
    route = mock_chart()
    async with KRXPriceClient() as client:
        for year in range(2015, 2025):
            await client.close_on_or_before("054950.KQ", date(year, 12, 31))
        await client.daily_closes("054950.KQ")

    assert route.call_count == 1


@respx.mock
async def test_suffix_variants_share_one_cache_entry():
    route = mock_chart()
    async with KRXPriceClient() as client:
        await client.daily_closes("054950.KQ")
        await client.daily_closes("054950")

    assert route.call_count == 1


@respx.mock
async def test_unknown_ticker_raises_rather_than_returning_empty():
    """
    An empty chartdata block means the symbol isn't listed. Returning {} would
    silently produce a company with no market cap and no explanation.
    """
    mock_chart('<?xml version="1.0" encoding="EUC-KR" ?><protocol><chartdata count="0"/></protocol>')
    async with KRXPriceClient() as client:
        with pytest.raises(KRXError, match="No price history"):
            await client.daily_closes("999999.KQ")


@respx.mock
async def test_http_error_is_reported_as_a_provider_error():
    mock_chart(status=503)
    async with KRXPriceClient() as client:
        with pytest.raises(KRXError):
            await client.daily_closes("054950.KQ")


@respx.mock
async def test_korean_company_names_do_not_break_parsing():
    """
    The body is EUC-KR and carries a Korean company name. We read only the
    numeric attributes, so a name that fails to decode must not lose the prices.
    """
    body = BODY.replace('name="\xc1\xa6\xc0\xcc\xba\xea\xc0\xcc\xbf\xa5"', 'name="\udcff\udcfe broken"')
    respx.get(CHART_URL).mock(
        return_value=httpx.Response(200, content=body.encode("euc-kr", "replace"))
    )
    async with KRXPriceClient() as client:
        assert await client.close_on_or_before("054950.KQ", date(2024, 12, 31)) == 19_060


@respx.mock
async def test_krx_error_is_a_provider_error():
    """So `ingest_ticker`'s `except ProviderError` branch catches it."""
    from app.services.provider import ProviderError

    assert issubclass(KRXError, ProviderError)
