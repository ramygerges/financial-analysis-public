"""
Turning DART's XBRL account rows into the FMP-shaped dicts ingestion expects.

The adapter emits FMP's key names rather than model objects on purpose: it means
all four `parse_*` functions, the required-field gating, the fiscal-date dedup
and the batched inserts in `ingestion` are reused untouched instead of
reimplemented per provider. The cost is that FMP's own spelling quirks leak in
here - `epsdiluted`, `othertotalStockholdersEquity`, and the misspelled
`otherInvestingActivites` family - which is why they appear below.

Three things about DART's data that this module exists to absorb:

1. TWO TAXONOMY VINTAGES. Older filings tag accounts `ifrs_Revenue`; newer ones
   tag the same account `ifrs-full_Revenue`. JVM's 2016 report shares only one of
   thirteen key account ids with its 2024 report purely because of this prefix.
   `canonical_account` collapses the two so one mapping covers both, which is
   what makes a decade of history reachable instead of six years.

2. NON-STANDARD CODES. Roughly half of JVM's rows carry the literal account id
   `-표준계정코드 미사용-` ("standard account code not used"), including net income on
   the cash flow statement. Those can only be matched on their Korean label, so
   each mapping carries a name fallback.

3. FIELDS THAT MUST BE DERIVED. `operatingExpenses` is never reported directly;
   gross profit minus operating income reproduces it exactly (for JVM FY2024 that
   is 33,049,662,772, precisely SG&A plus R&D). Capex and free cash flow are
   likewise assembled from their components.
"""

import logging
import re
from datetime import date as Date

from app.services.dart_notes import Interest

logger = logging.getLogger(__name__)

# Statement sections in DART's payload (`sj_div`).
BALANCE_SHEET = "BS"
INCOME_STATEMENT = "IS"
COMPREHENSIVE_INCOME = "CIS"
CASH_FLOW = "CF"

NON_STANDARD_CODE = "-표준계정코드 미사용-"

# Korean statement labels carry an optional "(손실)" / "(손익)" suffix meaning
# "(loss)" - JVM's cash flow says 당기순이익 in 2024 and 당기순이익(손실) in 2016 for the
# very same line. Stripping parentheses and spaces makes one fallback cover both.
_PARENTHETICAL = re.compile(r"\(.*?\)")


def normalize_label(name: str | None) -> str:
    return _PARENTHETICAL.sub("", name or "").replace(" ", "").strip()


def canonical_account(account_id: str | None) -> str:
    """
    'ifrs-full_Revenue' and 'ifrs_Revenue' name the same account; return 'Revenue'.

    `dart_*` codes are identical across both vintages and pass through unchanged.
    """
    if not account_id:
        return ""
    for prefix in ("ifrs-full_", "ifrs_"):
        if account_id.startswith(prefix):
            return account_id[len(prefix) :]
    return account_id


# canonical account id -> FMP key.
INCOME_ACCOUNTS = {
    "Revenue": "revenue",
    "CostOfSales": "costOfRevenue",
    "GrossProfit": "grossProfit",
    "dart_OperatingIncomeLoss": "operatingIncome",
    "ProfitLoss": "netIncome",
    "ProfitLossBeforeTax": "incomeBeforeTax",
    "IncomeTaxExpenseContinuingOperations": "incomeTaxExpense",
    "dart_TotalSellingGeneralAdministrativeExpenses": "sellingGeneralAndAdministrativeExpenses",
    # Interest itself, for a filer that itemises it on the face of the income
    # statement. Most - JVM among them - print only 금융비용 / 금융수익, finance
    # costs and income, which are deliberately NOT mapped: they hold exchange
    # losses and gains as well as interest, and JVM's FY2025 finance costs of
    # 3.00bn were 0.95bn of interest. Interest comes from the finance note
    # instead (`apply_interest`, `dart_notes.interest`).
    "InterestExpense": "interestExpense",
    "dart_InterestExpenseFinanceExpense": "interestExpense",
    "dart_InterestIncomeFinanceIncome": "interestIncome",
    "DilutedEarningsLossPerShare": "epsdiluted",
}

# Only used when the diluted figure is absent. Korean filers routinely report a
# single "basic and diluted" line, which is what JVM does.
BASIC_EPS_ACCOUNT = "BasicEarningsLossPerShare"

BALANCE_ACCOUNTS = {
    "Assets": "totalAssets",
    "CurrentAssets": "totalCurrentAssets",
    "NoncurrentAssets": "totalNonCurrentAssets",
    "PropertyPlantAndEquipment": "propertyPlantEquipmentNet",
    "Liabilities": "totalLiabilities",
    "CurrentLiabilities": "totalCurrentLiabilities",
    "NoncurrentLiabilities": "totalNonCurrentLiabilities",
    "IssuedCapital": "commonStock",
    "EquityAttributableToOwnersOfParent": "totalStockholdersEquity",
    "Equity": "totalEquity",
    "NoncontrollingInterests": "minorityInterest",
    "Goodwill": "goodwill",
    "IntangibleAssetsOtherThanGoodwill": "intangibleAssets",
    "Inventories": "inventory",
    # Receivables can arrive as one line or two. 054950.KQ files a single
    # TradeAndOtherCurrentReceivables; 120240.KQ splits trade receivables
    # (매출채권) from other receivables (기타유동채권) and puts 97% of the value in the
    # former. These are SUMMED rather than first-wins - mapping only the
    # ifrs-full line left 14.3bn of 120240's receivables out of every year.
    "TradeAndOtherCurrentReceivables": "netReceivables",
    "dart_ShortTermTradeReceivable": "_tradeReceivables",
    "CurrentTradeReceivables": "_tradeReceivables",
    "TradeAndOtherCurrentPayables": "accountPayables",
    "CashAndCashEquivalents": "cashAndCashEquivalents",
    # 단기금융상품 - term deposits held as current assets, and for a cash-rich
    # Korean filer usually far larger than cash itself: JVM held 136bn KRW here
    # at Q2 2026 against 15bn of cash. Omitting it understated its liquid assets
    # roughly tenfold and skewed every ex-cash metric.
    # Three tags for the same line across JVM's own filings: ifrs-full_Shortterm…
    # from 2023, dart_ShortTerm… in 2020 (note the differing capitalisation), and
    # no standard code at all in 2016 - see the Korean fallback below.
    "ShorttermDepositsNotClassifiedAsCashEquivalents": "shortTermInvestments",
    "dart_ShortTermDepositsNotClassifiedAsCashEquivalents": "shortTermInvestments",
    "OtherCurrentFinancialAssets": "shortTermInvestments",
    "LongtermDeposits": "longTermInvestments",
    "dart_LongTermDepositsNotClassifiedAsCashEquivalents": "longTermInvestments",
    "InvestmentProperty": "longTermInvestments",
    # Short-term borrowings carry three different ids across JVM's own filings -
    # `CurrentLoansReceived...` in 2024, `ShorttermBorrowings` in 2020,
    # `dart_ShortTermBorrowings` in 2016 - so all three map to the same field, and
    # the Korean label backs them up. Without this, totalDebt is NULL for older
    # years, which silently blanks Enterprise Value and DE Ratio.
    "CurrentLoansReceivedAndCurrentPortionOfNoncurrentLoansReceived": "shortTermDebt",
    "ShorttermBorrowings": "shortTermDebt",
    "dart_ShortTermBorrowings": "shortTermDebt",
    "NoncurrentLoansReceived": "longTermDebt",
    "LongtermBorrowings": "longTermDebt",
    "dart_LongTermBorrowingsGross": "longTermDebt",
    "NoncurrentLeaseLiabilities": "capitalLeaseObligationsNonCurrent",
    "RetainedEarnings": "retainedEarnings",
    "EquityAndLiabilities": "totalLiabilitiesAndStockholdersEquity",
    "dart_CapitalSurplus": "othertotalStockholdersEquity",
    "dart_ElementsOfOtherStockholdersEquity": "accumulatedOtherComprehensiveIncomeLoss",
    "AccumulatedOtherComprehensiveIncome": "accumulatedOtherComprehensiveIncomeLoss",
    "DeferredTaxLiabilities": "deferredTaxLiabilitiesNonCurrent",
    "OtherCurrentLiabilities": "otherCurrentLiabilities",
    "OtherNoncurrentLiabilities": "otherNonCurrentLiabilities",
    "OtherCurrentAssets": "otherCurrentAssets",
    "CurrentLeaseLiabilities": "capitalLeaseObligations",
}

CASH_FLOW_ACCOUNTS = {
    "CashFlowsFromUsedInOperatingActivities": "operatingCashFlow",
    "CashFlowsFromUsedInInvestingActivities": "netCashUsedForInvestingActivites",
    "CashFlowsFromUsedInFinancingActivities": "netCashUsedProvidedByFinancingActivities",
    "IncreaseDecreaseInCashAndCashEquivalents": "netChangeInCash",
    "EffectOfExchangeRateChangesOnCashAndCashEquivalents": "effectOfForexChangesOnCash",
    "dart_CashAndCashEquivalentsAtBeginningOfPeriod": "cashAtBeginningOfPeriod",
    "dart_CashAndCashEquivalentsAtEndOfPeriodCf": "cashAtEndOfPeriod",
}

# Dividends paid, summed from every line that pays one rather than taken from
# the first (`_dividends_paid`). JVM tags the line with its standard code only
# from FY2024: FY2020-FY2023 file 배당금의 지급 with no code at all, which left
# those years with no dividends, and FY2016 shows only 중간배당 - its interim
# dividend - which a year with a final dividend too would carry beside it.
# 배당금수취, dividends RECEIVED, is not among them: it has a code of its own.
DIVIDENDS_PAID_ACCOUNT = "DividendsPaidClassifiedAsFinancingActivities"
DIVIDENDS_PAID_LABELS = {"배당금의지급", "배당금지급", "중간배당"}

# Matched on normalized Korean labels when a row carries no standard account
# code. Roughly half of JVM's rows don't, and which half changes by filing year:
# its 2016 balance sheet tags 자본금 (issued capital) as non-standard where 2020
# tags it `ifrs-full_IssuedCapital`, and net income on the cash flow statement is
# non-standard in every year. Without these, 2016 loses its balance sheet and
# every year loses its cash flow statement to the required-field gate.
INCOME_NAME_FALLBACKS = {
    "매출액": "revenue",
    "수익": "revenue",
    "매출원가": "costOfRevenue",
    "매출총이익": "grossProfit",
    "영업이익": "operatingIncome",
    "당기순이익": "netIncome",
    "법인세비용차감전순이익": "incomeBeforeTax",
    "법인세비용": "incomeTaxExpense",
    "판매비와관리비": "sellingGeneralAndAdministrativeExpenses",
    "이자비용": "interestExpense",
    "이자수익": "interestIncome",
}

BALANCE_NAME_FALLBACKS = {
    "자본금": "commonStock",
    "자산총계": "totalAssets",
    "유동자산": "totalCurrentAssets",
    "비유동자산": "totalNonCurrentAssets",
    "유형자산": "propertyPlantEquipmentNet",
    "부채총계": "totalLiabilities",
    "유동부채": "totalCurrentLiabilities",
    "비유동부채": "totalNonCurrentLiabilities",
    "자본총계": "totalEquity",
    "이익잉여금": "retainedEarnings",
    "무형자산": "intangibleAssets",
    "재고자산": "inventory",
    "매출채권": "_tradeReceivables",
    "현금및현금성자산": "cashAndCashEquivalents",
    # 2016 tags these with no standard code at all. Only the two 금융상품 lines are
    # mapped by name: the fair-value and available-for-sale accounts beside them
    # use labels that differ between the current and non-current sections by a
    # single space, which normalize_label strips - so matching those on name
    # would depend on row order to tell a current holding from a long-term one.
    "단기금융상품": "shortTermInvestments",
    # Older filings call the same thing 유동성금융상품 / 비유동성금융상품 ("current" and
    # "non-current financial instruments") rather than 단기/장기. 120240.KQ used
    # these in 2015-2016 and nothing else, leaving half its current assets
    # unmapped in exactly those years.
    "유동성금융상품": "shortTermInvestments",
    "장기금융상품": "longTermInvestments",
    "비유동금융상품": "longTermInvestments",
    "비유동성금융상품": "longTermInvestments",
    "자본잉여금": "othertotalStockholdersEquity",
    "기타자본구성요소": "accumulatedOtherComprehensiveIncomeLoss",
    "단기차입금": "shortTermDebt",
    "장기차입금": "longTermDebt",
}

# Net income on the cash flow statement is non-standard in every filing, and its
# Korean label carries a PERIOD PREFIX that changes with the report type:
# 당기순이익 in an annual report, 반기순이익 in a half-year one, 분기순이익 in a quarter.
# Matching only the annual form silently dropped six of JVM's 42 quarterly cash
# flow statements - the required-field gate rejects the statement outright, so
# the quarter keeps its income statement and loses its cash flow.
CASH_FLOW_NAME_FALLBACKS = {
    "당기순이익": "netIncome",
    "반기순이익": "netIncome",
    "분기순이익": "netIncome",
    "당기순손실": "netIncome",
    "반기순손실": "netIncome",
    "분기순손실": "netIncome",
    "영업활동현금흐름": "operatingCashFlow",
    "영업활동으로인한현금흐름": "operatingCashFlow",
}

# Summed to produce `capitalExpenditure`, which DART never reports as one line.
CAPEX_ACCOUNTS = (
    "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
    "PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities",
)


def _amount(row: dict) -> int | None:
    """
    DART sends amounts as strings with thousands separators, '-' for nil, and
    parentheses or a leading minus for negatives.
    """
    raw = (row.get("thstrm_amount") or "").strip()
    if not raw or raw == "-":
        return None
    negative = raw.startswith("(") and raw.endswith(")")
    cleaned = raw.strip("()").replace(",", "").replace(" ", "")
    try:
        value = int(cleaned)
    except ValueError:
        try:
            value = int(float(cleaned))
        except ValueError:
            return None
    return -value if negative else value


def _collect(rows: list[dict], section: str, accounts: dict[str, str], name_fallbacks: dict[str, str] | None = None):
    """Pull one statement section into {FMP key -> amount}."""
    out: dict[str, int] = {}
    for row in rows:
        if row.get("sj_div") != section:
            continue
        amount = _amount(row)
        if amount is None:
            continue

        key = accounts.get(canonical_account(row.get("account_id")))
        if key is None and name_fallbacks:
            key = name_fallbacks.get(normalize_label(row.get("account_nm")))
        if key is None or key in out:
            # First occurrence wins: DART repeats some accounts across
            # subtotal blocks, and the earlier row is the headline figure.
            continue
        out[key] = amount
    return out


def _dividends_paid(rows: list[dict]) -> int | None:
    """
    Every dividends-paid line on the cash flow statement, summed, as FMP's
    single negative figure - or None when the filing has no such line. A line
    counts by its standard code, or by its label when it carries none; a row
    is counted once either way.
    """
    total = None
    for row in rows:
        if row.get("sj_div") != CASH_FLOW:
            continue
        account = row.get("account_id") or NON_STANDARD_CODE
        coded = canonical_account(account) == DIVIDENDS_PAID_ACCOUNT
        labelled = account == NON_STANDARD_CODE and normalize_label(row.get("account_nm")) in DIVIDENDS_PAID_LABELS
        amount = _amount(row) if coded or labelled else None
        if amount is not None:
            # Signs vary by year - JVM's FY2024 prints a positive outflow, FY2020 a negative one.
            total = (total or 0) + abs(amount)
    return None if total is None else -total


def _section_amount(rows: list[dict], section: str, canonical: str) -> int | None:
    for row in rows:
        if row.get("sj_div") == section and canonical_account(row.get("account_id")) == canonical:
            return _amount(row)
    return None


def to_income_statement(rows: list[dict], fiscal_date: Date, shares_outstanding: int | None) -> dict:
    """One FMP-shaped income-statement dict for a single filing."""
    out = _collect(rows, INCOME_STATEMENT, INCOME_ACCOUNTS, INCOME_NAME_FALLBACKS)

    # Filers that publish a SINGLE statement of comprehensive income (포괄손익계산서)
    # rather than separating profit and loss from other comprehensive income have
    # no `IS` section at all - every line, revenue included, sits under `CIS`.
    # 120240.KQ files this way, and reading only `IS` left its income statements
    # with nothing but net income, so all eleven years were dropped by the
    # required-field gate while its cash flow statements sailed through.
    if not out:
        out = _collect(rows, COMPREHENSIVE_INCOME, INCOME_ACCOUNTS, INCOME_NAME_FALLBACKS)
    else:
        for key, value in _collect(rows, COMPREHENSIVE_INCOME, INCOME_ACCOUNTS, INCOME_NAME_FALLBACKS).items():
            out.setdefault(key, value)

    # Korean filers usually report one "basic and diluted" EPS line.
    if "epsdiluted" not in out:
        for section in (INCOME_STATEMENT, COMPREHENSIVE_INCOME):
            basic = _section_amount(rows, section, BASIC_EPS_ACCOUNT)
            if basic is not None:
                out["epsdiluted"] = basic
                break

    # Net income and comprehensive income both live under ProfitLoss; if the
    # income statement didn't carry it, the CIS section will.
    if "netIncome" not in out:
        profit = _section_amount(rows, COMPREHENSIVE_INCOME, "ProfitLoss")
        if profit is not None:
            out["netIncome"] = profit

    # Never reported directly. Gross profit less operating income reproduces it
    # exactly - for JVM FY2024, 33,049,662,772, which is SG&A plus R&D to the won.
    if out.get("grossProfit") is not None and out.get("operatingIncome") is not None:
        out["operatingExpenses"] = out["grossProfit"] - out["operatingIncome"]

    if out.get("revenue"):
        for ratio_key, source in (
            ("grossProfitRatio", "grossProfit"),
            ("operatingIncomeRatio", "operatingIncome"),
            ("netIncomeRatio", "netIncome"),
            ("incomeBeforeTaxRatio", "incomeBeforeTax"),
        ):
            if out.get(source) is not None:
                out[ratio_key] = out[source] / out["revenue"]

    out["date"] = fiscal_date.isoformat()
    out["reportedCurrency"] = "KRW"
    # Absent from the statement entirely - supplied by stockTotqySttus. Without
    # it every income statement fails INCOME_STATEMENT_REQUIRED_FIELDS.
    out["weightedAverageShsOutDil"] = shares_outstanding
    return out


def to_balance_sheet(rows: list[dict], fiscal_date: Date) -> dict:
    out = _collect(rows, BALANCE_SHEET, BALANCE_ACCOUNTS, BALANCE_NAME_FALLBACKS)

    # FMP's `totalDebt` folds in capital lease obligations, and metrics.py's
    # `_total_debt` prefers it for exactly that reason, so match the definition
    # here rather than leaving the DCF bridge to guess.
    borrowings = [
        out.get("shortTermDebt"),
        out.get("longTermDebt"),
        out.get("capitalLeaseObligations"),
        out.pop("capitalLeaseObligationsNonCurrent", None),
    ]
    if any(value is not None for value in borrowings):
        out["totalDebt"] = sum(value or 0 for value in borrowings)
        if out.get("cashAndCashEquivalents") is not None:
            out["netDebt"] = out["totalDebt"] - out["cashAndCashEquivalents"]

    # Fold the separately-filed trade receivable line into the total.
    trade = out.pop("_tradeReceivables", None)
    if trade is not None:
        out["netReceivables"] = (out.get("netReceivables") or 0) + trade

    if out.get("goodwill") is not None or out.get("intangibleAssets") is not None:
        out["goodwillAndIntangibleAssets"] = (out.get("goodwill") or 0) + (out.get("intangibleAssets") or 0)

    # `derived_metrics.cash_per_share`, "Cash & Invest", "Net Cash per Share" and
    # both ex-cash ROCE variants read this, so it has to include term deposits
    # rather than cash alone.
    if out.get("cashAndCashEquivalents") is not None or out.get("shortTermInvestments") is not None:
        out["cashAndShortTermInvestments"] = (out.get("cashAndCashEquivalents") or 0) + (
            out.get("shortTermInvestments") or 0
        )

    if out.get("totalEquity") is None and out.get("totalStockholdersEquity") is not None:
        out["totalEquity"] = out["totalStockholdersEquity"] + (out.get("minorityInterest") or 0)

    # A filer with no subsidiaries has no "attributable to owners of parent"
    # line, because there are no non-controlling interests to separate out -
    # total equity IS shareholders' equity. Without this the balance sheet fails
    # BALANCE_SHEET_REQUIRED_FIELDS and is dropped whole. Separate-accounts (OFS)
    # filings are the common case, but consolidated ones can omit it too.
    if out.get("totalStockholdersEquity") is None and out.get("totalEquity") is not None:
        out["totalStockholdersEquity"] = out["totalEquity"] - (out.get("minorityInterest") or 0)

    out["date"] = fiscal_date.isoformat()
    out["reportedCurrency"] = "KRW"
    return out


def to_cash_flow_statement(rows: list[dict], fiscal_date: Date) -> dict:
    out = _collect(rows, CASH_FLOW, CASH_FLOW_ACCOUNTS, CASH_FLOW_NAME_FALLBACKS)

    # Reported as positive outflows across two lines; FMP's convention is a
    # single negative figure.
    purchases = [_section_amount(rows, CASH_FLOW, account) for account in CAPEX_ACCOUNTS]
    spent = [value for value in purchases if value is not None]
    if spent:
        out["capitalExpenditure"] = -sum(abs(value) for value in spent)

    if out.get("operatingCashFlow") is not None:
        out["netCashProvidedByOperatingActivities"] = out["operatingCashFlow"]
        # The DCF reads this. It stays computable without depreciation, which is
        # what keeps a DART-sourced company valuable despite that gap.
        out["freeCashFlow"] = out["operatingCashFlow"] + (out.get("capitalExpenditure") or 0)

    dividends = _dividends_paid(rows)
    if dividends is not None:
        out["dividendsPaid"] = dividends

    # `depreciationAndAmortization` is NOT mapped here, because it is not in this
    # statement to map: Korean filers roll it into the single 조정 ("adjustments")
    # line above rather than itemising it. It is published in the notes instead,
    # and `apply_depreciation` puts it on afterwards - see `dart_notes`.

    out["date"] = fiscal_date.isoformat()
    out["reportedCurrency"] = "KRW"
    return out


def apply_depreciation(payload: dict, depreciation: int | None) -> dict:
    """
    Add D&A - and, on an income statement, the EBITDA it unlocks - to a payload.

    Separate from `to_income_statement` / `to_cash_flow_statement` because those
    convert one filing's statement rows and this figure comes from a different
    document entirely. Mutates and returns the payload, so it composes onto
    either converter without either knowing about the notes.

    `None` leaves the payload untouched rather than writing zero: a company with
    no expenses-by-nature note has UNKNOWN depreciation, and zero would claim
    EBITDA equals EBIT - true for no one, and invisible once stored.

    EBITDA is operating income plus D&A, which is FMP's own definition on current
    data: across AAPL's last five annual filings `ebitda` equals
    `operatingIncome + depreciationAndAmortization` to the dollar, where the
    net-income route (NI + interest + tax + D&A) misses every year. Matching FMP
    matters more than picking a textbook variant, because these columns are
    screened and sorted against every FMP-sourced company in the database.
    """
    if depreciation is None:
        return payload

    payload["depreciationAndAmortization"] = depreciation
    operating_income = payload.get("operatingIncome")
    if operating_income is None:
        # A cash flow statement, or an income statement that lost its operating
        # income line. D&A stands on its own; EBITDA needs both.
        return payload

    payload["ebitda"] = operating_income + depreciation
    revenue = payload.get("revenue")
    if revenue:
        payload["ebitdaratio"] = payload["ebitda"] / revenue
    return payload


def apply_interest(payload: dict, interest: Interest | None) -> dict:
    """
    Add interest expense and income from the finance note to an income statement.

    Only where the statement didn't itemise them itself: a filer that prints
    이자비용 on the face of its income statement has already been mapped, and
    the face and the note are the same figure. None - a filing with no finance
    note, or a quarter, whose note is year-to-date like depreciation's - leaves
    the payload untouched, so interest is unknown rather than zero or the
    finance-cost total it used to be.
    """
    if interest is None:
        return payload
    if interest.expense is not None:
        payload.setdefault("interestExpense", interest.expense)
    if interest.income is not None:
        payload.setdefault("interestIncome", interest.income)
    return payload


def unmapped_accounts(rows: list[dict], section: str, accounts: dict, name_fallbacks: dict | None = None):
    """
    Accounts present in a filing that nothing maps, largest first.

    This is the other half of a reconciliation warning: knowing that 15bn of
    current assets is unaccounted for is only useful alongside the line that
    holds it. The largest unmapped figure is almost always the answer - it was
    `dart_ShortTermTradeReceivable` for 120240.KQ, found by hand before this
    existed.
    """
    found = []
    for row in rows:
        if row.get("sj_div") != section:
            continue
        amount = _amount(row)
        if amount in (None, 0):
            continue
        key = accounts.get(canonical_account(row.get("account_id")))
        if key is None and name_fallbacks:
            key = name_fallbacks.get(normalize_label(row.get("account_nm")))
        if key is None:
            found.append((row.get("account_id") or "", (row.get("account_nm") or "").strip(), amount))
    return sorted(found, key=lambda item: -abs(item[2]))


def unmapped_balance_accounts(rows: list[dict]):
    return unmapped_accounts(rows, BALANCE_SHEET, BALANCE_ACCOUNTS, BALANCE_NAME_FALLBACKS)


def unmapped_income_accounts(rows: list[dict]):
    return unmapped_accounts(rows, INCOME_STATEMENT, INCOME_ACCOUNTS, INCOME_NAME_FALLBACKS)
