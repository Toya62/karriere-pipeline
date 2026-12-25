"""Tests for extension auto-mark Applied endpoints and status guards."""

from datetime import datetime
from pathlib import Path
import json
import sqlite3
import uuid

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from src.dashboard.app import app
from src.dashboard.routers.auth import create_access_token
from src.db.database import create_user
import src.dashboard.routers.tracker as tracker_mod


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def user_and_headers():
    suffix = uuid.uuid4().hex[:8]
    email = f"automark_{suffix}@example.com"
    user = create_user(email, "password123", "Auto Mark Tester", tier="pro", is_verified=True)
    user_id = user["id"]
    token = create_access_token({
        "sub": f"user_{user_id}",
        "user_id": user_id,
        "id": user_id,
        "email": email,
        "role": "candidate",
    })
    return user_id, {"Authorization": f"Bearer {token}"}


def setup_apps_db(tmp_path, monkeypatch, rows):
    db_file = tmp_path / "auto_mark.db"
    conn = sqlite3.connect(db_file)
    conn.execute(
        "CREATE TABLE applications (id INTEGER PRIMARY KEY, user_id INTEGER, status TEXT, applied_at TEXT)"
    )
    conn.executemany(
        "INSERT INTO applications (id, user_id, status, applied_at) VALUES (?, ?, ?, ?)",
        rows,
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(
        tracker_mod,
        "get_db_connection",
        lambda *args, **kwargs: sqlite3.connect(db_file),
    )
    monkeypatch.setattr(tracker_mod, "git_sync_async", lambda *args, **kwargs: None)
    monkeypatch.setattr(tracker_mod, "clear_data_caches", lambda *args, **kwargs: None)
    return db_file


def mock_tracker_df(monkeypatch, rows):
    columns = ["id", "company", "position", "job_url", "status", "date_applied"]
    monkeypatch.setattr(
        tracker_mod,
        "load_tracker_df",
        lambda *args, **kwargs: pd.DataFrame(rows, columns=columns) if rows else pd.DataFrame(columns=columns),
    )


def read_app(db_file, app_id):
    conn = sqlite3.connect(db_file)
    try:
        return conn.execute(
            "SELECT status, applied_at FROM applications WHERE id = ?",
            (app_id,),
        ).fetchone()
    finally:
        conn.close()


def base_row(user_id, app_id, job_url, status="Prepared", company="Acme GmbH", position="Backend Engineer", date_applied="2026-12-20"):
    return [
        {
            "id": app_id,
            "company": company,
            "position": position,
            "job_url": job_url,
            "status": status,
            "date_applied": date_applied,
        }
    ]


def test_auto_mark_prepared_to_applied_and_undo(client, user_and_headers, tmp_path, monkeypatch):
    user_id, headers = user_and_headers
    job_url = "https://boards.greenhouse.io/acme/jobs/123456"
    rows = base_row(user_id, 11, job_url)
    db_file = setup_apps_db(tmp_path, monkeypatch, [(11, user_id, "Prepared", "2026-12-20")])
    mock_tracker_df(monkeypatch, rows)

    resp = client.post(
        "/api/applications/auto-mark-applied",
        json={"job_url": job_url, "company": "Acme", "page_title": "Backend Engineer - Acme"},
        headers=headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True
    assert data["marked"] is True
    assert data["reason"] == "marked_applied"
    assert data["application_id"] == 11
    assert data["status"] == "Applied"
    assert data["previous_status"] == "Prepared"
    assert data["previous_applied_at"] == "2026-12-20"
    assert data["applied_at"] == datetime.now().strftime("%Y-%m-%d")
    assert read_app(db_file, 11) == ("Applied", datetime.now().strftime("%Y-%m-%d"))

    undo = client.post(
        "/api/applications/undo-auto-applied",
        json={"application_id": 11, "previous_status": "Prepared", "previous_applied_at": "2026-12-20"},
        headers=headers,
    )
    assert undo.status_code == 200
    undo_data = undo.json()
    assert undo_data["restored"] is True
    assert undo_data["status"] == "Prepared"
    assert read_app(db_file, 11) == ("Prepared", "2026-12-20")


@pytest.mark.parametrize("status", ["Draft", "Not applied", ""])
def test_auto_mark_allows_prepared_like_statuses(client, user_and_headers, tmp_path, monkeypatch, status):
    user_id, headers = user_and_headers
    job_url = f"https://boards.greenhouse.io/acme/jobs/22{len(status)}"
    rows = base_row(user_id, 21, job_url, status=status)
    db_file = setup_apps_db(tmp_path, monkeypatch, [(21, user_id, status, "2026-12-19")])
    mock_tracker_df(monkeypatch, rows)

    resp = client.post(
        "/api/applications/auto-mark-applied",
        json={"job_url": job_url, "company": "Acme GmbH", "page_title": "Backend Engineer"},
        headers=headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["marked"] is True
    assert data["previous_status"] == (status or "Prepared")
    assert read_app(db_file, 21)[0] == "Applied"


@pytest.mark.parametrize("status", ["Interview", "Interviewed", "Offer", "Accepted", "Rejected", "Dismissed"])
def test_auto_mark_never_overwrites_later_stages(client, user_and_headers, tmp_path, monkeypatch, status):
    user_id, headers = user_and_headers
    job_url = f"https://boards.greenhouse.io/acme/jobs/33{len(status)}"
    rows = base_row(user_id, 31, job_url, status=status)
    db_file = setup_apps_db(tmp_path, monkeypatch, [(31, user_id, status, "2026-12-18")])
    mock_tracker_df(monkeypatch, rows)

    resp = client.post(
        "/api/applications/auto-mark-applied",
        json={"job_url": job_url, "company": "Acme", "page_title": "Backend Engineer - Acme"},
        headers=headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["marked"] is False
    assert data["reason"] == "status_kept"
    assert data["status"] == status
    assert read_app(db_file, 31) == (status, "2026-12-18")


@pytest.mark.parametrize("status", ["Applied", "Sent"])
def test_auto_mark_reports_already_applied(client, user_and_headers, tmp_path, monkeypatch, status):
    user_id, headers = user_and_headers
    job_url = f"https://boards.greenhouse.io/acme/jobs/44{len(status)}"
    rows = base_row(user_id, 41, job_url, status=status)
    db_file = setup_apps_db(tmp_path, monkeypatch, [(41, user_id, status, "2026-12-17")])
    mock_tracker_df(monkeypatch, rows)

    resp = client.post(
        "/api/applications/auto-mark-applied",
        json={"job_url": job_url, "company": "Acme"},
        headers=headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["marked"] is False
    assert data["reason"] == "already_applied"
    assert read_app(db_file, 41) == (status, "2026-12-17")


def test_auto_mark_matches_referrer_chain(client, user_and_headers, tmp_path, monkeypatch):
    user_id, headers = user_and_headers
    saved_url = "https://www.linkedin.com/jobs/view/123456789"
    rows = base_row(user_id, 51, saved_url)
    db_file = setup_apps_db(tmp_path, monkeypatch, [(51, user_id, "Prepared", "2026-12-16")])
    mock_tracker_df(monkeypatch, rows)

    resp = client.post(
        "/api/applications/auto-mark-applied",
        json={
            "job_url": "https://boards.greenhouse.io/acme/jobs/999999/thanks",
            "referrer": saved_url,
            "company": "Acme",
        },
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["marked"] is True
    assert read_app(db_file, 51)[0] == "Applied"


def test_auto_mark_does_not_guess_wrong_role_at_same_company(client, user_and_headers, tmp_path, monkeypatch):
    user_id, headers = user_and_headers
    rows = base_row(
        user_id,
        61,
        "https://boards.greenhouse.io/acme/jobs/111111",
        position="Backend Engineer",
    )
    db_file = setup_apps_db(tmp_path, monkeypatch, [(61, user_id, "Prepared", "2026-12-15")])
    mock_tracker_df(monkeypatch, rows)

    resp = client.post(
        "/api/applications/auto-mark-applied",
        json={
            "job_url": "https://boards.greenhouse.io/acme/jobs/222222/apply",
            "company": "Acme",
            "page_title": "Sales Manager - Acme",
        },
        headers=headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["marked"] is False
    assert data["reason"] == "not_found"
    assert read_app(db_file, 61) == ("Prepared", "2026-12-15")


def test_auto_mark_breaks_same_company_tie_with_role_title(client, user_and_headers, tmp_path, monkeypatch):
    user_id, headers = user_and_headers
    rows = base_row(
        user_id,
        71,
        "https://boards.greenhouse.io/acme/jobs/111111",
        position="Backend Engineer",
    ) + base_row(
        user_id,
        72,
        "https://boards.greenhouse.io/acme/jobs/222222",
        position="Frontend Engineer",
    )
    db_file = setup_apps_db(
        tmp_path,
        monkeypatch,
        [(71, user_id, "Prepared", "2026-12-14"), (72, user_id, "Prepared", "2026-12-14")],
    )
    mock_tracker_df(monkeypatch, rows)

    resp = client.post(
        "/api/applications/auto-mark-applied",
        json={
            "job_url": "https://boards.greenhouse.io/acme/jobs/333333/apply",
            "company": "Acme",
            "page_title": "Frontend Engineer - Acme",
        },
        headers=headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["marked"] is True
    assert data["application_id"] == 72
    assert read_app(db_file, 72)[0] == "Applied"
    assert read_app(db_file, 71) == ("Prepared", "2026-12-14")


def test_auto_mark_not_found_when_no_rows(client, user_and_headers, tmp_path, monkeypatch):
    user_id, headers = user_and_headers
    setup_apps_db(tmp_path, monkeypatch, [])
    mock_tracker_df(monkeypatch, [])

    resp = client.post(
        "/api/applications/auto-mark-applied",
        json={"job_url": "https://boards.greenhouse.io/nobody/jobs/123456", "company": "Nobody"},
        headers=headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["marked"] is False
    assert data["reason"] == "not_found"


def test_undo_keeps_later_stage(client, user_and_headers, tmp_path, monkeypatch):
    user_id, headers = user_and_headers
    db_file = setup_apps_db(tmp_path, monkeypatch, [(81, user_id, "Interviewed", "2026-12-13")])
    mock_tracker_df(monkeypatch, [])

    resp = client.post(
        "/api/applications/undo-auto-applied",
        json={"application_id": 81, "previous_status": "Prepared"},
        headers=headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["restored"] is False
    assert data["reason"] == "status_changed"
    assert data["status"] == "Interviewed"
    assert read_app(db_file, 81)[0] == "Interviewed"


def test_undo_rejects_other_users_row_and_missing_row(client, user_and_headers, tmp_path, monkeypatch):
    user_id, headers = user_and_headers
    other_user = user_id + 999999
    setup_apps_db(tmp_path, monkeypatch, [(91, other_user, "Applied", "2026-12-12")])
    mock_tracker_df(monkeypatch, [])

    resp = client.post(
        "/api/applications/undo-auto-applied",
        json={"application_id": 91, "previous_status": "Prepared"},
        headers=headers,
    )
    assert resp.status_code == 404

    missing = client.post(
        "/api/applications/undo-auto-applied",
        json={"application_id": 9999, "previous_status": "Prepared"},
        headers=headers,
    )
    assert missing.status_code == 404


def test_auto_mark_endpoints_require_auth(client):
    assert client.post("/api/applications/auto-mark-applied", json={}).status_code == 401
    assert client.post(
        "/api/applications/undo-auto-applied",
        json={"application_id": 1},
    ).status_code == 401


def test_extension_wires_auto_mark_actions_and_versions():
    root = Path(__file__).parent.parent
    bg_js = (root / "extension" / "background.js").read_text(encoding="utf-8")
    content_js = (root / "extension" / "content.js").read_text(encoding="utf-8")
    manifest = json.loads((root / "extension" / "manifest.json").read_text(encoding="utf-8"))
    popup_html = (root / "extension" / "popup.html").read_text(encoding="utf-8")

    assert 'case "auto_mark_applied"' in bg_js
    assert "/api/applications/auto-mark-applied" in bg_js
    assert 'case "undo_auto_applied"' in bg_js
    assert "/api/applications/undo-auto-applied" in bg_js
    assert 'action: "auto_mark_applied"' in content_js
    assert 'action: "undo_auto_applied"' in content_js
    assert "sarathi_pending_submission" in content_js
    assert manifest["version"] == "1.4.4"
    assert f"v{manifest['version']}" in popup_html
