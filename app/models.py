"""
Plain, immutable value objects mirroring the 5 database tables (see
app/db/tables.py). Pure data - no SQL, no FMP-parsing concerns. Persistence
lives in app/db/repositories/, FMP response parsing lives in
app/services/fmp_schemas.py. Keeping those three concerns in three different
places (instead of one dataclass per table each carrying insert/fetch SQL
*and* required-field lists, as the old models/*.py did) is what lets each be
tested independently.
"""

from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True, slots=True)
class Company:
    name: str
    ticker: str
    stock_exchange: str
    stock_exchange_short_name: str
    market_cap: int | None = None
    currency: str | None = None
    industry: str | None = None
    description: str | None = None
    full_time_employees: int | None = None
    seen: bool | None = None
    data_source: str = "fmp"
    created: datetime | None = None
    id: int | None = None


@dataclass(frozen=True, slots=True)
class IncomeStatement:
    company_id: int
    currency: str
    period: str
    fiscal_date: date
    revenue: int
    cost_of_revenue: int
    gross_profit: int
    gross_profit_ratio: float
    operating_expenses: int
    operating_income: int
    net_income: int
    eps_diluted: float
    weighted_average_shs_out_dil: int
    research_and_development_expenses: int | None = None
    general_and_administrative_expenses: int | None = None
    selling_and_marketing_expenses: int | None = None
    selling_general_and_administrative_expenses: int | None = None
    other_expenses: int | None = None
    cost_and_expenses: int | None = None
    interest_income: int | None = None
    interest_expense: int | None = None
    depreciation_and_amortization: int | None = None
    ebitda: int | None = None
    ebitda_ratio: float | None = None
    operating_income_ratio: float | None = None
    total_other_income_expenses_net: int | None = None
    income_before_tax: int | None = None
    income_before_tax_ratio: float | None = None
    income_tax_expense: int | None = None
    net_income_ratio: float | None = None
    owners_earnings: int | None = None
    growth_capex: int | None = None
    maintenance_capex: int | None = None
    owners_earnings_per_share: float | None = None
    created: datetime | None = None
    id: int | None = None


@dataclass(frozen=True, slots=True)
class BalanceSheet:
    company_id: int
    currency: str
    period: str
    fiscal_date: date
    total_current_assets: int
    property_plant_equipment_net: int
    total_non_current_assets: int
    total_assets: int
    total_current_liabilities: int
    total_liabilities: int
    common_stock: int
    total_stockholders_equity: int
    wacc: float | None = None
    cash_and_cash_equivalents: int | None = None
    short_term_investments: int | None = None
    cash_and_short_term_investments: int | None = None
    net_receivables: int | None = None
    inventory: int | None = None
    other_current_assets: int | None = None
    goodwill: int | None = None
    intangible_assets: int | None = None
    goodwill_and_intangible_assets: int | None = None
    long_term_investments: int | None = None
    tax_assets: int | None = None
    other_non_current_assets: int | None = None
    other_assets: int | None = None
    account_payables: int | None = None
    short_term_debt: int | None = None
    tax_payables: int | None = None
    deferred_revenue: int | None = None
    other_current_liabilities: int | None = None
    long_term_debt: int | None = None
    deferred_revenue_non_current: int | None = None
    deferred_tax_liabilities_non_current: int | None = None
    other_non_current_liabilities: int | None = None
    total_non_current_liabilities: int | None = None
    other_liabilities: int | None = None
    capital_lease_obligations: int | None = None
    preferred_stock: int | None = None
    retained_earnings: int | None = None
    accumulated_other_comprehensive_income_loss: int | None = None
    othertotal_stockholders_equity: int | None = None
    total_equity: int | None = None
    total_liabilities_and_stockholders_equity: int | None = None
    minority_interest: int | None = None
    total_liabilities_and_total_equity: int | None = None
    total_investments: int | None = None
    total_debt: int | None = None
    net_debt: int | None = None
    created: datetime | None = None
    id: int | None = None


@dataclass(frozen=True, slots=True)
class CashFlowStatement:
    company_id: int
    currency: str
    period: str
    fiscal_date: date
    net_income: int
    depreciation_and_amortization: int
    operating_cash_flow: int | None = None
    capital_expenditure: int | None = None
    free_cash_flow: int | None = None
    deferred_income_tax: int | None = None
    stock_based_compensation: int | None = None
    change_in_working_capital: int | None = None
    accounts_receivables: int | None = None
    inventory: int | None = None
    accounts_payables: int | None = None
    other_working_capital: int | None = None
    other_non_cash_items: int | None = None
    net_cash_provided_by_operating_activities: int | None = None
    investments_in_property_plant_and_equipment: int | None = None
    acquisitions_net: int | None = None
    purchases_of_investments: int | None = None
    sales_maturities_of_investments: int | None = None
    other_investing_activites: int | None = None
    net_cash_used_for_investing_activites: int | None = None
    debt_repayment: int | None = None
    common_stock_issued: int | None = None
    common_stock_repurchased: int | None = None
    dividends_paid: int | None = None
    other_financing_activites: int | None = None
    net_cash_used_provided_by_financing_activities: int | None = None
    effect_of_forex_changes_on_cash: int | None = None
    net_change_in_cash: int | None = None
    cash_at_end_of_period: int | None = None
    cash_at_beginning_of_period: int | None = None
    created: datetime | None = None
    id: int | None = None


@dataclass(frozen=True, slots=True)
class FinancialMetrics:
    company_id: int
    period: str
    fiscal_date: date
    revenue_per_share: float | None = None
    net_income_per_share: float | None = None
    operating_cash_flow_per_share: float | None = None
    free_cash_flow_per_share: float | None = None
    cash_per_share: float | None = None
    book_value_per_share: float | None = None
    tangible_book_value_per_share: float | None = None
    shareholders_equity_per_share: float | None = None
    interest_debt_per_share: float | None = None
    market_cap: int | None = None
    enterprise_value: int | None = None
    pe_ratio: float | None = None
    price_to_sales_ratio: float | None = None
    pocfratio: float | None = None
    pfcf_ratio: float | None = None
    pb_ratio: float | None = None
    ptb_ratio: float | None = None
    ev_to_sales: float | None = None
    enterprise_value_over_ebitda: float | None = None
    ev_to_operating_cash_flow: float | None = None
    ev_to_free_cash_flow: float | None = None
    earnings_yield: float | None = None
    free_cash_flow_yield: float | None = None
    debt_to_equity: float | None = None
    debt_to_assets: float | None = None
    net_debt_to_ebitda: float | None = None
    current_ratio: float | None = None
    interest_coverage: float | None = None
    income_quality: float | None = None
    dividend_yield: float | None = None
    payout_ratio: float | None = None
    sales_general_and_administrative_to_revenue: float | None = None
    research_and_ddevelopement_to_revenue: float | None = None
    intangibles_to_total_assets: float | None = None
    capex_to_operating_cash_flow: float | None = None
    capex_to_revenue: float | None = None
    capex_to_depreciation: float | None = None
    stock_based_compensation_to_revenue: float | None = None
    graham_number: float | None = None
    return_on_capital_employed: float | None = None
    return_on_invested_capital: float | None = None
    return_on_tangible_assets: float | None = None
    return_on_equity: float | None = None
    graham_net_net: float | None = None
    working_capital: int | None = None
    tangible_asset_value: int | None = None
    net_current_asset_value: int | None = None
    invested_capital: int | None = None
    average_receivables: int | None = None
    average_payables: int | None = None
    average_inventory: int | None = None
    days_sales_outstanding: float | None = None
    days_payables_outstanding: float | None = None
    days_of_inventory_on_hand: float | None = None
    receivables_turnover: int | None = None
    payables_turnover: int | None = None
    inventory_turnover: int | None = None
    capex_per_share: float | None = None
    created: datetime | None = None
    id: int | None = None


@dataclass(frozen=True, slots=True)
class PortfolioHolding:
    """
    One LOT you own, not one position: two purchases of the same ticker are two
    of these, and the portfolio page totals them. Merging at entry would discard
    the purchase dates.

    `average_purchase_price` is in the security's own trading currency - the
    currency you actually paid in - and is never converted for storage. Only the
    gain is expressed in USD, and only for display.
    """

    ticker: str
    purchase_date: date
    average_purchase_price: float
    shares: float
    # USD per 1 unit of the security's currency ON `purchase_date`. None until a
    # refresh has looked it up, or when no rate could be found for that date.
    purchase_usd_rate: float | None = None
    created: datetime | None = None
    id: int | None = None


@dataclass(frozen=True, slots=True)
class PortfolioQuote:
    """
    Cached market data for one ticker, shared by every lot of it.

    Every field but `ticker` and `fetched_at` is optional, because a refresh
    that fails is still worth recording: the row keeps `error` and the previous
    values, so the page can say when it last had good data instead of silently
    showing a stale number as current.
    """

    ticker: str
    fetched_at: datetime
    name: str | None = None
    currency: str | None = None
    last_close: float | None = None
    last_close_date: date | None = None
    usd_rate: float | None = None
    next_dividend_date: date | None = None
    last_dividend_date: date | None = None
    # Per share, own currency, trailing 365 days. None = never paid a dividend;
    # 0 = has paid before, but nothing in the last year.
    dividend_ttm: float | None = None
    dividend_ttm_payments: int = 0
    next_dividend_amount: float | None = None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class DividendPayment:
    """
    One dividend, per share, in the security's own currency.

    `ex_date` is what decides entitlement: a lot receives this payment only if
    it was bought BEFORE this date. `usd_rate` is the rate on that day, so the
    income converts at the rate it was actually worth.
    """

    ticker: str
    ex_date: date
    amount: float
    usd_rate: float | None = None


@dataclass(frozen=True, slots=True)
class LotSale:
    """
    Shares sold out of one lot.

    `price` is per share in the security's own currency - the same units as the
    lot's purchase price, so realised gain is a direct subtraction. `usd_rate`
    is the rate on `sold_on`, so proceeds convert at what they were worth when
    received rather than at today's rate.
    """

    holding_id: int
    sold_on: date
    shares: float
    price: float
    usd_rate: float | None = None
    created: datetime | None = None
    id: int | None = None

    @property
    def proceeds(self) -> float:
        """In the security's own currency."""
        return self.shares * self.price


# How far along each part of the analysis framework is - a question, a heading,
# a section - marked beside it on the pages that show it.
#
# A question on the TEMPLATE is complete once it has a prompt: writing the
# prompts is the work done there. A question on a BUSINESS ANALYSIS is complete
# once it has an answer as well - answering is the work done there, and its
# prompts mostly arrive ready, copied from the template. So it is empty until it
# is answered, whether or not it has a prompt, and in progress while it has an
# answer but no prompt.
#
# Anything with parts under it is complete once all of them are, empty while
# none has been started - as is anything with no parts at all - and in progress
# in between. static/js/completion.js works out the same again on a section
# page, as it is edited.
COMPLETE = "complete"
IN_PROGRESS = "in-progress"
EMPTY = "empty"


def _completion(parts) -> str:
    statuses = list(parts)
    if statuses and all(status == COMPLETE for status in statuses):
        return COMPLETE
    if all(status == EMPTY for status in statuses):
        return EMPTY
    return IN_PROGRESS


@dataclass(frozen=True, slots=True)
class FrameworkQuestion:
    """A question or task under one heading of the analysis framework."""

    heading_id: int
    text: str
    position: int
    # The question put the way an AI model should be asked it. Saved on the
    # template's questions as well as an analysis's, and copied with them.
    prompt: str | None = None
    # Only ever on a business analysis's questions: the template's answer boxes
    # are not saved.
    answer: str | None = None
    # When it was marked to monitor, and None while it is not - also only ever
    # on a business analysis's questions.
    monitored_at: datetime | None = None
    created: datetime | None = None
    id: int | None = None
    # Not a column: whether the question is a business analysis's, whose
    # completion needs an answer too. Filled in when the framework is read.
    in_analysis: bool = False

    @property
    def completion(self) -> str:
        if not self.in_analysis:
            return COMPLETE if self.prompt else EMPTY
        if not self.answer:
            return EMPTY
        return COMPLETE if self.prompt else IN_PROGRESS


@dataclass(frozen=True, slots=True)
class FrameworkHeading:
    """One heading within a framework section, grouping some of its questions."""

    section_id: int
    title: str
    position: int
    created: datetime | None = None
    id: int | None = None
    # Not a column: filled in, in order, when the framework is read as a whole.
    questions: tuple[FrameworkQuestion, ...] = ()

    @property
    def completion(self) -> str:
        return _completion(question.completion for question in self.questions)


@dataclass(frozen=True, slots=True)
class FrameworkSection:
    """
    One section of the analysis framework, such as Business Economics - the
    template's when `analysis_id` is None, otherwise that business analysis's
    own copy.
    """

    title: str
    position: int
    description: str | None = None
    analysis_id: int | None = None
    created: datetime | None = None
    id: int | None = None
    # Not a column: filled in, in order, when the framework is read as a whole.
    headings: tuple[FrameworkHeading, ...] = ()

    @property
    def question_count(self) -> int:
        return sum(len(heading.questions) for heading in self.headings)

    @property
    def answered_count(self) -> int:
        return sum(1 for heading in self.headings for question in heading.questions if question.answer)

    @property
    def completion(self) -> str:
        return _completion(heading.completion for heading in self.headings)


# ------------------------------------------------------------------- verdicts
#
# Where a business ends up once it has been put through the framework (see
# migrations/011). Two rejections and one acceptance, which is the whole of it:
# either something stops you investing, or the business is worth owning and
# gets a thesis written for it.
#
# The strings are stored, so they are not renamed lightly. What each one is
# CALLED on a page is in the `verdict_badge` macro (templates/_macros.html).
RED_FLAGS = "red_flags"
FAILS_PARAMETERS = "fails_parameters"
GOOD_BUSINESS = "good_business"

VERDICTS = (RED_FLAGS, FAILS_PARAMETERS, GOOD_BUSINESS)
REJECTIONS = (RED_FLAGS, FAILS_PARAMETERS)


@dataclass(frozen=True, slots=True)
class Analysis:
    """
    One business's analysis: the company, and - in the framework tables, under
    this id - its own copy of the framework, answered.

    `ticker` is None for a company that could not be found and was entered by
    name alone.
    """

    company_name: str
    ticker: str | None = None
    # The verdict, and when it was last set: one of VERDICTS, or None while
    # the analysis is still being worked through.
    verdict: str | None = None
    decided_at: datetime | None = None
    # Why it was rejected. Kept when the verdict changes, so a business picked
    # up again still says why it was put down.
    reason: str | None = None
    # The case for owning it: explained like you are five, and in full. Kept
    # the same way.
    thesis_eli5: str | None = None
    thesis: str | None = None
    # The price worth paying, in the major unit of the currency the stock
    # trades in. Whether today's price is under it is not stored: the last
    # close decides that, and it moves every day.
    buy_below: float | None = None
    created: datetime | None = None
    id: int | None = None
    # Not columns: counted when the analyses are listed.
    question_count: int = 0
    answered_count: int = 0
    monitored_count: int = 0

    @property
    def rejected(self) -> bool:
        """Decided against: the reason is what the page shows, not the thesis."""
        return self.verdict in REJECTIONS

    @property
    def good_business(self) -> bool:
        """Worth owning, and so worth a thesis and a price to pay."""
        return self.verdict == GOOD_BUSINESS
