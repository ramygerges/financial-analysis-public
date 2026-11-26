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
from app.db import migrations, schema_check
from app.db.engine import get_engine
from app.db.repositories import screener
from app.db.repositories.screener import ScreenerFilters
from app.services.fmp_client import FMPClient
from app.services.ingestion import discover_new_tickers, ingest_ticker
from app.services import ingest_diagnostics, providers
from app.services.usd_rates import fetch_usd_rates

cli = typer.Typer(help="Financial analysis: ingest statements and screen companies.", no_args_is_help=True)


def _client() -> FMPClient:
    settings = get_settings()
    return FMPClient(
        providers.fmp_api_key(),
        timeout=settings.fmp_timeout_seconds,
        concurrency=settings.fmp_concurrency,
    )


@cli.command("populate-ticker")
def populate_ticker(
    ticker: str = typer.Argument(..., help="Ticker symbol, e.g. AAPL or 054950.KQ"),
    period: str = typer.Option("annual", help="annual or quarter"),
    source: str = typer.Option(
        providers.FMP,
        help="Where to read from: 'fmp', or for listings FMP doesn't carry 'dart' (Korea), 'mops' (Taiwan), "
        "'hkex', 'yahoo' or 'filings'.",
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
    market_cap_min: int = typer.Option(None, help="Minimum market cap, in US dollars"),
    net_cash: bool = typer.Option(False, "--net-cash", help="Only market cap < net cash: cash & short-term investments less short- and long-term debt"),
    buybacks: bool = typer.Option(False, "--buybacks", help="Only share count shrinking >=5%/yr"),
    industry: str = typer.Option(None, help='Only this industry, e.g. "Software - Application"'),
    sort_by: str = typer.Option("market_cap"),
    sort_order: str = typer.Option("desc"),
    limit: int = typer.Option(25),
):
    """Run the screener and print matching companies, market caps in US dollars."""
    filters = ScreenerFilters(
        period=period,
        exclude_seen=not include_seen,
        pe_ratio_max=pe_max,
        roce_min=roce_min,
        market_cap_min=market_cap_min,
        market_cap_less_than_net_cash="true" if net_cash else None,
        shares_dropping_cagr_5pct=buybacks,
        industry=industry,
        sort_by=sort_by,
        sort_order=sort_order,
    )

    with get_engine().connect() as conn:
        rates = asyncio.run(fetch_usd_rates(screener.statement_currency_dates(conn, filters.period)))
        total = screener.count(conn, filters, usd_rates=rates)
        rows = screener.search(conn, filters, limit=limit, usd_rates=rates)

    typer.echo(f"{total} match(es); showing {len(rows)}\n")
    typer.echo(f"{'TICKER':<10} {'MARKET CAP (USD)':>18} {'PE':>8} {'EV/OI':>8} {'ROCE':>8}  NAME")
    for row in rows:
        def fmt(value, places=2):
            return f"{float(value):.{places}f}" if value is not None else "-"

        market_cap = "-" if row["market_cap_usd"] is None else f"{row['market_cap_usd']:,.0f}"
        typer.echo(
            f"{row['ticker']:<10} {market_cap:>18} {fmt(row['pe_ratio']):>8} "
            f"{fmt(row['ev_oi']):>8} {fmt(row['roce']):>8}  {row['name'][:40]}"
        )


# ------------------------------------------------------------------ migrations


_STATE_LABEL = {
    migrations.State.APPLIED: ("applied", typer.colors.GREEN),
    migrations.State.PENDING: ("PENDING", typer.colors.YELLOW),
    migrations.State.UNRECORDED: ("unrecorded", typer.colors.CYAN),
    migrations.State.UNKNOWN: ("UNKNOWN", typer.colors.RED),
}


def _print_status(entries) -> None:
    for entry in entries:
        label, colour = _STATE_LABEL[entry.state]
        detail = ""
        if entry.state is migrations.State.APPLIED:
            detail = f"  {entry.applied_at:%Y-%m-%d %H:%M}"
            if entry.baselined:
                detail += " (baselined)"
            if entry.checksum_changed:
                detail += typer.style("  [file changed since it was applied]", fg=typer.colors.YELLOW)
            elif not entry.checksum_recorded:
                detail += typer.style("  [self-recorded; checksum not verified]", fg=typer.colors.BRIGHT_BLACK)
        typer.echo(f"  {typer.style(label, fg=colour):<22} {entry.filename}{detail}")


@cli.command("migrate-status")
def migrate_status():
    """
    Show which migrations this database has had.

    Read-only: it does not create the ledger, so it is safe to point at anything.
    """
    with get_engine().connect() as conn:
        entries = migrations.status(conn)
        has_ledger = migrations.ledger_exists(conn)
        orphans = migrations.orphaned(conn)

    if not entries:
        typer.echo("No migrations found in migrations/.")
        return

    if not has_ledger:
        typer.secho(
            "No migration ledger on this database yet - state below is inferred from the schema itself.",
            fg=typer.colors.YELLOW,
        )
    _print_status(entries)

    pending = [e for e in entries if e.state in (migrations.State.PENDING, migrations.State.UNKNOWN)]
    unrecorded = [e for e in entries if e.state is migrations.State.UNRECORDED]

    typer.echo("")
    if pending:
        typer.secho(f"{len(pending)} to apply:  financial-analysis migrate", fg=typer.colors.YELLOW)
    if unrecorded:
        typer.secho(
            f"{len(unrecorded)} already applied but unrecorded (this database predates the ledger):"
            "  financial-analysis migrate --baseline",
            fg=typer.colors.CYAN,
        )
    if not pending and not unrecorded:
        typer.secho("Up to date.", fg=typer.colors.GREEN)

    if orphans:
        # The normal aftermath of a squash. Nothing reads these rows; saying so
        # is better than leaving them to be discovered and puzzled over.
        typer.secho(
            f"\n{len(orphans)} ledger row(s) name a migration no longer in migrations/ "
            "(expected after a squash; harmless):",
            fg=typer.colors.BRIGHT_BLACK,
        )
        for name in orphans:
            typer.secho(f"  {name}", fg=typer.colors.BRIGHT_BLACK)


@cli.command("migrate")
def migrate(
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would run, change nothing."),
    baseline: bool = typer.Option(
        False,
        "--baseline",
        help="Record migrations the schema shows are ALREADY applied, without running them. "
        "For a database that predates the ledger.",
    ),
    force_unknown: bool = typer.Option(
        False,
        "--force-unknown",
        help="Also run migrations with no probe, which cannot be checked against the schema first.",
    ),
):
    """
    Apply the migrations in migrations/ that this database has not had.

    The only command in this application that runs DDL. Nothing served over HTTP
    creates or alters a table.
    """
    engine = get_engine()
    with engine.connect() as conn:
        entries = migrations.status(conn)

        if baseline:
            targets = [e for e in entries if e.state is migrations.State.UNRECORDED]
            if not targets:
                typer.secho("Nothing to baseline - no migration is applied-but-unrecorded.", fg=typer.colors.GREEN)
                raise typer.Exit()

            typer.echo("These are already applied according to the schema, and will be RECORDED, not run:")
            for entry in targets:
                typer.echo(f"  {entry.filename}")
            if dry_run:
                typer.secho("\n--dry-run: nothing written.", fg=typer.colors.YELLOW)
                raise typer.Exit()

            migrations.ensure_ledger(conn)
            for entry in targets:
                migrations.record(conn, entry.migration, baselined=True)
            typer.secho(f"\nRecorded {len(targets)} migration(s) as already applied.", fg=typer.colors.GREEN)
            raise typer.Exit()

        unrecorded = [e for e in entries if e.state is migrations.State.UNRECORDED]
        if unrecorded:
            # Running these would fail on a duplicate column or an existing
            # table, so stop before touching anything rather than half-way
            # through the list.
            typer.secho(
                f"{len(unrecorded)} migration(s) have already been applied but are not recorded:",
                fg=typer.colors.RED,
            )
            for entry in unrecorded:
                typer.echo(f"  {entry.filename}")
            typer.secho(
                "\nRun `financial-analysis migrate --baseline` first to record them, then migrate again.",
                fg=typer.colors.YELLOW,
            )
            raise typer.Exit(code=1)

        unknown = [e for e in entries if e.state is migrations.State.UNKNOWN]
        if unknown and not force_unknown:
            typer.secho(
                f"{len(unknown)} migration(s) have no probe, so whether they have already run "
                "cannot be checked against the schema:",
                fg=typer.colors.RED,
            )
            for entry in unknown:
                typer.echo(f"  {entry.filename}")
            typer.secho(
                "\nAdd a probe in app/db/migrations.py, or re-run with --force-unknown if you are "
                "certain they have not run.",
                fg=typer.colors.YELLOW,
            )
            raise typer.Exit(code=1)

        targets = [e for e in entries if e.state in (migrations.State.PENDING, migrations.State.UNKNOWN)]
        if not targets:
            typer.secho("Up to date - nothing to apply.", fg=typer.colors.GREEN)
            raise typer.Exit()

        typer.echo(f"{len(targets)} migration(s) to apply, in order:")
        for entry in targets:
            typer.echo(f"  {entry.filename}")
        if dry_run:
            typer.secho("\n--dry-run: nothing applied.", fg=typer.colors.YELLOW)
            raise typer.Exit()

        migrations.ensure_ledger(conn)
        typer.echo("")
        for entry in targets:
            try:
                count = migrations.apply(conn, entry.migration)
            except Exception as exc:
                # MySQL commits DDL implicitly, so a failure part-way through a
                # file leaves what ran in place and nothing recorded. Say so -
                # the next run will report it as still outstanding.
                typer.secho(f"  FAILED  {entry.filename}: {exc}", fg=typer.colors.RED)
                typer.secho(
                    "\nStopped. Any statements before the failing one in that file HAVE been applied "
                    "(MySQL commits DDL implicitly) and it is NOT recorded as applied. "
                    "Fix it, then run `financial-analysis migrate-status`.",
                    fg=typer.colors.YELLOW,
                )
                raise typer.Exit(code=1)
            typer.secho(f"  applied {entry.filename} ({count} statement(s))", fg=typer.colors.GREEN)

        typer.secho(f"\nApplied {len(targets)} migration(s).", fg=typer.colors.GREEN)

        # The squashed schema is all CREATE TABLE IF NOT EXISTS, which cannot add
        # a COLUMN to a table that already exists - MySQL has no
        # `ADD COLUMN IF NOT EXISTS`. So "applied" is not the same as "correct",
        # and the only honest thing is to look again and say what is still wrong.
        report = schema_check.check(conn)
        if report.has_schema_gap:
            typer.secho(
                "\nBUT THE SCHEMA IS STILL INCOMPLETE - these could not be created by a "
                "CREATE TABLE IF NOT EXISTS, and need adding by hand:",
                fg=typer.colors.RED,
            )
            for name in report.missing_tables:
                typer.echo(f"  missing table:  {name}")
            for name in report.missing_columns:
                typer.echo(f"  missing column: {name}")
            raise typer.Exit(code=1)


@cli.command("demo-reset")
def demo_reset():
    """
    Put the demo's database back as the seed left it: every change visitors
    made is gone. Refused unless DEMO_MODE is on and every stored company is
    one of the demo's made-up ones (app/demo_seed.py).
    """
    from app import demo_seed

    with get_engine().connect() as conn:
        try:
            demo_seed.reset(conn)
        except demo_seed.ResetRefused as exc:
            typer.secho(f"Not reset: {exc}", fg=typer.colors.RED)
            raise typer.Exit(code=1)
    typer.secho("The demo is back as the seed left it.", fg=typer.colors.GREEN)


if __name__ == "__main__":
    cli()
