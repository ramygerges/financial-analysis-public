"""
A `StatementProvider` backed by MOPS, for Taiwanese listings FMP doesn't carry.

MOPS (公開資訊觀測站, mopsov.twse.com.tw) is the Taiwan Stock Exchange's filing
system - Taiwan's DART. Every TWSE, TPEx and emerging-board company files its
quarterly report there as XBRL, tagged with the IFRS taxonomy plus Taiwan's own
extensions, so the statements are the company's own rather than an aggregator's
reading of them. 7805.TWO (QNAP) is the case that prompted it: FMP has nothing,
and Yahoo has four years where MOPS keeps everything filed since 2013.

What shapes this class:

- NO API, AND NO KEY. MOPS serves one report per company per quarter, as a
  download (`FileDownLoad`, step 9). That needs no registration - and has no
  bulk form, so a decade of quarters is forty-odd requests.
- IT IS SLOW. MOPS throttles each connection to ~20KB/s, so a ~650KB report
  takes about thirty seconds; four in parallel take forty. That is why
  downloads run `concurrency` at a time, why discovery stops scanning once it
  passes the company's first filing, and why every report is CACHED ON DISK - a
  filed report doesn't change, so an ingest after the first is nearly free.
- COMPARATIVES FILL GAPS. Each report also carries the prior year's matching
  figures, and they are used where a period has no report of its own. QNAP
  filed nothing for FY2022, Q1 2024 or Q3 2024 - it went public late in 2024 -
  yet its FY2023 report holds FY2022, and its 2025 reports hold the 2024
  quarters. A period's OWN report is always preferred to a later one's
  comparative.
- NO MARKET DATA. `get_key_metrics` computes what FMP would have published, from
  Yahoo's closes - Yahoo prices every TWSE and TPEx listing - exactly as DART
  pairs with KRX.

QUARTERLY PERIODS carry the same trap as Korea's, a little differently:

- the income statement in a Q2 or Q3 report has the discrete quarter AND the
  year to date, so the quarter is read directly where it is printed;
- the cash flow statement is ONLY year to date, so every quarter after the first
  is this report's figure less the last one's;
- there is no Q4 report at all. Q4 is the annual report less nine months.

A quarter that can't be isolated is left out rather than stored as something
else. That is the trap a third-party feed fell into for QNAP: with no Q3 2024
report it stored the second HALF of 2024 as "Q4 2024", revenue 2.95B for what
was really two quarters.

SHARE COUNTS AND EPS ARE RESTATED for the splits Yahoo records after them -
Taiwan's stock dividends among them - so they are in today's shares, as FMP's
and Yahoo's are (services/splits.py has why). EPS is restated per REPORT,
before any quarter is derived: a derived Q4 is the annual report's EPS less the
Q3 report's, and the two can stand on different share bases.
"""

import asyncio
import calendar
import logging
import re
import time
from datetime import date as Date
from pathlib import Path

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.services import derived_metrics, mops_mapping, mops_xbrl, splits
from app.services.mops_xbrl import Filing, Period
from app.services.provider import ProviderError

logger = logging.getLogger(__name__)

DOWNLOAD_URL = "https://mopsov.twse.com.tw/server-java/FileDownLoad"

# Consolidated first. A company with no subsidiaries files individual accounts
# only, so "A" is the fallback, not an alternative - the same order as DART's
# CFS then OFS.
CONSOLIDATED, INDIVIDUAL = "C", "A"
REPORT_KINDS = (CONSOLIDATED, INDIVIDUAL)

# The first year MOPS holds XBRL for. Taiwan's listed companies moved to IFRS for
# 2013; before that the filings are ROC GAAP and not tagged this way.
FIRST_XBRL_YEAR = 2013

# The exchanges' own company registers: par value, share count, industry. They
# return every company on the board in one ~1MB response, fetched once per client.
TWSE_REGISTER_URL = "https://openapi.twse.com.tw/v1/opendata/t187ap03_L"
TPEX_REGISTER_URL = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O"
EMERGING_REGISTER_URL = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_R"

# suffix -> (exchange, FMP's short code, registers to look in). Yahoo writes TPEx
# listings - main board and emerging board alike - as .TWO and TWSE ones as .TW,
# and FMP's codes for the two exchanges are TWO and TAI.
TWSE = ("Taiwan Stock Exchange", "TAI")
TPEX = ("Taipei Exchange", "TWO")
REGISTERS_BY_SUFFIX = {
    "TW": ((TWSE_REGISTER_URL, TWSE),),
    "TWO": ((TPEX_REGISTER_URL, TPEX), (EMERGING_REGISTER_URL, TPEX)),
}
ALL_REGISTERS = REGISTERS_BY_SUFFIX["TW"] + REGISTERS_BY_SUFFIX["TWO"]

# Nearly every Taiwanese company's par value. Used only when the register can't
# be read, since a different par would scale every share count with it.
DEFAULT_PAR_VALUE = 10.0

# The exchanges' shared industry codes (產業別), as the registers give them.
INDUSTRIES = {
    "01": "Cement",
    "02": "Food",
    "03": "Plastics",
    "04": "Textiles",
    "05": "Electric Machinery",
    "06": "Electrical and Cable",
    "08": "Glass and Ceramics",
    "09": "Paper and Pulp",
    "10": "Iron and Steel",
    "11": "Rubber",
    "12": "Automobile",
    "14": "Building Material and Construction",
    "15": "Shipping and Transportation",
    "16": "Tourism and Hospitality",
    "17": "Financial and Insurance",
    "18": "Trading and Consumer Goods",
    "20": "Other",
    "21": "Chemical",
    "22": "Biotechnology and Medical Care",
    "23": "Oil, Gas and Electricity",
    "24": "Semiconductor",
    "25": "Computer and Peripheral Equipment",
    "26": "Optoelectronic",
    "27": "Communications and Internet",
    "28": "Electronic Parts and Components",
    "29": "Electronic Products Distribution",
    "30": "Information Service",
    "31": "Other Electronic",
    "32": "Cultural and Creative",
    "33": "Agricultural Science and Technology",
    "34": "E-commerce",
    "35": "Green Energy and Environmental Services",
    "36": "Digital and Cloud Services",
    "37": "Sports and Leisure",
    "38": "Home Living",
}

CACHE_DIR = Path(".cache/mops")
# A report is final once filed, so a cached one is trusted for good - except in
# its first year, when an amended filing is still plausible.
RECENT_PERIOD_DAYS = 365
RECENT_CACHE_MAX_AGE_SECONDS = 7 * 24 * 60 * 60
# A report that still isn't there this long after its period ended never will
# be, so the miss is remembered and not asked again. Shorter than that, it may
# simply not be due yet: the annual report's deadline is three months out.
MISSING_IS_FINAL_DAYS = 365 + 120

# Discovery walks back a year at a time; once it has found a report, this many
# consecutive years without one means it has passed the company's first filing.
CONSECUTIVE_MISSING_YEARS = 2

# MOPS's answer when it has had enough of one client.
_BLOCKED = re.compile(r"FOR SECURITY REASONS|THIS PAGE CAN NOT BE ACCESSED", re.I)
_PAR_VALUE = re.compile(r"([0-9]+(?:\.[0-9]+)?)")
# Taiwanese company codes start with a digit; a few carry a letter after it.
_CODE = re.compile(r"^[0-9][0-9A-Z]{3,5}$")


class MOPSError(ProviderError):
    """A MOPS request failed in a way that isn't worth retrying."""


def mops_code(ticker: str) -> str:
    """'7805.TWO' -> '7805'. MOPS keys on the bare company code."""
    code = (ticker or "").strip().upper().split(".", 1)[0]
    if not _CODE.match(code):
        raise MOPSError(f"'{ticker}' is not a Taiwanese company code")
    return code


def ticker_suffix(ticker: str) -> str:
    ticker = (ticker or "").strip().upper()
    return ticker.rsplit(".", 1)[1] if "." in ticker else ""


def quarter_end(year: int, quarter: int) -> Date:
    month = quarter * 3
    return Date(year, month, calendar.monthrange(year, month)[1])


def quarter_start(year: int, quarter: int) -> Date:
    return Date(year, quarter * 3 - 2, 1)


def is_quarterly(period: str) -> bool:
    return (period or "").strip().lower() in {"quarter", "quarterly", "q"}


def filing_deadline(year: int, season: int) -> Date:
    """
    The last day a listed company may file this report: three months after the
    year end for the annual report, 45 days after the quarter for the others
    (Securities and Exchange Act, art. 36).

    Stands in for the authorisation date where a report's note can't be read.
    It is the latest that date can be, so a split between the real approval
    and the deadline is taken as already in the EPS when it isn't.
    """
    if season == 4:
        return Date(year + 1, 3, 31)
    return {1: Date(year, 5, 15), 2: Date(year, 8, 14), 3: Date(year, 11, 14)}[season]


# The per-share concepts a report's EPS is read from.
_PER_SHARE = frozenset(mops_mapping.EPS_DILUTED)


def restate_per_share(filing: Filing, found_splits, cutoff: Date) -> Filing:
    """
    The filing with its EPS in today's shares. A copy, never the cached report
    itself: annual and quarterly discovery share the same parsed reports.
    """
    if splits.factor_after(found_splits, cutoff) == 1:
        return filing
    return Filing(
        facts={
            period: {
                concept: splits.restate_per_share(value, found_splits, cutoff) if concept in _PER_SHARE else value
                for concept, value in facts.items()
            }
            for period, facts in filing.facts.items()
        },
        authorised=filing.authorised,
    )


def par_value(text: str | None) -> float | None:
    """'新台幣                 10.0000元' -> 10.0."""
    match = _PAR_VALUE.search(text or "")
    if not match:
        return None
    value = float(match.group(1))
    return value if value > 0 else None


def _decode(content: bytes) -> str:
    """Reports are UTF-8; MOPS's own error pages are Big5."""
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return content.decode("big5", errors="replace")


# Lines that must be present in BOTH year-to-date figures before one is taken
# from the other. Treating an absent line as zero is right for an account that
# first appears mid-year, but if the earlier report lacks revenue altogether the
# "quarter" would be the whole year to date.
_ANCHORS = (
    mops_mapping.REVENUE + mops_mapping.CONSOLIDATED_PROFIT + mops_mapping.OPERATING_CASH_FLOW
)


def difference(current: dict[str, float] | None, earlier: dict[str, float] | None) -> dict[str, float] | None:
    """
    One year-to-date period less an earlier one: the flows between them.

    Applied to the raw facts, before mapping, so every mapped field - EPS
    included, which is how Taiwan's own Q4 EPS is derived - comes out discrete.
    """
    if current is None or earlier is None:
        return None
    for anchor in _ANCHORS:
        if anchor in current and anchor not in earlier:
            return None
    return {concept: value - earlier.get(concept, 0.0) for concept, value in current.items()}


class MOPSClient:
    def __init__(
        self,
        timeout: float = 180.0,
        concurrency: int = 4,
        years: int = 14,
        price_client=None,
        cache_dir: Path | None = None,
        today: Date | None = None,
    ):
        self._years = years
        self._today = today
        self._cache_dir = Path(cache_dir) if cache_dir else CACHE_DIR
        self._semaphore = asyncio.Semaphore(concurrency)
        self._concurrency = concurrency
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            limits=httpx.Limits(max_connections=concurrency * 2, max_keepalive_connections=concurrency),
            headers={"User-Agent": "Mozilla/5.0 (compatible; financial-analysis/1.0)"},
        )
        self._owns_price_client = price_client is None
        if price_client is None:
            from app.services.yahoo_client import YahooClient

            price_client = YahooClient(concurrency=concurrency)
        self._prices = price_client
        # In-flight TASKS, not finished values - ingestion asks for all four
        # statements at once, and they read the same reports. Caching only
        # results let concurrent callers each start the same downloads; see the
        # stampede note in `dart_client`.
        self._filings: dict[tuple[str, int, int], asyncio.Future] = {}
        self._discovered: dict[tuple[str, bool], asyncio.Future] = {}
        self._registers: dict[str, asyncio.Future] = {}

    async def __aenter__(self) -> "MOPSClient":
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()
        if self._owns_price_client:
            await self._prices.aclose()

    def _now(self) -> Date:
        return self._today or Date.today()

    @staticmethod
    def _once(store: dict, key, factory):
        task = store.get(key)
        if task is None:
            task = asyncio.ensure_future(factory())
            store[key] = task
        return task

    # ---------------------------------------------------------------- transport

    @retry(
        retry=retry_if_exception_type(httpx.TransportError),
        wait=wait_exponential(multiplier=2, min=2, max=30),
        stop=stop_after_attempt(3),
        reraise=True,
    )
    async def _post(self, data: dict) -> bytes:
        async with self._semaphore:
            response = await self._client.post(DOWNLOAD_URL, data=data)
        if response.status_code != 200:
            raise MOPSError(f"{response.status_code} from MOPS for {data}")
        return response.content

    async def _download(self, code: str, year: int, season: int) -> str | None:
        """The report's XBRL text, or None when MOPS holds no such report."""
        for report in REPORT_KINDS:
            text = _decode(
                await self._post(
                    {
                        "step": "9",
                        "functionName": "t164sb01",
                        "report_id": report,
                        "co_id": code,
                        "year": str(year),
                        "season": str(season),
                    }
                )
            )
            if "contextRef" in text:
                return text
            if _BLOCKED.search(text):
                raise MOPSError(
                    "MOPS refused the request (it blocks clients that ask too quickly). Wait a few "
                    "minutes and try again; reports already downloaded are cached and won't be fetched twice."
                )
        return None

    # -------------------------------------------------------------------- cache

    def _cache_path(self, code: str, year: int, season: int, suffix: str) -> Path:
        return self._cache_dir / code / f"{year}Q{season}.{suffix}"

    def _cached(self, code: str, year: int, season: int) -> str | None:
        path = self._cache_path(code, year, season, "xbrl")
        try:
            if not path.exists():
                return None
            recent = (self._now() - quarter_end(year, season)).days < RECENT_PERIOD_DAYS
            if recent and time.time() - path.stat().st_mtime > RECENT_CACHE_MAX_AGE_SECONDS:
                return None
            return path.read_text(encoding="utf-8")
        except OSError:
            return None  # an unreadable cache is a miss, never a failure

    def _known_missing(self, code: str, year: int, season: int) -> bool:
        return self._cache_path(code, year, season, "missing").exists()

    def _store(self, code: str, year: int, season: int, text: str | None) -> None:
        try:
            if text is None:
                if (self._now() - quarter_end(year, season)).days < MISSING_IS_FINAL_DAYS:
                    return  # may simply not be due yet
                path = self._cache_path(code, year, season, "missing")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
                return
            path = self._cache_path(code, year, season, "xbrl")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        except OSError as exc:
            logger.warning("Could not cache MOPS report %s %dQ%d: %s", code, year, season, exc)

    # ------------------------------------------------------------------ reports

    async def _filing(self, code: str, year: int, season: int) -> Filing | None:
        return await self._once(
            self._filings, (code, year, season), lambda: self._filing_uncached(code, year, season)
        )

    async def _filing_uncached(self, code: str, year: int, season: int) -> Filing | None:
        if quarter_end(year, season) >= self._now():
            return None  # the quarter hasn't ended, so nothing can have been filed
        text = self._cached(code, year, season)
        if text is None:
            if self._known_missing(code, year, season):
                return None
            text = await self._download(code, year, season)
            self._store(code, year, season, text)
            if text is None:
                return None
        return mops_xbrl.parse(text)

    def _candidate_years(self) -> list[int]:
        latest = self._now().year
        return [year for year in range(latest, latest - self._years, -1) if year >= FIRST_XBRL_YEAR]

    async def _reports(self, ticker: str, quarterly: bool) -> list[tuple[Date, Filing]]:
        return await self._once(
            self._discovered, (mops_code(ticker), quarterly), lambda: self._reports_uncached(ticker, quarterly)
        )

    async def _reports_uncached(self, ticker: str, quarterly: bool) -> list[tuple[Date, Filing]]:
        """
        [(period end, report)] for every report the company has, oldest first.

        Annual reports are found by walking back a year at a time, `concurrency`
        years per step, and stopping once the walk is CONSECUTIVE_MISSING_YEARS
        past the earliest one. Without that, a company that listed in 2024 costs
        ten years of empty requests on every ingest. The quarterly reports are
        then fetched for the years that proved to have annual ones, plus the last
        two, which may not have an annual report yet.
        """
        code = mops_code(ticker)
        found: dict[tuple[int, int], Filing] = {}
        years = self._candidate_years()
        seen_any, missing_run = False, 0
        for start in range(0, len(years), self._concurrency):
            batch = years[start : start + self._concurrency]
            results = await asyncio.gather(*(self._filing(code, year, 4) for year in batch))
            for year, filing in zip(batch, results):
                if filing is not None:
                    found[(year, 4)] = filing
                    seen_any, missing_run = True, 0
                elif seen_any:
                    missing_run += 1
            if seen_any and missing_run >= CONSECUTIVE_MISSING_YEARS:
                break

        if quarterly:
            filed_years = {year for year, _ in found}
            latest = self._now().year
            wanted = sorted(filed_years | {latest, latest - 1})
            keys = [(year, season) for year in wanted for season in (1, 2, 3, 4) if (year, season) not in found]
            results = await asyncio.gather(*(self._filing(code, year, season) for year, season in keys))
            for key, filing in zip(keys, results):
                if filing is not None:
                    found[key] = filing

        # Each report's EPS is on the share basis of the day it was approved.
        # Restating here, per report, puts every one in today's shares before
        # `_periods` subtracts one report's figures from another's.
        found_splits = await self._splits(ticker) if found else ()
        return [
            (
                quarter_end(year, season),
                restate_per_share(
                    found[(year, season)], found_splits, found[(year, season)].authorised or filing_deadline(year, season)
                ),
            )
            for year, season in sorted(found)
        ]

    @staticmethod
    def _resolve(reports: list[tuple[Date, Filing]], period: Period) -> dict[str, float] | None:
        """
        The facts for one period, from the best report that carries it: the
        period's own report first, then the earliest later report holding it as
        a comparative - as close to "as originally reported" as is available.
        """
        holders = [(end, filing) for end, filing in reports if period in filing.facts]
        if not holders:
            return None
        holders.sort(key=lambda item: (item[0] != period[1], item[0]))
        return holders[0][1].facts[period]

    # ------------------------------------------------------------------ periods

    async def _periods(self, ticker: str, period: str):
        """
        [(fiscal date, income facts, flow facts, balance facts, prior balance facts)]
        newest first - every period the reports can support, each part None where
        it can't be isolated.
        """
        quarterly = is_quarterly(period)
        reports = await self._reports(ticker, quarterly)
        if not reports:
            return []
        years = sorted({end.year for end, _ in reports} | {end.year - 1 for end, _ in reports})

        out = []
        for year in years:
            if not quarterly:
                year_flow = self._resolve(reports, (Date(year, 1, 1), Date(year, 12, 31)))
                balance = self._resolve(reports, (None, Date(year, 12, 31)))
                prior = self._resolve(reports, (None, Date(year - 1, 12, 31)))
                if year_flow or balance:
                    out.append((Date(year, 12, 31), year_flow, year_flow, balance, prior))
                continue

            for quarter in (1, 2, 3, 4):
                end = quarter_end(year, quarter)
                if end >= self._now():
                    continue
                to_date = self._resolve(reports, (Date(year, 1, 1), end))
                if quarter == 1:
                    flow = to_date
                    prior_end = Date(year - 1, 12, 31)
                else:
                    prior_end = quarter_end(year, quarter - 1)
                    flow = difference(to_date, self._resolve(reports, (Date(year, 1, 1), prior_end)))
                # Where the report prints the quarter itself, that is the figure;
                # differencing is only for what it doesn't print.
                income = self._resolve(reports, (quarter_start(year, quarter), end)) or flow
                balance = self._resolve(reports, (None, end))
                prior = self._resolve(reports, (None, prior_end))
                if income or flow or balance:
                    out.append((end, income, flow, balance, prior))

        out.sort(key=lambda item: item[0], reverse=True)
        return out

    # ---------------------------------------------------------------- registers

    async def _register(self, url: str) -> dict[str, dict]:
        return await self._once(self._registers, url, lambda: self._register_uncached(url))

    async def _register_uncached(self, url: str) -> dict[str, dict]:
        """{company code -> register row}. Empty, never an error, if it can't be read."""
        try:
            response = await self._client.get(url, timeout=httpx.Timeout(60.0))
            rows = response.json() if response.status_code == 200 else []
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Could not read the company register at %s: %s", url, exc)
            return {}
        out = {}
        for row in rows if isinstance(rows, list) else []:
            code = (row.get("SecuritiesCompanyCode") or row.get("公司代號") or "").strip()
            if code:
                out[code] = row
        return out

    async def _listing(self, ticker: str) -> tuple[dict, tuple[str, str]] | None:
        """(register row, (exchange, short code)) for the company, if a register lists it."""
        code = mops_code(ticker)
        for url, exchange in REGISTERS_BY_SUFFIX.get(ticker_suffix(ticker), ALL_REGISTERS):
            row = (await self._register(url)).get(code)
            if row is not None:
                return row, exchange
        return None

    async def _par_value(self, ticker: str) -> float:
        listing = await self._listing(ticker)
        if listing is not None:
            row, _ = listing
            value = par_value(row.get("ParValueOfCommonStock") or row.get("普通股每股面額"))
            if value:
                return value
        return DEFAULT_PAR_VALUE

    # ------------------------------------------------------------------ profile

    def _yahoo_symbol(self, ticker: str, exchange: tuple[str, str] | None) -> str:
        if ticker_suffix(ticker) in REGISTERS_BY_SUFFIX:
            return ticker.strip().upper()
        return f"{mops_code(ticker)}.{'TW' if exchange == TWSE else 'TWO'}"

    async def _symbol(self, ticker: str) -> str:
        listing = await self._listing(ticker)
        return self._yahoo_symbol(ticker, listing[1] if listing else None)

    async def _splits(self, ticker: str) -> tuple[splits.Split, ...]:
        """
        Yahoo's record of the company's splits and stock dividends. Empty, with
        a warning, when Yahoo can't be reached: the figures then stay as filed,
        which is only wrong for a company that has split since.
        """
        symbol = await self._symbol(ticker)
        try:
            return await self._prices.splits(symbol)
        except (ProviderError, httpx.HTTPError) as exc:
            logger.warning("No Yahoo split history for %s, so share counts and EPS stay as filed: %s", symbol, exc)
            return ()

    async def get_company_profile(self, ticker: str) -> dict | None:
        listing = await self._listing(ticker)
        row, exchange = listing if listing else ({}, None)

        # Yahoo's English name where it has one - the database is otherwise
        # Latin-script, and a Chinese-only name can't be found in the screener.
        name = None
        try:
            name = (await self._prices.price_history(self._yahoo_symbol(ticker, exchange))).name
        except (ProviderError, httpx.HTTPError) as exc:
            logger.info("No Yahoo name for %s: %s", ticker, exc)
        name = name or row.get("Symbol") or row.get("英文簡稱") or row.get("CompanyName") or row.get("公司名稱")
        if not name:
            return None

        exchange = exchange or (TWSE if ticker_suffix(ticker) == "TW" else TPEX)
        industry = row.get("SecuritiesIndustryCode") or row.get("產業別")
        return {
            "symbol": ticker.strip().upper(),
            "companyName": name,
            "exchange": exchange[0],
            "exchangeShortName": exchange[1],
            "currency": mops_mapping.CURRENCY,
            "industry": INDUSTRIES.get((industry or "").strip()),
            "description": None,
            "mktCap": None,
            "fullTimeEmployees": None,
        }

    # --------------------------------------------------------------- statements

    async def get_income_statements(self, ticker: str, period: str) -> list[dict]:
        par = await self._par_value(ticker)
        periods = await self._periods(ticker, period)
        found_splits = await self._splits(ticker) if periods else ()
        out = []
        for fiscal_date, income, flow, balance, _prior in periods:
            if not income:
                continue
            # The capital issued at the balance sheet date, which no later
            # report revises - so restated for every split after that date.
            shares = splits.restate_count(mops_mapping.shares_outstanding(balance, par), found_splits, fiscal_date)
            depreciation = mops_mapping.depreciation_and_amortisation(flow) if flow else None
            out.append(mops_mapping.to_income_statement(income, fiscal_date, shares, depreciation))
        return out

    async def get_balance_sheets(self, ticker: str, period: str) -> list[dict]:
        return [
            mops_mapping.to_balance_sheet(balance, fiscal_date)
            for fiscal_date, _income, _flow, balance, _prior in await self._periods(ticker, period)
            if balance
        ]

    async def get_cash_flow_statements(self, ticker: str, period: str) -> list[dict]:
        out = []
        for fiscal_date, _income, flow, balance, prior in await self._periods(ticker, period):
            if not flow:
                continue
            out.append(
                mops_mapping.to_cash_flow_statement(
                    flow,
                    fiscal_date,
                    mops_mapping.depreciation_and_amortisation(flow),
                    cash_at_beginning=mops_mapping._int(mops_mapping.first(prior or {}, mops_mapping.CASH)),
                    cash_at_end=mops_mapping._int(mops_mapping.first(balance or {}, mops_mapping.CASH)),
                )
            )
        return out

    async def get_key_metrics(self, ticker: str, period: str) -> list[dict]:
        """
        What FMP would have published, computed - as for DART and Yahoo, and for
        the same reason: `screener.py` INNER JOINs `financial_metrics`, so a
        company without it never appears in a screen.

        Market cap is the period-end close times the period-end share count. The
        stock trades in NT$ and reports in NT$, so no conversion is involved.

        Both halves are in today's shares: Yahoo's close is restated for later
        splits, and so is the count (`get_income_statements`). Pairing the
        restated close with the count as filed instead cut every QNAP market
        cap before its 2026 stock dividend by a sixth.
        """
        from app.services.dart_client import _metrics_to_fmp_shape
        from app.services.fmp_parsing import parse_balance_sheet, parse_cash_flow_statement, parse_income_statement

        incomes = await self.get_income_statements(ticker, period)
        balances = {row["date"]: row for row in await self.get_balance_sheets(ticker, period)}
        cash_flows = {row["date"]: row for row in await self.get_cash_flow_statements(ticker, period)}
        symbol = await self._symbol(ticker)

        metrics = []
        for raw_income in incomes:
            fiscal_date = Date.fromisoformat(raw_income["date"])
            income = parse_income_statement(raw_income, 0, period)
            raw_balance, raw_cash_flow = balances.get(raw_income["date"]), cash_flows.get(raw_income["date"])
            balance = parse_balance_sheet(raw_balance, 0, period, None) if raw_balance else None
            cash_flow = parse_cash_flow_statement(raw_cash_flow, 0, period) if raw_cash_flow else None

            try:
                close = await self._prices.close_on_or_before(symbol, fiscal_date)
            except (ProviderError, httpx.HTTPError) as exc:
                logger.info("No Yahoo close for %s at %s: %s", symbol, fiscal_date, exc)
                close = None
            market_cap = derived_metrics.market_cap_from_price(close, raw_income.get("weightedAverageShsOutDil"))

            metrics.append(
                _metrics_to_fmp_shape(
                    derived_metrics.derive(
                        company_id=0,
                        period=period,
                        fiscal_date=fiscal_date,
                        income=income,
                        balance=balance,
                        cash_flow=cash_flow,
                        market_cap=market_cap,
                    ),
                    fiscal_date,
                )
            )
        return metrics

    async def get_advanced_dcf(self, ticker: str) -> list[dict]:
        """MOPS publishes no cost of capital, so `balance_sheets.wacc` stays NULL."""
        return []


__all__ = ["MOPSClient", "MOPSError", "difference", "mops_code", "par_value", "quarter_end"]
