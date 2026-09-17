import sqlalchemy as sa


def test_can_query_throwaway_database(test_engine):
    with test_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT 1")).scalar_one() == 1


def test_throwaway_database_is_not_the_dev_database(test_engine):
    with test_engine.connect() as conn:
        db_name = conn.execute(sa.text("SELECT DATABASE()")).scalar_one()
    assert db_name == "financial_analysis_test"
