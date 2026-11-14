"""
The Company Screener's columns as arranged on the page (see migrations/014):
the order they were dragged into, every column by key, left to right - empty
for the default order - and the columns hidden or shown where that differs
from the default.
"""

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from app.db.tables import screener_column_order as order_table
from app.db.tables import screener_column_visibility as visibility_table


def fetch_order(conn: Connection) -> list[str]:
    """The saved order, leftmost first - empty when the columns have never been moved."""
    stmt = sa.select(order_table.c.column_key).order_by(order_table.c.position, order_table.c.column_key)
    return list(conn.execute(stmt).scalars())


def save_order(conn: Connection, keys: list[str]) -> None:
    """Replaces the saved order with this one, in one commit."""
    conn.execute(sa.delete(order_table))
    if keys:
        conn.execute(
            sa.insert(order_table), [{"column_key": key, "position": i} for i, key in enumerate(keys, start=1)]
        )
    conn.commit()


def fetch_visibility(conn: Connection) -> dict[str, bool]:
    """Every column hidden or shown against the default, key to whether it is hidden."""
    stmt = sa.select(visibility_table.c.column_key, visibility_table.c.hidden)
    return {key: bool(hidden) for key, hidden in conn.execute(stmt)}


def save_visibility(conn: Connection, key: str, hidden: bool) -> None:
    """Records the column as hidden or shown, replacing whatever was recorded for it."""
    conn.execute(sa.delete(visibility_table).where(visibility_table.c.column_key == key))
    conn.execute(sa.insert(visibility_table).values(column_key=key, hidden=hidden))
    conn.commit()


def clear_visibility(conn: Connection, key: str | None = None) -> None:
    """Back to the default for the column - or, with no key, for every column."""
    stmt = sa.delete(visibility_table)
    if key is not None:
        stmt = stmt.where(visibility_table.c.column_key == key)
    conn.execute(stmt)
    conn.commit()


def reset(conn: Connection) -> None:
    """Every column back where the code puts it, and shown or hidden as it says."""
    conn.execute(sa.delete(order_table))
    conn.execute(sa.delete(visibility_table))
    conn.commit()
