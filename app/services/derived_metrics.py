"""
Computing `financial_metrics` from statements, for providers that don't serve them.

FMP ships ~60 precomputed ratios per fiscal date. DART ships filings and nothing
else, so for a DART-sourced company `financial_metrics` would be empty - and an
empty row there is not a cosmetic loss:

- `screener.py` INNER JOINs `financial_metrics`, so a company without it never
  appears in a screen at all.
- Consolidated analysis reads nine of its fields; without them 16 of the 54
  columns render "N/A", including Market Cap, PE, EV and every Limit Price row.

Every formula here was reverse-engineered against FMP's own output rather than
guessed, using 036540.KQ - a KOSDAQ company FMP *does* cover, with 14 years of
both statements and key-metrics. Each one below reproduced FMP's published value
for all 14 years unless its docstring says otherwise. Matching FMP's definitions
rather than picking textbook-correct ones is deliberate: these columns are
screened and sorted across the whole database, so a Korean company computed on a
different basis than every US company would quietly poison the comparison.

Two definitions worth knowing, because both look like bugs and neither is:

- `tangible_book_value_per_share` uses total assets - total liabilities, which
  INCLUDES minority interest, rather than `total_stockholders_equity`, which
  excludes it. FMP does the former; for 036540 the two differ by up to 25%.
- FMP's own `market_cap` is not consistently dated. Across 14 fiscal years it is
  the fiscal-year-end close in six, the next trading day's close in three, and
  reconciles to neither in the rest (those are the years the share count moved,
  which is what tells us FMP multiplies by shares actually outstanding rather
  than the weighted average diluted count on the income statement). We use one
  consistent rule instead - see `market_cap_from_price`.
"""

import logging
from datetime import date as Date

from app.models import BalanceSheet, CashFlowStatement, FinancialMetrics, IncomeStatement

logger = logging.getLogger(__name__)


def _div(numerator, denominator):
    """
    Ratio, or None if it isn't defined.

    Every field here is nullable and every consumer already renders None as
    "N/A", so a missing input or a zero denominator produces a blank cell rather
    than an exception that would fail the whole ingestion.
    """
    if numerator is None or denominator is None:
        return None
    try:
        numerator, denominator = float(numerator), float(denominator)
    except (TypeError, ValueError):
        return None
    if denominator == 0:
        return None
    return numerator / denominator


def _sub(*values):
    """Subtract the rest from the first, treating None as 0 - but None if the first is None."""
    if not values or values[0] is None:
        return None
    total = float(values[0])
    for value in values[1:]:
        total -= float(value or 0)
    return total


def _get(statement, field):
    if statement is None:
        return None
    return getattr(statement, field, None)


def market_cap_from_price(close_price: float | None, shares_outstanding: int | None) -> int | None:
    """
    Market capitalisation at a fiscal date.

    The caller supplies the close on the last trading day ON OR BEFORE the
    fiscal date - Korean fiscal years end 31 December, which is never a KRX
    trading day, so "the close on the fiscal date" does not exist and some rule
    is unavoidable. Looking backwards is the conservative one: it uses a price
    that had actually printed by the time the period closed, where looking
    forward would date the market cap after the period it describes.

    `shares_outstanding` should be shares ACTUALLY outstanding, not the income
    statement's weighted average diluted count. The two agree except in years
    with issuance, and using the weighted average there understates market cap.
    """
    if close_price is None or shares_outstanding is None or shares_outstanding <= 0:
        return None
    return int(round(float(close_price) * shares_outstanding))


def derive(
    company_id: int,
    period: str,
    fiscal_date: Date,
    income: IncomeStatement | None = None,
    balance: BalanceSheet | None = None,
    cash_flow: CashFlowStatement | None = None,
    market_cap: int | None = None,
) -> FinancialMetrics:
    """
    One `FinancialMetrics` row computed from the statements for a single fiscal date.

    Pure: no DB, no network, no clock. Fields that can't be computed from the
    inputs stay None, which is the same thing FMP does when it has no value.
    """
    revenue = _get(income, "revenue")
    net_income = _get(income, "net_income")
    operating_income = _get(income, "operating_income")
    ebitda = _get(income, "ebitda")
    interest_expense = _get(income, "interest_expense")
    shares = _get(income, "weighted_average_shs_out_dil")

    total_assets = _get(balance, "total_assets")
    total_liabilities = _get(balance, "total_liabilities")
    total_equity = _get(balance, "total_stockholders_equity")
    total_debt = _get(balance, "total_debt")
    net_debt = _get(balance, "net_debt")
    cash_equivalents = _get(balance, "cash_and_cash_equivalents")
    cash_and_sti = _get(balance, "cash_and_short_term_investments")
    current_assets = _get(balance, "total_current_assets")
    current_liabilities = _get(balance, "total_current_liabilities")
    goodwill_intangibles = _get(balance, "goodwill_and_intangible_assets")

    operating_cash_flow = _get(cash_flow, "operating_cash_flow")
    # FMP divides by the CASH FLOW statement's net income, not the income
    # statement's. The two differ in 5 of 036540's 14 years - consolidated vs
    # attributable-to-parent - and using the income statement's figure was off
    # by a factor of 9 in 2014. Falls back when no cash flow statement exists.
    cash_flow_net_income = _get(cash_flow, "net_income")
    free_cash_flow = _get(cash_flow, "free_cash_flow")
    dividends_paid = _get(cash_flow, "dividends_paid")
    stock_comp = _get(cash_flow, "stock_based_compensation")

    # FMP: marketCap + totalDebt - cashAndCashEquivalents. Equivalent to
    # marketCap + netDebt, which matched equally well; this form is used because
    # `net_debt` is the more often-null column of the two.
    enterprise_value = None
    if market_cap is not None and total_debt is not None:
        enterprise_value = market_cap + total_debt - (cash_equivalents or 0)
    elif market_cap is not None and net_debt is not None:
        enterprise_value = market_cap + net_debt

    # Includes minority interest, matching FMP - see the module docstring.
    tangible_asset_value = _sub(total_assets, total_liabilities, goodwill_intangibles)

    return FinancialMetrics(
        company_id=company_id,
        period=period,
        fiscal_date=fiscal_date,
        # --- The nine consolidated-analysis and screener read ---
        market_cap=market_cap,
        enterprise_value=int(enterprise_value) if enterprise_value is not None else None,
        pe_ratio=_div(market_cap, net_income),
        return_on_equity=_div(net_income, total_equity),
        return_on_tangible_assets=_div(net_income, _sub(total_assets, goodwill_intangibles)),
        tangible_book_value_per_share=_div(tangible_asset_value, shares),
        free_cash_flow_yield=_div(free_cash_flow, market_cap),
        debt_to_equity=_div(total_debt, total_equity),
        interest_coverage=_div(operating_income, interest_expense),
        # --- Confirmed against all 14 oracle years ---
        current_ratio=_div(current_assets, current_liabilities),
        debt_to_assets=_div(total_debt, total_assets),
        payout_ratio=_div(-dividends_paid if dividends_paid is not None else None, net_income),
        price_to_sales_ratio=_div(market_cap, revenue),
        pb_ratio=_div(market_cap, total_equity),
        ptb_ratio=_div(market_cap, total_equity),
        ev_to_sales=_div(enterprise_value, revenue),
        enterprise_value_over_ebitda=_div(enterprise_value, ebitda),
        ev_to_operating_cash_flow=_div(enterprise_value, operating_cash_flow),
        ev_to_free_cash_flow=_div(enterprise_value, free_cash_flow),
        earnings_yield=_div(net_income, market_cap),
        pocfratio=_div(market_cap, operating_cash_flow),
        pfcf_ratio=_div(market_cap, free_cash_flow),
        net_debt_to_ebitda=_div(net_debt, ebitda),
        intangibles_to_total_assets=_div(goodwill_intangibles or 0, total_assets),
        stock_based_compensation_to_revenue=_div(stock_comp or 0, revenue),
        research_and_ddevelopement_to_revenue=_div(_get(income, "research_and_development_expenses") or 0, revenue),
        sales_general_and_administrative_to_revenue=_div(
            _get(income, "selling_general_and_administrative_expenses") or 0, revenue
        ),
        working_capital=_int_or_none(_sub(current_assets, current_liabilities)),
        net_current_asset_value=_int_or_none(_sub(current_assets, total_liabilities)),
        tangible_asset_value=_int_or_none(tangible_asset_value),
        # --- Per-share family ---
        # These reproduced FMP in 11 of 14 years. The three misses are the years
        # 036540's share count moved, where FMP divides by shares outstanding and
        # we divide by the weighted average diluted count the income statement
        # actually carries. Ours is the internally consistent choice: every other
        # per-share figure in this app, including the DCF's value per share, uses
        # the same denominator.
        revenue_per_share=_div(revenue, shares),
        net_income_per_share=_div(net_income, shares),
        operating_cash_flow_per_share=_div(operating_cash_flow, shares),
        free_cash_flow_per_share=_div(free_cash_flow, shares),
        cash_per_share=_div(cash_and_sti, shares),
        shareholders_equity_per_share=_div(total_equity, shares),
        # Not a per-share figure - grouped here only because it shares the block.
        income_quality=_div(operating_cash_flow, cash_flow_net_income if cash_flow_net_income is not None else net_income),
    )


def _int_or_none(value):
    return int(value) if value is not None else None
