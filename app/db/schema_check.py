"""
Does the live database match what app/db/tables.py says it should?

`tests/test_schema_drift.py` already keeps tables.py and tests/schema.sql honest
against each other. Nothing checked either of them against a REAL database, and
that was the actual hole: the local dev database sat two migrations behind in
silence until a page threw `Unknown column 'companies.data_source'` mid-request.

This turns that class of failure into a sentence on the dashboard and a line in
the startup log, naming the migration that would fix it.

Strictly read-only, and never raises: it is called from a request handler and
from startup, and a diagnostic that can take the app down with it is worse than
no diagnostic.
"""

import logging
from dataclasses import dataclass, field

import sqlalchemy as sa

from app.db import migrations
from app.db.tables import metadata, schema_migrations

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SchemaReport:
    ok: bool
    # Tables and columns declared in tables.py that the database does not have.
    missing_tables: list[str] = field(default_factory=list)
    missing_columns: list[str] = field(default_factory=list)
    # Migrations that would close the gap, by filename.
    outstanding_migrations: list[str] = field(default_factory=list)
    # Outstanding migrations whose SQL has NOT run (as opposed to ones that have
    # run but predate the ledger, which need `--baseline`, not `migrate`).
    pending_migrations: list[str] = field(default_factory=list)
    unrecorded_migrations: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def has_schema_gap(self) -> bool:
        """A real structural gap - something will fail at runtime."""
        return bool(self.missing_tables or self.missing_columns)

    @property
    def summary(self) -> str:
        if self.error:
            return f"Schema could not be checked: {self.error}"
        if self.has_schema_gap:
            missing = len(self.missing_tables) + len(self.missing_columns)
            return f"{missing} table/column(s) missing from the database"
        if self.pending_migrations:
            return f"{len(self.pending_migrations)} migration(s) not applied"
        if self.unrecorded_migrations:
            return f"{len(self.unrecorded_migrations)} migration(s) applied but not recorded"
        return "Schema up to date"

    @property
    def remedy(self) -> str | None:
        """The exact command to run, or None when there is nothing to do."""
        if self.error:
            return None
        if self.pending_migrations or self.has_schema_gap:
            return "financial-analysis migrate"
        if self.unrecorded_migrations:
            return "financial-analysis migrate --baseline"
        return None


def check(conn: sa.Connection) -> SchemaReport:
    try:
        inspector = sa.inspect(conn)
        existing = set(inspector.get_table_names())

        missing_tables, missing_columns = [], []
        for table in metadata.tables.values():
            # The ledger is infrastructure, not schema: its absence means "this
            # database predates migration tracking", which is reported through
            # the migration status below rather than as a missing table.
            if table.name == schema_migrations.name:
                continue
            if table.name not in existing:
                missing_tables.append(table.name)
                continue
            present = {col["name"] for col in inspector.get_columns(table.name)}
            missing_columns.extend(
                f"{table.name}.{col.name}" for col in table.columns if col.name not in present
            )

        entries = migrations.status(conn)
        pending = [
            e.filename for e in entries if e.state in (migrations.State.PENDING, migrations.State.UNKNOWN)
        ]
        unrecorded = [e.filename for e in entries if e.state is migrations.State.UNRECORDED]

        return SchemaReport(
            ok=not (missing_tables or missing_columns or pending or unrecorded),
            missing_tables=sorted(missing_tables),
            missing_columns=sorted(missing_columns),
            outstanding_migrations=pending + unrecorded,
            pending_migrations=pending,
            unrecorded_migrations=unrecorded,
        )
    except Exception as exc:  # pragma: no cover - a diagnostic must not raise
        logger.warning("Schema check failed: %s", exc)
        return SchemaReport(ok=False, error=str(exc))


def log_startup_report(engine: sa.Engine) -> SchemaReport:
    """
    Called from the app's lifespan. Warns rather than refuses to start: the
    dashboard is where the problem is explained, and an app that won't boot
    can't show it to you.
    """
    try:
        with engine.connect() as conn:
            report = check(conn)
    except Exception as exc:  # pragma: no cover - unreachable database at startup
        logger.warning("Could not check the database schema at startup: %s", exc)
        return SchemaReport(ok=False, error=str(exc))

    if report.ok:
        logger.info("Database schema is up to date.")
        return report

    logger.warning("DATABASE SCHEMA: %s", report.summary)
    for name in report.missing_tables:
        logger.warning("  missing table:  %s", name)
    for name in report.missing_columns:
        logger.warning("  missing column: %s", name)
    for name in report.pending_migrations:
        logger.warning("  not applied:    %s", name)
    for name in report.unrecorded_migrations:
        logger.warning("  applied, unrecorded: %s", name)
    if report.remedy:
        logger.warning("  fix with: %s", report.remedy)
    return report
