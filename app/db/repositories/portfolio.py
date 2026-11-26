"""
Holdings and their cached quotes.

Deliberately not routed through `_rowmapping.py`: those helpers are shaped
around the company_id/period/fiscal_date pattern the four statement tables
share, and neither table here has any of the three.
"""

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from sqlalchemy.dialects.mysql import insert as mysql_insert

from app.db.repositories._rowmapping import row_to_model
from app.db.tables import portfolio_dividends as dividends_table
from app.db.tables import portfolio_holdings as holdings_table
from app.db.tables import portfolio_quotes as quotes_table
from app.db.tables import portfolio_sales as sales_table
from app.models import DividendPayment, LotSale, PortfolioHolding, PortfolioQuote

# --------------------------------------------------------------------- holdings


def fetch_all_holdings(conn: Connection) -> list[PortfolioHolding]:
    """
    Ordered by ticker then purchase date, so the lots of one position sit
    together and read oldest first.
    """
    stmt = sa.select(holdings_table).order_by(
        holdings_table.c.ticker.asc(), holdings_table.c.purchase_date.asc()
    )
    return [row_to_model(row, PortfolioHolding) for row in conn.execute(stmt).mappings()]


def fetch_holding(conn: Connection, holding_id: int) -> PortfolioHolding | None:
    stmt = sa.select(holdings_table).where(holdings_table.c.id == holding_id)
    row = conn.execute(stmt).mappings().first()
    return row_to_model(row, PortfolioHolding) if row else None


def insert_holding(conn: Connection, holding: PortfolioHolding) -> PortfolioHolding:
    result = conn.execute(
        sa.insert(holdings_table).values(
            ticker=holding.ticker,
            purchase_date=holding.purchase_date,
            average_purchase_price=holding.average_purchase_price,
            shares=holding.shares,
            purchase_usd_rate=holding.purchase_usd_rate,
        )
    )
    conn.commit()
    return fetch_holding(conn, result.inserted_primary_key[0])


def update_holding(
    conn: Connection,
    holding_id: int,
    purchase_date,
    average_purchase_price: float,
    shares: float,
    purchase_usd_rate: float | None,
) -> int:
    """
    Edits the numbers on an existing lot.

    THE FX RATE IS WRITTEN WITH THEM, and not left alone, because it belongs to
    the purchase DATE: correcting a 2023 purchase to 2024 while keeping the 2023
    rate would report a dollar cost that was never paid, and would do it
    silently. The caller re-fetches the rate when the date moves.

    The ticker is not editable - a different ticker is a different holding, not
    an amended one, and it would carry a different currency, quote and dividend
    history with it.
    """
    result = conn.execute(
        sa.update(holdings_table)
        .where(holdings_table.c.id == holding_id)
        .values(
            purchase_date=purchase_date,
            average_purchase_price=average_purchase_price,
            shares=shares,
            purchase_usd_rate=purchase_usd_rate,
        )
    )
    conn.commit()
    return result.rowcount


def delete_holding(conn: Connection, holding_id: int) -> int:
    result = conn.execute(sa.delete(holdings_table).where(holdings_table.c.id == holding_id))
    conn.commit()
    return result.rowcount


def set_purchase_usd_rate(conn: Connection, holding_id: int, rate: float | None) -> int:
    """
    Fills in the historical rate for one lot. Written once and never revised -
    the USD/HKD rate on a day in 2023 is not going to change.
    """
    result = conn.execute(
        sa.update(holdings_table).where(holdings_table.c.id == holding_id).values(purchase_usd_rate=rate)
    )
    conn.commit()
    return result.rowcount


def holdings_missing_purchase_rate(conn: Connection) -> list[PortfolioHolding]:
    """
    Lots whose purchase-date rate has never been looked up - every holding added
    before this column existed, plus any whose lookup failed. The refresh
    backfills them.
    """
    stmt = sa.select(holdings_table).where(holdings_table.c.purchase_usd_rate.is_(None))
    return [row_to_model(row, PortfolioHolding) for row in conn.execute(stmt).mappings()]


def held_tickers(conn: Connection) -> list[str]:
    stmt = sa.select(holdings_table.c.ticker).distinct().order_by(holdings_table.c.ticker.asc())
    return [ticker for (ticker,) in conn.execute(stmt)]


def held_names(conn: Connection) -> dict[str, str | None]:
    """
    Every held ticker, with the name its last quote gave - None until the
    portfolio has been refreshed once, since a holding stores no name itself.
    """
    stmt = (
        sa.select(holdings_table.c.ticker, quotes_table.c.name)
        .select_from(holdings_table.outerjoin(quotes_table, quotes_table.c.ticker == holdings_table.c.ticker))
        .distinct()
    )
    return {ticker: name for ticker, name in conn.execute(stmt)}


# ----------------------------------------------------------------------- quotes


def fetch_quotes(conn: Connection) -> dict[str, PortfolioQuote]:
    """Every cached quote, keyed by ticker for joining against holdings in the view."""
    rows = conn.execute(sa.select(quotes_table)).mappings()
    return {row["ticker"]: row_to_model(row, PortfolioQuote) for row in rows}


def upsert_quote(conn: Connection, quote: PortfolioQuote) -> None:
    """
    One row per ticker, replaced wholesale on each refresh.

    MySQL's ON DUPLICATE KEY UPDATE rather than a SELECT-then-INSERT-or-UPDATE:
    a refresh writes every held ticker at once, and the two-step version races
    with itself if two refreshes overlap - which they can, since the page
    auto-refreshes on load and the button is right there.
    """
    values = {
        "ticker": quote.ticker,
        "name": quote.name,
        "currency": quote.currency,
        "last_close": quote.last_close,
        "last_close_date": quote.last_close_date,
        "usd_rate": quote.usd_rate,
        "next_dividend_date": quote.next_dividend_date,
        "last_dividend_date": quote.last_dividend_date,
        "dividend_ttm": quote.dividend_ttm,
        "dividend_ttm_payments": quote.dividend_ttm_payments,
        "next_dividend_amount": quote.next_dividend_amount,
        "fetched_at": quote.fetched_at,
        "error": quote.error,
    }
    statement = mysql_insert(quotes_table).values(**values)
    conn.execute(
        statement.on_duplicate_key_update(**{key: value for key, value in values.items() if key != "ticker"})
    )
    conn.commit()


# ---------------------------------------------------------------------- sales


def fetch_sales(conn: Connection) -> dict[int, list[LotSale]]:
    """Every recorded sale, grouped by the lot it came out of, oldest first."""
    rows = conn.execute(
        sa.select(sales_table).order_by(sales_table.c.holding_id, sales_table.c.sold_on)
    ).mappings()
    grouped: dict[int, list[LotSale]] = {}
    for row in rows:
        grouped.setdefault(row["holding_id"], []).append(row_to_model(row, LotSale))
    return grouped


def insert_sale(conn: Connection, sale: LotSale) -> LotSale:
    result = conn.execute(
        sa.insert(sales_table).values(
            holding_id=sale.holding_id,
            sold_on=sale.sold_on,
            shares=sale.shares,
            price=sale.price,
            usd_rate=sale.usd_rate,
        )
    )
    conn.commit()
    row = conn.execute(
        sa.select(sales_table).where(sales_table.c.id == result.inserted_primary_key[0])
    ).mappings().first()
    return row_to_model(row, LotSale)


def fetch_sale(conn: Connection, sale_id: int) -> LotSale | None:
    row = conn.execute(sa.select(sales_table).where(sales_table.c.id == sale_id)).mappings().first()
    return row_to_model(row, LotSale) if row else None


def sales_for_holding(conn: Connection, holding_id: int) -> list[LotSale]:
    """One lot's sales, oldest first - what an edit to that lot is bounded by."""
    rows = conn.execute(
        sa.select(sales_table)
        .where(sales_table.c.holding_id == holding_id)
        .order_by(sales_table.c.sold_on)
    ).mappings()
    return [row_to_model(row, LotSale) for row in rows]


def update_sale(
    conn: Connection, sale_id: int, sold_on, shares: float, price: float, usd_rate: float | None
) -> int:
    """
    Amends a recorded sale. The rate goes with the date for the same reason it
    does on a lot: proceeds are worth what they were worth on the day received.

    The lot a sale came out of is not editable - moving shares between lots
    would change which purchase price they are measured against, and that is a
    different sale, not a corrected one.
    """
    result = conn.execute(
        sa.update(sales_table)
        .where(sales_table.c.id == sale_id)
        .values(sold_on=sold_on, shares=shares, price=price, usd_rate=usd_rate)
    )
    conn.commit()
    return result.rowcount


def delete_sale(conn: Connection, sale_id: int) -> int:
    """Undo a mistyped sale. The lot's remaining shares go back up by themselves."""
    result = conn.execute(sa.delete(sales_table).where(sales_table.c.id == sale_id))
    conn.commit()
    return result.rowcount


def shares_sold(conn: Connection, holding_id: int) -> float:
    """How many of one lot's shares are already gone - what a new sale is bounded by."""
    total = conn.execute(
        sa.select(sa.func.coalesce(sa.func.sum(sales_table.c.shares), 0)).where(
            sales_table.c.holding_id == holding_id
        )
    ).scalar_one()
    return float(total)


# ------------------------------------------------------------- dividend history


def fetch_dividends(conn: Connection) -> dict[str, list[DividendPayment]]:
    """
    Every stored payment, grouped by ticker and oldest first, so a position's
    lots can each be credited with the ones that went ex after they were bought.
    """
    rows = conn.execute(
        sa.select(dividends_table).order_by(dividends_table.c.ticker, dividends_table.c.ex_date)
    ).mappings()
    grouped: dict[str, list[DividendPayment]] = {}
    for row in rows:
        grouped.setdefault(row["ticker"], []).append(row_to_model(row, DividendPayment))
    return grouped


def replace_dividends(conn: Connection, ticker: str, payments: list[DividendPayment]) -> int:
    """
    Swap one ticker's history wholesale.

    Delete-then-insert rather than an upsert per row: a provider that restates
    or withdraws a payment should have that reflected, and an upsert alone would
    leave a withdrawn payment in place forever. Scoped to one ticker so a
    failure on another leaves this one intact.
    """
    conn.execute(sa.delete(dividends_table).where(dividends_table.c.ticker == ticker))
    if payments:
        conn.execute(
            sa.insert(dividends_table),
            [
                {
                    "ticker": p.ticker,
                    "ex_date": p.ex_date,
                    "amount": p.amount,
                    "usd_rate": p.usd_rate,
                }
                for p in payments
            ],
        )
    conn.commit()
    return len(payments)


def delete_orphaned_dividends(conn: Connection) -> int:
    """Drops history for tickers no longer held, alongside their quotes."""
    still_held = sa.select(holdings_table.c.ticker).distinct().scalar_subquery()
    result = conn.execute(sa.delete(dividends_table).where(dividends_table.c.ticker.notin_(still_held)))
    conn.commit()
    return result.rowcount


def delete_orphaned_quotes(conn: Connection) -> int:
    """
    Drops cached quotes for tickers no longer held, so removing a position stops
    it being re-fetched on every refresh forever.
    """
    still_held = sa.select(holdings_table.c.ticker).distinct().scalar_subquery()
    result = conn.execute(sa.delete(quotes_table).where(quotes_table.c.ticker.notin_(still_held)))
    conn.commit()
    return result.rowcount
