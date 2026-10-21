"""
The migration ledger, and the schema check that reports on it.

The case these exist for is the one that actually happened: a database sitting
two migrations behind in complete silence until a page 500'd on the column the
migration was supposed to add. Two things have to hold for that not to recur.

BASELINING IS THE HARD PART. A ledger introduced after the fact starts empty, so
an already-applied migration looks pending. The probe is what tells those apart,
and `test_a_database_that_predates_the_ledger` is the test that matters most
here: it is the exact shape of a real database on the day this ships.

The schema is now ONE squashed migration, which adds a second obligation:
`001_initial_schema.sql` is the definition of the schema for a fresh database,
so it is a third place the schema is written down. TestTheSquashedSchemaMatches-
EverythingElse is what stops it drifting from tables.py and tests/schema.sql.

These tests build their own throwaway tables rather than migrating the test
database, which the fixtures create from tests/schema.sql fully-formed.
"""

import re
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import httpx
import pytest
import sqlalchemy as sa

import app.db.engine as engine_module
from app.db import migrations, schema_check
from app.db.migrations import Migration, State
from app.main import app as fastapi_app


@pytest.fixture
def client(conn):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    yield httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def empty_ledger(conn):
    """
    The test database is created from tests/schema.sql, which already contains
    `schema_migrations` - but empty. That IS the pre-ledger state: schema fully
    applied, nothing recorded.
    """
    conn.execute(sa.text("DELETE FROM schema_migrations"))
    conn.commit()
    return conn


@contextmanager
def temporarily_dropped(conn, *table_names):
    """
    Drop tables for the duration of a test and rebuild them FROM app/db/tables.py.

    Hand-written restore DDL is a trap: the first one here was a literal CREATE
    TABLE copied out of tests/schema.sql, and the day a migration added a column
    it started quietly rebuilding the table WITHOUT it - leaving the test
    database wrong for every test that ran afterwards. Rebuilding from the
    declaration cannot drift.
    """
    from app.db.tables import metadata

    tables = [metadata.tables[name] for name in table_names]
    try:
        # Foreign keys off for the duration: `portfolio_sales` references
        # `portfolio_holdings`, so dropping the parent alone is refused, and the
        # point of this helper is to simulate ONE table going missing rather
        # than to tear down a dependency graph.
        conn.execute(sa.text("SET FOREIGN_KEY_CHECKS = 0"))
        for table in tables:
            conn.execute(sa.text(f"DROP TABLE IF EXISTS {table.name}"))
        conn.commit()
        yield conn
    finally:
        for table in tables:
            table.create(conn, checkfirst=True)
        conn.execute(sa.text("SET FOREIGN_KEY_CHECKS = 1"))
        conn.commit()


@pytest.fixture
def migration_dir(tmp_path):
    """A throwaway migrations/ so tests never depend on the real files' contents."""
    (tmp_path / "001_first.sql").write_text("-- a comment\nCREATE TABLE probe_one (id INT PRIMARY KEY);\n")
    (tmp_path / "002_second.sql").write_text(
        "-- two statements in one file\n"
        "CREATE TABLE probe_two (id INT PRIMARY KEY);\n"
        "CREATE TABLE probe_three (id INT PRIMARY KEY);\n"
    )
    return tmp_path


class TestDiscovery:
    def test_files_are_found_in_filename_order(self, migration_dir):
        assert [m.filename for m in migrations.discover(migration_dir)] == ["001_first.sql", "002_second.sql"]

    def test_a_missing_directory_is_empty_not_an_error(self, tmp_path):
        assert migrations.discover(tmp_path / "nope") == []

    def test_the_real_migrations_are_discovered_in_order(self):
        found = [m.filename for m in migrations.discover()]
        assert found and found == sorted(found)

    def test_every_real_migration_has_a_probe(self):
        """
        Without one, `migrate` cannot tell an unapplied migration from an
        already-applied one, and reports UNKNOWN rather than guessing. This test
        is the reminder to add a probe alongside a new migration.
        """
        for migration in migrations.discover():
            assert migration.filename in migrations.PROBES, (
                f"{migration.filename} has no probe in app/db/migrations.py - "
                "add one so `migrate` can tell whether it has already run"
            )

    def test_the_checksum_follows_the_file(self, migration_dir):
        migration = migrations.discover(migration_dir)[0]
        before = migration.checksum
        migration.path.write_text("CREATE TABLE probe_one (id INT PRIMARY KEY); -- edited\n")
        assert migration.checksum != before


def _parse_ddl(sql: str) -> dict[str, dict[str, str]]:
    """
    {table -> {column -> its type/constraint text}} from CREATE TABLE statements.

    Deliberately small and specific to this repo's own DDL, which is regular:
    one column per line, constraint lines (PRIMARY KEY / UNIQUE / INDEX /
    FOREIGN KEY) recognised by their leading keyword.
    """
    tables = {}
    for name, body in re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?(\w+) \((.*?)^\);", sql, re.S | re.M):
        columns = {}
        for line in body.splitlines():
            line = line.strip().rstrip(",")
            if not line or line.startswith("--"):
                continue
            if re.match(r"(PRIMARY KEY|UNIQUE|INDEX|KEY|FOREIGN KEY|CONSTRAINT)\b", line, re.I):
                continue
            column, _, rest = line.partition(" ")
            columns[column] = rest.strip()
        tables[name] = columns
    return tables


class TestTheMigrationsMatchEverythingElse:
    """
    The migrations are a third place the schema is written down, alongside
    app/db/tables.py and tests/schema.sql - and since the squash,
    `001_initial_schema.sql` is what a fresh database is actually built from.
    These are the tripwires that stop the three drifting, the same job
    test_schema_drift.py does for the other two.

    Compared CUMULATIVELY - the initial file's CREATEs plus every later file's
    ADD COLUMNs - so that adding a migration is not blocked by a test that
    froze the squashed file.
    """

    def test_the_initial_schema_still_leads(self):
        found = [m.filename for m in migrations.discover()]
        assert found[0] == "001_initial_schema.sql"
        assert found == sorted(found)

    def test_they_create_exactly_the_tables_tests_schema_sql_does(self):
        assert set(migrations.cumulative_schema()) == set(_parse_ddl(Path("tests/schema.sql").read_text()))

    def test_every_column_matches_tests_schema_sql(self):
        canonical = _parse_ddl(Path("tests/schema.sql").read_text())
        cumulative = migrations.cumulative_schema()
        for table, columns in canonical.items():
            assert cumulative[table] == set(columns), (
                f"{table} differs between migrations/ and tests/schema.sql"
            )

    def test_they_cover_every_table_declared_in_tables_py(self):
        from app.db.tables import metadata

        assert set(migrations.cumulative_schema()) == {t.name for t in metadata.tables.values()}

    def test_they_cover_every_column_declared_in_tables_py(self):
        from app.db.tables import metadata

        cumulative = migrations.cumulative_schema()
        for table in metadata.tables.values():
            assert {col.name for col in table.columns} == cumulative[table.name], (
                f"{table.name} differs between migrations/ and app/db/tables.py"
            )

    def test_a_later_migrations_column_is_not_in_the_initial_file(self):
        """
        The rule a squash establishes: 001 is frozen, and anything after it goes
        forward as its own migration. Editing 001 instead would silently skip
        every database that has already recorded it.
        """
        initial = migrations.parse_create_tables(
            (migrations.MIGRATIONS_DIR / "001_initial_schema.sql").read_text()
        )
        assert "purchase_usd_rate" not in initial["portfolio_holdings"]
        assert "purchase_usd_rate" in migrations.cumulative_schema()["portfolio_holdings"]

    def test_a_renamed_column_goes_by_its_new_name(self, tmp_path):
        (tmp_path / "001_first.sql").write_text("CREATE TABLE probe_one (\n    id INT PRIMARY KEY,\n    old_name TEXT\n);\n")
        (tmp_path / "002_rename.sql").write_text(
            "-- CHANGE COLUMN in a comment is not a rename;\n"
            "ALTER TABLE probe_one\n    CHANGE COLUMN old_name new_name MEDIUMTEXT NULL;\n"
        )
        assert migrations.cumulative_schema(tmp_path) == {"probe_one": {"id", "new_name"}}

    def test_the_one_line_thesis_became_the_eli5_thesis(self):
        analyses = migrations.cumulative_schema()["analyses"]
        assert "thesis_eli5" in analyses and "thesis_summary" not in analyses

    def test_the_initial_probe_is_scoped_to_its_own_file(self, conn):
        """
        Not to app/db/tables.py. A probe reading the CURRENT declared schema
        would start reporting 001 as pending the moment a later migration added
        a column - on a database that had run it perfectly.
        """
        conn.execute(sa.text("ALTER TABLE portfolio_holdings DROP COLUMN purchase_usd_rate"))
        conn.commit()
        try:
            assert migrations.PROBES["001_initial_schema.sql"](sa.inspect(conn)) is True
            assert migrations.PROBES["002_add_holding_purchase_usd_rate.sql"](sa.inspect(conn)) is False
        finally:
            conn.execute(
                sa.text("ALTER TABLE portfolio_holdings ADD COLUMN purchase_usd_rate DECIMAL(20,10) AFTER shares")
            )
            conn.commit()

    def test_it_includes_the_ledger_and_records_itself(self):
        """
        So that applying it by hand with `mysql <` leaves a correctly-recorded
        database, with no CLI step required afterwards.
        """
        sql = (migrations.MIGRATIONS_DIR / "001_initial_schema.sql").read_text()
        assert "CREATE TABLE IF NOT EXISTS schema_migrations" in sql
        assert "INSERT IGNORE INTO schema_migrations" in sql
        assert "'001_initial_schema.sql'" in sql

    def test_every_create_is_if_not_exists(self):
        """What makes it safe to run against a database that already has some of this."""
        sql = (migrations.MIGRATIONS_DIR / "001_initial_schema.sql").read_text()
        assert "CREATE TABLE " not in sql.replace("CREATE TABLE IF NOT EXISTS ", "")


class TestStatementSplitting:
    def test_a_file_with_two_statements_splits_into_two(self, migration_dir):
        sql = (migration_dir / "002_second.sql").read_text()
        assert len(migrations.split_statements(sql)) == 2

    def test_comments_are_stripped(self):
        statements = migrations.split_statements("-- explanatory\nSELECT 1;\n-- more\nSELECT 2;")
        assert statements == ["SELECT 1", "SELECT 2"]

    def test_a_semicolon_inside_a_comment_does_not_split(self):
        """The reason comments are stripped before splitting rather than after."""
        assert migrations.split_statements("-- a; b; c\nSELECT 1;") == ["SELECT 1"]

    def test_a_trailing_semicolon_does_not_produce_an_empty_statement(self):
        assert migrations.split_statements("SELECT 1;\n\n") == ["SELECT 1"]

    @pytest.mark.parametrize("filename", [m.filename for m in migrations.discover()])
    def test_every_real_migration_splits_into_runnable_statements(self, filename):
        migration = next(m for m in migrations.discover() if m.filename == filename)
        statements = migrations.split_statements(migration.sql)
        assert statements, f"{filename} produced no statements"
        assert all(not s.startswith("--") for s in statements)


class TestLedger:
    def test_recording_and_reading_back(self, empty_ledger, migration_dir):
        migration = migrations.discover(migration_dir)[0]
        migrations.record(empty_ledger, migration)

        rows = migrations.applied_rows(empty_ledger)
        assert set(rows) == {"001_first.sql"}
        assert rows["001_first.sql"]["checksum"] == migration.checksum
        assert not rows["001_first.sql"]["baselined"]

    def test_a_baselined_row_is_marked_as_such(self, empty_ledger, migration_dir):
        """So `migrate-status` can say the migration was recorded, not run."""
        migrations.record(empty_ledger, migrations.discover(migration_dir)[0], baselined=True)
        assert migrations.applied_rows(empty_ledger)["001_first.sql"]["baselined"]

    def test_ensure_ledger_is_a_no_op_when_it_exists(self, conn):
        assert migrations.ledger_exists(conn)
        assert migrations.ensure_ledger(conn) is False


class TestStatus:
    def test_a_recorded_migration_reads_as_applied(self, empty_ledger, migration_dir):
        migrations.record(empty_ledger, migrations.discover(migration_dir)[0])
        entries = migrations.status(empty_ledger, migration_dir)

        assert entries[0].state is State.APPLIED
        assert not entries[0].is_outstanding

    def test_an_unrecorded_migration_with_no_probe_is_unknown_not_pending(self, empty_ledger, migration_dir):
        """
        The honest answer when the schema cannot be asked. `migrate` refuses to
        run these without --force-unknown rather than risking a re-run.
        """
        entries = migrations.status(empty_ledger, migration_dir)
        assert [e.state for e in entries] == [State.UNKNOWN, State.UNKNOWN]
        assert all(e.is_outstanding for e in entries)

    def test_editing_an_applied_migration_is_flagged(self, empty_ledger, migration_dir):
        migration = migrations.discover(migration_dir)[0]
        migrations.record(empty_ledger, migration)
        migration.path.write_text("CREATE TABLE probe_one (id INT PRIMARY KEY); -- edited after the fact\n")

        entry = migrations.status(empty_ledger, migration_dir)[0]
        assert entry.state is State.APPLIED
        assert entry.checksum_changed

    def test_status_never_creates_the_ledger(self, conn, migration_dir):
        """
        It is called from a request handler and from startup. A read-only check
        that writes DDL would be exactly the thing this codebase forbids.
        """
        conn.execute(sa.text("DROP TABLE schema_migrations"))
        conn.commit()
        try:
            entries = migrations.status(conn, migration_dir)
            assert [e.state for e in entries] == [State.UNKNOWN, State.UNKNOWN]
            assert not migrations.ledger_exists(conn)
        finally:
            migrations.ensure_ledger(conn)


class TestProbes:
    """
    The read-only questions that let a first run distinguish "already applied"
    from "not applied". Checked against the test database, which has the full
    schema, so every probe must answer yes.
    """

    @pytest.mark.parametrize("filename", list(migrations.PROBES))
    def test_every_probe_says_applied_against_a_fully_migrated_database(self, conn, filename):
        assert migrations.PROBES[filename](sa.inspect(conn)) is True

    def test_the_probe_says_no_when_a_table_is_absent(self, conn):
        """The failure direction: a database that has not had the whole schema."""
        with temporarily_dropped(conn, "portfolio_quotes"):
            assert migrations.PROBES["001_initial_schema.sql"](sa.inspect(conn)) is False


class TestApplying:
    def test_a_migration_runs_and_is_recorded(self, empty_ledger, migration_dir):
        migration = migrations.discover(migration_dir)[0]
        try:
            assert migrations.apply(empty_ledger, migration) == 1
            assert sa.inspect(empty_ledger).has_table("probe_one")
            assert "001_first.sql" in migrations.applied_rows(empty_ledger)
        finally:
            empty_ledger.execute(sa.text("DROP TABLE IF EXISTS probe_one"))
            empty_ledger.commit()

    def test_a_two_statement_file_runs_both(self, empty_ledger, migration_dir):
        migration = migrations.discover(migration_dir)[1]
        try:
            assert migrations.apply(empty_ledger, migration) == 2
            inspector = sa.inspect(empty_ledger)
            assert inspector.has_table("probe_two") and inspector.has_table("probe_three")
        finally:
            for table in ("probe_two", "probe_three"):
                empty_ledger.execute(sa.text(f"DROP TABLE IF EXISTS {table}"))
            empty_ledger.commit()

    def test_a_failing_migration_is_not_recorded(self, empty_ledger, tmp_path):
        """
        MySQL commits DDL implicitly, so a half-applied file cannot be rolled
        back. Leaving it unrecorded means the next status report still shows it
        outstanding - wrong in the direction that makes you look at it.
        """
        (tmp_path / "001_broken.sql").write_text("CREATE TABLE probe_ok (id INT PRIMARY KEY);\nNOT VALID SQL;\n")
        migration = migrations.discover(tmp_path)[0]
        try:
            with pytest.raises(Exception):
                migrations.apply(empty_ledger, migration)
            assert migrations.applied_rows(empty_ledger) == {}
        finally:
            empty_ledger.rollback()
            empty_ledger.execute(sa.text("DROP TABLE IF EXISTS probe_ok"))
            empty_ledger.commit()


class TestBaselineScenario:
    def test_a_database_that_predates_the_ledger(self, empty_ledger):
        """
        THE case this whole mechanism exists for, end to end.

        Schema fully applied, ledger empty - which is every database that
        existed before migration tracking. Every real migration must report
        UNRECORDED (not PENDING), because running any of them again would fail;
        and recording them must leave the database up to date.
        """
        before = migrations.status(empty_ledger)
        assert before, "no migrations discovered"
        assert all(e.state is State.UNRECORDED for e in before), [
            (e.filename, e.state) for e in before
        ]

        report = schema_check.check(empty_ledger)
        assert not report.ok
        assert not report.has_schema_gap  # nothing is actually missing
        assert report.pending_migrations == []
        assert report.remedy == "financial-analysis migrate --baseline"

        for entry in before:
            migrations.record(empty_ledger, entry.migration, baselined=True)

        after = migrations.status(empty_ledger)
        assert all(e.state is State.APPLIED for e in after)
        assert schema_check.check(empty_ledger).ok


class TestSchemaCheck:
    def test_a_fully_migrated_recorded_database_is_ok(self, conn):
        for migration in migrations.discover():
            migrations.record(conn, migration, baselined=True)
        report = schema_check.check(conn)
        assert report.ok
        assert report.summary == "Schema up to date"
        assert report.remedy is None

    def test_a_missing_table_is_reported_with_the_migration_that_supplies_it(self, empty_ledger):
        with temporarily_dropped(empty_ledger, "portfolio_holdings"):
            report = schema_check.check(empty_ledger)
            assert not report.ok
            assert report.has_schema_gap
            assert "portfolio_holdings" in report.missing_tables
            assert "001_initial_schema.sql" in report.pending_migrations
            assert report.remedy == "financial-analysis migrate"

    def test_a_missing_ledger_is_not_reported_as_a_missing_table(self, conn):
        """
        Its absence means "this database predates tracking", which is reported
        as unrecorded migrations - not as a schema gap that breaks pages.
        """
        conn.execute(sa.text("DROP TABLE schema_migrations"))
        conn.commit()
        try:
            report = schema_check.check(conn)
            assert "schema_migrations" not in report.missing_tables
            assert not report.has_schema_gap
            assert report.unrecorded_migrations
        finally:
            migrations.ensure_ledger(conn)

    def test_the_check_never_raises(self):
        """It runs inside a request handler and at startup; it must degrade, not crash."""
        class Broken:
            def __getattr__(self, name):
                raise RuntimeError("database on fire")

        report = schema_check.check(Broken())
        assert not report.ok
        assert report.error is not None
        assert "could not be checked" in report.summary


class TestDashboardCard:
    async def test_an_up_to_date_database_says_so(self, client, conn):
        for migration in migrations.discover():
            migrations.record(conn, migration, baselined=True)
        async with client as ac:
            response = await ac.get("/fragments/db-status")
        assert "Schema up to date" in response.text

    async def test_an_unrecorded_database_is_told_to_baseline(self, client, empty_ledger):
        async with client as ac:
            response = await ac.get("/fragments/db-status")
        body = response.text
        assert "predates the migration ledger" in body
        assert "financial-analysis migrate --baseline" in body

    async def test_a_missing_table_names_the_migration_to_run(self, client, empty_ledger):
        with temporarily_dropped(empty_ledger, "portfolio_quotes"):
            async with client as ac:
                body = (await ac.get("/fragments/db-status")).text
            assert "portfolio_quotes" in body
            assert "001_initial_schema.sql" in body
            assert "financial-analysis migrate" in body

    async def test_the_card_still_reports_connectivity(self, client, conn):
        async with client as ac:
            response = await ac.get("/fragments/db-status")
        assert "Database connected" in response.text
