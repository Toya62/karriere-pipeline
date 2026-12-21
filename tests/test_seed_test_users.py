"""Safety and behaviour tests for scripts/seed_test_users.py."""

import os

import pytest

from scripts import seed_test_users as seed


def test_refuses_without_explicit_flag(monkeypatch):
    monkeypatch.delenv("ALLOW_TEST_SEED", raising=False)
    monkeypatch.delenv("ENV", raising=False)
    with pytest.raises(SystemExit, match="ALLOW_TEST_SEED"):
        seed.main([])


def test_refuses_in_production_even_with_flag(monkeypatch):
    monkeypatch.setenv("ALLOW_TEST_SEED", "true")
    monkeypatch.setenv("ENV", "production")
    with pytest.raises(SystemExit, match="production"):
        seed.main([])


def test_refuses_when_node_env_is_production(monkeypatch):
    monkeypatch.setenv("ALLOW_TEST_SEED", "true")
    monkeypatch.setenv("NODE_ENV", "production")
    with pytest.raises(SystemExit, match="production"):
        seed.main([])


def test_seed_is_idempotent_and_deletable(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("ALLOW_TEST_SEED", "true")
    monkeypatch.delenv("ENV", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("NODE_ENV", raising=False)
    monkeypatch.setenv("TEST_USER1_PASSWORD", "LocalOnly!Pass1-ForTest")
    monkeypatch.setenv("TEST_USER2_PASSWORD", "LocalOnly!Pass2-ForTest")
    monkeypatch.setenv("TEST_ADMIN_PASSWORD", "LocalOnly!Pass3-ForTest")

    assert seed.main([]) == 0
    from src.db import database as db

    u1 = db.get_user_by_email("agent.user1@karriere-test.local")
    u2 = db.get_user_by_email("agent.user2@karriere-test.local")
    admin = db.get_user_by_email("agent.admin@karriere-test.local")
    assert u1 and u2 and admin
    assert u1["is_verified"] in (True, 1)
    assert admin["role"] == "admin" and admin["tier"] == "pro"

    # User A and B each have seeded evaluations and applications, isolated by user_id.
    conn = db.get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM user_jobs WHERE user_id = ?", (u1["id"],))
        assert cur.fetchone()[0] == 4
        cur.execute("SELECT COUNT(*) FROM user_jobs WHERE user_id = ?", (u2["id"],))
        assert cur.fetchone()[0] == 4
        cur.execute("SELECT COUNT(*) FROM applications WHERE user_id = ?", (u1["id"],))
        assert cur.fetchone()[0] == 3
        cur.execute("SELECT COUNT(*) FROM applications WHERE user_id = ?", (u2["id"],))
        assert cur.fetchone()[0] == 2
    finally:
        conn.close()

    # Re-running is idempotent (no duplicate users or rows).
    assert seed.main(["--reset"]) == 0
    assert db.get_user_by_email("agent.user1@karriere-test.local")["id"] == u1["id"]
    conn = db.get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM applications WHERE user_id = ?", (u1["id"],))
        assert cur.fetchone()[0] == 3
    finally:
        conn.close()

    # Disable blocks normal sign-in by clearing verification.
    assert seed.main(["--disable"]) == 0
    assert bool(db.get_user_by_email("agent.user1@karriere-test.local")["is_verified"]) is False

    # Delete removes accounts and seeded jobs.
    assert seed.main(["--delete"]) == 0
    assert db.get_user_by_email("agent.user1@karriere-test.local") is None
    conn = db.get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM jobs WHERE url LIKE ?", (seed.SEED_URL_PREFIX + "%",))
        assert cur.fetchone()[0] == 0
    finally:
        conn.close()
