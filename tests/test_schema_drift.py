"""
Keeps app/db/tables.py and tests/schema.sql honest against each other.

Both are hand-written descriptions of the same schema (see the module docstring
in app/db/tables.py for why: neither is ever generated from the other, and
neither is ever used to run DDL against a real database). This test is the
tripwire that catches them drifting apart silently.
"""

import sqlalchemy as sa

from app.db.tables import metadata


def test_every_declared_table_and_column_exists_in_the_database(test_engine):
    inspector = sa.inspect(test_engine)
    db_tables = set(inspector.get_table_names())

    for table in metadata.tables.values():
        assert table.name in db_tables, f"{table.name} is declared in tables.py but missing from schema.sql"

        db_columns = {col["name"] for col in inspector.get_columns(table.name)}
        declared_columns = {col.name for col in table.columns}

        missing_in_db = declared_columns - db_columns
        missing_in_declaration = db_columns - declared_columns

        assert not missing_in_db, f"{table.name}: columns in tables.py but not in schema.sql: {missing_in_db}"
        assert not missing_in_declaration, (
            f"{table.name}: columns in schema.sql but not in tables.py: {missing_in_declaration}"
        )


def test_no_undeclared_tables_in_the_database(test_engine):
    inspector = sa.inspect(test_engine)
    db_tables = set(inspector.get_table_names())
    declared_tables = {table.name for table in metadata.tables.values()}
    assert db_tables == declared_tables
