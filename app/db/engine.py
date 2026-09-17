import time

import sqlalchemy as sa

from app.config import get_settings

_engine: sa.Engine | None = None


def get_engine() -> sa.Engine:
    """
    Process-wide connection-pooled engine, created lazily on first use.

    `pool_pre_ping` matters concretely for a long-lived dev/admin process: without
    it, a connection MySQL closed for being idle past `wait_timeout` surfaces as a
    confusing "MySQL server has gone away" error on the next request instead of
    being transparently replaced. The old app opened a brand-new unpooled
    `mysql.connector.connect()` per request instead.
    """
    global _engine
    if _engine is None:
        settings = get_settings()
        _engine = sa.create_engine(
            settings.database_url,
            pool_size=5,
            max_overflow=5,
            pool_pre_ping=True,
            pool_recycle=1800,
        )
    return _engine


def dispose_engine() -> None:
    global _engine
    if _engine is not None:
        _engine.dispose()
        _engine = None


def ping() -> bool:
    try:
        with get_engine().connect() as conn:
            conn.execute(sa.text("SELECT 1"))
        return True
    except Exception:
        return False


def check_status() -> dict:
    """Live connectivity snapshot for the dashboard's status card."""
    started = time.perf_counter()
    try:
        with get_engine().connect() as conn:
            conn.execute(sa.text("SELECT 1"))
            company_count = None
            try:
                company_count = conn.execute(sa.text("SELECT COUNT(*) FROM companies")).scalar_one()
            except Exception:
                pass  # schema not applied yet - status is still "connected"
        return {
            "connected": True,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "company_count": company_count,
            "error": None,
        }
    except Exception as exc:
        return {
            "connected": False,
            "latency_ms": None,
            "company_count": None,
            "error": str(exc),
        }


def get_connection():
    """FastAPI dependency: yields a pooled connection, closed after the request."""
    with get_engine().connect() as conn:
        yield conn
