import asyncio

from fastapi import APIRouter, Form, Request

from app.config import get_settings
from app.db.engine import get_engine
from app.services import jobs
from app.services.fmp_client import FMPClient
from app.services.ingestion import discover_new_tickers, ingest_ticker
from app.templating import templates

router = APIRouter()


@router.get("/populate-companies", name="populate_companies_page")
def populate_companies_page(request: Request):
    return templates.TemplateResponse(
        request,
        "populate_companies.html",
        {"active_page": "populate", "recent_jobs": jobs.registry.recent()},
    )


async def _run_bulk_populate(
    job: jobs.Job,
    period: str,
    country: str | None,
    market_cap_lower_limit: int | None,
    market_cap_upper_limit: int | None,
    limit: int | None,
) -> None:
    settings = get_settings()
    job.state = jobs.JobState.RUNNING
    job.log("Running the Financial Modeling Prep stock screener…")

    processed = failed = 0
    try:
        async with FMPClient(
            settings.financial_modeling_prep_api_key,
            timeout=settings.fmp_timeout_seconds,
            concurrency=settings.fmp_concurrency,
        ) as client:
            with get_engine().connect() as conn:
                tickers, breakdown = await discover_new_tickers(
                    conn, client, country, market_cap_lower_limit, market_cap_upper_limit, limit
                )

                job.log(
                    f"Screener returned {breakdown['total_screened']} stocks: "
                    f"{breakdown['new_tickers']} new, {breakdown['already_tracked']} already tracked, "
                    f"{breakdown['skipped_etf_fund']} ETFs/funds skipped"
                )
                job.summary = dict(breakdown, processed=0, failed=0)

                if not tickers:
                    job.log("Nothing new to populate.", "warning")
                    job.finish(jobs.JobState.SUCCEEDED)
                    return

                job.total = len(tickers)
                lock = asyncio.Lock()

                async def ingest_one(ticker: str):
                    nonlocal processed, failed
                    result = await ingest_ticker(conn, client, ticker, period)
                    async with lock:
                        job.completed += 1
                        if result.ok:
                            processed += 1
                            job.log(f"{ticker}: {result.total_inserted} record(s) stored", "success")
                        else:
                            failed += 1
                            job.log(f"{ticker}: {result.error}", "error")
                        job.summary.update(processed=processed, failed=failed)

                # Bounded by the client's semaphore; return_exceptions so one bad
                # ticker can't abort the batch (matching the original's per-ticker
                # try/except/continue, but concurrent instead of serial).
                results = await asyncio.gather(*(ingest_one(t) for t in tickers), return_exceptions=True)
                for ticker, outcome in zip(tickers, results):
                    if isinstance(outcome, Exception):
                        failed += 1
                        job.log(f"{ticker}: {type(outcome).__name__}: {outcome}", "error")
                job.summary.update(processed=processed, failed=failed)

        job.log(f"Done — {processed} populated, {failed} failed", "success" if processed else "warning")
        job.finish(jobs.JobState.SUCCEEDED)

    except Exception as exc:
        job.log(f"{type(exc).__name__}: {exc}", "error")
        job.finish(jobs.JobState.FAILED, str(exc))


@router.post("/populate-companies", name="populate_companies_run")
async def populate_companies_run(
    request: Request,
    period: str = Form(default="annual"),
    country: str = Form(default=""),
    market_cap_lower_limit: str = Form(default=""),
    market_cap_upper_limit: str = Form(default=""),
    limit: str = Form(default=""),
):
    def as_int(raw: str) -> int | None:
        raw = (raw or "").strip()
        return int(raw) if raw.lstrip("-").isdigit() else None

    lower, upper = as_int(market_cap_lower_limit), as_int(market_cap_upper_limit)
    if lower is not None and upper is not None and lower >= upper:
        return templates.TemplateResponse(
            request,
            "partials/job_progress.html",
            {"job": None, "error": "Market cap lower limit must be less than the upper limit."},
        )

    period = period if period in ("annual", "quarter") else "annual"
    job = jobs.registry.create(f"Populate companies ({period})")
    jobs.run_in_background(
        _run_bulk_populate(job, period, (country or "").strip() or None, lower, upper, as_int(limit))
    )

    return templates.TemplateResponse(request, "partials/job_progress.html", {"job": job})
