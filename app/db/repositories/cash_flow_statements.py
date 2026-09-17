from dataclasses import asdict

from sqlalchemy.engine import Connection

from app.db.repositories import _rowmapping as _rm
from app.db.tables import cash_flow_statements as table
from app.models import CashFlowStatement


def fetch_all_for_company(conn: Connection, company_id: int) -> list[CashFlowStatement]:
    return _rm.fetch_all_for_company(conn, table, CashFlowStatement, company_id)


def fetch_all_for_company_and_period(conn: Connection, company_id: int, period: str) -> list[CashFlowStatement]:
    return _rm.fetch_all_for_company_and_period(conn, table, CashFlowStatement, company_id, period)


def fetch_existing_fiscal_dates(conn: Connection, company_id: int, period: str) -> set[str]:
    return _rm.fetch_existing_fiscal_dates(conn, table, company_id, period)


def bulk_insert_new(conn: Connection, statements: list[CashFlowStatement]) -> int:
    rows = [{k: v for k, v in asdict(s).items() if k not in ("id", "created")} for s in statements]
    return _rm.bulk_insert(conn, table, rows)


def delete_for_company_period_range(conn: Connection, company_id: int, period: str, from_date=None, to_date=None) -> int:
    return _rm.delete_for_company_period_range(conn, table, company_id, period, from_date, to_date)
