from unittest.mock import patch
import src.db.database as db


def test_get_pg_pool_respects_db_pool_maxconn(monkeypatch):
    monkeypatch.setenv("DB_POOL_MAXCONN", "6")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost:5432/db")
    db.close_pg_pool()
    with patch("src.db.database.psycopg2.pool.ThreadedConnectionPool") as mock_pool:
        db.get_pg_pool()
        assert mock_pool.call_args[0][1] == 6
    db.close_pg_pool()
