"""
A `StatementProvider` backed by HKEXnews filings, for Hong Kong listings.

The authoritative source for HK: these are the audited reports themselves, not
a vendor's transcription. It reads further back than Yahoo's four periods and
carries both annual and interim reports.

The route, established by watching the site rather than guessing at it:

1. `prefix.do` maps a stock code to HKEXnews's internal `stockId`. Plain JSON.
2. The document search is an ordinary form POST to `titlesearch.xhtml`, which
   returns server-rendered HTML. A GET first is required - the POST returns an
   empty form without a session cookie, which is what made an earlier attempt
   look like it was being blocked.
3. Result rows carry direct PDF links. Those fetch with no cookies at all.
4. `pdf_statements` reads the figures out of the extracted text.

RESULTS ARE CAPPED AT 100 ROWS and no row-count parameter lifts it. The site's
own answer is a "load more" postback carrying JSF view state; this pages by DATE
WINDOW instead, which reaches the same filings without threading server-side
state through every request. A company files a few dozen documents a year, so
two-year windows stay comfortably under the cap.

Market data is not here - HKEXnews publishes filings only - so market cap comes
from `YahooClient`, converted into the statements' reporting currency the same
way `YahooClient` does it for itself.
"""

import asyncio
import logging
import re
from datetime import date as Date
from datetime import timedelta

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.services import derived_metrics, pdf_statements, splits
from app.services.provider import ProviderError

logger = logging.getLogger(__name__)

BASE = "https://www1.hkexnews.hk"
SEARCH_URL = f"{BASE}/search/titlesearch.xhtml?lang=en"
PREFIX_URL = f"{BASE}/search/prefix.do"

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

# The search caps here however it is asked, so windows must stay under it.
ROW_CAP = 100
WINDOW_YEARS = 2

# HKEXnews only holds filings from 1999.
EARLIEST = Date(1999, 4, 1)

REPORT_LINK = re.compile(r'<a href="(/listedco/listconews/[^"]+\.pdf)"[^>]*>(.*?)</a>', re.S)
STOCK_ENTRY = re.compile(r'"code"\s*:\s*"(\d+)"\s*,\s*"name"\s*:\s*"([^"]*)"')
STOCK_ID = re.compile(r'"stockId"\s*:\s*(\d+)\s*,\s*"code"\s*:\s*"(\d+)"')

# Anchored to the start of the title on purpose. A loose match also catches
# "Notification Letter ... of publication of the annual report", which is a
# covering letter, not the report - it dragged in eight false positives for
# 1346.HK before this was tightened.
ANNUAL_TITLE = re.compile(r"^\s*Annual Report\b", re.I)
INTERIM_TITLE = re.compile(r"^\s*(Interim|Half[- ]?Year) Report\b", re.I)
# "Annual Report 2025" - the year the report COVERS, not the year it was filed.
TITLE_YEAR = re.compile(r"(19|20)\d{2}")


class HKEXError(ProviderError):
    """An HKEXnews request failed in a way that isn't worth retrying."""


def hk_code(ticker: str) -> str:
    """'1346.HK' -> '01346'. HKEXnews pads to five digits."""
    bare = (ticker or "").strip().upper().split(".")[0]
    return bare.zfill(5) if bare.isdigit() else bare


def is_quarterly(period: str) -> bool:
    return (period or "").strip().lower().startswith("q")


# HKEXnews files every document under the day it was published:
# /listedco/listconews/sehk/2025/0425/2025042500123.pdf went up on 25 April 2025.
_PUBLISHED = re.compile(r"/(\d{4})/(\d{2})(\d{2})/")
# The Listing Rules' outer limits - four months for an annual report, three for
# an interim one - for a path that carries no date.
_PUBLICATION_LIMIT = {False: timedelta(days=122), True: timedelta(days=92)}
# What a report's EPS note fixes: the figure and the weighted count behind it.
_COUNT_FIELDS = ("weightedAverageShsOut", "weightedAverageShsOutDil")
_PER_SHARE_FIELDS = ("eps", "epsdiluted")


def published_on(path: str | None) -> Date | None:
    """The day HKEXnews published the document at `path`, if the path says."""
    match = _PUBLISHED.search(path or "")
    if not match:
        return None
    try:
        return Date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def restate_for_splits(row: dict, found_splits, interim: bool) -> dict:
    """
    The row's share counts and EPS in today's shares (services/splits.py).

    Both come from the EPS note, which IAS 33.64 restates for any split up to
    the day the statements are authorised - so that is the cutoff, and the day
    the report was PUBLISHED stands in for it. For an interim report that is
    the same day. An annual report can follow the results by weeks, so a split
    in between is taken as restated in the EPS when it isn't.
    """
    cutoff = published_on(row.get("_sourceDocument")) or (
        Date.fromisoformat(row["date"]) + _PUBLICATION_LIMIT[interim]
    )
    for field in _COUNT_FIELDS:
        if row.get(field) is not None:
            row[field] = splits.restate_count(row[field], found_splits, cutoff)
    for field in _PER_SHARE_FIELDS:
        if row.get(field) is not None:
            row[field] = splits.restate_per_share(row[field], found_splits, cutoff)
    return row


class HKEXClient:
    def __init__(self, timeout: float = 60.0, concurrency: int = 3, years: int = 12, price_client=None):
        # Deliberately lower than the other providers: this fetches multi-megabyte
        # PDFs from a public regulator site, and there is no reason to hammer it.
        self._semaphore = asyncio.Semaphore(concurrency)
        self._years = years
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
        )
        self._owns_prices = price_client is None
        self._prices = price_client
        self._stock_ids: dict[str, str] = {}
        # These cache the in-flight TASK, not the finished value. `ingest_ticker`
        # gathers income, balance, cash flow and key metrics concurrently, and
        # all four read the same reports - so caching only completed results lets
        # the four miss an empty cache together and each download and parse the
        # whole PDF set. That turned 7 PDFs into 28 and one ticker into a
        # ten-minute job.
        self._reports: dict[tuple[str, str], asyncio.Future] = {}
        self._statements: dict[tuple[str, str], asyncio.Future] = {}

    async def __aenter__(self) -> "HKEXClient":
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()
        if self._owns_prices and self._prices is not None:
            await self._prices.aclose()

    def _price_client(self):
        if self._prices is None:
            from app.services.yahoo_client import YahooClient

            self._prices = YahooClient()
        return self._prices

    # ---------------------------------------------------------------- lookup

    @retry(
        retry=retry_if_exception_type(httpx.TransportError),
        wait=wait_exponential(multiplier=1, min=2, max=20),
        stop=stop_after_attempt(3),
        reraise=True,
    )
    async def _stock_id(self, ticker: str) -> str:
        code = hk_code(ticker)
        if code in self._stock_ids:
            return self._stock_ids[code]

        async with self._semaphore:
            response = await self._client.get(
                PREFIX_URL, params={"callback": "c", "lang": "EN", "type": "A", "name": code, "market": "SEHK"}
            )
        if response.status_code != 200:
            raise HKEXError(f"{response.status_code} from HKEXnews looking up '{ticker}'")

        for stock_id, found in STOCK_ID.findall(response.text):
            if found.lstrip("0") == code.lstrip("0"):
                self._stock_ids[code] = stock_id
                return stock_id
        raise HKEXError(f"'{ticker}' is not a listed HKEX security in HKEXnews")

    # ---------------------------------------------------------------- search

    async def _search_window(self, stock_id: str, start: Date, end: Date) -> list[tuple[str, str]]:
        """
        (title, pdf path) for one date window.

        A GET precedes the POST to establish a session: without the cookie the
        POST returns the empty search form, which reads like a block and isn't.
        """
        async with self._semaphore:
            await self._client.get(SEARCH_URL)
            response = await self._client.post(
                SEARCH_URL,
                headers={"Referer": SEARCH_URL, "Content-Type": "application/x-www-form-urlencoded"},
                data={
                    "lang": "EN",
                    "category": "0",
                    "market": "SEHK",
                    "searchType": "0",
                    "documentType": "-1",
                    "t1code": "-2",
                    "t2Gcode": "-2",
                    "t2code": "-2",
                    "stockId": stock_id,
                    "from": start.strftime("%Y%m%d"),
                    "to": end.strftime("%Y%m%d"),
                    "MB-Daterange": "0",
                    "title": "",
                },
            )
        if response.status_code != 200:
            raise HKEXError(f"{response.status_code} from the HKEXnews search")

        found = [(re.sub(r"\s+", " ", title).strip(), path) for path, title in REPORT_LINK.findall(response.text)]
        if len(found) >= ROW_CAP:
            logger.warning(
                "HKEXnews returned its %d-row cap for %s..%s; narrow WINDOW_YEARS or filings will be missed",
                ROW_CAP, start, end,
            )
        return found

    @staticmethod
    def _once(store: dict, key, factory):
        """Share one in-flight coroutine between concurrent callers."""
        task = store.get(key)
        if task is None:
            task = asyncio.ensure_future(factory())
            store[key] = task
        return task

    async def _report_index(self, ticker: str, period: str) -> list[dict]:
        key = (hk_code(ticker), "interim" if is_quarterly(period) else "annual")
        return await self._once(self._reports, key, lambda: self._report_index_uncached(ticker, period))

    async def _report_index_uncached(self, ticker: str, period: str) -> list[dict]:
        """
        Every annual or interim report for a ticker, newest first.

        The year in the TITLE is used, not the filing date: "Annual Report 2025"
        is published in 2026 and describes 2025, and dating it by publication
        would shift every fiscal period by one.
        """
        stock_id = await self._stock_id(ticker)
        wanted = INTERIM_TITLE if is_quarterly(period) else ANNUAL_TITLE

        # Step back in whole years. A report for year N is filed in N+1, so the
        # window runs a year past the oldest fiscal year wanted.
        today = Date.today()
        windows, end_year = [], today.year
        oldest = max(EARLIEST.year, today.year - self._years - 1)
        while end_year >= oldest:
            start_year = max(oldest, end_year - WINDOW_YEARS + 1)
            windows.append((Date(start_year, 1, 1), Date(end_year, 12, 31)))
            end_year = start_year - 1

        seen: dict[str, dict] = {}
        for start, window_end in windows:
            try:
                rows = await self._search_window(stock_id, start, window_end)
            except HKEXError as exc:
                logger.warning("HKEXnews search failed for %s %s..%s: %s", ticker, start, window_end, exc)
                continue
            for title, path in rows:
                if not wanted.search(title):
                    continue
                year_match = TITLE_YEAR.search(title)
                if not year_match:
                    continue
                seen.setdefault(path, {"title": title, "path": path, "year": int(year_match.group(0))})

        reports = sorted(seen.values(), key=lambda r: -r["year"])
        logger.info("HKEXnews: %d report(s) for %s (%s)", len(reports), ticker, period)
        return reports

    # ------------------------------------------------------------------ pdfs

    async def _fetch_pdf(self, path: str) -> bytes:
        async with self._semaphore:
            response = await self._client.get(f"{BASE}{path}")
        if response.status_code != 200:
            raise HKEXError(f"{response.status_code} fetching {path}")
        return response.content

    @staticmethod
    def _pages(content: bytes) -> list[str]:
        """
        Page text, via pdfplumber.

        Imported here rather than at module scope so the dependency is only
        required when HK filings are actually being read.
        """
        try:
            import pdfplumber
        except ImportError as exc:  # pragma: no cover - depends on the install
            raise HKEXError(
                "Reading HKEX filings needs pdfplumber. Install the extra: pip install -e '.[pdf]'"
            ) from exc

        import io
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with pdfplumber.open(io.BytesIO(content)) as pdf:
                return [(page.extract_text() or "") for page in pdf.pages]

    async def _parse_report(self, report: dict, period: str) -> dict | None:
        """One report's three statements, merged into one FMP-shaped dict."""
        pages = await asyncio.to_thread(self._pages, await self._fetch_pdf(report["path"]))

        merged: dict = {}
        for statement in ("income", "balance", "cash"):
            merged.update(pdf_statements.extract(pages, statement))

        # Earnings per share sits at the foot of the income statement and often
        # spills onto the following page, which `find_statement_pages` does not
        # claim. Look one page past for it.
        income_pages = pdf_statements.find_statement_pages(pages, "income")
        if merged.get("epsdiluted") is None and income_pages:
            window = [pages[i] for i in income_pages] + (
                [pages[income_pages[-1] + 1]] if income_pages[-1] + 1 < len(pages) else []
            )
            eps = pdf_statements.extract_eps(window)
            if eps is not None:
                merged["epsdiluted"] = eps

        # The share count lives in the capital note, not on the statements, so
        # it is backed out of EPS. Exact to the rounding of the published EPS,
        # which is what every per-share figure downstream is based on anyway.
        if merged.get("weightedAverageShsOutDil") is None:
            eps, profit = merged.get("epsdiluted"), merged.get("netIncome")
            if eps and profit:
                merged["weightedAverageShsOutDil"] = int(round(profit / eps))
        if not merged.get("revenue") and not merged.get("totalAssets"):
            logger.warning("No figures extracted from %s (%s)", report["title"], report["path"])
            return None

        # Date and currency come from the INCOME STATEMENT page, not from a scan
        # of the whole document. A 199-page annual report contains dozens of
        # dates in headers and notes: scanning found "31 August 2024" in the 2024
        # report and stamped the fiscal year with it, and read a note's HK$ as
        # the reporting currency for 2020 when the statements are in US$.
        statement_pages = pdf_statements.find_statement_pages(pages, "income") or pdf_statements.find_statement_pages(
            pages, "balance"
        )
        header = " ".join(pages[i][:700] for i in statement_pages[:2]) if statement_pages else ""

        fiscal_date = pdf_statements.period_end(header)
        if fiscal_date is None or fiscal_date.year not in (report["year"], report["year"] + 1):
            # HK annual periods end 31 December and interims 30 June unless the
            # filing says otherwise, and the title year is the period it covers.
            fiscal_date = Date(report["year"], 6, 30) if is_quarterly(period) else Date(report["year"], 12, 31)

        merged["date"] = fiscal_date.isoformat()
        merged["reportedCurrency"] = pdf_statements.detect_currency(header) or "HKD"
        # Interim balance sheets print the two subtotals and no "Total assets"
        # line, which `parse_balance_sheet` requires - so every interim balance
        # sheet would be dropped. The sum is exact by definition.
        if merged.get("totalAssets") is None:
            current, non_current = merged.get("totalCurrentAssets"), merged.get("totalNonCurrentAssets")
            if current is not None and non_current is not None:
                merged["totalAssets"] = current + non_current

        # HK filings print "Total equity" and separate out non-controlling
        # interests below it; the schema wants the owners' share. Identical to
        # the DART case, and for the same reason.
        if merged.get("totalStockholdersEquity") is None and merged.get("totalEquity") is not None:
            merged["totalStockholdersEquity"] = merged["totalEquity"] - (merged.get("minorityInterest") or 0)

        if merged.get("totalLiabilities") is None:
            current, non_current = merged.get("totalCurrentLiabilities"), merged.get("totalNonCurrentLiabilities")
            if current is not None and non_current is not None:
                merged["totalLiabilities"] = current + non_current

        merged["_sourceDocument"] = report["path"]
        return merged

    async def _all_statements(self, ticker: str, period: str) -> list[dict]:
        key = (hk_code(ticker), "interim" if is_quarterly(period) else "annual")
        return await self._once(self._statements, key, lambda: self._all_statements_uncached(ticker, period))

    async def _all_statements_uncached(self, ticker: str, period: str) -> list[dict]:
        reports = (await self._report_index(ticker, period))[: self._years]
        parsed = await asyncio.gather(*(self._parse_report(r, period) for r in reports), return_exceptions=True)

        rows = []
        for report, result in zip(reports, parsed):
            if isinstance(result, BaseException):
                logger.warning("Could not read %s: %s", report["title"], result)
                continue
            if result:
                rows.append(result)

        found_splits = await self._splits(ticker) if rows else ()
        rows = [restate_for_splits(row, found_splits, is_quarterly(period)) for row in rows]
        rows.sort(key=lambda r: r["date"], reverse=True)
        return rows

    async def _splits(self, ticker: str) -> tuple[splits.Split, ...]:
        """Yahoo's record of the company's splits, bonus issues and consolidations."""
        try:
            return await self._price_client().splits(ticker)
        except (ProviderError, httpx.HTTPError) as exc:
            logger.warning("No Yahoo split history for %s, so share counts and EPS stay as filed: %s", ticker, exc)
            return ()

    # ------------------------------------------------------- provider surface

    async def get_company_profile(self, ticker: str) -> dict | None:
        code = hk_code(ticker)
        async with self._semaphore:
            response = await self._client.get(
                PREFIX_URL, params={"callback": "c", "lang": "EN", "type": "A", "name": code, "market": "SEHK"}
            )
        name = next((n for c, n in STOCK_ENTRY.findall(response.text) if c.lstrip("0") == code.lstrip("0")), None)
        if name is None:
            return None

        statements = await self._all_statements(ticker, "annual")
        currency = next((row.get("reportedCurrency") for row in statements if row.get("reportedCurrency")), "HKD")
        return {
            "symbol": ticker.strip().upper(),
            "companyName": name.title(),
            "exchange": "Hong Kong Stock Exchange",
            "exchangeShortName": "HKSE",
            "currency": currency,
            "industry": None,
            "description": None,
            "mktCap": None,
            "fullTimeEmployees": None,
        }

    async def _rows(self, ticker: str, period: str, fields: set) -> list[dict]:
        keep = fields | {"date", "reportedCurrency"}
        return [{k: v for k, v in row.items() if k in keep} for row in await self._all_statements(ticker, period)]

    # Fields computed rather than read off a line, so they are not in the label
    # maps and would otherwise be filtered out of the statement they belong to.
    DERIVED_INCOME = {
        "operatingExpenses",
        "operatingIncome",
        "weightedAverageShsOutDil",
        "epsdiluted",
        # `gross_profit_ratio` is NOT NULL in the schema, so omitting these
        # fails the INSERT rather than storing an incomplete row.
        *(name for name, _ in pdf_statements.INCOME_RATIOS),
    }
    DERIVED_BALANCE = {"totalAssets", "totalLiabilities", "totalStockholdersEquity", "minorityInterest"}

    async def get_income_statements(self, ticker: str, period: str) -> list[dict]:
        return await self._rows(ticker, period, set(pdf_statements.INCOME_LABELS.values()) | self.DERIVED_INCOME)

    async def get_balance_sheets(self, ticker: str, period: str) -> list[dict]:
        return await self._rows(ticker, period, set(pdf_statements.BALANCE_LABELS.values()) | self.DERIVED_BALANCE)

    async def get_cash_flow_statements(self, ticker: str, period: str) -> list[dict]:
        # `netIncome` comes from the income statement, not the cash flow one: HK
        # cash flow statements open at "Profit before tax" and reconcile upward,
        # so the line FMP calls netIncome is never printed there. All three
        # statements are parsed into one dict per report, so it is already to
        # hand - and without it every cash flow statement fails its gate.
        extras = {"freeCashFlow", "depreciationAndAmortization", "netIncome"}
        return await self._rows(ticker, period, set(pdf_statements.CASH_LABELS.values()) | extras)

    async def get_advanced_dcf(self, ticker: str) -> list[dict]:
        """Filings carry no cost of capital, so `balance_sheets.wacc` stays NULL."""
        return []

    async def get_key_metrics(self, ticker: str, period: str) -> list[dict]:
        """
        Computed, because filings publish statements and not ratios.

        Share counts are the weak point: a report states them in its capital
        note rather than on the face of the statements, and this reads only the
        statements. Where the count is missing the per-share and market-cap
        fields stay None rather than being guessed at.

        The count is restated for later splits (`restate_for_splits`), and so is
        Yahoo's close, so the two meet in today's shares. As filed, Hong Kong's
        bonus issues and share consolidations would misstate every market cap
        before them - by the full ratio, for a consolidation.
        """
        from app.services.dart_client import _metrics_to_fmp_shape
        from app.services.fmp_parsing import parse_balance_sheet, parse_cash_flow_statement, parse_income_statement

        prices = self._price_client()
        statements = await self._all_statements(ticker, period)

        metrics = []
        for row in statements:
            fiscal_date = Date.fromisoformat(row["date"])
            income = parse_income_statement(row, 0, period)
            balance = parse_balance_sheet(row, 0, period, None)
            cash_flow = parse_cash_flow_statement(row, 0, period)

            market_cap = None
            shares = row.get("weightedAverageShsOutDil")
            if shares:
                close = await prices.close_on_or_before(ticker, fiscal_date)
                rate = await prices._fx_rate("HKD", row.get("reportedCurrency"), fiscal_date)
                if close is not None and rate is not None:
                    market_cap = derived_metrics.market_cap_from_price(close * rate, shares)

            metrics.append(
                _metrics_to_fmp_shape(
                    derived_metrics.derive(
                        company_id=0, period=period, fiscal_date=fiscal_date,
                        income=income, balance=balance, cash_flow=cash_flow, market_cap=market_cap,
                    ),
                    fiscal_date,
                )
            )
        return metrics
