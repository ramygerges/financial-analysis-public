"""
Applying the SQL files in migrations/, and remembering which ones ran.

Before this existed there was no record at all: the files were applied by hand
and the only way to discover that a database had missed one was for a page to
500 on the column it was supposed to add. That is exactly how the local dev
database was found to be two migrations behind - `/metrics/1` died on
"Unknown column 'companies.data_source'".

THE DDL RULE, restated rather than broken. The web app still never runs DDL:
`status()` and everything the dashboard calls are pure reads, and a request can
no more create the ledger than it can create a table. `apply()` is reached only
from `financial-analysis migrate`, which you type. That is the whole of the
change - DDL moved from "you, at a mysql prompt" to "you, at a CLI command that
writes down what it did".

BASELINING, which is the part that matters for a database that predates this.
A ledger that starts empty calls every migration pending, and re-running one is
not always harmless. So each migration also carries a PROBE: a read-only
question to the live schema that answers "has this already been applied?". A
migration whose probe says yes but whose ledger row is missing is reported as
`unrecorded`, and `--baseline` records it without running it.

The probes are what make the first run against an existing database safe. They
are deliberately per-migration and hand-written, because "did this run?" is a
question only the migration itself can answer.
"""

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.engine import Connection

from app.db.tables import schema_migrations as ledger

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent.parent / "migrations"


class State(str, Enum):
    APPLIED = "applied"
    """In the ledger. Nothing to do."""

    PENDING = "pending"
    """Not in the ledger, and the schema confirms it has not run. `migrate` runs it."""

    UNRECORDED = "unrecorded"
    """
    Not in the ledger, but the schema says it has already been applied - the
    normal state of every migration on a database that predates this ledger.
    `migrate --baseline` records it without running it.
    """

    UNKNOWN = "unknown"
    """
    Not in the ledger and it has no probe, so whether it ran cannot be
    determined from the schema. Treated as pending, and flagged as needing a
    look before it runs.
    """


@dataclass(frozen=True, slots=True)
class Migration:
    filename: str
    path: Path

    @property
    def sql(self) -> str:
        return self.path.read_text()

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.path.read_bytes()).hexdigest()


@dataclass(frozen=True, slots=True)
class MigrationStatus:
    migration: Migration
    state: State
    applied_at: datetime | None = None
    baselined: bool = False
    # True when the file has changed since it was applied. Not an error - it is
    # usually a comment edit - but it is the only warning you will get that an
    # applied migration no longer says what it said.
    checksum_changed: bool = False
    # False when the row was written by the migration itself, which cannot know
    # its own hash - so there is nothing to compare against later.
    checksum_recorded: bool = True

    @property
    def filename(self) -> str:
        return self.migration.filename

    @property
    def is_outstanding(self) -> bool:
        """Needs `migrate` (or `--baseline`) before the schema is current."""
        return self.state is not State.APPLIED


# ------------------------------------------------------------------- probes
#
# Each answers, read-only: does the live schema already show this migration's
# effect? A migration with no entry here reports UNKNOWN when unrecorded, which
# is honest about the one thing this design cannot infer.


def _has_column(inspector, table: str, column: str) -> bool:
    if table not in inspector.get_table_names():
        return False
    return any(col["name"] == column for col in inspector.get_columns(table))


def _column_is_nullable(inspector, table: str, column: str) -> bool:
    if table not in inspector.get_table_names():
        return False
    return any(col["name"] == column and col["nullable"] for col in inspector.get_columns(table))


def _has_tables(inspector, *tables: str) -> bool:
    existing = set(inspector.get_table_names())
    return all(table in existing for table in tables)


_CREATE_TABLE = re.compile(r"CREATE TABLE (?:IF NOT EXISTS )?(\w+)\s*\((.*?)^\s*\);", re.S | re.M)
# One ALTER may add SEVERAL columns in a single statement, which is how they are
# usually written - so the table name and the column names are matched
# separately, over the whole statement, rather than as one pattern that would
# silently see only the first ADD.
_ALTER_TABLE = re.compile(r"ALTER TABLE\s+(\w+)(.*?);", re.S | re.I)
_ADD_COLUMN = re.compile(r"ADD COLUMN\s+(\w+)", re.I)
# A rename: the old name, then the new one.
_CHANGE_COLUMN = re.compile(r"CHANGE COLUMN\s+(\w+)\s+(\w+)", re.I)
_CONSTRAINT = re.compile(r"(PRIMARY KEY|UNIQUE|INDEX|KEY|FOREIGN KEY|CONSTRAINT)\b", re.I)


def parse_create_tables(sql: str) -> dict[str, set[str]]:
    """
    {table -> column names} from the CREATE TABLE statements in one file.

    Deliberately small and specific to this repo's own DDL, which is regular:
    one column per line, constraint lines recognised by their leading keyword.
    It is not a SQL parser and does not need to be - it exists so a migration
    can be checked against a live schema without anyone hand-maintaining a list
    of what that migration creates.
    """
    tables = {}
    for name, body in _CREATE_TABLE.findall(sql):
        columns = set()
        for line in body.splitlines():
            line = line.strip().rstrip(",")
            if not line or line.startswith("--") or _CONSTRAINT.match(line):
                continue
            columns.add(line.split()[0])
        tables[name] = columns
    return tables


def cumulative_schema(directory: Path | None = None) -> dict[str, set[str]]:
    """
    The schema every migration in order adds up to: the initial file's CREATEs
    plus each later file's ADD COLUMNs, with its CHANGE COLUMNs' renames.

    This is what `tests/test_migrations.py` compares against app/db/tables.py,
    so the chain as a whole is proved to produce the schema the app queries -
    rather than freezing the squashed file the moment a new migration lands.
    """
    schema: dict[str, set[str]] = {}
    for migration in discover(directory):
        sql = migration.sql
        for table, columns in parse_create_tables(sql).items():
            schema.setdefault(table, set()).update(columns)
        # Comments stripped first: a `--` line mentioning a semicolon would
        # otherwise cut an ALTER statement short.
        for table, body in _ALTER_TABLE.findall(_LINE_COMMENT.sub("", sql)):
            columns = schema.setdefault(table, set())
            columns.update(_ADD_COLUMN.findall(body))
            for old, new in _CHANGE_COLUMN.findall(body):
                columns.discard(old)
                columns.add(new)
    return schema


def _schema_of(filename: str):
    """
    Probe factory: is everything THAT migration's own CREATEs declare present?

    Scoped to the file rather than to app/db/tables.py on purpose. A probe that
    checked the current declared schema would start answering "no" the moment a
    LATER migration added a column - reporting an applied migration as pending,
    on a database that had run it perfectly.

    Strict about columns, not just tables. A database with all the tables but
    one missing column would otherwise be baselined - recorded as applied while
    still broken - and the squashed initial file cannot fix a missing column
    afterwards (MySQL has no `ADD COLUMN IF NOT EXISTS`). Answering "no" routes
    it to `migrate`, which applies what it can and then reports what is left.
    """

    def probe(inspector) -> bool:
        path = MIGRATIONS_DIR / filename
        if not path.is_file():
            return False
        existing = set(inspector.get_table_names())
        for table, columns in parse_create_tables(path.read_text()).items():
            # The ledger is excluded: its absence means "never migrated", which
            # is what this probe is being asked about, not a hole in the schema.
            if table == ledger.name:
                continue
            if table not in existing:
                return False
            present = {col["name"] for col in inspector.get_columns(table)}
            if columns - present:
                return False
        return True

    return probe


# One entry, because there is one migration: the schema was squashed into
# `001_initial_schema.sql`. A new migration added later needs its own probe here
# - `tests/test_migrations.py` fails if one is missing.
PROBES = {
    "001_initial_schema.sql": _schema_of("001_initial_schema.sql"),
    "002_add_holding_purchase_usd_rate.sql": lambda i: _has_column(
        i, "portfolio_holdings", "purchase_usd_rate"
    ),
    "003_add_quote_dividend_amounts.sql": lambda i: _has_column(i, "portfolio_quotes", "dividend_ttm"),
    "004_add_dividend_history.sql": lambda i: _has_tables(i, "portfolio_dividends"),
    "005_add_lot_sales.sql": lambda i: _has_tables(i, "portfolio_sales"),
    "006_add_analysis_framework.sql": lambda i: _has_tables(
        i, "framework_sections", "framework_headings", "framework_questions"
    ),
    "007_add_business_analyses.sql": lambda i: (
        _has_tables(i, "analyses")
        and _has_column(i, "framework_sections", "analysis_id")
        and _has_column(i, "framework_questions", "answer")
    ),
    "008_add_question_prompts.sql": lambda i: _has_column(i, "framework_questions", "prompt"),
    "009_add_consolidated_row_order.sql": lambda i: _has_tables(i, "consolidated_row_order"),
    "010_add_question_monitoring.sql": lambda i: _has_column(i, "framework_questions", "monitored_at"),
    "011_add_analysis_verdict.sql": lambda i: _has_column(i, "analyses", "verdict"),
    "012_add_analysis_eli5_thesis.sql": lambda i: _has_column(i, "analyses", "thesis_eli5"),
    "013_add_consolidated_row_visibility.sql": lambda i: _has_tables(i, "consolidated_row_visibility"),
    "014_add_screener_columns.sql": lambda i: _has_tables(i, "screener_column_order", "screener_column_visibility"),
}


# ------------------------------------------------------------------ discovery


def discover(directory: Path | None = None) -> list[Migration]:
    """Every .sql file in migrations/, in filename order - which is why they are numbered."""
    directory = directory or MIGRATIONS_DIR
    if not directory.is_dir():
        return []
    return [Migration(filename=path.name, path=path) for path in sorted(directory.glob("*.sql"))]


# --------------------------------------------------------------------- ledger


def ledger_exists(conn: Connection) -> bool:
    return sa.inspect(conn).has_table(ledger.name)


def ensure_ledger(conn: Connection) -> bool:
    """
    Create the ledger if it is missing. Returns whether it had to.

    The one piece of DDL the application issues, and only from the `migrate`
    command - a ledger cannot record the migration that would have created it,
    so it bootstraps itself the way every migration tool's does.
    """
    if ledger_exists(conn):
        return False
    ledger.create(conn)
    conn.commit()
    return True


def applied_rows(conn: Connection) -> dict[str, sa.RowMapping]:
    """Empty when the ledger does not exist yet - a read-only caller must not create it."""
    if not ledger_exists(conn):
        return {}
    rows = conn.execute(sa.select(ledger)).mappings()
    return {row["filename"]: row for row in rows}


def record(conn: Connection, migration: Migration, baselined: bool = False) -> None:
    """
    Write the ledger row, replacing one that is already there.

    An upsert rather than an insert because a migration may record ITSELF - the
    initial-schema file ends with its own INSERT, so that applying it by hand
    leaves a correctly-recorded database. That row carries a NULL checksum,
    since a file cannot contain its own hash; when the CLI is the one applying
    it, this call then fills the real value in.
    """
    values = {
        "filename": migration.filename,
        "applied_at": datetime.now(),
        "checksum": migration.checksum,
        "baselined": baselined,
    }
    statement = mysql_insert(ledger).values(**values)
    conn.execute(
        statement.on_duplicate_key_update(
            applied_at=values["applied_at"], checksum=values["checksum"], baselined=values["baselined"]
        )
    )
    conn.commit()


# --------------------------------------------------------------------- status


def status(conn: Connection, directory: Path | None = None) -> list[MigrationStatus]:
    """
    Read-only. Safe to call from a request, and from a database with no ledger.
    """
    recorded = applied_rows(conn)
    inspector = sa.inspect(conn)
    report = []

    for migration in discover(directory):
        row = recorded.get(migration.filename)
        if row is not None:
            report.append(
                MigrationStatus(
                    migration=migration,
                    state=State.APPLIED,
                    applied_at=row["applied_at"],
                    baselined=bool(row["baselined"]),
                    # A NULL checksum is a row the migration wrote about
                    # itself - unverifiable, which is not the same as changed.
                    checksum_changed=(
                        row["checksum"] is not None and row["checksum"] != migration.checksum
                    ),
                    checksum_recorded=row["checksum"] is not None,
                )
            )
            continue

        probe = PROBES.get(migration.filename)
        if probe is None:
            report.append(MigrationStatus(migration=migration, state=State.UNKNOWN))
        else:
            report.append(
                MigrationStatus(
                    migration=migration,
                    state=State.UNRECORDED if probe(inspector) else State.PENDING,
                )
            )

    return report


def outstanding(conn: Connection, directory: Path | None = None) -> list[MigrationStatus]:
    return [entry for entry in status(conn, directory) if entry.is_outstanding]


def orphaned(conn: Connection, directory: Path | None = None) -> list[str]:
    """
    Ledger rows naming a file that is no longer in migrations/.

    The expected aftermath of a squash: rows for the old 001-003 survive on a
    database that was migrated before they were folded into
    `001_initial_schema.sql`. Harmless - nothing reads them - but worth saying
    out loud rather than leaving as a puzzle.
    """
    present = {migration.filename for migration in discover(directory)}
    return sorted(set(applied_rows(conn)) - present)


# -------------------------------------------------------------------- running

# Strips `--` line comments so the split below doesn't trip over a semicolon in
# one. It does NOT understand string literals, and would mangle a `;` inside
# quotes - no migration here has one, and a migration that needs one should say
# so loudly rather than being silently mis-split.
_LINE_COMMENT = re.compile(r"--[^\n]*")


def split_statements(sql: str) -> list[str]:
    """
    One SQL file into executable statements.

    Needed because the DBAPI runs one statement per call, and a migration
    that creates two tables (003) is two statements.
    """
    stripped = _LINE_COMMENT.sub("", sql)
    return [statement.strip() for statement in stripped.split(";") if statement.strip()]


def apply(conn: Connection, migration: Migration) -> int:
    """
    Run one migration and record it. Returns the number of statements executed.

    NOT ATOMIC, and cannot be: MySQL commits DDL implicitly, so a file whose
    second statement fails leaves the first one applied and nothing recorded.
    The ledger row is written only on full success, so a partial failure shows
    up as still-outstanding - which is the safe direction to be wrong in, since
    it means you look at it rather than assume it worked.
    """
    statements = split_statements(migration.sql)
    for statement in statements:
        conn.exec_driver_sql(statement)
    conn.commit()
    record(conn, migration)
    return len(statements)
