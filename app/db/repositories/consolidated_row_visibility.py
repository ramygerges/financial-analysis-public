"""
Consolidated Analysis' rows hidden or shown where that differs from the default
(see migrations/013): metric to whether it is hidden. Empty means every row is
as the code has it.
"""

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from app.db.tables import consolidated_row_visibility as table


def fetch(conn: Connection) -> dict[str, bool]:
    """Every row hidden or shown against the default, metric to whether it is hidden."""
    stmt = sa.select(table.c.metric, table.c.hidden)
    return {metric: bool(hidden) for metric, hidden in conn.execute(stmt)}


def save(conn: Connection, metric: str, hidden: bool) -> None:
    """Records the row as hidden or shown, replacing whatever was recorded for it."""
    conn.execute(sa.delete(table).where(table.c.metric == metric))
    conn.execute(sa.insert(table).values(metric=metric, hidden=hidden))
    conn.commit()


def clear(conn: Connection, metric: str) -> None:
    """Back to the default for the row."""
    conn.execute(sa.delete(table).where(table.c.metric == metric))
    conn.commit()
