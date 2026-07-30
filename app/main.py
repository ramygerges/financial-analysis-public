from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.db.engine import dispose_engine, get_engine
from app.routers import (
    commands,
    consolidated_analysis,
    dashboard,
    delete_statements,
    metrics,
    populate_companies,
    screener,
)
from app.security import SameOriginMiddleware


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_engine()  # warm the connection pool
    yield
    dispose_engine()


app = FastAPI(title="Financial Analysis", version="2.0.0", lifespan=lifespan)

app.add_middleware(SameOriginMiddleware)
app.mount("/static", StaticFiles(directory="static"), name="static")

app.include_router(dashboard.router)
app.include_router(commands.router)
app.include_router(populate_companies.router)
app.include_router(delete_statements.router)
app.include_router(consolidated_analysis.router)
app.include_router(screener.router)
app.include_router(metrics.router)
