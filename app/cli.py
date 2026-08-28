"""
Command-line entry points, replacing the standalone `populate_companies.py`
and `populate_financial_statements_for_ticker.py` scripts.

Those duplicated the web app's ingestion logic wholesale; these call the same
`app.services.ingestion` functions the web routes use, so there's one
implementation to keep correct.

    financial-analysis populate-ticker AAPL --period annual
    financial-analysis populate-companies --country US --limit 25
    financial-analysis screen --roce-min 15 --limit 20
"""

import asyncio

import typer

from app.config import get_settings
from app.db.engine import get_engine
from app.db.repositories import screener
from app.db.repositories.screener import ScreenerFilters
from app.services.fmp_client import FMPClient
from app.services.ingestion import discover_new_tickers, ingest_ticker
from app.services import ingest_diagnostics, providers

cli = typer.Typer(help="Financial analysis: ingest statements and screen companies.", no_args_is_help=True)


def _client() -> FMPClient:
    settings = get_settings()
    return FMPClient(
        settings.financial_modeling_prep_api_key,
        timeout=settings.fmp_timeout_seconds,
        concurrency=settings.fmp_concurrency,
    )


@cli.command("populate-ticker")
def populate_ticker(
    ticker: str = typer.Argument(..., help="Ticker symbol, e.g. AAPL or 054950.KQ"),
    period: str = typer.Option("annual", help="annual or quarter"),
    source: str = typer.Option(
        providers.FMP,
        help="Where to read from: 'fmp', or 'dart' for Korean listings FMP doesn't carry.",
    ),
    replace: bool = typer.Option(
        False,
        "--replace",
        help="Re-fetch statements already stored for this ticker AND PERIOD. Needed after a mapping fix.",
    ),
):
    """Fetch and store every statement not already saved for one ticker."""
    source = providers.normalize_source(source)
    if not providers.is_source_available(ticker, source):
        offered = ", ".join(providers.available_sources(ticker))
        typer.secho(
            f"{providers.describe(source)} doesn't cover {ticker}. Available for this exchange: {offered}.",
            fg=typer.colors.RED,
        )
        raise typer.Exit(1)

    async def run():
        async with providers.open_provider(source) as client:
            # `connect()` is a sync context manager - nesting it rather than
            # chaining it onto the `async with` is required, not stylistic.
            with get_engine().connect() as conn:
                return await ingest_ticker(
                    conn, client, ticker, period, data_source=source, replace_existing=replace
                )

    result = asyncio.run(run())
    if not result.ok:
        typer.secho(f"{result.ticker}: {result.error}", fg=typer.colors.RED)
        hint = providers.suggestion_for(ticker, source)
        if hint:
            typer.secho(hint, fg=typer.colors.YELLOW)
        raise typer.Exit(1)

    if result.replaced:
        typer.secho(f"Cleared {result.replaced} existing {period} record(s) before re-fetching", fg=typer.colors.YELLOW)

    for level, message in ingest_diagnostics.summarise(result.diagnostics):
        typer.secho(message, fg=typer.colors.YELLOW if level == "warning" else None)

    typer.secho(
        f"{result.ticker}: {result.total_inserted} new record(s) "
        f"({result.income_statements} income, {result.balance_sheets} balance, "
        f"{result.cash_flow_statements} cash flow, {result.financial_metrics} metrics)",
        fg=typer.colors.GREEN,
    )


@cli.command("populate-companies")
def populate_companies(
    country: str = typer.Option(None, help="Country code, e.g. US"),
    market_cap_min: int = typer.Option(None, help="Minimum market cap"),
    market_cap_max: int = typer.Option(None, help="Maximum market cap"),
    limit: int = typer.Option(None, help="Max companies from the screener"),
    period: str = typer.Option("annual", help="annual or quarter"),
):
    """Discover companies via the FMP screener and ingest the ones not tracked yet."""

    async def run():
        # `connect()` is a sync context manager - nesting it rather than chaining
        # it onto the `async with` is required, not stylistic.
        async with _client() as client:
            with get_engine().connect() as conn:
                tickers, breakdown = await discover_new_tickers(
                    conn, client, country, market_cap_min, market_cap_max, limit
                )
                typer.echo(
                    f"Screener returned {breakdown['total_screened']}: {breakdown['new_tickers']} new, "
                    f"{breakdown['already_tracked']} tracked, {breakdown['skipped_etf_fund']} ETFs/funds"
                )
                if not tickers:
                    return []

                with typer.progressbar(length=len(tickers), label="Ingesting") as bar:

                    async def one(ticker: str):
                        result = await ingest_ticker(conn, client, ticker, period)
                        bar.update(1)
                        return result

                    return await asyncio.gather(*(one(t) for t in tickers), return_exceptions=True)

    results = asyncio.run(run())
    succeeded = [r for r in results if not isinstance(r, Exception) and r.ok]
    failed = [r for r in results if isinstance(r, Exception) or not r.ok]

    for result in failed:
        message = str(result) if isinstance(result, Exception) else f"{result.ticker}: {result.error}"
        typer.secho(f"  failed  {message}", fg=typer.colors.RED)

    typer.secho(f"{len(succeeded)} populated, {len(failed)} failed", fg=typer.colors.GREEN)


@cli.command("screen")
def screen(
    period: str = typer.Option("annual"),
    include_seen: bool = typer.Option(False, "--include-seen"),
    pe_max: float = typer.Option(None),
    roce_min: float = typer.Option(None),
    market_cap_min: int = typer.Option(None),
    net_cash: bool = typer.Option(False, "--net-cash", help="Only market cap < net cash"),
    buybacks: bool = typer.Option(False, "--buybacks", help="Only share count shrinking >=5%/yr"),
    sort_by: str = typer.Option("market_cap"),
    sort_order: str = typer.Option("desc"),
    limit: int = typer.Option(25),
):
    """Run the screener and print matching companies."""
    filters = ScreenerFilters(
        period=period,
        exclude_seen=not include_seen,
        pe_ratio_max=pe_max,
        roce_min=roce_min,
        market_cap_min=market_cap_min,
        market_cap_less_than_net_cash="true" if net_cash else None,
        shares_dropping_cagr_5pct=buybacks,
        sort_by=sort_by,
        sort_order=sort_order,
    )

    with get_engine().connect() as conn:
        total = screener.count(conn, filters)
        rows = screener.search(conn, filters, limit=limit)

    typer.echo(f"{total} match(es); showing {len(rows)}\n")
    typer.echo(f"{'TICKER':<10} {'MARKET CAP':>18} {'PE':>8} {'EV/OI':>8} {'ROCE':>8}  NAME")
    for row in rows:
        def fmt(value, places=2):
            return f"{float(value):.{places}f}" if value is not None else "-"

        typer.echo(
            f"{row['ticker']:<10} {row['market_cap'] or 0:>18,} {fmt(row['pe_ratio']):>8} "
            f"{fmt(row['ev_oi']):>8} {fmt(row['roce']):>8}  {row['name'][:40]}"
        )


if __name__ == "__main__":
    cli()
