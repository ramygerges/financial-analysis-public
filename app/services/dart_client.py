"""
A `StatementProvider` backed by OpenDART, for Korean listings FMP doesn't carry.

FMP's KOSDAQ coverage is 448 of roughly 1,700 listings; 054950.KQ (JVM) is one
of the ~75% it omits. DART is the Korean regulator's own filing repository, so
the statements are authoritative rather than scraped - but it publishes filings
and nothing else, which shapes this class:

- No screener. Bulk discovery stays FMP-only; DART serves one filer at a time,
  which is why `discover_new_tickers` is still typed to `FMPClient`.
- No market data. `get_key_metrics` computes what FMP would have published,
  using `KRXPriceClient` for the close and `derived_metrics` for the ratios.
- No cost of capital. `get_advanced_dcf` returns [], so `balance_sheets.wacc`
  stays NULL and consolidated analysis renders "N/A" for that one cell.
- No itemised depreciation, and no interest, IN THE STATEMENTS - only finance
  costs and income, which hold exchange losses and gains too. Both are published
  in the notes, so `_annual_notes` reads the filing document itself - one extra
  ~1.5MB fetch per year, annual periods only, read once for both. See
  `dart_notes` for why that is worth it.

Fetches are keyed by an 8-digit `corp_code`, not a ticker, so the ~3.6MB corp
code archive is downloaded once per instance and cached.

QUARTERLY PERIODS carry a trap worth stating plainly: Korean interim reports are
CUMULATIVE year-to-date. A Q3 filing's revenue is nine months, not three. Left
alone that would store a Q3 figure roughly three times its true size, so
`_discrete_quarters` differences consecutive filings. Balance sheets are
point-in-time and are never differenced.
"""

import asyncio
import calendar
import io
import logging
import time
from pathlib import Path
import xml.etree.ElementTree as ElementTree
import zipfile
from datetime import date as Date

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.services import dart_notes, derived_metrics
from app.services.dart_mapping import (
    apply_depreciation,
    apply_interest,
    to_balance_sheet,
    to_cash_flow_statement,
    to_income_statement,
    unmapped_balance_accounts,
    unmapped_income_accounts,
)
from app.services.krx_client import KRXPriceClient, naver_symbol
from app.services.provider import ProviderError

logger = logging.getLogger(__name__)

BASE = "https://opendart.fss.or.kr/api"

# A year whose report could not be read: nothing from its notes.
NO_NOTES = dart_notes.AnnualNotes()

# DART report codes, paired with the quarter each one closes.
ANNUAL_REPORT = "11011"
QUARTERLY_REPORTS = [("11013", 1), ("11012", 2), ("11014", 3), (ANNUAL_REPORT, 4)]

# How `thstrm_amount` behaves in an INTERIM filing, which differs by statement -
# established by reading JVM's Q3 2024 report rather than assumed:
#   income sheet  37,370,710,773 with thstrm_add_amount 115,276,590,071
#                 -> the plain field is already the discrete three months
#   cash flow     26,181,859,545 and no cumulative field at all; larger than the
#                 whole of FY2024, so it can only be year-to-date
#   balance sheet a snapshot, meaningful as-is
# The ANNUAL filing is always twelve months regardless, so Q4 is derived either
# way. Differencing income statements as if they were cumulative - the obvious
# reading, and what an earlier draft did - produced a NEGATIVE Q3 revenue.
DISCRETE, CUMULATIVE, POINT_IN_TIME = "discrete", "cumulative", "point_in_time"

# Consolidated first. Filers with no subsidiaries publish only separate accounts,
# so OFS is the fallback rather than an alternative.
CONSOLIDATED, SEPARATE = "CFS", "OFS"

# corp_cls -> the exchange short name we store. Matches FMP's own codes for
# Korea so a DART-sourced company sorts alongside an FMP-sourced one.
EXCHANGE_BY_CLASS = {
    "Y": ("KOSPI", "KSC"),
    "K": ("KOSDAQ", "KOE"),
    "N": ("KONEX", "KNX"),
}

# "no data for this request" - a normal answer for a year the company didn't
# file, not a failure. Anything else is.
NO_DATA_STATUS = "013"

# DART serves the ~3.6MB corp code archive at roughly 18KB/s: measured at 200.8
# seconds, against 10.7 for all fourteen years of a company's statements. It is
# the entire cost of ingesting one ticker, and it only changes when a company
# lists or delists, so it is cached on disk. A week is well inside the window
# where a newly listed company has no annual filing to fetch anyway.
CORP_CODE_CACHE = Path(".cache/dart/corpcode.zip")
CORP_CODE_MAX_AGE_SECONDS = 7 * 24 * 60 * 60

# Depreciation is published in the notes, not the statements, so it costs one
# extra fetch per fiscal year - the whole annual report, ~1.5MB against ~40KB for
# the statements. Measured on JVM: fourteen documents in roughly 40 seconds at
# the default concurrency, against 10.7 for everything else combined.
#
# That is worth paying rather than working around, because without it `ebitda` is
# NULL for every DART company and so are EV/EBITDA, Net Debt/EBITDA and the seven
# consolidated-analysis columns built on D&A. It is also bounded: annual filings
# only, once per ingest. A failed document fetch costs that year its D&A and
# nothing else, which is why the gather below tolerates exceptions.
DOCUMENT_TIMEOUT_SECONDS = 120.0


class DARTError(ProviderError):
    """A DART request failed in a way that isn't worth retrying."""


class DARTClient:
    def __init__(
        self,
        api_key: str,
        timeout: float = 30.0,
        corp_code_timeout: float = 300.0,
        concurrency: int = 5,
        years: int = 14,
        price_client: KRXPriceClient | None = None,
        cache_path: Path | None = None,
    ):
        if not api_key:
            raise DARTError("No DART API key configured (set DART_API_KEY).")
        self._api_key = api_key
        self._years = years
        self._corp_code_timeout = corp_code_timeout
        self._cache_path = Path(cache_path) if cache_path else CORP_CODE_CACHE
        self._semaphore = asyncio.Semaphore(concurrency)
        self._corp_codes: dict[str, dict] | None = None
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            limits=httpx.Limits(max_connections=concurrency * 2, max_keepalive_connections=concurrency),
        )
        self._owns_price_client = price_client is None
        self._prices = price_client or KRXPriceClient(concurrency=concurrency)
        # These cache the in-flight TASK, not the finished value. `ingest_ticker`
        # gathers income, balance, cash flow and key metrics concurrently, and all
        # four read the same underlying filings - so caching only completed
        # results lets the four miss an empty cache simultaneously and each fire
        # its own requests. That stampede turned ~28 HTTP calls into ~112 and one
        # ticker into three and a half minutes.
        self._statements: dict[tuple[str, int, str], asyncio.Future] = {}
        self._shares: dict[tuple[str, int], asyncio.Future] = {}
        self._payloads: dict[str, asyncio.Future] = {}
        # Income statements and cash flow statements both carry what the notes
        # add, and both are fetched concurrently, so this is shared for the same
        # reason as above - otherwise one ingest downloads every annual report twice.
        self._notes: dict[str, asyncio.Future] = {}

    async def __aenter__(self) -> "DARTClient":
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()
        if self._owns_price_client:
            await self._prices.aclose()

    # ---------------------------------------------------------------- transport

    @retry(
        retry=retry_if_exception_type(httpx.TransportError),
        wait=wait_exponential(multiplier=1, min=1, max=20),
        stop=stop_after_attempt(4),
        reraise=True,
    )
    async def _get(self, path: str, params: dict, timeout: float | None = None) -> httpx.Response:
        async with self._semaphore:
            response = await self._client.get(
                f"{BASE}/{path}",
                params={"crtfc_key": self._api_key, **params},
                timeout=httpx.Timeout(timeout) if timeout else None,
            )
        if response.status_code != 200:
            raise DARTError(f"{response.status_code} from DART {path}")
        return response

    async def _get_json(self, path: str, params: dict) -> dict | None:
        """Returns None when DART reports 'no data', which is not an error."""
        payload = self._get_json_raw(await self._get(path, params))
        status = payload.get("status")
        if status == NO_DATA_STATUS:
            return None
        if status != "000":
            raise DARTError(f"DART {path} returned {status}: {payload.get('message')}")
        return payload

    @staticmethod
    def _get_json_raw(response: httpx.Response) -> dict:
        try:
            return response.json()
        except ValueError as exc:
            raise DARTError(f"Non-JSON response from DART: {response.text[:200]}") from exc

    # -------------------------------------------------------------- corp codes

    def _cached_archive(self) -> bytes | None:
        """The corp code archive from disk, if present and recent enough."""
        try:
            if not self._cache_path.exists():
                return None
            if time.time() - self._cache_path.stat().st_mtime > CORP_CODE_MAX_AGE_SECONDS:
                return None
            return self._cache_path.read_bytes()
        except OSError:
            return None  # unreadable cache is a cache miss, never a failure

    def _store_archive(self, content: bytes) -> None:
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            self._cache_path.write_bytes(content)
        except OSError as exc:
            logger.warning("Could not cache DART corp codes at %s: %s", self._cache_path, exc)

    async def _corp_code_map(self) -> dict[str, dict]:
        """{6-digit stock code -> {corp_code, name}}, from disk when it's fresh."""
        if self._corp_codes is not None:
            return self._corp_codes

        content = self._cached_archive()
        if content is None:
            logger.info("Downloading DART corp codes (~3.6MB, slow - cached for a week afterwards)")
            content = (await self._get("corpCode.xml", {}, timeout=self._corp_code_timeout)).content
            self._store_archive(content)

        try:
            archive = zipfile.ZipFile(io.BytesIO(content))
            raw = archive.read(archive.namelist()[0])
        except (zipfile.BadZipFile, IndexError) as exc:
            # Almost always a truncated download rather than a corrupt archive -
            # the file is ~3.6MB and a short timeout cuts it off mid-stream.
            # A truncated download and a corrupt cache look identical here, so
            # clear the cache rather than pinning the failure forever.
            self._cache_path.unlink(missing_ok=True)
            raise DARTError(
                f"Could not open DART's corp code archive ({len(content)} bytes). This is usually a "
                "truncated download; raise dart_corp_code_timeout_seconds and try again."
            ) from exc

        codes: dict[str, dict] = {}
        for entry in ElementTree.fromstring(raw).findall("list"):
            stock_code = (entry.findtext("stock_code") or "").strip()
            if not stock_code:
                continue  # unlisted filer
            codes[stock_code] = {
                "corp_code": (entry.findtext("corp_code") or "").strip(),
                "corp_name": (entry.findtext("corp_name") or "").strip(),
                "corp_eng_name": (entry.findtext("corp_eng_name") or "").strip(),
            }
        logger.info("Loaded %d listed Korean filers from DART", len(codes))
        self._corp_codes = codes
        return codes

    async def _resolve(self, ticker: str) -> dict:
        codes = await self._corp_code_map()
        entry = codes.get(naver_symbol(ticker))
        if entry is None:
            raise DARTError(f"'{ticker}' is not a listed Korean filer in DART's corp code registry")
        return entry

    # ---------------------------------------------------------------- profile

    async def get_company_profile(self, ticker: str) -> dict | None:
        entry = await self._resolve(ticker)
        payload = await self._get_json("company.json", {"corp_code": entry["corp_code"]})
        if payload is None:
            return None

        exchange, short_name = EXCHANGE_BY_CLASS.get(payload.get("corp_cls", ""), ("KRX", "KRX"))
        # English name where DART has one - the database is otherwise Latin-script,
        # and a Korean-only name makes the company unsearchable in the screener.
        name = entry["corp_eng_name"] or payload.get("corp_name_eng") or entry["corp_name"]
        return {
            "symbol": ticker.strip().upper(),
            "companyName": name,
            "exchange": exchange,
            "exchangeShortName": short_name,
            "currency": "KRW",
            "industry": payload.get("induty_code"),
            "description": None,
            "mktCap": None,
            "fullTimeEmployees": None,
        }

    # ------------------------------------------------------------- statements

    @staticmethod
    def _once(store: dict, key, factory):
        """Share one in-flight coroutine between concurrent callers."""
        task = store.get(key)
        if task is None:
            task = asyncio.ensure_future(factory())
            store[key] = task
        return task

    async def _fetch_statements(self, corp_code: str, year: int, report: str) -> list[dict]:
        return await self._once(
            self._statements, (corp_code, year, report), lambda: self._fetch_statements_uncached(corp_code, year, report)
        )

    async def _fetch_statements_uncached(self, corp_code: str, year: int, report: str) -> list[dict]:
        rows: list[dict] = []
        for fs_div in (CONSOLIDATED, SEPARATE):
            payload = await self._get_json(
                "fnlttSinglAcntAll.json",
                {"corp_code": corp_code, "bsns_year": str(year), "reprt_code": report, "fs_div": fs_div},
            )
            if payload and payload.get("list"):
                rows = payload["list"]
                break  # consolidated wins; separate is only for filers without it

        return rows

    async def _fetch_document(self, receipt_no: str) -> str:
        """
        One filing's full report XML, unzipped.

        DART returns a ZIP holding the main document plus its attachments. The
        main one is named for the receipt number and the attachments carry an
        `_00760`-style suffix; those are the auditor's own files, which repeat the
        note on a different basis. Picking the wrong member would silently read
        the wrong statement, so it is selected by name rather than by position.

        Matching is on the BASENAME, because the name is not always bare: a
        [기재정정] correction is served with a leading slash - JVM's amended FY2015
        report is `/20160512003744.xml`, where its FY2013 one is
        `20140514003480.xml`. An exact match dropped the amended years silently,
        costing them their depreciation while every other year succeeded.
        """
        response = await self._get("document.xml", {"rcept_no": receipt_no}, timeout=DOCUMENT_TIMEOUT_SECONDS)
        content = response.content
        if content[:2] != b"PK":
            # An error is served as XML, not a ZIP - a revoked key, or a filing
            # whose document is withheld.
            raise DARTError(f"DART served no document for {receipt_no}: {response.text[:200]}")
        archive = zipfile.ZipFile(io.BytesIO(content))
        wanted = f"{receipt_no}.xml"
        name = next((n for n in archive.namelist() if n.rsplit("/", 1)[-1] == wanted), None)
        if name is None:
            raise DARTError(
                f"No main document in DART's archive for {receipt_no} (holds {archive.namelist()})"
            )
        raw = archive.read(name)
        # Older filings are EUC-KR; newer ones UTF-8. Neither declares it in a way
        # httpx can act on, so the decode is attempted rather than assumed.
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("euc-kr", errors="replace")

    async def _annual_notes(self, ticker: str) -> dict[Date, dart_notes.AnnualNotes]:
        return await self._once(self._notes, ticker, lambda: self._annual_notes_uncached(ticker))

    async def _annual_notes_uncached(self, ticker: str) -> dict[Date, dart_notes.AnnualNotes]:
        """
        {fiscal date -> what its annual report's notes add}: D&A, and interest.

        Years whose document fails to fetch are simply absent, and a note a
        filing doesn't have reads as None - the caller leaves those statements'
        D&A and interest NULL rather than guessing.
        """
        payloads = await self._annual_payloads(ticker)
        receipts = [
            (fiscal_date, rows[0]["rcept_no"])
            for fiscal_date, rows, _ in payloads
            if rows and rows[0].get("rcept_no")
        ]
        documents = await asyncio.gather(
            *(self._fetch_document(receipt) for _, receipt in receipts), return_exceptions=True
        )

        found: dict[Date, dart_notes.AnnualNotes] = {}
        for (fiscal_date, receipt), document in zip(receipts, documents):
            if isinstance(document, BaseException):
                logger.warning("Could not read DART document %s for %s: %s", receipt, ticker, document)
                continue
            found[fiscal_date] = dart_notes.read_notes(document)
        if receipts and not any(notes.depreciation is not None for notes in found.values()):
            logger.info("No expenses-by-nature note in any of %s's %d annual filings", ticker, len(receipts))
        return found

    async def _shares_outstanding(self, corp_code: str, year: int) -> int | None:
        """
        Shares actually outstanding, which the income statement never carries.

        Without this every income statement fails INCOME_STATEMENT_REQUIRED_FIELDS
        on `weightedAverageShsOutDil` and is skipped. Prefers the distributed
        (유통) count over total issued, since that is the base Korean filers compute
        EPS on - for JVM FY2024, net income / EPS lands within 0.01% of it.
        """
        shares = await self._once(self._shares, (corp_code, year), lambda: self._shares_uncached(corp_code, year))
        if shares is not None:
            return shares
        # The share count comes from the ANNUAL report, which doesn't exist yet
        # for the current year - so this year's quarters would have no market cap
        # at all. The prior year's count is the best available answer and is
        # exact unless the company issued shares since.
        return await self._once(
            self._shares, (corp_code, year - 1), lambda: self._shares_uncached(corp_code, year - 1)
        )

    async def _shares_uncached(self, corp_code: str, year: int) -> int | None:
        shares = None
        payload = await self._get_json(
            "stockTotqySttus.json", {"corp_code": corp_code, "bsns_year": str(year), "reprt_code": ANNUAL_REPORT}
        )
        for row in (payload or {}).get("list", []):
            if row.get("se", "").strip() not in ("보통주", "합계"):
                continue
            for field in ("distb_stock_co", "istc_totqy"):
                value = (row.get(field) or "").replace(",", "").strip()
                if value.isdigit() and int(value) > 0:
                    shares = int(value)
                    break
            if shares:
                break

        return shares

    def _fiscal_year_end(self, year: int) -> Date:
        """
        Korean fiscal years end 31 December. A filer on a different calendar would
        need its period end read from the filing itself; none is handled here, and
        a wrong date would surface as a duplicate rather than silently corrupt a
        row, because ingestion dedupes on fiscal date.
        """
        return Date(year, 12, 31)

    def _years_to_fetch(self) -> list[int]:
        current = Date.today().year
        return list(range(current, current - self._years, -1))

    async def _annual_payloads(self, ticker: str):
        """[(fiscal_date, rows, shares)] newest first, skipping years with no filing."""
        return await self._once(self._payloads, ticker, lambda: self._annual_payloads_uncached(ticker))

    async def _annual_payloads_uncached(self, ticker: str):
        entry = await self._resolve(ticker)
        corp_code = entry["corp_code"]

        results = await asyncio.gather(
            *(self._fetch_statements(corp_code, year, ANNUAL_REPORT) for year in self._years_to_fetch()),
            return_exceptions=True,
        )

        payloads = []
        for year, rows in zip(self._years_to_fetch(), results):
            if isinstance(rows, BaseException) or not rows:
                continue
            payloads.append((year, rows))

        shares = await asyncio.gather(*(self._shares_outstanding(corp_code, year) for year, _ in payloads))
        return [(self._fiscal_year_end(year), rows, share) for (year, rows), share in zip(payloads, shares)]

    async def get_income_statements(self, ticker: str, period: str) -> list[dict]:
        # QUARTERLY GETS NO DEPRECIATION, deliberately - nor interest from the
        # finance note, which is year-to-date in the same way. The note is year-to-date
        # even in an interim filing - JVM's Q3 2024 note prints 3,401,033 thousand
        # under the heading 당분기, which is nine months of the 4,516,706 thousand
        # its annual report reports, not three. The interim INCOME STATEMENT is
        # already discrete (see the DISCRETE/CUMULATIVE note at the top), so the
        # two are on different bases and a note figure dropped into a quarterly
        # row would overstate D&A by up to 3x. Annual only until that is
        # differenced properly; quarterly D&A stays NULL, as it was.
        if _is_quarterly(period):
            return await self._quarterly(ticker, to_income_statement, DISCRETE)

        payloads = await self._annual_payloads(ticker)
        notes = await self._annual_notes(ticker)
        return [
            apply_interest(
                apply_depreciation(
                    to_income_statement(rows, fiscal_date, shares), notes.get(fiscal_date, NO_NOTES).depreciation
                ),
                notes.get(fiscal_date, NO_NOTES).interest,
            )
            for fiscal_date, rows, shares in payloads
        ]

    async def get_balance_sheets(self, ticker: str, period: str) -> list[dict]:
        if _is_quarterly(period):
            return await self._quarterly(ticker, to_balance_sheet, POINT_IN_TIME)
        return [to_balance_sheet(rows, fiscal_date) for fiscal_date, rows, _ in await self._annual_payloads(ticker)]

    async def get_cash_flow_statements(self, ticker: str, period: str) -> list[dict]:
        # Quarterly is excluded here for the same reason as the income statement.
        if _is_quarterly(period):
            return await self._quarterly(ticker, to_cash_flow_statement, CUMULATIVE)

        payloads = await self._annual_payloads(ticker)
        notes = await self._annual_notes(ticker)
        # Consolidated analysis reads D&A from the CASH FLOW statement, not the
        # income statement, so writing it to only one of the two would leave the
        # seven columns that need it reading "N/A" while EBITDA quietly worked.
        # FMP populates both with the same figure, so this matches it.
        return [
            apply_depreciation(to_cash_flow_statement(rows, fiscal_date), notes.get(fiscal_date, NO_NOTES).depreciation)
            for fiscal_date, rows, _ in payloads
        ]

    async def get_key_metrics(self, ticker: str, period: str) -> list[dict]:
        """
        What FMP would have published, computed instead.

        DART has no ratios and no market data, and an empty `financial_metrics`
        is not cosmetic: `screener.py` INNER JOINs it, so the company would never
        appear in a screen, and 16 of consolidated analysis's 54 columns would
        read "N/A". `derived_metrics` reproduces FMP's own definitions - they were
        reverse-engineered against its output for a KOSDAQ company it does cover.

        Built from the statements for the REQUESTED period, not always the annual
        ones: an earlier version ignored `period` and returned annual metrics for
        a quarterly ingest, which stored eleven annual rows stamped with Q4 dates
        and left Q1-Q3 with no metrics at all.
        """
        from app.services.fmp_parsing import parse_balance_sheet, parse_cash_flow_statement, parse_income_statement

        incomes = await self.get_income_statements(ticker, period)
        balances = {row["date"]: row for row in await self.get_balance_sheets(ticker, period)}
        cash_flows = {row["date"]: row for row in await self.get_cash_flow_statements(ticker, period)}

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

            close = await self._prices.close_on_or_before(ticker, fiscal_date)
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

    async def explain_unmapped(self, ticker: str, period: str, limit: int = 3) -> dict[str, list[str]]:
        """
        {fiscal date -> descriptions of the largest accounts nothing maps}.

        Optional, and called by ingestion only when a subtotal fails to
        reconcile - so it costs nothing on a clean ingest and turns "15bn
        unaccounted" into the account id holding it.
        """
        out: dict[str, list[str]] = {}
        for fiscal_date, rows, _shares in await self._annual_payloads(ticker):
            described = [
                f"{account_id or '(no standard code)'} / {name or '?'} = {amount:,}"
                for account_id, name, amount in (unmapped_balance_accounts(rows) + unmapped_income_accounts(rows))[
                    :limit
                ]
            ]
            if described:
                out[fiscal_date.isoformat()] = described
        return out

    async def get_advanced_dcf(self, ticker: str) -> list[dict]:
        """DART publishes no cost of capital, so `balance_sheets.wacc` stays NULL."""
        return []

    # -------------------------------------------------------------- quarterly

    async def _quarterly(self, ticker: str, convert, semantics: str) -> list[dict]:
        """Discrete quarters, assembled according to `semantics` - see the note above."""
        entry = await self._resolve(ticker)
        corp_code = entry["corp_code"]
        out: list[dict] = []

        for year in self._years_to_fetch():
            by_quarter: dict[int, dict] = {}
            for report, quarter in QUARTERLY_REPORTS:
                rows = await self._fetch_statements(corp_code, year, report)
                if not rows:
                    continue
                shares = await self._shares_outstanding(corp_code, year)
                period_end = _quarter_end(year, quarter * 3)
                by_quarter[quarter] = (
                    convert(rows, period_end, shares) if convert is to_income_statement else convert(rows, period_end)
                )
            out.extend(_assemble_quarters(by_quarter, semantics))
        return out


def _is_quarterly(period: str) -> bool:
    return (period or "").strip().lower() in {"quarter", "quarterly", "q"}


def _quarter_end(year: int, months: int) -> Date:
    """Last day of the cumulative period: 3 -> 31 Mar, 6 -> 30 Jun, 12 -> 31 Dec."""
    return Date(year, months, calendar.monthrange(year, months)[1])


def _assemble_quarters(by_quarter: dict[int, dict], semantics: str) -> list[dict]:
    """
    Turn {quarter -> payload} into discrete quarterly rows.

    POINT_IN_TIME  balance sheets: a snapshot per quarter, never differenced.
    DISCRETE       income statements: Q1-Q3 arrive discrete already; only Q4 has
                   to be backed out of the twelve-month annual filing.
    CUMULATIVE     cash flows: each filing is year-to-date, so every quarter
                   after the first is the difference from the one before.
    """
    if not by_quarter:
        return []
    if semantics == POINT_IN_TIME:
        return [by_quarter[q] for q in sorted(by_quarter)]

    if semantics == CUMULATIVE:
        out = []
        for quarter in sorted(by_quarter):
            previous = by_quarter.get(quarter - 1)
            out.append(by_quarter[quarter] if previous is None else _difference(by_quarter[quarter], previous))
        return out

    # DISCRETE. Q4 is only recoverable when all four filings are present -
    # otherwise the annual figure would masquerade as a single quarter.
    out = [by_quarter[q] for q in sorted(by_quarter) if q != 4]
    if 4 in by_quarter and {1, 2, 3} <= set(by_quarter):
        out.append(_subtract_many(by_quarter[4], [by_quarter[q] for q in (1, 2, 3)]))
    return out


def _subtract_many(total: dict, parts: list[dict]) -> dict:
    result = dict(total)
    for part in parts:
        result = _difference(result, part)
    return result


# Point-in-time or already-per-share values that must survive differencing intact.
_NON_CUMULATIVE_KEYS = {"date", "reportedCurrency", "weightedAverageShsOutDil", "epsdiluted"}


def _difference(current: dict, previous: dict) -> dict:
    out = dict(current)
    for key, value in current.items():
        if key in _NON_CUMULATIVE_KEYS or key.endswith("Ratio") or not isinstance(value, (int, float)):
            continue
        earlier = previous.get(key)
        if isinstance(earlier, (int, float)):
            out[key] = value - earlier
    return out


def _metrics_to_fmp_shape(metrics, fiscal_date: Date) -> dict:
    """
    `parse_financial_metrics` reads FMP's key names, so a computed
    `FinancialMetrics` has to be turned back into that shape to reuse it.
    """
    from dataclasses import fields

    # model field -> FMP key, for the ones whose names differ.
    renames = {
        "return_on_equity": "roe",
        "return_on_invested_capital": "roic",
        "net_debt_to_ebitda": "netDebtToEBITDA",
        "pocfratio": "pocfratio",
        "pfcf_ratio": "pfcfRatio",
        "pe_ratio": "peRatio",
        "pb_ratio": "pbRatio",
        "ptb_ratio": "ptbRatio",
        "ev_to_sales": "evToSales",
        "research_and_ddevelopement_to_revenue": "researchAndDdevelopementToRevenue",
    }

    def camel(name: str) -> str:
        head, *tail = name.split("_")
        return head + "".join(part.title() for part in tail)

    out = {"date": fiscal_date.isoformat()}
    for field in fields(metrics):
        if field.name in {"company_id", "period", "fiscal_date", "id", "created"}:
            continue
        value = getattr(metrics, field.name)
        if value is not None:
            out[renames.get(field.name, camel(field.name))] = value
    return out
