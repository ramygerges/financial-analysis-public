from fastapi import APIRouter, Form, Request

from app.config import get_settings
from app.db.engine import get_engine
from app.services import jobs
from app.services.fmp_client import FMPClient
from app.services.ingestion import ingest_ticker
from app.templating import templates

router = APIRouter()


@router.get("/commands", name="commands_page")
def commands_page(request: Request):
    return templates.TemplateResponse(
        request,
        "commands.html",
        {"active_page": "commands", "recent_jobs": jobs.registry.recent()},
    )


async def _run_ingestion(job: jobs.Job, ticker: str, period: str) -> None:
    """Background worker. Uses its own connection - the request's is long gone."""
    settings = get_settings()
    job.state = jobs.JobState.RUNNING
    job.log(f"Fetching {period} statements for {ticker} from Financial Modeling Prep…")

    try:
        async with FMPClient(
            settings.financial_modeling_prep_api_key,
            timeout=settings.fmp_timeout_seconds,
            concurrency=settings.fmp_concurrency,
        ) as client:
            with get_engine().connect() as conn:
                result = await ingest_ticker(conn, client, ticker, period)

        if not result.ok:
            job.log(result.error, "error")
            job.finish(jobs.JobState.FAILED, result.error)
            return

        if result.company_created:
            job.log(f"Created new company {ticker}", "success")
        else:
            job.log(f"Found existing company {ticker}")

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
async def commands_run(request: Request, ticker: str = Form(default=""), period: str = Form(default="annual")):
    ticker = ticker.strip().upper()
    period = period if period in ("annual", "quarter") else "annual"

    if not ticker:
        return templates.TemplateResponse(
            request, "partials/job_progress.html", {"job": None, "error": "Enter a ticker symbol."}
        )

    job = jobs.registry.create(f"Populate {ticker} ({period})", total=1)
    jobs.run_in_background(_run_ingestion(job, ticker, period))

    return templates.TemplateResponse(request, "partials/job_progress.html", {"job": job})


@router.get("/jobs/{job_id}", name="job_progress_fragment")
def job_progress_fragment(request: Request, job_id: str):
    job = jobs.registry.get(job_id)
    return templates.TemplateResponse(
        request,
        "partials/job_progress.html",
        {"job": job, "error": None if job else "That job is no longer available."},
    )
