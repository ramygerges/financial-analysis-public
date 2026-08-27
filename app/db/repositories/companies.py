import sqlalchemy as sa
from sqlalchemy.engine import Connection

from app.db.repositories._rowmapping import row_to_model
from app.db.tables import companies as table
from app.models import Company


def fetch_by_id(conn: Connection, company_id: int) -> Company | None:
    row = conn.execute(sa.select(table).where(table.c.id == company_id)).mappings().first()
    return row_to_model(row, Company) if row else None


def fetch_from_ticker(conn: Connection, ticker: str) -> Company | None:
    row = conn.execute(sa.select(table).where(table.c.ticker == ticker).limit(1)).mappings().first()
    return row_to_model(row, Company) if row else None


def fetch_all_tickers(conn: Connection) -> set[str]:
    return {ticker for (ticker,) in conn.execute(sa.select(table.c.ticker))}


def fetch_all(conn: Connection) -> list[Company]:
    rows = conn.execute(sa.select(table).order_by(table.c.ticker.asc())).mappings()
    return [row_to_model(row, Company) for row in rows]


def insert(conn: Connection, company: Company) -> Company:
    """Insert a new company and return it with its generated id set."""
    values = {
        "name": company.name,
        "ticker": company.ticker,
        "market_cap": company.market_cap,
        "currency": company.currency,
        "industry": company.industry,
        "description": company.description,
        "stock_exchange": company.stock_exchange,
        "stock_exchange_short_name": company.stock_exchange_short_name,
        "full_time_employees": company.full_time_employees,
        "data_source": company.data_source,
    }
    result = conn.execute(sa.insert(table).values(**values))
    conn.commit()
    new_id = result.inserted_primary_key[0]
    return fetch_by_id(conn, new_id)


def set_seen(conn: Connection, company_id: int, seen: bool = True) -> None:
    conn.execute(sa.update(table).where(table.c.id == company_id).values(seen=seen))
    conn.commit()
