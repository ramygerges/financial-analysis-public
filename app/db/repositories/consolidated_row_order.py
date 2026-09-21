"""
The order Consolidated Analysis shows its metrics in, as the rows were dragged
(see migrations/009): every metric by name, top to bottom. Empty means the
default order.
"""

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from app.db.tables import consolidated_row_order as table


def fetch(conn: Connection) -> list[str]:
    """The saved order, top first - empty when the rows have never been moved."""
    stmt = sa.select(table.c.metric).order_by(table.c.position, table.c.metric)
    return list(conn.execute(stmt).scalars())


def save(conn: Connection, metrics: list[str]) -> None:
    """Replaces the saved order with this one, in one commit."""
    conn.execute(sa.delete(table))
    if metrics:
        conn.execute(sa.insert(table), [{"metric": metric, "position": i} for i, metric in enumerate(metrics, start=1)])
    conn.commit()


def clear(conn: Connection) -> None:
    """Back to the default order."""
    conn.execute(sa.delete(table))
    conn.commit()
