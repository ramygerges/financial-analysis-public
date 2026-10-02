from fastapi import APIRouter, Form, Request

from app.db.engine import get_engine
from app.services import ingest_diagnostics, jobs, providers
from app.services.filings_client import tickers_with_filings
from app.services.ingestion import ingest_ticker
from app.templating import templates

router = APIRouter()


@router.get("/commands", name="commands_page")
def commands_page(request: Request):
    return templates.TemplateResponse(
        request,
        "commands.html",
        {
            "active_page": "commands",
            "recent_jobs": jobs.registry.recent(),
            # The dropdown is built client-side as the ticker is typed, but the
            # suffix -> fallback map stays server-owned so there is one source of
            # truth for it - the same one `is_source_available` enforces with.
            "source_options": {
                "fallbacks": providers.FALLBACK_BY_SUFFIX,
                "filed": tickers_with_filings(),
                "labels": {name: providers.describe(name) for name in providers.DATA_SOURCES},
            },
        },
    )


async def run_ingestion(
    job: jobs.Job, ticker: str, period: str, source: str = providers.FMP, replace: bool = False
) -> None:
    """
    Background worker. Uses its own connection - the request's is long gone.

    Public because Consolidated Analysis' Update runs it too, so a fetch started
    from that page logs exactly what one started here does.
    """
    job.state = jobs.JobState.RUNNING
    job.log(f"Fetching {period} statements for {ticker} from {providers.describe(source)}…")
    if source == providers.DART:
        # Worth saying up front rather than leaving the operator to wonder why
        # some consolidated-analysis columns came back empty - and, now that the
        # notes are read too, why a DART ingest takes noticeably longer than it
        # used to.
        job.log(
            "DART publishes filings only, so financial metrics are computed from the statements.",
            "info",
        )
        if period == "annual":
            job.log(
                "Reading depreciation from each year's filing notes — one extra document "
                "per fiscal year, so this takes a minute or so longer.",
                "info",
            )
        else:
            job.log("Depreciation is annual-only: quarterly filings report it year-to-date.", "info")

    try:
        async with providers.open_provider(source) as client:
            with get_engine().connect() as conn:
                result = await ingest_ticker(
                    conn, client, ticker, period, data_source=source, replace_existing=replace
                )

        if not result.ok:
            job.log(result.error, "error")
            hint = providers.suggestion_for(ticker, source)
            if hint:
                job.log(hint, "info")
            job.finish(jobs.JobState.FAILED, result.error)
            return

        if result.replaced:
            job.log(f"Cleared {result.replaced} existing {period} record(s) before re-fetching", "warning")

        if result.company_created:
            job.log(f"Created new company {ticker}", "success")
        else:
            job.log(f"Found existing company {ticker}")

        for level, message in ingest_diagnostics.summarise(result.diagnostics):
            job.log(message, level)

        for label, count in [
            ("income statements", result.income_statements),
            ("balance sheets", result.balance_sheets),
            ("cash flow statements", result.cash_flow_statements),
            ("financial metrics", result.financial_metrics),
        ]:
            job.log(f"{count} new {label}", "success" if count else "info")

        job.summary = {
            "ticker": ticker,
            "period": period,
            "source": providers.describe(source),
            "income_statements": result.income_statements,
            "balance_sheets": result.balance_sheets,
            "cash_flow_statements": result.cash_flow_statements,
            "financial_metrics": result.financial_metrics,
            "total": result.total_inserted,
        }
        job.completed = job.total = 1
        job.log(
            f"Done — {result.total_inserted} new record(s) stored"
            if result.total_inserted
            else "Done — everything was already up to date",
            "success",
        )
        job.finish(jobs.JobState.SUCCEEDED)

    except Exception as exc:
        job.log(f"{type(exc).__name__}: {exc}", "error")
        job.finish(jobs.JobState.FAILED, str(exc))


@router.post("/commands", name="commands_run")
async def commands_run(
    request: Request,
    ticker: str = Form(default=""),
    period: str = Form(default="annual"),
    source: str = Form(default=providers.FMP),
    replace: str = Form(default=""),
):
    ticker = ticker.strip().upper()
    period = period if period in ("annual", "quarter") else "annual"

    try:
        source = providers.normalize_source(source)
    except providers.UnknownDataSource as exc:
        return templates.TemplateResponse(
            request, "partials/job_progress.html", {"job": None, "error": str(exc)}
        )

    if not ticker:
        return templates.TemplateResponse(
            request, "partials/job_progress.html", {"job": None, "error": "Enter a ticker symbol."}
        )

    # The dropdown already hides sources an exchange has no fallback for, but a
    # posted form is not obliged to have used the dropdown.
    if not providers.is_source_available(ticker, source):
        offered = ", ".join(providers.describe(name) for name in providers.available_sources(ticker))
        return templates.TemplateResponse(
            request,
            "partials/job_progress.html",
            {
                "job": None,
                "error": (
                    f"{providers.describe(source)} doesn't cover {ticker}. "
                    f"Available for this exchange: {offered}."
                ),
            },
        )

    replacing = bool(replace)
    title = f"Populate {ticker} ({period}, {source}{', replace' if replacing else ''})"
    job = jobs.registry.create(title, total=1)
    jobs.run_in_background(run_ingestion(job, ticker, period, source, replacing))

    return templates.TemplateResponse(request, "partials/job_progress.html", {"job": job})


@router.get("/jobs/{job_id}", name="job_progress_fragment")
def job_progress_fragment(request: Request, job_id: str):
    job = jobs.registry.get(job_id)
    return templates.TemplateResponse(
        request,
        "partials/job_progress.html",
        {"job": job, "error": None if job else "That job is no longer available."},
    )
