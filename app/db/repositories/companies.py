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


def _match(query: str):
    """
    The WHERE predicate and ORDER BY ranking shared by `search` and `fetch_page`.

    Ranked so the most useful match is top: a ticker that STARTS with what was
    typed, then a name that starts with it, then anything merely containing it.
    Typing "05495" should offer 054950.KQ before a company that has those digits
    somewhere in the middle.

    LIKE with an escaped, parameterised pattern - the wildcards are ours, the
    user's %/_ are literal.
    """
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    starts, contains = f"{escaped}%", f"%{escaped}%"

    predicate = sa.or_(
        table.c.ticker.ilike(contains, escape="\\"),
        table.c.name.ilike(contains, escape="\\"),
    )
    ranking = sa.case(
        (table.c.ticker.ilike(starts, escape="\\"), 0),
        (table.c.name.ilike(starts, escape="\\"), 1),
        else_=2,
    )
    return predicate, ranking


def _ordered(stmt, query: str, ranking):
    """Best match first while searching, plain ticker order while browsing."""
    if query:
        return stmt.order_by(ranking, sa.func.length(table.c.ticker), table.c.ticker.asc())
    return stmt.order_by(table.c.ticker.asc())


def search(conn: Connection, query: str, limit: int = 10) -> list[Company]:
    """
    Best-matching companies for the autocomplete dropdowns.

    An empty query returns nothing: with nothing typed there is no suggestion to
    make. `fetch_page` deliberately reads the empty query the other way.
    """
    query = (query or "").strip()
    if not query:
        return []

    predicate, ranking = _match(query)
    rows = _ordered(sa.select(table).where(predicate), query, ranking).limit(limit)
    return [row_to_model(row, Company) for row in conn.execute(rows).mappings()]


def example_tickers(conn: Connection) -> list[str]:
    """
    Up to two stored tickers for a field's hint to name, so whatever it suggests
    typing turns up: the largest company with no exchange suffix and the largest
    with one, so the hint shows both forms. Market caps are in each company's
    own currency, which makes "largest" among the suffixed ones rough - an
    example only has to exist.
    """
    suffixed = table.c.ticker.like("%.%")
    examples = []
    for kind in (sa.not_(suffixed), suffixed):
        stmt = sa.select(table.c.ticker).where(kind).order_by(table.c.market_cap.desc(), table.c.ticker.asc()).limit(1)
        ticker = conn.execute(stmt).scalar()
        if ticker:
            examples.append(ticker)
    return examples


def count_matching(conn: Connection, query: str = "") -> int:
    """How many companies `fetch_page` has to page through for this query."""
    query = (query or "").strip()
    stmt = sa.select(sa.func.count()).select_from(table)
    if query:
        predicate, _ = _match(query)
        stmt = stmt.where(predicate)
    return conn.execute(stmt).scalar_one()


def fetch_page(conn: Connection, query: str = "", limit: int = 20, offset: int = 0) -> list[Company]:
    """
    One page of the browsable company list.

    Unlike `search`, an empty query means EVERYTHING rather than nothing - the
    list page opens on the whole universe and narrows as you type. Paging in the
    database rather than the template is what keeps that page off the ~14,000
    rows it used to render in full.
    """
    query = (query or "").strip()
    stmt = sa.select(table)
    ranking = None
    if query:
        predicate, ranking = _match(query)
        stmt = stmt.where(predicate)

    stmt = _ordered(stmt, query, ranking).limit(limit).offset(offset)
    return [row_to_model(row, Company) for row in conn.execute(stmt).mappings()]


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
