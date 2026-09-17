from datetime import date

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from app.db.tables import balance_sheets, cash_flow_statements, financial_metrics, income_statements

_STATEMENT_TABLES = (income_statements, balance_sheets, cash_flow_statements, financial_metrics)


def available_for_company_and_period(conn: Connection, company_id: int, period: str) -> list[date]:
    """
    Every fiscal date this company has data for in ANY of the 4 statement tables,
    most recent first. One UNION query instead of the old app's four full-table
    fetches (which hydrated every column of every row just to collect dates).
    """
    union = sa.union(
        *[
            sa.select(table.c.fiscal_date).where(table.c.company_id == company_id, table.c.period == period)
            for table in _STATEMENT_TABLES
        ]
    ).subquery()
    stmt = sa.select(union.c.fiscal_date).order_by(union.c.fiscal_date.desc())
    return list(conn.execute(stmt).scalars())
