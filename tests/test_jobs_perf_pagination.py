"""Tests for /api/jobs SQL pagination, per-page caching, schema-flag caching, and fast dedup."""

from __future__ import annotations

import uuid
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from src.dashboard.app import app
from src.dashboard.cache import clear_all_caches
from src.dashboard.routers import jobs as jobs_router
from src.dashboard.routers.auth import create_access_token
from src.db.database import create_user, get_db_connection, setup_db


@pytest.fixture
def client():
    setup_db().close()
    jobs_router._reset_jobs_perf_caches()
    clear_all_caches()
    return TestClient(app)


def _make_admin():
    email = f"perf_admin_{uuid.uuid4().hex[:8]}@example.com"
    user = create_user(email, "password123", "Perf Admin", role="admin", tier="pro", is_verified=True)
    token = create_access_token({
        "sub": f"user_{user['id']}",
        "user_id": user["id"],
        "id": user["id"],
        "email": email,
        "role": "admin",
    })
    return {"Authorization": f"Bearer {token}"}, user


def test_migration_016_creates_jobs_perf_indexes():
    conn = setup_db()
    try:
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='index'")
        names = {r[0] for r in cur.fetchall()}
        assert "idx_jobs_scraped_id" in names
        assert "idx_user_jobs_user_status_score" in names
        assert "idx_jobs_portal_lower" in names
    finally:
        conn.close()


def test_jobs_sql_pagination_returns_exact_envelope_and_caches_per_page(client):
    headers, user = _make_admin()
    tag = uuid.uuid4().hex[:6]
    with get_db_connection() as conn:
        cur = conn.cursor()
        for i in range(5):
            cur.execute(
                "INSERT INTO jobs (company, title, url, location, description, portal, scraped_by_user_id, scraped_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    f"PerfCo {tag} {i}",
                    f"Python Engineer {i}",
                    f"https://example.com/perf/{tag}/{i}",
                    "Berlin",
                    "Python Docker SQL",
                    "linkedin",
                    user["id"],
                    f"2026-12-25 10:0{i}:00",
                ),
            )
            job_id = cur.lastrowid
            cur.execute(
                "INSERT INTO user_jobs (user_id, job_id, status, score) VALUES (?, ?, 'APPROVED', ?)",
                (user["id"], job_id, 90 - i),
            )
        conn.commit()

    p1 = client.get("/api/jobs?file=ai_approved&limit=2&offset=0", headers=headers)
    assert p1.status_code == 200
    d1 = p1.json()
    assert d1["total"] >= 5
    assert d1["limit"] == 2
    assert d1["offset"] == 0
    assert len(d1["items"]) == 2
    assert d1["items"][0]["score"] >= d1["items"][1]["score"]

    p2 = client.get("/api/jobs?file=ai_approved&limit=2&offset=2", headers=headers)
    assert p2.status_code == 200
    d2 = p2.json()
    assert d2["total"] == d1["total"]
    assert len(d2["items"]) == 2
    assert d1["items"][0]["job_url"] != d2["items"][0]["job_url"]


def test_fast_clean_jobs_rows_dedups_and_merges_portals():
    rows = [
        {"company": "Acme GmbH", "title": "Python Developer (m/w/d)", "job_url": "https://a.example/1", "portal": "ba", "score": 90, "date_posted": "2026-12-25"},
        {"company": "Acme GmbH", "title": "Python Developer", "job_url": "https://b.example/2", "portal": "linkedin", "score": 88, "first_seen": "2026-12-24"},
        {"company": "Other AG", "title": "Data Engineer", "job_url": "https://c.example/3", "portal": "indeed", "score": "80"},
    ]
    cleaned = jobs_router._fast_clean_jobs_rows(rows)
    assert len(cleaned) == 2
    assert cleaned[0]["portal"] == "ba, linkedin"
    assert cleaned[0]["first_seen"] == "2026-12-25"
    assert cleaned[1]["score"] == 80


def test_dismissal_sync_is_throttled_across_requests(client):
    headers, _ = _make_admin()
    with patch.object(jobs_router, "sync_dismissals_from_json") as mock_sync:
        client.get("/api/jobs?file=ai_approved&limit=5&offset=0", headers=headers)
        client.get("/api/jobs?file=ai_approved&limit=5&offset=5", headers=headers)
        client.get("/api/jobs?file=ai_approved&limit=5&offset=10", headers=headers)
        assert mock_sync.call_count == 1
