"""
The company screener query.

A port of the old app.py's `filter_companies`, rebuilt on SQLAlchemy Core's
expression API. Same filter semantics and same computed columns; what changed
is how the SQL is assembled - every filter is a bound-parameter expression
appended to a conditions list, so no user input is ever formatted into a SQL
string (the old version built its WHERE clause and ORDER BY by string
concatenation).

Each row is a company's LATEST fiscal date for the chosen period, joined
across income statement + balance sheet + financial metrics, plus four
derived columns (ROCE, EV/OI, net profit margin, 5-year share buyback CAGR).
"""

from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from app.db.tables import balance_sheets as bs
from app.db.tables import companies as c
from app.db.tables import financial_metrics as fm
from app.db.tables import income_statements as i

# Sortable columns, mapped to the expression they sort by. Keys are the only
# values the `sort_by` request parameter may take (anything else falls back to
# ticker), which is what keeps ORDER BY injection-proof without string checks.
SORT_COLUMNS = {
    "ticker": lambda cols: c.c.ticker,
    "name": lambda cols: c.c.name,
    "fiscal_date": lambda cols: i.c.fiscal_date,
    "pe_ratio": lambda cols: fm.c.pe_ratio,
    "ev_oi": lambda cols: cols["ev_oi"],
    "market_cap": lambda cols: fm.c.market_cap,
    "roce": lambda cols: cols["roce"],
    "net_profit_margin": lambda cols: cols["net_profit_margin"],
    "shares_buyback_cagr_5y": lambda cols: cols["shares_buyback_cagr_5y"],
    "revenue": lambda cols: i.c.revenue,
    "operating_income": lambda cols: i.c.operating_income,
}

# Sorts where NULL should land last rather than first (MySQL sorts NULL first
# ascending). Applied via a leading `<expr> IS NULL` sort key.
NULLABLE_SORTS = {"pe_ratio", "ev_oi", "roce", "net_profit_margin", "shares_buyback_cagr_5y", "market_cap"}

_DAYS_MIN_5Y = 365 * 4.5
_DAYS_MAX_5Y = 365 * 5.5


@dataclass
class ScreenerFilters:
    period: str = "annual"
    exclude_seen: bool = True
    fiscal_year_min: int | None = None
    fiscal_year_max: int | None = None
    pe_ratio_min: float | None = None
    pe_ratio_max: float | None = None
    ev_oi_min: float | None = None
    ev_oi_max: float | None = None
    market_cap_min: int | None = None
    market_cap_max: int | None = None
    roce_min: float | None = None
    roce_max: float | None = None
    net_profit_margin_min: float | None = None
    net_profit_margin_max: float | None = None
    stock_exchanges: list[str] = field(default_factory=list)
    market_cap_less_than_cash: str | None = None  # 'true' | 'false' | None
    market_cap_less_than_net_cash: str | None = None  # 'true' | 'false' | None
    tangible_book_greater_than_price: bool = False
    operating_income_greater_than_market_cap: bool = False
    market_cap_less_than_working_capital: bool = False
    shares_dropping_cagr_5pct: bool = False
    sort_by: str = "ticker"
    sort_order: str = "asc"


def parse_exchanges(raw: str | None) -> list[str]:
    """'NASDAQ, NYSE; LSE' -> ['NASDAQ', 'NYSE', 'LSE'] (order preserved, deduped)."""
    if not raw:
        return []
    seen, result = set(), []
    for part in raw.replace(";", ",").split(","):
        value = part.strip()
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _latest_fiscal_dates(period: str):
    """Each company's most recent fiscal date for this period."""
    return (
        sa.select(
            i.c.company_id.label("company_id"),
            sa.func.max(i.c.fiscal_date).label("max_fiscal_date"),
        )
        .where(i.c.period == period)
        .group_by(i.c.company_id)
        .subquery()
    )


def _shares_five_years_ago(period: str):
    """
    The income statement closest to exactly 5 years before each company's
    latest one (within a 4.5-5.5 year window), for the buyback-CAGR column.
    """
    max_dates = _latest_fiscal_dates(period)
    i2 = i.alias("i2")
    days_back = sa.func.datediff(max_dates.c.max_fiscal_date, i2.c.fiscal_date)

    return (
        sa.select(
            i2.c.company_id.label("company_id"),
            i2.c.fiscal_date.label("fiscal_date"),
            i2.c.weighted_average_shs_out_dil.label("weighted_average_shs_out_dil"),
            sa.func.row_number()
            .over(
                partition_by=i2.c.company_id,
                order_by=sa.func.abs(
                    sa.func.datediff(
                        i2.c.fiscal_date,
                        sa.func.date_sub(max_dates.c.max_fiscal_date, sa.text("INTERVAL 5 YEAR")),
                    )
                ),
            )
            .label("rn"),
        )
        .select_from(i2.join(max_dates, max_dates.c.company_id == i2.c.company_id))
        .where(
            i2.c.period == period,
            i2.c.weighted_average_shs_out_dil.is_not(None),
            days_back >= _DAYS_MIN_5Y,
            days_back <= _DAYS_MAX_5Y,
        )
        .subquery()
    )


def _build_query(filters: ScreenerFilters):
    latest = _latest_fiscal_dates(filters.period)
    i5 = _shares_five_years_ago(filters.period)

    capital_employed = bs.c.total_assets - bs.c.total_current_liabilities
    roce = sa.case(
        (
            sa.and_(
                i.c.operating_income.is_not(None),
                bs.c.total_assets.is_not(None),
                bs.c.total_current_liabilities.is_not(None),
                capital_employed > 0,
            ),
            (i.c.operating_income / capital_employed) * 100,
        ),
        else_=sa.null(),
    ).label("roce")

    ev_oi = sa.case(
        (
            sa.and_(fm.c.enterprise_value.is_not(None), i.c.operating_income.is_not(None), i.c.operating_income > 0),
            fm.c.enterprise_value / i.c.operating_income,
        ),
        else_=sa.null(),
    ).label("ev_oi")

    net_profit_margin = sa.case(
        (
            sa.and_(i.c.net_income.is_not(None), i.c.revenue.is_not(None), i.c.revenue > 0),
            (i.c.net_income / i.c.revenue) * 100,
        ),
        else_=sa.null(),
    ).label("net_profit_margin")

    years_between = sa.func.datediff(i.c.fiscal_date, i5.c.fiscal_date) / 365.0
    shares_buyback_cagr_5y = sa.case(
        (
            sa.and_(
                i.c.weighted_average_shs_out_dil.is_not(None),
                i.c.weighted_average_shs_out_dil > 0,
                i5.c.weighted_average_shs_out_dil.is_not(None),
                i5.c.weighted_average_shs_out_dil > 0,
                sa.func.datediff(i.c.fiscal_date, i5.c.fiscal_date) >= _DAYS_MIN_5Y,
                sa.func.datediff(i.c.fiscal_date, i5.c.fiscal_date) <= _DAYS_MAX_5Y,
            ),
            (
                sa.func.pow(
                    i.c.weighted_average_shs_out_dil / i5.c.weighted_average_shs_out_dil,
                    1.0 / years_between,
                )
                - 1.0
            )
            * 100,
        ),
        else_=sa.null(),
    ).label("shares_buyback_cagr_5y")

    computed = {"roce": roce, "ev_oi": ev_oi, "net_profit_margin": net_profit_margin, "shares_buyback_cagr_5y": shares_buyback_cagr_5y}

    join = (
        c.join(i, i.c.company_id == c.c.id)
        .join(bs, sa.and_(bs.c.company_id == c.c.id, bs.c.fiscal_date == i.c.fiscal_date, bs.c.period == i.c.period))
        .join(fm, sa.and_(fm.c.company_id == c.c.id, fm.c.fiscal_date == i.c.fiscal_date, fm.c.period == i.c.period))
        .join(latest, sa.and_(latest.c.company_id == c.c.id, latest.c.max_fiscal_date == i.c.fiscal_date))
        .outerjoin(i5, sa.and_(i5.c.company_id == c.c.id, i5.c.rn == 1))
    )

    conditions: list[Any] = [i.c.period == filters.period]

    if filters.pe_ratio_min is not None:
        conditions.append(fm.c.pe_ratio >= filters.pe_ratio_min)
    if filters.pe_ratio_max is not None:
        conditions.append(fm.c.pe_ratio <= filters.pe_ratio_max)

    if filters.ev_oi_min is not None:
        conditions.append(fm.c.enterprise_value / sa.func.nullif(i.c.operating_income, 0) >= filters.ev_oi_min)
    if filters.ev_oi_max is not None:
        conditions.append(fm.c.enterprise_value / sa.func.nullif(i.c.operating_income, 0) <= filters.ev_oi_max)

    if filters.stock_exchanges:
        conditions.append(c.c.stock_exchange_short_name.in_(filters.stock_exchanges))

    if filters.market_cap_min is not None:
        conditions.append(fm.c.market_cap >= filters.market_cap_min)
    if filters.market_cap_max is not None:
        conditions.append(fm.c.market_cap <= filters.market_cap_max)

    if filters.roce_min is not None:
        conditions.append((i.c.operating_income / sa.func.nullif(capital_employed, 0)) * 100 >= filters.roce_min)
    if filters.roce_max is not None:
        conditions.append((i.c.operating_income / sa.func.nullif(capital_employed, 0)) * 100 <= filters.roce_max)

    if filters.net_profit_margin_min is not None:
        conditions.append((i.c.net_income / sa.func.nullif(i.c.revenue, 0)) * 100 >= filters.net_profit_margin_min)
    if filters.net_profit_margin_max is not None:
        conditions.append((i.c.net_income / sa.func.nullif(i.c.revenue, 0)) * 100 <= filters.net_profit_margin_max)

    if filters.exclude_seen:
        conditions.append(sa.or_(c.c.seen.is_(None), c.c.seen == 0))

    if filters.fiscal_year_min is not None:
        conditions.append(sa.func.year(i.c.fiscal_date) >= filters.fiscal_year_min)
    if filters.fiscal_year_max is not None:
        conditions.append(sa.func.year(i.c.fiscal_date) <= filters.fiscal_year_max)

    if filters.market_cap_less_than_cash == "true":
        conditions.append(fm.c.market_cap < bs.c.cash_and_short_term_investments)
        conditions.append(bs.c.cash_and_short_term_investments.is_not(None))
    elif filters.market_cap_less_than_cash == "false":
        conditions.append(
            sa.or_(
                fm.c.market_cap >= bs.c.cash_and_short_term_investments,
                bs.c.cash_and_short_term_investments.is_(None),
            )
        )

    net_cash = bs.c.cash_and_short_term_investments - sa.func.coalesce(bs.c.long_term_debt, 0)
    if filters.market_cap_less_than_net_cash == "true":
        conditions.append(fm.c.market_cap < net_cash)
        conditions.append(bs.c.cash_and_short_term_investments.is_not(None))
    elif filters.market_cap_less_than_net_cash == "false":
        conditions.append(sa.or_(fm.c.market_cap >= net_cash, bs.c.cash_and_short_term_investments.is_(None)))

    if filters.tangible_book_greater_than_price:
        conditions += [
            fm.c.tangible_book_value_per_share > (fm.c.market_cap / sa.func.nullif(i.c.weighted_average_shs_out_dil, 0)),
            fm.c.tangible_book_value_per_share.is_not(None),
            fm.c.market_cap.is_not(None),
            i.c.weighted_average_shs_out_dil.is_not(None),
            i.c.weighted_average_shs_out_dil > 0,
        ]

    if filters.operating_income_greater_than_market_cap:
        conditions += [
            i.c.operating_income > fm.c.market_cap,
            i.c.operating_income.is_not(None),
            fm.c.market_cap.is_not(None),
        ]

    working_capital = bs.c.total_current_assets - bs.c.total_current_liabilities
    if filters.market_cap_less_than_working_capital:
        conditions += [
            fm.c.market_cap < working_capital,
            fm.c.market_cap.is_not(None),
            bs.c.total_current_assets.is_not(None),
            bs.c.total_current_liabilities.is_not(None),
            working_capital > 0,
        ]

    if filters.shares_dropping_cagr_5pct:
        i3 = i.alias("i3")
        span_days = sa.func.datediff(i.c.fiscal_date, i3.c.fiscal_date)
        conditions.append(
            sa.exists(
                sa.select(sa.literal(1))
                .select_from(i3)
                .where(
                    i3.c.company_id == c.c.id,
                    i3.c.period == filters.period,
                    i3.c.weighted_average_shs_out_dil.is_not(None),
                    i3.c.weighted_average_shs_out_dil > 0,
                    i.c.weighted_average_shs_out_dil.is_not(None),
                    i.c.weighted_average_shs_out_dil > 0,
                    span_days >= _DAYS_MIN_5Y,
                    span_days <= _DAYS_MAX_5Y,
                    sa.func.pow(
                        i.c.weighted_average_shs_out_dil / i3.c.weighted_average_shs_out_dil,
                        1.0 / (span_days / 365.0),
                    )
                    - 1.0
                    <= -0.05,
                )
            )
        )

    query = (
        sa.select(
            c.c.id.label("company_id"),
            c.c.ticker,
            c.c.name,
            c.c.industry,
            c.c.seen,
            c.c.stock_exchange_short_name,
            c.c.currency,
            i.c.fiscal_date,
            i.c.revenue,
            i.c.operating_income,
            i.c.net_income,
            i.c.weighted_average_shs_out_dil,
            bs.c.total_assets,
            bs.c.total_current_liabilities,
            fm.c.pe_ratio,
            fm.c.market_cap,
            fm.c.enterprise_value,
            roce,
            ev_oi,
            net_profit_margin,
            shares_buyback_cagr_5y,
        )
        .select_from(join)
        .where(*conditions)
    )

    return query, computed


def _apply_sort(query, filters: ScreenerFilters, computed: dict):
    sort_key = filters.sort_by if filters.sort_by in SORT_COLUMNS else "ticker"
    column = SORT_COLUMNS[sort_key](computed)
    direction = sa.asc if filters.sort_order == "asc" else sa.desc

    order_by = []
    if sort_key in NULLABLE_SORTS:
        # MySQL orders NULL first; this keeps "no data" rows last in both directions.
        order_by.append(sa.asc(column.is_(None)))
    order_by.append(direction(column))
    # Stable tiebreaker so pagination can't repeat or skip rows between pages.
    if sort_key != "ticker":
        order_by.append(sa.asc(c.c.ticker))

    return query.order_by(*order_by)


def search(conn: Connection, filters: ScreenerFilters, limit: int | None = None, offset: int = 0) -> list[dict]:
    query, computed = _build_query(filters)
    query = _apply_sort(query, filters, computed)
    if limit is not None:
        query = query.limit(limit).offset(offset)
    return [dict(row) for row in conn.execute(query).mappings()]


def count(conn: Connection, filters: ScreenerFilters) -> int:
    query, _ = _build_query(filters)
    return conn.execute(sa.select(sa.func.count()).select_from(query.subquery())).scalar_one()
