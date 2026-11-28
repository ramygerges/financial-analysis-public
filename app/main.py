from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.db.engine import dispose_engine, get_engine
from app.db.schema_check import log_startup_report
from app.routers import (
    analyses,
    benchmark,
    commands,
    compare_fundamentals,
    compare_stocks,
    consolidated_analysis,
    dashboard,
    delete_statements,
    demo,
    metrics,
    populate_companies,
    portfolio,
    screener,
)
from app.public_demo import PublicDemoMiddleware, start_resets
from app.security import SameOriginMiddleware
from app.static_files import RevalidatedStaticFiles
from app.visit_alerts import VisitAlertsMiddleware
from app.visit_alerts import router as visit_alerts_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    engine = get_engine()  # warm the connection pool
    # Warns, never refuses to start. A missing migration used to surface as a
    # 500 mid-request on whichever page happened to touch the missing column;
    # this names it in the log at boot, and the dashboard card explains it. The
    # app still has to come up for that card to be readable.
    log_startup_report(engine)
    # The public demo going back to its seed on a schedule, when it is set to.
    resets = start_resets()
    yield
    if resets is not None:
        resets.cancel()
    dispose_engine()


app = FastAPI(title="Financial Analysis", version="2.0.0", lifespan=lifespan)

app.add_middleware(SameOriginMiddleware)
# Outside everything but visit alerts, so a refused request in the public demo
# never reaches a route.
app.add_middleware(PublicDemoMiddleware)
# Outermost, so it sees the pages the public demo serves in place of a tool's.
app.add_middleware(VisitAlertsMiddleware)
app.mount("/static", RevalidatedStaticFiles(directory="static"), name="static")

app.include_router(dashboard.router)
app.include_router(demo.router)
app.include_router(visit_alerts_router)
app.include_router(commands.router)
app.include_router(populate_companies.router)
app.include_router(delete_statements.router)
app.include_router(consolidated_analysis.router)
app.include_router(compare_fundamentals.router)
app.include_router(screener.router)
app.include_router(metrics.router)
app.include_router(portfolio.router)
app.include_router(benchmark.router)
app.include_router(compare_stocks.router)
app.include_router(analyses.router)
