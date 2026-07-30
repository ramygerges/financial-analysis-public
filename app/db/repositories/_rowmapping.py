"""
Small helpers shared by the per-table repository modules for the 4 statement
tables (income_statements, balance_sheets, cash_flow_statements,
financial_metrics), which all share the same company_id/period/fiscal_date
shape. Deliberately just functions, not a generic Repository[T] base class -
`companies.py` and `screener.py` have query shapes different enough from this
CRUD pattern that forcing them through a shared abstraction would fight the
code more than help it.
"""

from decimal import Decimal
from typing import TypeVar

import sqlalchemy as sa
from sqlalchemy.engine import Connection

T = TypeVar("T")


def _coerce(value):
    # MySQL DECIMAL columns come back as Decimal; the models declare these
    # fields as float, and every consumer (formatting, arithmetic against
    # other floats) wants float. Converting once here means callers never
    # need the Decimal/float juggling the old app did ad hoc (see
    # `safe_multiply` in the old app.py).
    return float(value) if isinstance(value, Decimal) else value


def row_to_model(row: sa.RowMapping, model_cls: type[T]) -> T:
    return model_cls(**{key: _coerce(value) for key, value in row.items()})


def fetch_all_for_company(
    conn: Connection, table: sa.Table, model_cls: type[T], company_id: int
) -> list[T]:
    stmt = sa.select(table).where(table.c.company_id == company_id).order_by(table.c.fiscal_date.desc())
    return [row_to_model(row, model_cls) for row in conn.execute(stmt).mappings()]


def fetch_all_for_company_and_period(
    conn: Connection, table: sa.Table, model_cls: type[T], company_id: int, period: str
) -> list[T]:
    stmt = (
        sa.select(table)
        .where(table.c.company_id == company_id, table.c.period == period)
        .order_by(table.c.fiscal_date.asc())
    )
    return [row_to_model(row, model_cls) for row in conn.execute(stmt).mappings()]


def fetch_existing_fiscal_dates(
    conn: Connection, table: sa.Table, company_id: int, period: str
) -> set[str]:
    """Fiscal dates (as 'YYYY-MM-DD' strings) already stored for this company+period."""
    stmt = sa.select(table.c.fiscal_date).where(table.c.company_id == company_id, table.c.period == period)
    return {fiscal_date.strftime("%Y-%m-%d") for (fiscal_date,) in conn.execute(stmt)}


def bulk_insert(conn: Connection, table: sa.Table, rows: list[dict]) -> int:
    """Insert every row in one batched statement (executemany) and commit. No-op on an empty list."""
    if not rows:
        return 0
    conn.execute(sa.insert(table), rows)
    conn.commit()
    return len(rows)


def delete_for_company_period_range(
    conn: Connection,
    table: sa.Table,
    company_id: int,
    period: str,
    from_date=None,
    to_date=None,
) -> int:
    """Bound-parameter delete - replaces the old app's f-string date-range interpolation."""
    conditions = [table.c.company_id == company_id, table.c.period == period]
    if from_date is not None:
        conditions.append(table.c.fiscal_date >= from_date)
    if to_date is not None:
        conditions.append(table.c.fiscal_date <= to_date)
    result = conn.execute(sa.delete(table).where(*conditions))
    conn.commit()
    return result.rowcount
