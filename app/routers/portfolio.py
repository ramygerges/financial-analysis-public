"""
My Portfolio: the holdings you own, priced daily.

The page renders from stored quotes and never blocks on the network. When
anything is over 24 hours old the table carries an htmx trigger that refetches
it in the background and swaps itself - so a first load is instant and the
numbers catch up a moment later, rather than the page hanging on however many
tickers happen to be stale (see the module docstring in portfolio_refresh.py for
why the 24 hours is a staleness check rather than a scheduler).
"""

import logging
from datetime import date, datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from app.config import get_settings
from app.db.engine import get_connection
from app.db.repositories import portfolio as portfolio_repo
from app.models import LotSale, PortfolioHolding
from app.services import dividends as dividend_service
from app.services import portfolio as valuation
from app.services import portfolio_refresh
from app.services import transactions as ledger_service
from app.services.yahoo_client import YahooClient
from app.templating import templates

logger = logging.getLogger(__name__)

router = APIRouter()


def _open_client() -> YahooClient:
    settings = get_settings()
    return YahooClient(timeout=settings.yahoo_timeout_seconds, concurrency=settings.fmp_concurrency)


def _table_context(conn) -> dict:
    """
    One row per POSITION, with its lots underneath.

    The table used to be one row per lot, which is the shape the data has but
    not the shape the question has: nobody asks what their third Toyota lot is
    worth. Lots stay the unit of truth - each keeps its own price, date and
    purchase-date FX rate, and dividends are credited to them individually -
    they are just totalled before they are shown.
    """
    holdings = portfolio_repo.fetch_all_holdings(conn)
    quotes = portfolio_repo.fetch_quotes(conn)
    dividends = portfolio_repo.fetch_dividends(conn)
    sales = portfolio_repo.fetch_sales(conn)
    # What each lot's Short or Long term is measured to.
    today = date.today()
    positions = valuation.value_positions(holdings, quotes, dividends, sales, today)

    realised = valuation.realised_positions(positions)

    return {
        "positions": positions,
        # The table of what has been sold, under the holdings.
        "realised": realised,
        "realised_totals": valuation.realised_totals(realised),
        # Each position's share of the portfolio, which no single position can
        # know - see valuation.position_weights.
        "weights": valuation.position_weights(positions),
        # For the sale form's max= attribute: a sale cannot be in the future.
        "today": today.isoformat(),
        # Totals still run over LOTS, so a position holding one unpriced lot is
        # counted as the one holding it is rather than as a whole position lost.
        "totals": valuation.total([lot for p in positions for lot in p.lots]),
        "stale_tickers": sorted({p.ticker for p in positions if valuation.is_stale(p.quote)}),
        "last_refreshed": max((q.fetched_at for q in quotes.values() if q.fetched_at), default=None),
    }


def _ledger_context(conn) -> dict:
    """Every buy and sell, newest first, with the running position after each."""
    holdings = portfolio_repo.fetch_all_holdings(conn)
    sales = portfolio_repo.fetch_sales(conn)
    quotes = portfolio_repo.fetch_quotes(conn)
    entries = ledger_service.ledger(holdings, sales, quotes)
    return {
        "transactions": entries,
        "summary": ledger_service.summarise(entries),
        "today": date.today().isoformat(),
        # How many sales hang off each lot, so removing a buy can say what else
        # it is about to take with it (the FK cascades).
        "sale_counts": {holding_id: len(rows) for holding_id, rows in sales.items()},
    }


def _dividends_context(conn) -> dict:
    """Every dividend received, per ticker - the working behind the portfolio's dividend column."""
    holdings = portfolio_repo.fetch_all_holdings(conn)
    quotes = portfolio_repo.fetch_quotes(conn)
    tickers = dividend_service.received(
        holdings, portfolio_repo.fetch_sales(conn), portfolio_repo.fetch_dividends(conn), quotes
    )
    return {
        "tickers": tickers,
        "summary": dividend_service.summarise(tickers),
        "income_shares": dividend_service.income_shares(tickers),
        "not_yet_paid": dividend_service.not_yet_paid(holdings, tickers),
        "has_holdings": bool(holdings),
        "current_year": date.today().year,
        # The histories are refetched with the prices, so the prices' age is
        # theirs too.
        "last_refreshed": max((q.fetched_at for q in quotes.values() if q.fetched_at), default=None),
    }


def _back_url(request: Request, back: str):
    """
    Edit and delete are posted from two different pages and must return to the
    one they came from. A whitelist of the two route names rather than a URL
    from the form - a redirect target taken from a request body is an open
    redirect, however friendly the form that sent it looks.
    """
    name = "portfolio_transactions_page" if back.strip() == "transactions" else "portfolio_page"
    return request.url_for(name)


async def _rate_on(conn, ticker: str, when: date) -> float | None:
    """The USD rate for a ticker's currency on a given day, or None if unknown."""
    quote = portfolio_repo.fetch_quotes(conn).get(ticker)
    async with _open_client() as client:
        return await portfolio_refresh.fetch_purchase_rate(
            client, quote.currency if quote else None, when
        )


def _parse_date(raw: str | None) -> date | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        return None


def _parse_positive(raw: str | None) -> float | None:
    """
    Prices and share counts must be real positive numbers. A blank, a word, or a
    negative all come back as None and become the form's own error message - a
    negative holding is not a short position here, it is a typo.
    """
    try:
        value = float((raw or "").strip())
    except ValueError:
        return None
    if value <= 0 or value != value or value in (float("inf"), float("-inf")):
        return None
    return value


@router.get("/portfolio", name="portfolio_page")
def portfolio_page(request: Request, conn=Depends(get_connection)):
    context = {"active_page": "portfolio", "error": None, "message": None, **_table_context(conn)}
    return templates.TemplateResponse(request, "portfolio.html", context)


@router.post("/portfolio/holdings", name="portfolio_add_holding")
async def portfolio_add_holding(
    request: Request,
    ticker: str = Form(...),
    purchase_date: str = Form(default=""),
    average_purchase_price: str = Form(default=""),
    shares: str = Form(default=""),
    conn=Depends(get_connection),
):
    ticker = ticker.strip().upper()
    parsed_date = _parse_date(purchase_date)
    price = _parse_positive(average_purchase_price)
    quantity = _parse_positive(shares)

    def rendered(error: str):
        context = {
            "active_page": "portfolio",
            "error": error,
            "message": None,
            # The rejected values are handed back so a single bad field doesn't
            # cost the user the other three.
            "form": {
                "ticker": ticker,
                "purchase_date": purchase_date,
                "average_purchase_price": average_purchase_price,
                "shares": shares,
            },
            **_table_context(conn),
        }
        return templates.TemplateResponse(request, "portfolio.html", context, status_code=400)

    if not ticker:
        return rendered("Enter a ticker.")
    if parsed_date is None:
        return rendered("Enter the purchase date as YYYY-MM-DD.")
    if parsed_date > date.today():
        return rendered("The purchase date is in the future.")
    if price is None:
        return rendered("Enter the average purchase price as a positive number.")
    if quantity is None:
        return rendered("Enter the number of shares as a positive number.")

    # Priced at entry, which is what turns an unknown ticker into an error here
    # instead of a permanently blank row later. The purchase-date FX rate is
    # fetched in the same session: it needs the currency the quote just told us,
    # and it is a historical fact that will never need fetching again.
    async with _open_client() as client:
        quote, payments = await portfolio_refresh.fetch_quote_and_dividends(client, ticker)
        purchase_rate = await portfolio_refresh.fetch_purchase_rate(client, quote.currency, parsed_date)

    if quote.currency is None and quote.last_close is None:
        return rendered(
            f"No market data found for '{ticker}'. Check the symbol - foreign listings need their "
            f"exchange suffix, like 1346.HK or 054950.KQ."
        )

    portfolio_repo.insert_holding(
        conn,
        PortfolioHolding(
            ticker=ticker,
            purchase_date=parsed_date,
            average_purchase_price=price,
            shares=quantity,
            purchase_usd_rate=purchase_rate,
        ),
    )
    portfolio_repo.upsert_quote(conn, quote)
    if payments:
        portfolio_repo.replace_dividends(conn, ticker, payments)

    # POST-redirect-GET: refreshing the browser after adding a lot must not add
    # it twice.
    return RedirectResponse(request.url_for("portfolio_page"), status_code=303)


@router.post("/portfolio/holdings/{holding_id}/delete", name="portfolio_delete_holding")
def portfolio_delete_holding(
    request: Request, holding_id: int, back: str = Form(default=""), conn=Depends(get_connection)
):
    """
    Removes a lot outright, for an entry that should never have existed.

    Its sales go with it (the foreign key cascades), which is right - a sale out
    of a lot that was never bought is not a transaction anyone made - but it is
    also why the button says how many it is about to take.
    """
    portfolio_repo.delete_holding(conn, holding_id)
    # Stops a sold-out position being refetched on every refresh forever. Only
    # fires when the LAST lot of a ticker goes - selling one lot of three leaves
    # the ticker held, so its quote and history stay.
    portfolio_repo.delete_orphaned_quotes(conn)
    portfolio_repo.delete_orphaned_dividends(conn)
    return RedirectResponse(_back_url(request, back), status_code=303)


@router.post("/portfolio/lots/{holding_id}/sell", name="portfolio_sell_lot")
async def portfolio_sell_lot(
    request: Request,
    holding_id: int,
    sold_on: str = Form(default=""),
    shares: str = Form(default=""),
    price: str = Form(default=""),
    conn=Depends(get_connection),
):
    """
    Record shares leaving one lot.

    A SALE, not a deletion: the lot stays, keeping its purchase date, its
    purchase-date FX rate and every dividend it earned before the shares went.
    Deleting a lot is a separate action, for correcting an entry that should
    never have existed.
    """
    holding = portfolio_repo.fetch_holding(conn, holding_id)
    if holding is None:
        return RedirectResponse(request.url_for("portfolio_page"), status_code=303)

    parsed_date = _parse_date(sold_on)
    quantity = _parse_positive(shares)
    sale_price = _parse_positive(price)
    already_sold = portfolio_repo.shares_sold(conn, holding_id)
    remaining = float(holding.shares) - already_sold

    def rejected(error: str):
        context = {"active_page": "portfolio", "error": error, "message": None, **_table_context(conn)}
        return templates.TemplateResponse(request, "portfolio.html", context, status_code=400)

    if parsed_date is None:
        return rejected("Enter the sale date as YYYY-MM-DD.")
    if parsed_date < holding.purchase_date:
        return rejected(
            f"A sale on {parsed_date} predates the lot, which was bought on {holding.purchase_date}."
        )
    if parsed_date > date.today():
        return rejected("The sale date is in the future.")
    if quantity is None:
        return rejected("Enter the number of shares sold as a positive number.")
    if quantity > remaining + 1e-9:
        # Selling more than is left would make the remainder negative, and a
        # negative holding here is a typo rather than a short position.
        return rejected(
            f"That lot has {remaining:,.4f} shares left; you cannot sell {quantity:,.4f}."
        )
    if sale_price is None:
        return rejected("Enter the sale price per share as a positive number.")

    # The rate on the sale date, so proceeds convert at what they were worth
    # when received - the mirror of the lot's purchase-date rate.
    quote = portfolio_repo.fetch_quotes(conn).get(holding.ticker)
    async with _open_client() as client:
        rate = await portfolio_refresh.fetch_purchase_rate(
            client, quote.currency if quote else None, parsed_date
        )

    portfolio_repo.insert_sale(
        conn,
        LotSale(
            holding_id=holding_id,
            sold_on=parsed_date,
            shares=quantity,
            price=sale_price,
            usd_rate=rate,
        ),
    )
    return RedirectResponse(request.url_for("portfolio_page"), status_code=303)


@router.post("/portfolio/sales/{sale_id}/delete", name="portfolio_delete_sale")
def portfolio_delete_sale(
    request: Request, sale_id: int, back: str = Form(default=""), conn=Depends(get_connection)
):
    """Undo a mistyped sale; the lot's remaining shares go back up by themselves."""
    portfolio_repo.delete_sale(conn, sale_id)
    return RedirectResponse(_back_url(request, back), status_code=303)


# ------------------------------------------------------------------- ledger


@router.get("/portfolio/transactions", name="portfolio_transactions_page")
def portfolio_transactions_page(request: Request, conn=Depends(get_connection)):
    context = {
        "active_page": "transactions",
        "error": None,
        "message": None,
        **_ledger_context(conn),
    }
    return templates.TemplateResponse(request, "portfolio_transactions.html", context)


def _ledger_error(request: Request, conn, error: str):
    context = {"active_page": "transactions", "error": error, "message": None, **_ledger_context(conn)}
    return templates.TemplateResponse(request, "portfolio_transactions.html", context, status_code=400)


def _table_fragment(request: Request, conn):
    """
    The holdings table on its own, for htmx to swap into the page.

    `refreshed` is always set: whatever asked for this fragment, it is not a
    fresh visit, and the table's on-load refresh has already had its turn.
    """
    return templates.TemplateResponse(
        request, "partials/portfolio_table.html", {"refreshed": True, **_table_context(conn)}
    )


@router.post("/portfolio/lots/{holding_id}/edit", name="portfolio_edit_lot")
async def portfolio_edit_lot(
    request: Request,
    holding_id: int,
    purchase_date: str | None = Form(default=None),
    average_purchase_price: str | None = Form(default=None),
    shares: str | None = Form(default=None),
    conn=Depends(get_connection),
):
    """
    Corrects a purchase already recorded - whichever of its three fields were
    posted. One left out, or sent empty (FastAPI reads the two the same), keeps
    what is stored.

    Three fields and not four: the ticker stays put. Changing it would mean a
    different currency, a different quote and a different dividend history, and
    the honest way to record that is to remove this lot and add the right one.

    Posted from two places. The ledger's edit popover is a plain form with all
    three, and comes back to the ledger. My Portfolio's lots table edits one
    cell at a time, click-to-edit (static/js/inline-edit.js), and sends just
    that field as an htmx-style request: a refusal is a 400 whose detail the
    box shows, and a save answers with the table fragment rather than a
    redirect - every figure that depends on the lot (cost, gain, term,
    dividends, the totals) has to be redrawn, and a whole page would close the
    lots you were editing.
    """
    in_place = request.headers.get("hx-request") == "true"

    holding = portfolio_repo.fetch_holding(conn, holding_id)
    if holding is None:
        if in_place:
            raise HTTPException(404, "This lot no longer exists - reload the page.")
        return RedirectResponse(request.url_for("portfolio_transactions_page"), status_code=303)

    def rejected(error: str):
        if in_place:
            raise HTTPException(400, error)
        return _ledger_error(request, conn, error)

    parsed_date = holding.purchase_date if purchase_date is None else _parse_date(purchase_date)
    price = (
        holding.average_purchase_price
        if average_purchase_price is None
        else _parse_positive(average_purchase_price)
    )
    quantity = holding.shares if shares is None else _parse_positive(shares)

    if parsed_date is None:
        return rejected("Enter the purchase date as YYYY-MM-DD.")
    if price is None:
        return rejected("Enter the purchase price as a positive number.")
    if quantity is None:
        return rejected("Enter the number of shares as a positive number.")

    sales = portfolio_repo.sales_for_holding(conn, holding_id)
    error = ledger_service.buy_edit_error(holding, sales, parsed_date, quantity)
    if error:
        return rejected(error)

    # Only when the date actually moves. A rate for a day that has not changed
    # is already stored and is not worth a network round trip - and re-fetching
    # one that happens to fail would blank a figure the edit never touched.
    rate = holding.purchase_usd_rate
    if parsed_date != holding.purchase_date or rate is None:
        rate = await _rate_on(conn, holding.ticker, parsed_date)

    portfolio_repo.update_holding(conn, holding_id, parsed_date, price, quantity, rate)
    if in_place:
        return _table_fragment(request, conn)
    return RedirectResponse(request.url_for("portfolio_transactions_page"), status_code=303)


@router.post("/portfolio/sales/{sale_id}/edit", name="portfolio_edit_sale")
async def portfolio_edit_sale(
    request: Request,
    sale_id: int,
    sold_on: str = Form(default=""),
    shares: str = Form(default=""),
    price: str = Form(default=""),
    conn=Depends(get_connection),
):
    """Corrects a sale already recorded. The lot it came out of is not editable."""
    sale = portfolio_repo.fetch_sale(conn, sale_id)
    if sale is None:
        return RedirectResponse(request.url_for("portfolio_transactions_page"), status_code=303)
    holding = portfolio_repo.fetch_holding(conn, sale.holding_id)
    if holding is None:
        return RedirectResponse(request.url_for("portfolio_transactions_page"), status_code=303)

    parsed_date = _parse_date(sold_on)
    quantity = _parse_positive(shares)
    sale_price = _parse_positive(price)

    if parsed_date is None:
        return _ledger_error(request, conn, "Enter the sale date as YYYY-MM-DD.")
    if quantity is None:
        return _ledger_error(request, conn, "Enter the number of shares sold as a positive number.")
    if sale_price is None:
        return _ledger_error(request, conn, "Enter the sale price per share as a positive number.")

    sales = portfolio_repo.sales_for_holding(conn, sale.holding_id)
    error = ledger_service.sell_edit_error(holding, sales, sale_id, parsed_date, quantity)
    if error:
        return _ledger_error(request, conn, error)

    rate = sale.usd_rate
    if parsed_date != sale.sold_on or rate is None:
        rate = await _rate_on(conn, holding.ticker, parsed_date)

    portfolio_repo.update_sale(conn, sale_id, parsed_date, quantity, sale_price, rate)
    return RedirectResponse(request.url_for("portfolio_transactions_page"), status_code=303)


# ---------------------------------------------------------------- dividends


@router.get("/portfolio/dividends", name="portfolio_dividends_page")
def portfolio_dividends_page(request: Request, conn=Depends(get_connection)):
    """
    Read-only, and never touches the network: it shows what the last refresh on
    My Portfolio stored, and says when that was.
    """
    context = {"active_page": "dividends", **_dividends_context(conn)}
    return templates.TemplateResponse(request, "portfolio_dividends.html", context)


@router.post("/portfolio/refresh", name="portfolio_refresh_fragment")
async def portfolio_refresh_fragment(
    request: Request,
    only_stale: str = Form(default=""),
    conn=Depends(get_connection),
):
    """
    Refetches quotes and returns the table fragment.

    `only_stale` is what the page's automatic on-load refresh sends, so a visit
    costs requests only for the tickers that have actually aged out. The button
    omits it and refetches everything.
    """
    tickers = portfolio_repo.held_tickers(conn)

    if only_stale.strip().lower() in ("1", "true", "yes"):
        quotes = portfolio_repo.fetch_quotes(conn)
        tickers = [t for t in tickers if valuation.is_stale(quotes.get(t))]

    # Lots added before the purchase-date rate existed, or whose lookup failed.
    # Backfilled here rather than on page load: it needs the network, and a
    # historical rate is worth exactly one attempt per refresh.
    missing_rates = portfolio_repo.holdings_missing_purchase_rate(conn)

    if tickers or missing_rates:
        async with _open_client() as client:
            for quote, payments in await portfolio_refresh.fetch_all(client, tickers):
                portfolio_repo.upsert_quote(conn, quote)
                # Replaced wholesale rather than appended, so a restated or
                # withdrawn payment corrects itself instead of persisting.
                if payments:
                    portfolio_repo.replace_dividends(conn, quote.ticker, payments)

            if missing_rates:
                # Read back AFTER the upserts, so a lot whose currency was only
                # just discovered gets its rate on this same pass.
                currencies = {t: q.currency for t, q in portfolio_repo.fetch_quotes(conn).items()}
                rates = await portfolio_refresh.backfill_purchase_rates(
                    client, missing_rates, currencies.get
                )
                for holding_id, rate in rates.items():
                    portfolio_repo.set_purchase_usd_rate(conn, holding_id, rate)

    return _table_fragment(request, conn)
