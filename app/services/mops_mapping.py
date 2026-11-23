"""
Turning one period's MOPS facts into the FMP-shaped dicts ingestion expects.

The input is `{canonical concept -> value}` for a single period, as
`mops_xbrl.parse` produces it - in NT$ units, signed as the statement prints
them (outflows negative). The output uses FMP's key names, quirks included, so
`fmp_parsing` and everything after it run unchanged, exactly as for DART.

Three things about Taiwanese filings this module exists to absorb:

1. TWO TAXONOMY VINTAGES with different names for the same line. Before 2019
   revenue is `tifrs-bsci-ci:OperatingRevenue` and operating income
   `tifrs-bsci-ci:NetOperatingIncomeLoss`; from 2019 they are `ifrs-full:Revenue`
   and `ifrs-full:ProfitLossFromOperatingActivities`. Every mapping below lists
   the newer name first and the older after it.

2. PARENTS AND THEIR CHILDREN BOTH TAGGED. Taiwan's statements print a subtotal
   and its breakdown with every line tagged - `LongtermBorrowings` above
   `LongtermBankLoans`, net receivables beside gross. Summing every matching
   concept would count those twice, so each field takes the FIRST candidate
   present, and only distinct lines are ever added together.

3. THE CASH FLOW STARTS FROM PROFIT BEFORE TAX. FMP's cash flow `netIncome` is
   net income, so it is read from the income statement's `ProfitLoss` - never
   from the cash flow's first line, which is 1,581M against QNAP's 1,352M of
   net income in FY2025. (This exact confusion was what made Yahoo report pre-tax
   profit as net income for Taiwan and Hong Kong.)

The `other*` fields are REMAINDERS - the subtotal less every component mapped
beside it - which is what FMP's own figures behave as. That keeps each
subtotal's parts summing to it, so ingest diagnostics' reconciliation passes by
construction, and a line nothing maps lands in `other` rather than vanishing.
"""

from datetime import date as Date

from app.services.dart_mapping import apply_depreciation
from app.services.mops_xbrl import canonical_concept

CURRENCY = "TWD"


def _c(*names: str) -> tuple[str, ...]:
    return tuple(canonical_concept(name) for name in names)


# --------------------------------------------------------------- income lines
REVENUE = _c("ifrs-full:Revenue", "tifrs-bsci-ci:OperatingRevenue")
COST_OF_REVENUE = _c("tifrs-bsci-ci:OperatingCosts", "ifrs-full:CostOfSales")
# Net of realised and unrealised profit on sales to associates (5950), which is
# the figure operating income is built from. The gross line (5900) is the fallback.
GROSS_PROFIT = _c(
    "ifrs-full:GrossProfit",
    "tifrs-bsci-ci:GrossProfitLossFromOperationsNet",
    "tifrs-bsci-ci:GrossProfitLossFromOperations",
)
SELLING = _c("ifrs-full:SellingExpense", "tifrs-bsci-ci:SellingExpenses")
ADMINISTRATIVE = _c("ifrs-full:AdministrativeExpense")
RESEARCH = _c("ifrs-full:ResearchAndDevelopmentExpense", "tifrs-bsci-ci:ResearchAndDevelopmentExpenses")
OPERATING_INCOME = _c("ifrs-full:ProfitLossFromOperatingActivities", "tifrs-bsci-ci:NetOperatingIncomeLoss")
INTEREST_INCOME = _c("ifrs-full:RevenueFromInterest", "tifrs-bsci-ci:InterestIncomeFromBankDeposits")
INTEREST_EXPENSE = _c("ifrs-full:FinanceCosts", "ifrs-full:InterestExpense")
NON_OPERATING = _c("tifrs-bsci-ci:NonoperatingIncomeAndExpenses")
PRETAX = _c("ifrs-full:ProfitLossBeforeTax")
TAX = _c("ifrs-full:IncomeTaxExpenseContinuingOperations")
# Attributable to the parent's owners, as FMP's `netIncome` is; consolidated
# profit only where a filer prints no attribution.
NET_INCOME = _c("ifrs-full:ProfitLossAttributableToOwnersOfParent", "ifrs-full:ProfitLoss")
CONSOLIDATED_PROFIT = _c("ifrs-full:ProfitLoss", "ifrs-full:ProfitLossAttributableToOwnersOfParent")
EPS_DILUTED = _c("ifrs-full:DilutedEarningsLossPerShare", "ifrs-full:BasicEarningsLossPerShare")

# ------------------------------------------------------------- balance lines
CASH = _c("ifrs-full:CashAndCashEquivalents")
# Distinct current holdings, summed. IFRS 9 names from 2018, IAS 39 before; a
# filer never carries both for one date. Other current financial assets (1476)
# are mostly time deposits beyond three months - for a cash-rich filer the same
# kind of money DART's 단기금융상품 is, and counted the same way.
SHORT_TERM_INVESTMENT_LINES = (
    _c(
        "ifrs-full:CurrentFinancialAssetsAtFairValueThroughProfitOrLoss",
        "tifrs-bsci-ci:CurrentFinancialAssetsAtFairvalueThroughProfitOrLoss",
    ),
    _c("ifrs-full:CurrentFinancialAssetsAtFairValueThroughOtherComprehensiveIncome"),
    _c("ifrs-full:CurrentFinancialAssetsAtAmortisedCost"),
    _c("tifrs-bsci-ci:CurrentAvailableForSaleFinancialAssets"),
    _c("tifrs-bsci-ci:CurrentHeldToMaturityFinancialAssets"),
    _c("tifrs-bsci-ci:CurrentBondInvestmentsWithoutActiveMarket"),
    _c("ifrs-full:OtherCurrentFinancialAssets"),
)
RECEIVABLE_LINES = (
    _c("tifrs-bsci-ci:NotesReceivableNet"),
    _c("tifrs-bsci-ci:NotesReceivableDueFromRelatedPartiesNet"),
    _c("tifrs-bsci-ci:AccountsReceivableNet"),
    _c("tifrs-bsci-ci:AccountsReceivableDuefromRelatedPartiesNet"),
    _c("ifrs-full:OtherCurrentReceivables", "tifrs-bsci-ci:OtherReceivables"),
    _c("tifrs-bsci-ci:OtherReceivablesDueFromRelatedParties"),
)
INVENTORY = _c("ifrs-full:Inventories")
CURRENT_ASSETS = _c("ifrs-full:CurrentAssets")
PPE = _c("ifrs-full:PropertyPlantAndEquipment")
GOODWILL = _c("ifrs-full:Goodwill")
GOODWILL_AND_INTANGIBLES = _c("ifrs-full:IntangibleAssetsAndGoodwill", "tifrs-bsci-ci:IntangibleAssets")
LONG_TERM_INVESTMENT_LINES = (
    _c(
        "ifrs-full:NoncurrentFinancialAssetsAtFairValueThroughProfitOrLoss",
        "tifrs-bsci-ci:NoncurrentFinancialAssetsAtFairValueThroughProfitOrLoss",
    ),
    _c("ifrs-full:NoncurrentFinancialAssetsAtFairValueThroughOtherComprehensiveIncome"),
    _c("ifrs-full:NoncurrentFinancialAssetsAtAmortisedCost"),
    _c("tifrs-bsci-ci:NoncurrentAvailableForSaleFinancialAssets"),
    _c("tifrs-bsci-ci:NoncurrentHeldToMaturityFinancialAssets"),
    _c("tifrs-bsci-ci:NoncurrentFinancialAssetsAtCost"),
    _c("tifrs-bsci-ci:NoncurrentBondInvestmentsWithoutActiveMarket"),
    _c("ifrs-full:InvestmentAccountedForUsingEquityMethod"),
)
TAX_ASSETS = _c("ifrs-full:DeferredTaxAssets")
NONCURRENT_ASSETS = _c("ifrs-full:NoncurrentAssets")
ASSETS = _c("ifrs-full:Assets")

PAYABLE_LINES = (
    _c("tifrs-bsci-ci:NotesPayable"),
    _c("tifrs-bsci-ci:NotesPayableToRelatedParties"),
    _c("ifrs-full:TradeAndOtherCurrentPayablesToTradeSuppliers", "tifrs-bsci-ci:AccountsPayable"),
    _c("ifrs-full:TradeAndOtherCurrentPayablesToRelatedParties", "tifrs-bsci-ci:AccountsPayableToRelatedParties"),
)
SHORT_TERM_DEBT_LINES = (
    _c("ifrs-full:ShorttermBorrowings"),
    # Commercial paper (短期應付票券), a large line for the conglomerates.
    _c(
        "ifrs-full:CurrentCommercialPapersIssuedAndCurrentPortionOfNoncurrentCommercialPapersIssued",
        "tifrs-bsci-ci:ShortTermNotesAndBillsPayable",
    ),
    # The parent line first: it holds the current portion of bonds AND of loans,
    # and the older filings also tag its loan-only child.
    _c("tifrs-bsci-ci:LongtermLiabilitiesCurrentPortion", "tifrs-bsci-ci:LongtermBorrowingsCurrentPortion"),
)
LONG_TERM_DEBT_LINES = (
    _c("ifrs-full:NoncurrentPortionOfNoncurrentBondsIssued", "tifrs-bsci-ci:BondsPayable"),
    _c("ifrs-full:LongtermBorrowings"),
)
CURRENT_LEASES = _c(
    "tifrs-bsci-ci:CurrentLeaseLiabilities", "ifrs-full:CurrentLeaseLiabilities", "ifrs-full:CurrentFinanceLeaseLiabilities"
)
NONCURRENT_LEASES = _c(
    "ifrs-full:NoncurrentFinanceLeaseLiabilities",
    "ifrs-full:NoncurrentLeaseLiabilities",
    "tifrs-bsci-ci:NoncurrentLeaseObligationsPayable",
)
TAX_PAYABLES = _c("ifrs-full:CurrentTaxLiabilities")
DEFERRED_REVENUE = _c("ifrs-full:CurrentContractLiabilities")
CURRENT_LIABILITIES = _c("ifrs-full:CurrentLiabilities")
DEFERRED_TAX_LIABILITIES = _c("ifrs-full:DeferredTaxLiabilities")
NONCURRENT_LIABILITIES = _c("ifrs-full:NoncurrentLiabilities")
LIABILITIES = _c("ifrs-full:Liabilities")

ISSUED_CAPITAL = _c("ifrs-full:IssuedCapital", "tifrs-bsci-ci:CapitalStock", "tifrs-bsci-ci:OrdinaryShare")
ORDINARY_SHARE_CAPITAL = _c("tifrs-bsci-ci:OrdinaryShare", "ifrs-full:IssuedCapital", "tifrs-bsci-ci:CapitalStock")
CAPITAL_SURPLUS = _c("ifrs-full:CapitalReserve", "tifrs-bsci-ci:CapitalSurplus")
RETAINED_EARNINGS = _c("ifrs-full:RetainedEarnings")
OTHER_EQUITY = _c("ifrs-full:OtherEquityInterest")
PARENT_EQUITY = _c("ifrs-full:EquityAttributableToOwnersOfParent")
MINORITY_INTEREST = _c("ifrs-full:NoncontrollingInterests")
EQUITY = _c("ifrs-full:Equity")
EQUITY_AND_LIABILITIES = _c("ifrs-full:EquityAndLiabilities")
# A count of shares, not an amount - the statement's own memo line.
TREASURY_SHARE_COUNT = _c("tifrs-bsci-ci:NumberOfSharesInEntityHeldByEntityAndByItsSubsidiaries")

# ----------------------------------------------------------- cash flow lines
DEPRECIATION_AND_AMORTISATION = _c("ifrs-full:AdjustmentsForDepreciationAndAmortisationExpense")
DEPRECIATION = _c("ifrs-full:AdjustmentsForDepreciationExpense", "tifrs-SCF:DepreciationExpense")
AMORTISATION = _c("ifrs-full:AdjustmentsForAmortisationExpense", "tifrs-SCF:AmortizationExpense")
OPERATING_CASH_FLOW = _c("ifrs-full:CashFlowsFromUsedInOperatingActivities")
PPE_PURCHASES = _c(
    "ifrs-full:PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
    "tifrs-SCF:AcquisitionOfPropertyPlantAndEquipment",
)
INTANGIBLE_PURCHASES = _c(
    "ifrs-full:PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities", "tifrs-SCF:AcquisitionOfIntangibleAssets"
)
INVESTING = _c("tifrs-SCF:NetCashFlowsFromUsedInInvestingActivities", "ifrs-full:CashFlowsFromUsedInInvestingActivities")
FINANCING = _c("tifrs-SCF:CashFlowsFromUsedInFinancingActivities", "ifrs-full:CashFlowsFromUsedInFinancingActivities")
DIVIDENDS_PAID = _c("ifrs-full:DividendsPaidClassifiedAsFinancingActivities", "tifrs-SCF:CashDividendsPaid")
SHARES_ISSUED = _c("ifrs-full:ProceedsFromIssuingShares")
SHARES_REPURCHASED = _c("tifrs-SCF:PaymentsToAcquireTreasuryShares", "ifrs-full:PaymentsToAcquireOrRedeemEntitysShares")
SHARE_BASED_PAYMENTS = _c("ifrs-full:AdjustmentsForSharebasedPayments", "tifrs-SCF:ShareBasedPayments")
WORKING_CAPITAL = _c("tifrs-SCF:ChangesInOperatingAssetsAndLiabilities")
FOREX = _c("ifrs-full:EffectOfExchangeRateChangesOnCashAndCashEquivalents")
NET_CHANGE_IN_CASH = _c("ifrs-full:IncreaseDecreaseInCashAndCashEquivalents")


def first(facts: dict[str, float], candidates: tuple[str, ...]) -> float | None:
    """The first candidate the filing tags - a line and its own breakdown are never both read."""
    for concept in candidates:
        value = facts.get(concept)
        if value is not None:
            return value
    return None


def total(facts: dict[str, float], lines) -> float | None:
    """Distinct lines added together; None when the filing carries none of them."""
    values = [first(facts, candidates) for candidates in lines]
    present = [value for value in values if value is not None]
    return sum(present) if present else None


def _int(value: float | None) -> int | None:
    return None if value is None else int(round(value))


def _eps(value: float | None) -> float | None:
    """
    EPS to the cent, as filed. A derived quarter's EPS is a difference of two
    filed ones (Q4 is the year's less nine months', which is how Taiwan itself
    reports it), and float subtraction leaves 5.669999999999998 for 5.67.
    """
    return None if value is None else round(value, 2)


def _remainder(subtotal: int | None, *parts: int | None) -> int | None:
    if subtotal is None:
        return None
    return subtotal - sum(part or 0 for part in parts)


def depreciation_and_amortisation(facts: dict[str, float]) -> int | None:
    """
    D&A from the cash flow statement, which Taiwanese filers ITEMISE - unlike
    DART, where it has to be dug out of the notes. A combined line wins where a
    filer prints one; otherwise depreciation and amortisation are added.
    """
    combined = first(facts, DEPRECIATION_AND_AMORTISATION)
    if combined is not None:
        return _int(combined)
    parts = [first(facts, DEPRECIATION), first(facts, AMORTISATION)]
    present = [value for value in parts if value is not None]
    return _int(sum(present)) if present else None


def shares_outstanding(balance_facts: dict[str, float] | None, par_value: float | None) -> int | None:
    """
    Ordinary shares outstanding at a balance-sheet date.

    The statements carry share CAPITAL in NT$, not a count, so the count is the
    capital over the par value - NT$10 for almost every Taiwanese company -
    less the treasury shares the balance sheet's memo line counts.

    A period-end count, as DART's is, and deliberately not the weighted average
    behind EPS: QNAP cut its capital from 1,390,860k to 300,051k NT$ during 2024,
    so its FY2024 EPS rests on ~67.6M weighted shares while 30.0M were
    outstanding at the year end that market cap is measured on.
    """
    if not balance_facts or not par_value:
        return None
    capital = first(balance_facts, ORDINARY_SHARE_CAPITAL)
    if not capital:
        return None
    treasury = first(balance_facts, TREASURY_SHARE_COUNT) or 0
    count = capital / par_value - treasury
    return int(round(count)) if count > 0 else None


def to_income_statement(
    facts: dict[str, float], fiscal_date: Date, shares: int | None, depreciation: int | None
) -> dict:
    out: dict = {}
    revenue = _int(first(facts, REVENUE))
    cost = _int(first(facts, COST_OF_REVENUE))
    gross = _int(first(facts, GROSS_PROFIT))
    if gross is None and revenue is not None and cost is not None:
        gross = revenue - cost
    operating_income = _int(first(facts, OPERATING_INCOME))

    selling, administrative = _int(first(facts, SELLING)), _int(first(facts, ADMINISTRATIVE))
    out.update(
        revenue=revenue,
        costOfRevenue=cost,
        grossProfit=gross,
        operatingIncome=operating_income,
        sellingAndMarketingExpenses=selling,
        generalAndAdministrativeExpenses=administrative,
        researchAndDevelopmentExpenses=_int(first(facts, RESEARCH)),
        interestIncome=_int(first(facts, INTEREST_INCOME)),
        interestExpense=_int(first(facts, INTEREST_EXPENSE)),
        totalOtherIncomeExpensesNet=_int(first(facts, NON_OPERATING)),
        incomeBeforeTax=_int(first(facts, PRETAX)),
        incomeTaxExpense=_int(first(facts, TAX)),
        netIncome=_int(first(facts, NET_INCOME)),
        epsdiluted=_eps(first(facts, EPS_DILUTED)),
    )
    if selling is not None or administrative is not None:
        out["sellingGeneralAndAdministrativeExpenses"] = (selling or 0) + (administrative or 0)

    # Gross profit less operating income, as for DART: Taiwan prints "other
    # operating income and expenses" (6500) between operating expenses and
    # operating income, so the printed 6000 line would break the identity
    # operating income = gross profit - operating expenses that FMP's figures keep.
    if gross is not None and operating_income is not None:
        out["operatingExpenses"] = gross - operating_income
        if cost is not None:
            out["costAndExpenses"] = cost + out["operatingExpenses"]

    if revenue:
        for ratio_key, source in (
            ("grossProfitRatio", "grossProfit"),
            ("operatingIncomeRatio", "operatingIncome"),
            ("netIncomeRatio", "netIncome"),
            ("incomeBeforeTaxRatio", "incomeBeforeTax"),
        ):
            if out.get(source) is not None:
                out[ratio_key] = out[source] / revenue

    out = {key: value for key, value in out.items() if value is not None}
    out["date"] = fiscal_date.isoformat()
    out["reportedCurrency"] = CURRENCY
    out["weightedAverageShsOutDil"] = shares
    return apply_depreciation(out, depreciation)


def to_balance_sheet(facts: dict[str, float], fiscal_date: Date) -> dict:
    cash = _int(first(facts, CASH))
    short_term = _int(total(facts, SHORT_TERM_INVESTMENT_LINES))
    receivables = _int(total(facts, RECEIVABLE_LINES))
    inventory = _int(first(facts, INVENTORY))
    current_assets = _int(first(facts, CURRENT_ASSETS))

    ppe = _int(first(facts, PPE))
    goodwill = _int(first(facts, GOODWILL))
    goodwill_and_intangibles = _int(first(facts, GOODWILL_AND_INTANGIBLES))
    long_term = _int(total(facts, LONG_TERM_INVESTMENT_LINES))
    tax_assets = _int(first(facts, TAX_ASSETS))
    noncurrent_assets = _int(first(facts, NONCURRENT_ASSETS))

    payables = _int(total(facts, PAYABLE_LINES))
    short_term_debt = _int(total(facts, SHORT_TERM_DEBT_LINES))
    long_term_debt = _int(total(facts, LONG_TERM_DEBT_LINES))
    current_leases = _int(first(facts, CURRENT_LEASES))
    noncurrent_leases = _int(first(facts, NONCURRENT_LEASES))
    tax_payables = _int(first(facts, TAX_PAYABLES))
    deferred_revenue = _int(first(facts, DEFERRED_REVENUE))
    current_liabilities = _int(first(facts, CURRENT_LIABILITIES))
    deferred_tax = _int(first(facts, DEFERRED_TAX_LIABILITIES))
    noncurrent_liabilities = _int(first(facts, NONCURRENT_LIABILITIES))

    parent_equity = _int(first(facts, PARENT_EQUITY))
    minority = _int(first(facts, MINORITY_INTEREST))
    equity = _int(first(facts, EQUITY))
    if equity is None and parent_equity is not None:
        equity = parent_equity + (minority or 0)
    # A filer with no subsidiaries has no attributable line: all equity is the
    # shareholders'. Without this the statement fails the required-field gate.
    if parent_equity is None and equity is not None:
        parent_equity = equity - (minority or 0)

    cash_and_short_term = None
    if cash is not None or short_term is not None:
        cash_and_short_term = (cash or 0) + (short_term or 0)

    intangibles = None
    if goodwill_and_intangibles is not None:
        intangibles = goodwill_and_intangibles - (goodwill or 0)

    out = {
        "cashAndCashEquivalents": cash,
        "shortTermInvestments": short_term,
        "cashAndShortTermInvestments": cash_and_short_term,
        "netReceivables": receivables,
        "inventory": inventory,
        "otherCurrentAssets": _remainder(current_assets, cash_and_short_term, receivables, inventory),
        "totalCurrentAssets": current_assets,
        "propertyPlantEquipmentNet": ppe,
        "goodwill": goodwill,
        "intangibleAssets": intangibles,
        "goodwillAndIntangibleAssets": goodwill_and_intangibles,
        "longTermInvestments": long_term,
        "taxAssets": tax_assets,
        "otherNonCurrentAssets": _remainder(noncurrent_assets, ppe, goodwill_and_intangibles, long_term, tax_assets),
        "totalNonCurrentAssets": noncurrent_assets,
        "totalAssets": _int(first(facts, ASSETS)),
        "accountPayables": payables,
        "shortTermDebt": short_term_debt,
        "taxPayables": tax_payables,
        "deferredRevenue": deferred_revenue,
        "capitalLeaseObligations": current_leases,
        "otherCurrentLiabilities": _remainder(
            current_liabilities, payables, short_term_debt, tax_payables, deferred_revenue, current_leases
        ),
        "totalCurrentLiabilities": current_liabilities,
        "longTermDebt": long_term_debt,
        "deferredTaxLiabilitiesNonCurrent": deferred_tax,
        "otherNonCurrentLiabilities": _remainder(noncurrent_liabilities, long_term_debt, noncurrent_leases, deferred_tax),
        "totalNonCurrentLiabilities": noncurrent_liabilities,
        "totalLiabilities": _int(first(facts, LIABILITIES)),
        "commonStock": _int(first(facts, ISSUED_CAPITAL)),
        "othertotalStockholdersEquity": _int(first(facts, CAPITAL_SURPLUS)),
        "retainedEarnings": _int(first(facts, RETAINED_EARNINGS)),
        "accumulatedOtherComprehensiveIncomeLoss": _int(first(facts, OTHER_EQUITY)),
        "totalStockholdersEquity": parent_equity,
        "minorityInterest": minority,
        "totalEquity": equity,
        "totalLiabilitiesAndStockholdersEquity": _int(first(facts, EQUITY_AND_LIABILITIES)),
        "totalLiabilitiesAndTotalEquity": _int(first(facts, EQUITY_AND_LIABILITIES)),
    }

    # FMP's totalDebt folds in leases, and metrics prefer it for that reason -
    # the same definition DART's adapter uses.
    borrowings = [short_term_debt, long_term_debt, current_leases, noncurrent_leases]
    if any(value is not None for value in borrowings):
        out["totalDebt"] = sum(value or 0 for value in borrowings)
        if cash is not None:
            out["netDebt"] = out["totalDebt"] - cash

    out = {key: value for key, value in out.items() if value is not None}
    out["date"] = fiscal_date.isoformat()
    out["reportedCurrency"] = CURRENCY
    return out


def to_cash_flow_statement(
    facts: dict[str, float],
    fiscal_date: Date,
    depreciation: int | None,
    cash_at_beginning: int | None = None,
    cash_at_end: int | None = None,
) -> dict:
    """
    Opening and closing cash come from the BALANCE SHEETS either side, not from
    the cash flow's own two lines: those are tagged at the period-end instant
    even for the opening balance, and a derived quarter has no lines of its own.
    """
    operating = _int(first(facts, OPERATING_CASH_FLOW))
    ppe_purchases = first(facts, PPE_PURCHASES)
    intangible_purchases = first(facts, INTANGIBLE_PURCHASES)
    spent = [abs(value) for value in (ppe_purchases, intangible_purchases) if value is not None]
    capex = -_int(sum(spent)) if spent else None

    dividends = first(facts, DIVIDENDS_PAID)
    repurchased = first(facts, SHARES_REPURCHASED)

    out = {
        "netIncome": _int(first(facts, CONSOLIDATED_PROFIT)),
        "operatingCashFlow": operating,
        "netCashProvidedByOperatingActivities": operating,
        "capitalExpenditure": capex,
        "investmentsInPropertyPlantAndEquipment": None if ppe_purchases is None else -_int(abs(ppe_purchases)),
        "netCashUsedForInvestingActivites": _int(first(facts, INVESTING)),
        "netCashUsedProvidedByFinancingActivities": _int(first(facts, FINANCING)),
        "dividendsPaid": None if dividends is None else -_int(abs(dividends)),
        "commonStockIssued": _int(first(facts, SHARES_ISSUED)),
        "commonStockRepurchased": None if repurchased is None else -_int(abs(repurchased)),
        "stockBasedCompensation": _int(first(facts, SHARE_BASED_PAYMENTS)),
        "changeInWorkingCapital": _int(first(facts, WORKING_CAPITAL)),
        "effectOfForexChangesOnCash": _int(first(facts, FOREX)),
        "netChangeInCash": _int(first(facts, NET_CHANGE_IN_CASH)),
        "cashAtBeginningOfPeriod": cash_at_beginning,
        "cashAtEndOfPeriod": cash_at_end,
    }
    if operating is not None:
        out["freeCashFlow"] = operating + (capex or 0)

    out = {key: value for key, value in out.items() if value is not None}
    out["date"] = fiscal_date.isoformat()
    out["reportedCurrency"] = CURRENCY
    return apply_depreciation(out, depreciation)
