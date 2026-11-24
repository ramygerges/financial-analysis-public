"""
A `StatementProvider` backed by Yahoo Finance, as a fallback for FMP.

Unlike DART, this is not here to fill a coverage gap. FMP covers Hong Kong
thoroughly - 3,019 stock-type HKSE symbols against roughly 2,600 listed
companies, and 1346.HK has ten years of everything. This exists because FMP's
v3 endpoints are legacy: if they are retired, every market in the database goes
dark at once, and a second path that already works is worth more then than a
plan to build one.

So the design goal is BREADTH, not depth. Yahoo's `fundamentals-timeseries`
endpoint serves the same field set for any listed symbol, which makes this a
fallback for markets generally rather than one exchange.

What it gives up against FMP:

- FOUR periods, against FMP's ten to twenty-six. That is the real cost, and it
  is why this is a fallback rather than a peer.
- No published ratios, so `financial_metrics` is computed by `derived_metrics`,
  exactly as for DART.
- No cost of capital, so `balance_sheets.wacc` stays NULL.

What it handles that DART could not: diluted share counts and depreciation both
come through as ordinary fields.

CURRENCY IS THE TRAP HERE. A stock can trade in one currency and report in
another - 1346.HK trades in HKD and reports in USD. Statement figures carry
their own `currencyCode`, but the price does not, so market capitalisation has
to be converted into the REPORTING currency before it meets a balance sheet in
enterprise value. FMP does the same: its market cap for 1346.HK implies 0.185
USD/share against a 1.415 HKD close, which is the HKD/USD rate. Getting this
wrong would not fail, it would quietly misprice EV by a factor of about eight.
"""

import asyncio
import logging
import math
from dataclasses import dataclass
from datetime import date as Date
from datetime import datetime, timedelta, timezone

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app import demo_prices
from app.config import get_settings
from app.services import derived_metrics
from app.services.provider import ProviderError

logger = logging.getLogger(__name__)

TIMESERIES_URL = "https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries"
CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart"

# Yahoo rejects requests without one.
USER_AGENT = "Mozilla/5.0 (compatible; financial-analysis/1.0)"

# Wide enough to cover everything Yahoo holds; it returns four periods regardless.
EPOCH_FROM, EPOCH_TO = 1_262_304_000, 1_900_000_000

# Yahoo field (minus the annual/quarterly prefix) -> FMP key.
INCOME_FIELDS = {
    "TotalRevenue": "revenue",
    "CostOfRevenue": "costOfRevenue",
    "GrossProfit": "grossProfit",
    "OperatingExpense": "operatingExpenses",
    "OperatingIncome": "operatingIncome",
    "NetIncome": "netIncome",
    "PretaxIncome": "incomeBeforeTax",
    "TaxProvision": "incomeTaxExpense",
    "InterestExpense": "interestExpense",
    "EBITDA": "ebitda",
    "DilutedEPS": "epsdiluted",
    "DilutedAverageShares": "weightedAverageShsOutDil",
    "ReconciledDepreciation": "depreciationAndAmortization",
}

BALANCE_FIELDS = {
    "TotalAssets": "totalAssets",
    "CurrentAssets": "totalCurrentAssets",
    "TotalNonCurrentAssets": "totalNonCurrentAssets",
    "NetPPE": "propertyPlantEquipmentNet",
    "TotalLiabilitiesNetMinorityInterest": "totalLiabilities",
    "CurrentLiabilities": "totalCurrentLiabilities",
    "TotalNonCurrentLiabilitiesNetMinorityInterest": "totalNonCurrentLiabilities",
    "CommonStock": "commonStock",
    "StockholdersEquity": "totalStockholdersEquity",
    "TotalEquityGrossMinorityInterest": "totalEquity",
    "MinorityInterest": "minorityInterest",
    "CashAndCashEquivalents": "cashAndCashEquivalents",
    "OtherShortTermInvestments": "shortTermInvestments",
    "Inventory": "inventory",
    "AccountsReceivable": "netReceivables",
    "AccountsPayable": "accountPayables",
    "RetainedEarnings": "retainedEarnings",
    "Goodwill": "goodwill",
    "TotalDebt": "totalDebt",
    "NetDebt": "netDebt",
    "CurrentDebt": "shortTermDebt",
    "LongTermDebt": "longTermDebt",
}

# Current assets Yahoo itemises that none of the mapped components above covers.
# They are SUMMED into `otherCurrentAssets`, which is where FMP puts them; left
# out, GM.MI's current assets reconciled 5-11% short every year - exactly its
# tax and other receivables. Each is a leaf: AccountsReceivable is their sibling
# under Receivables, and neither Receivables nor CurrentAssets, the totals they
# roll into, is summed alongside them.
OTHER_CURRENT_ASSET_FIELDS = (
    "OtherReceivables",
    "TaxesReceivable",
    "NotesReceivable",
    "LoansReceivable",
    "AccruedInterestReceivable",
    "DuefromRelatedPartiesCurrent",
    "PrepaidAssets",
    "AssetsHeldForSaleCurrent",
    "HedgingAssetsCurrent",
    "OtherCurrentAssets",
)
# Held under this prefix until `_derive_missing` sums them, and never stored.
_OTHER_CURRENT_PREFIX = "_otherCurrent:"

CASH_FLOW_FIELDS = {
    "OperatingCashFlow": "operatingCashFlow",
    "FreeCashFlow": "freeCashFlow",
    "CapitalExpenditure": "capitalExpenditure",
    # NOT `NetIncomeFromContinuingOperations`, though it is the cash flow's own
    # first line: an IFRS cash flow statement in Hong Kong or Taiwan starts from
    # PROFIT BEFORE TAX, and Yahoo passes that figure through under this name -
    # 1,581M for 7805.TWO's FY2025 against 1,352M of net income, and 19M against
    # 16M for 1346.HK. All three statements share one row per date, so mapping it
    # here let it overwrite the income statement's net income whenever Yahoo
    # happened to list it second. The cash flow takes the income statement's
    # figure instead - see CASH_FLOW_SHARED_KEYS.
    "DepreciationAndAmortization": "depreciationAndAmortization",
    "CashDividendsPaid": "dividendsPaid",
    "EndCashPosition": "cashAtEndOfPeriod",
    "BeginningCashPosition": "cashAtBeginningOfPeriod",
    "ChangesInCash": "netChangeInCash",
}

# FMP keys a cash flow statement carries that Yahoo serves only from the income
# statement. FMP's cash flow `netIncome` is the income statement's net income,
# which is also the one required cash flow field.
CASH_FLOW_SHARED_KEYS = frozenset({"netIncome"})


class YahooError(ProviderError):
    """A Yahoo request failed in a way that isn't worth retrying."""


def _from_snapshot(url: str) -> dict:
    """
    What Yahoo would have answered `url` with, in the public demo: a chart from
    the frozen snapshot (app/demo_prices.py), or the error Yahoo gives for a
    symbol it doesn't have. A symbol missing from it is logged, so a page that
    needs one more can be found and the snapshot recorded again.
    """
    if url.startswith(CHART_URL + "/"):
        symbol = url[len(CHART_URL) + 1 :]
        payload = demo_prices.chart(symbol)
        if payload is not None:
            return payload
        logger.warning("Not in the public demo's price snapshot: %s", symbol)
        raise YahooError(f"'{symbol}' isn't in the public demo's price snapshot")
    raise YahooError("The public demo fetches nothing from Yahoo but the prices in its snapshot")


def _prefix(period: str) -> str:
    return "quarterly" if (period or "").strip().lower().startswith("q") else "annual"


def _epoch_to_date(value) -> Date | None:
    try:
        return datetime.fromtimestamp(int(value), timezone.utc).date()
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _closes(chart: dict) -> dict[Date, float]:
    """{day -> close} from one chart result, leaving out days Yahoo has no close for."""
    return {
        datetime.fromtimestamp(stamp, timezone.utc).date(): close
        for stamp, close in zip(
            chart.get("timestamp") or [],
            (chart["indicators"]["quote"][0] or {}).get("close") or [],
        )
        if close is not None
    }


def _splits(chart: dict) -> tuple[tuple[Date, float], ...]:
    """
    (ex-date, shares each old share became), oldest first, from a chart fetched
    with `events=split`. 1.2 for QNAP's 2026 stock dividend of two shares per
    ten, which Yahoo records as a 1200:1000 split; 0.1 for a one-for-ten
    consolidation.
    """
    found = []
    for event in ((chart.get("events") or {}).get("splits") or {}).values():
        day = _epoch_to_date(event.get("date"))
        try:
            ratio = float(event["numerator"]) / float(event["denominator"])
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            try:
                new, old = str(event.get("splitRatio", "")).split(":")
                ratio = float(new) / float(old)
            except (TypeError, ValueError, ZeroDivisionError):
                continue
        if day is not None and math.isfinite(ratio) and ratio > 0:
            found.append((day, ratio))
    return tuple(sorted(found))


# Dividends counted as "a year's worth". A trailing window rather than a
# forward one because NOBODY PUBLISHES A FORWARD SCHEDULE: companies declare one
# dividend at a time, and Yahoo's chart events carry history plus at most a
# single already-declared future payment. 365 days is the right window whatever
# the payment frequency - it captures four quarterly payments or one annual one
# without needing to know which a company does.
DIVIDEND_WINDOW_DAYS = 365


@dataclass(frozen=True, slots=True)
class MarketSnapshot:
    """
    One security's market data at a point in time - what the portfolio stores
    and re-reads until it goes stale. Every field except `symbol` is optional:
    a newly listed security has no dividend history, and a halted one can come
    back with no closes at all.
    """

    symbol: str
    name: str | None = None
    currency: str | None = None
    close: float | None = None
    close_date: Date | None = None
    next_dividend_date: Date | None = None
    last_dividend_date: Date | None = None
    # Per share, in the security's own currency, summed over the trailing year.
    # None means Yahoo has no dividend history at all (the security does not
    # pay); 0.0 would mean it paid nothing in the last year despite having paid
    # before, which is a different and worth-distinguishing thing.
    dividend_ttm: float | None = None
    # How many payments made up that sum - 4 for a quarterly payer, 1 for an
    # annual one. Lets the table say what the figure is built from.
    dividend_ttm_payments: int = 0
    # The one already-declared future payment, when there is one. Rare: only a
    # company that has just announced its next dividend has this.
    next_dividend_amount: float | None = None
    # EVERY payment on record, (ex-date, per-share amount), oldest first. The
    # trailing total answers "what does this pay in a year"; only the full list
    # can answer "what has this paid the lots I actually hold", which needs each
    # payment's date to know which lots existed when it went ex.
    dividend_history: tuple[tuple[Date, float], ...] = ()


@dataclass(frozen=True, slots=True)
class PriceHistory:
    """
    Every daily close Yahoo holds for one symbol, with the name to label it by
    and the currency the closes are in - all three from the same response.
    """

    symbol: str
    closes: dict[Date, float]
    name: str | None = None
    currency: str | None = None


class YahooClient:
    def __init__(self, timeout: float = 20.0, concurrency: int = 5):
        self._semaphore = asyncio.Semaphore(concurrency)
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            headers={"User-Agent": USER_AGENT},
            limits=httpx.Limits(max_connections=concurrency * 2, max_keepalive_connections=concurrency),
        )
        self._statements: dict[tuple[str, str], dict] = {}
        self._closes: dict[str, dict[Date, float]] = {}
        self._splits: dict[str, tuple[tuple[Date, float], ...]] = {}
        self._profiles: dict[str, dict] = {}

    async def __aenter__(self) -> "YahooClient":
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
    async def _get(self, url: str, params: dict) -> dict:
        # The public demo never asks Yahoo: its charts come from a frozen
        # snapshot (app/demo_prices.py), and it fetches no statements.
        if get_settings().public_demo:
            return _from_snapshot(url)
        async with self._semaphore:
            response = await self._client.get(url, params=params)
        if response.status_code != 200:
            raise YahooError(f"{response.status_code} from Yahoo for {url}")
        try:
            return response.json()
        except ValueError as exc:
            raise YahooError(f"Non-JSON response from Yahoo for {url}") from exc

    # ------------------------------------------------------------- statements

    async def _fetch_period(self, ticker: str, period: str) -> dict[Date, dict]:
        """
        {fiscal date -> FMP-shaped dict} for one ticker and period.

        All three statements come out of one request: Yahoo keys by field, not by
        statement, so asking for them separately would fetch the same payload
        three times.
        """
        key = (ticker.upper(), _prefix(period))
        if key in self._statements:
            return self._statements[key]

        prefix = _prefix(period)
        wanted = {
            **INCOME_FIELDS,
            **BALANCE_FIELDS,
            **CASH_FLOW_FIELDS,
            **{field: f"{_OTHER_CURRENT_PREFIX}{field}" for field in OTHER_CURRENT_ASSET_FIELDS},
        }
        payload = await self._get(
            f"{TIMESERIES_URL}/{ticker}",
            {
                "symbol": ticker,
                "type": ",".join(f"{prefix}{field}" for field in wanted),
                "period1": EPOCH_FROM,
                "period2": EPOCH_TO,
                "merge": "false",
            },
        )

        by_date: dict[Date, dict] = {}
        for series in (payload.get("timeseries") or {}).get("result") or []:
            typed = series.get("meta", {}).get("type", [None])[0]
            if not typed:
                continue
            field = typed[len(prefix) :]
            fmp_key = wanted.get(field)
            if fmp_key is None:
                continue
            for point in series.get(typed) or []:
                if not point:
                    continue
                when = _parse_date(point.get("asOfDate"))
                value = (point.get("reportedValue") or {}).get("raw")
                if when is None or value is None:
                    continue
                row = by_date.setdefault(when, {"date": when.isoformat()})
                row[fmp_key] = value
                # Statement figures carry their own reporting currency, which is
                # not necessarily the currency the stock trades in.
                if point.get("currencyCode"):
                    row["reportedCurrency"] = point["currencyCode"]

        for row in by_date.values():
            _derive_missing(row)

        if not by_date:
            raise YahooError(f"Yahoo returned no {prefix} fundamentals for '{ticker}'")
        self._statements[key] = by_date
        return by_date

    async def _rows(self, ticker: str, period: str, fields: dict, shared: frozenset = frozenset()) -> list[dict]:
        """The subset of each date's payload belonging to one statement."""
        keep = set(fields.values()) | set(shared) | {"date", "reportedCurrency"}
        by_date = await self._fetch_period(ticker, period)
        return [
            {name: value for name, value in row.items() if name in keep or name in _DERIVED_KEYS}
            for _when, row in sorted(by_date.items(), reverse=True)
        ]

    async def get_income_statements(self, ticker: str, period: str) -> list[dict]:
        return await self._rows(ticker, period, INCOME_FIELDS)

    async def get_balance_sheets(self, ticker: str, period: str) -> list[dict]:
        return await self._rows(ticker, period, BALANCE_FIELDS)

    async def get_cash_flow_statements(self, ticker: str, period: str) -> list[dict]:
        return await self._rows(ticker, period, CASH_FLOW_FIELDS, CASH_FLOW_SHARED_KEYS)

    async def get_advanced_dcf(self, ticker: str) -> list[dict]:
        """Yahoo publishes no cost of capital, so `balance_sheets.wacc` stays NULL."""
        return []

    # ------------------------------------------------------------ market data

    async def _chart(self, symbol: str, events: str | None = None) -> dict:
        params = {"period1": EPOCH_FROM, "period2": EPOCH_TO, "interval": "1d"}
        # Dividends ride along on the same payload the closes come from, so the
        # portfolio's snapshot is one request per holding rather than two.
        if events:
            params["events"] = events
        payload = await self._get(f"{CHART_URL}/{symbol}", params)
        results = (payload.get("chart") or {}).get("result") or []
        if not results:
            raise YahooError(f"Yahoo returned no price history for '{symbol}'")
        return results[0]

    async def daily_closes(self, symbol: str) -> dict[Date, float]:
        if symbol.upper() in self._closes:
            return self._closes[symbol.upper()]
        closes = _closes(await self._chart(symbol))
        self._closes[symbol.upper()] = closes
        return closes

    async def price_history(self, symbol: str) -> PriceHistory:
        """
        `daily_closes` with the name and trading currency kept. The chart
        response carries them in `meta` beside the closes, so labelling a series
        costs no second request.
        """
        chart = await self._chart(symbol)
        meta = chart.get("meta") or {}
        closes = _closes(chart)
        self._closes[symbol.upper()] = closes
        return PriceHistory(
            symbol=symbol.strip().upper(),
            closes=closes,
            name=meta.get("longName") or meta.get("shortName"),
            currency=meta.get("currency"),
        )

    async def close_on_or_before(self, symbol: str, target: Date) -> float | None:
        """
        Looking backwards, so a fiscal year's price never post-dates the year.

        SPLIT-ADJUSTED, like every close Yahoo serves: each close before a split
        is restated in today's shares. That suits Yahoo's own share counts and
        FMP's, which are restated the same way, and the filing-based providers
        restate theirs to match with `splits` (services/splits.py).
        """
        closes = await self.daily_closes(symbol)
        candidates = [day for day in closes if day <= target]
        return closes[max(candidates)] if candidates else None

    async def splits(self, symbol: str) -> tuple[tuple[Date, float], ...]:
        """
        Every split Yahoo records for `symbol`, as `_splits` describes them -
        stock dividends and consolidations included, dated by their ex-date.
        What the filing-based providers restate their share counts and EPS
        with, so they are in the same shares as these closes.
        """
        key = symbol.upper()
        if key not in self._splits:
            chart = await self._chart(symbol, events="split")
            self._splits[key] = _splits(chart)
            # The closes came back in the same payload, so `daily_closes` needs
            # no request of its own.
            self._closes.setdefault(key, _closes(chart))
        return self._splits[key]

    async def market_snapshot(self, symbol: str) -> "MarketSnapshot":
        """
        Everything the portfolio needs about one security, from one request.

        Yahoo's chart endpoint carries the trading currency and the display name
        in `meta`, the closes in `indicators`, and - with `events=div` - the
        dividend history alongside them. Asking three endpoints for that would
        be three round trips per holding on every refresh.

        Dividend dates are Yahoo's EX-dividend dates, which is what its chart
        events carry; a payment date is typically a few weeks later. That is the
        date this reports, and the column says so.
        """
        chart = await self._chart(symbol, events="div")
        meta = chart.get("meta") or {}

        closes = _closes(chart)
        # The same cache `daily_closes` fills, so an FX lookup right after a
        # snapshot of the same symbol costs nothing.
        self._closes[symbol.upper()] = closes
        last_close_date = max(closes) if closes else None

        # (ex-date, amount per share), oldest first.
        dividends = sorted(
            (day, event.get("amount"))
            for day, event in (
                (_epoch_to_date(event.get("date")), event)
                for event in ((chart.get("events") or {}).get("dividends") or {}).values()
            )
            if day is not None
        )
        today = datetime.now(timezone.utc).date()
        upcoming = [row for row in dividends if row[0] >= today]
        past = [row for row in dividends if row[0] < today]

        window_start = today - timedelta(days=DIVIDEND_WINDOW_DAYS)
        trailing = [(day, amount) for day, amount in past if day >= window_start and amount is not None]

        return MarketSnapshot(
            symbol=symbol.strip().upper(),
            name=meta.get("longName") or meta.get("shortName"),
            currency=meta.get("currency"),
            close=closes[last_close_date] if last_close_date else None,
            close_date=last_close_date,
            next_dividend_date=upcoming[0][0] if upcoming else None,
            last_dividend_date=past[-1][0] if past else None,
            # None for a security with no dividend history at all, so "never
            # paid" stays distinguishable from "paid nothing this year".
            dividend_ttm=sum(amount for _, amount in trailing) if dividends else None,
            dividend_ttm_payments=len(trailing),
            next_dividend_amount=upcoming[0][1] if upcoming else None,
            # Past payments only. A declared-but-not-yet-ex dividend has not
            # been paid to anyone, so crediting a lot with it would report
            # income that does not exist.
            dividend_history=tuple((day, amount) for day, amount in past if amount is not None),
        )

    async def fx_rate(self, from_currency: str, to_currency: str, when: Date) -> float | None:
        """Public form of `_fx_rate`, for callers outside the statement path."""
        return await self._fx_rate(from_currency, to_currency, when)

    async def _fx_rate(self, from_currency: str, to_currency: str, when: Date) -> float | None:
        """
        Units of `to_currency` per unit of `from_currency`, at or before `when`.

        1.0 when they match, which is the common case and costs no request.
        """
        if not from_currency or not to_currency or from_currency == to_currency:
            return 1.0
        try:
            return await self.close_on_or_before(f"{from_currency}{to_currency}=X", when)
        except YahooError:
            logger.warning("No Yahoo FX series for %s%s", from_currency, to_currency)
            return None

    async def get_company_profile(self, ticker: str) -> dict | None:
        if ticker.upper() in self._profiles:
            return self._profiles[ticker.upper()]

        meta = (await self._chart(ticker)).get("meta") or {}
        name = meta.get("longName") or meta.get("shortName") or ticker
        exchange = meta.get("fullExchangeName") or meta.get("exchangeName") or "YAHOO"

        # The reporting currency is what the statements are denominated in, and
        # is what everything downstream compares against.
        try:
            statements = await self._fetch_period(ticker, "annual")
            reported = next((row.get("reportedCurrency") for row in statements.values() if row.get("reportedCurrency")), None)
        except YahooError:
            reported = None

        profile = {
            "symbol": ticker.strip().upper(),
            "companyName": name,
            "exchange": exchange,
            "exchangeShortName": exchange,
            "currency": reported or meta.get("currency"),
            "industry": None,
            "description": None,
            "mktCap": None,
            "fullTimeEmployees": None,
        }
        self._profiles[ticker.upper()] = profile
        return profile

    async def get_key_metrics(self, ticker: str, period: str) -> list[dict]:
        """
        What FMP would have published, computed instead - the same treatment
        DART gets, for the same reason: `screener.py` INNER JOINs
        `financial_metrics`, so a company without it never appears in a screen.
        """
        from app.services.fmp_parsing import parse_balance_sheet, parse_cash_flow_statement, parse_income_statement

        incomes = await self.get_income_statements(ticker, period)
        balances = {row["date"]: row for row in await self.get_balance_sheets(ticker, period)}
        cash_flows = {row["date"]: row for row in await self.get_cash_flow_statements(ticker, period)}

        chart_meta = (await self._chart(ticker)).get("meta") or {}
        trading_currency = chart_meta.get("currency")

        metrics = []
        for raw_income in incomes:
            when = raw_income.get("date")
            if not when:
                continue
            fiscal_date = Date.fromisoformat(when)

            income = parse_income_statement(raw_income, 0, period)
            raw_balance, raw_cash_flow = balances.get(when), cash_flows.get(when)
            balance = parse_balance_sheet(raw_balance, 0, period, None) if raw_balance else None
            cash_flow = parse_cash_flow_statement(raw_cash_flow, 0, period) if raw_cash_flow else None

            market_cap = await self._market_cap(
                ticker, fiscal_date, raw_income.get("weightedAverageShsOutDil"),
                trading_currency, raw_income.get("reportedCurrency"),
            )

            derived = derived_metrics.derive(
                company_id=0, period=period, fiscal_date=fiscal_date,
                income=income, balance=balance, cash_flow=cash_flow, market_cap=market_cap,
            )
            metrics.append(_metrics_to_fmp_shape(derived, fiscal_date))
        return metrics

    async def _market_cap(self, ticker, fiscal_date, shares, trading_currency, reporting_currency):
        """
        Market capitalisation IN THE REPORTING CURRENCY.

        The price is quoted in the trading currency and the balance sheet is in
        the reporting one; enterprise value adds the two together, so they have
        to agree first. For 1346.HK that is a factor of about eight.

        The close is split-adjusted and so are Yahoo's share counts - NVDA's
        FY2024 diluted count is 24.9bn, after the 10:1 split of June 2024 - so
        the two agree as they are.
        """
        close = await self.close_on_or_before(ticker, fiscal_date)
        if close is None or not shares:
            return None
        rate = await self._fx_rate(trading_currency, reporting_currency, fiscal_date)
        if rate is None:
            logger.warning(
                "No %s->%s rate for %s at %s; market cap left unset rather than mixing currencies",
                trading_currency, reporting_currency, ticker, fiscal_date,
            )
            return None
        return derived_metrics.market_cap_from_price(close * rate, shares)


_DERIVED_KEYS = {
    "grossProfitRatio",
    "operatingIncomeRatio",
    "netIncomeRatio",
    "cashAndShortTermInvestments",
    "otherCurrentAssets",
}


def _parse_date(value) -> Date | None:
    try:
        return Date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _derive_missing(row: dict) -> None:
    """Fields FMP publishes that Yahoo leaves to be computed."""
    revenue = row.get("revenue")
    if revenue:
        for ratio, source in (
            ("grossProfitRatio", "grossProfit"),
            ("operatingIncomeRatio", "operatingIncome"),
            ("netIncomeRatio", "netIncome"),
        ):
            if row.get(source) is not None:
                row[ratio] = row[source] / revenue

    if row.get("cashAndCashEquivalents") is not None or row.get("shortTermInvestments") is not None:
        row["cashAndShortTermInvestments"] = (row.get("cashAndCashEquivalents") or 0) + (
            row.get("shortTermInvestments") or 0
        )

    others = [row.pop(key) for key in [k for k in row if k.startswith(_OTHER_CURRENT_PREFIX)]]
    if others:
        row["otherCurrentAssets"] = sum(others)

    if row.get("goodwill") is not None:
        row["goodwillAndIntangibleAssets"] = row["goodwill"]

    # Yahoo reports dividends paid as a negative already; capex likewise.
    if row.get("operatingCashFlow") is not None and row.get("freeCashFlow") is None:
        row["freeCashFlow"] = row["operatingCashFlow"] + (row.get("capitalExpenditure") or 0)


def _metrics_to_fmp_shape(metrics, fiscal_date: Date) -> dict:
    from app.services.dart_client import _metrics_to_fmp_shape as shape

    return shape(metrics, fiscal_date)
