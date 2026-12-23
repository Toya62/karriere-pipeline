"""Tests for Phase 2 Gmail OAuth endpoints, Review Queue approve/dismiss, and Ghosted derived flag."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.core.key_vault import decrypt_key
from src.dashboard.app import create_app
from src.dashboard.routers.auth import require_authenticated_user
from src.dashboard.routers.tracker import _get_ghosted_candidate_keys, get_current_user
from src.db.database import get_db_connection, setup_db


def _setup_test_app(tmp_path, monkeypatch):
    db_path = str(tmp_path / "test_phase2_gmail.db")
    monkeypatch.setattr("src.db.database.DB_PATH", db_path)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir(exist_ok=True)
    db_file = str(tmp_path / "data" / "karriere.db")
    setup_db(db_file)

    old_date = (datetime.now(timezone.utc) - timedelta(days=35)).strftime("%Y-%m-%d")
    fresh_date = (datetime.now(timezone.utc) - timedelta(days=5)).strftime("%Y-%m-%d")

    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT OR IGNORE INTO users (id, email, full_name, role) VALUES (1, 'pandeytoya22@gmail.com', 'Toya', 'admin')"
        )
        cur.execute(
            """
            INSERT INTO jobs (id, title, company, url) VALUES
                (10, 'Backend Dev', 'Acme GmbH', 'https://acme.de/1'),
                (11, 'Data Dev', 'GhostCorp', 'https://ghostcorp.de/2'),
                (12, 'Fresh Dev', 'FreshCorp', 'https://freshcorp.de/3')
            """
        )
        cur.execute(
            """
            INSERT INTO applications (id, user_id, job_id, status, applied_at, notes) VALUES
                (100, 1, 10, 'Applied', ?, ''),
                (101, 1, 11, 'Applied', ?, ''),
                (102, 1, 12, 'Applied', ?, '')
            """,
            (old_date, old_date, fresh_date),
        )
        cur.execute(
            """
            INSERT INTO processed_emails (id, user_id, message_id, sender, subject, pre_filter_result)
            VALUES
                (200, 1, '<m1@acme.de>', 'hr@acme.de', 'Interview Invite', 'MATCHED_SENDER'),
                (201, 1, '<m2@acme.de>', 'hr@acme.de', 'Salary Question', 'MATCHED_SENDER'),
                (202, 1, '<m3@ghostcorp.de>', 'hr@ghostcorp.de', 'False Positive', 'MATCHED_DOMAIN')
            """
        )
        cur.execute(
            """
            INSERT INTO email_review_queue
                (id, user_id, processed_email_id, application_id, raw_category, suggested_status, confidence, reason, review_state)
            VALUES
                (300, 1, 200, 100, 'INTERVIEWED', 'Interviewed', 0.92, 'Technical call', 'PENDING'),
                (301, 1, 201, 100, 'ACTION_REQUIRED', NULL, 0.85, 'Send salary expectation', 'PENDING'),
                (302, 1, 202, 101, 'REJECTED', 'Rejected', 0.70, 'Noise', 'PENDING')
            """
        )
        conn.commit()

    app = create_app()
    fake_user = {"id": 1, "email": "pandeytoya22@gmail.com", "role": "admin"}
    app.dependency_overrides[require_authenticated_user] = lambda: fake_user
    app.dependency_overrides[get_current_user] = lambda: fake_user
    return TestClient(app), db_file


def test_gmail_oauth_connect_callback_status_disconnect(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("GOOGLE_GMAIL_REDIRECT_URI", "http://localhost:8000/api/integrations/gmail/callback")
    client, db_file = _setup_test_app(tmp_path, monkeypatch)

    st_resp = client.get("/api/integrations/gmail/status")
    assert st_resp.status_code == 200, st_resp.text
    st = st_resp.json()
    assert st["connected"] is False
    assert st["oauth_configured"] is True

    conn_resp = client.get("/api/integrations/gmail/connect")
    assert conn_resp.status_code == 200
    auth_url = conn_resp.json()["auth_url"]
    assert "gmail.readonly" in auth_url
    state_param = auth_url.split("state=")[1].split("&")[0]

    with patch(
        "src.dashboard.routers.gmail_sync._http_post_form",
        return_value={"access_token": "acc-123", "refresh_token": "ref-secret-xyz"},
    ), patch(
        "src.dashboard.routers.gmail_sync._http_get_json",
        return_value={"emailAddress": "pandeytoya22@gmail.com"},
    ):
        cb = client.get(f"/api/integrations/gmail/callback?code=authcode&state={state_param}", follow_redirects=False)
        assert cb.status_code in (302, 307)

    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute("SELECT email_address, encrypted_refresh_token FROM user_oauth_tokens WHERE user_id = 1")
        email_addr, enc = cur.fetchone()
        assert email_addr == "pandeytoya22@gmail.com"
        assert enc != "ref-secret-xyz"
        assert decrypt_key(enc) == "ref-secret-xyz"

    st2 = client.get("/api/integrations/gmail/status").json()
    assert st2["connected"] is True
    assert st2["email"] == "pandeytoya22@gmail.com"

    assert client.delete("/api/integrations/gmail").status_code == 200
    assert client.get("/api/integrations/gmail/status").json()["connected"] is False


def test_gmail_oauth_invalid_client_redirects_without_leaking_body(tmp_path, monkeypatch):
    import io
    import urllib.error

    monkeypatch.setenv("GOOGLE_GMAIL_CLIENT_ID", "gmail-only-client-id")
    monkeypatch.setenv("GOOGLE_GMAIL_CLIENT_SECRET", "gmail-only-secret")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "login-client-id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "login-secret")
    monkeypatch.setenv("GOOGLE_GMAIL_REDIRECT_URI", "https://app.example.com/api/integrations/gmail/callback")
    client, _ = _setup_test_app(tmp_path, monkeypatch)

    st = client.get("/api/integrations/gmail/status").json()
    assert st["client_id_prefix"] == "gmail-only-c"
    assert st["redirect_uri"] == "https://app.example.com/api/integrations/gmail/callback"
    assert "secret" not in str(st).lower()

    conn_resp = client.get("/api/integrations/gmail/connect")
    auth_url = conn_resp.json()["auth_url"]
    assert "client_id=gmail-only-client-id" in auth_url
    state_param = auth_url.split("state=")[1].split("&")[0]

    err = urllib.error.HTTPError(
        "https://oauth2.googleapis.com/token",
        401,
        "Unauthorized",
        None,
        io.BytesIO(b'{"error":"invalid_client","error_description":"The provided client secret is invalid."}'),
    )
    with patch("src.dashboard.routers.gmail_sync._http_post_form", side_effect=err):
        cb = client.get(f"/api/integrations/gmail/callback?code=bad&state={state_param}", follow_redirects=False)
        assert cb.status_code in (302, 307)
        assert cb.headers["location"] == "/?view=applications&gmail_error=invalid_client"


def test_gmail_sync_invalid_grant_clears_stale_token(tmp_path, monkeypatch):
    import io
    import urllib.error

    from src.core.key_vault import encrypt_key

    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-client-secret")
    client, db_file = _setup_test_app(tmp_path, monkeypatch)

    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO user_oauth_tokens (user_id, provider, email_address, encrypted_refresh_token, scopes) "
            "VALUES (1, 'google_gmail', 'u@example.com', ?, 'gmail.readonly')",
            (encrypt_key("stale-refresh"),),
        )
        conn.commit()

    err = urllib.error.HTTPError(
        "https://oauth2.googleapis.com/token",
        400,
        "Bad Request",
        None,
        io.BytesIO(b'{"error":"invalid_grant","error_description":"Token has been expired or revoked."}'),
    )
    with patch("src.dashboard.routers.gmail_sync._http_post_form", side_effect=err):
        resp = client.post("/api/integrations/gmail/sync?days=7")
        assert resp.status_code == 401
        assert "reconnect" in resp.json()["error"].lower()

    assert client.get("/api/integrations/gmail/status").json()["connected"] is False


def test_review_queue_approve_dismiss_and_ghosted_flag(tmp_path, monkeypatch):
    client, db_file = _setup_test_app(tmp_path, monkeypatch)

    # Before any action: both app 100 and 101 are >= 28d old Applied with no APPROVED review
    ghosted = _get_ghosted_candidate_keys(1)
    assert ("Acme GmbH", "Backend Dev", "https://acme.de/1") in ghosted
    assert ("GhostCorp", "Data Dev", "https://ghostcorp.de/2") in ghosted
    assert ("FreshCorp", "Fresh Dev", "https://freshcorp.de/3") not in ghosted

    # Dismissing review 302 (for GhostCorp 101) must NOT suppress Ghosted flag
    assert client.post("/api/email-reviews/302/dismiss").status_code == 200
    ghosted_after_dismiss = _get_ghosted_candidate_keys(1)
    assert ("GhostCorp", "Data Dev", "https://ghostcorp.de/2") in ghosted_after_dismiss

    # Approving ACTION_REQUIRED (301) keeps Applied, sets follow_up_at, appends note, and suppresses Ghosted
    assert client.post("/api/email-reviews/301/approve").status_code == 200
    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute("SELECT status, notes, follow_up_at FROM applications WHERE id = 100")
        st, notes, fup = cur.fetchone()
        assert st == "Applied"
        assert "Gmail Action" in notes
        assert fup is not None

    ghosted_after_action = _get_ghosted_candidate_keys(1)
    assert ("Acme GmbH", "Backend Dev", "https://acme.de/1") not in ghosted_after_action

    # Approving INTERVIEWED (300) moves status -> Interviewed (title-case)
    assert client.post("/api/email-reviews/300/approve").status_code == 200
    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute("SELECT status, notes FROM applications WHERE id = 100")
        st, notes = cur.fetchone()
        assert st == "Interviewed"
        assert "Technical call" in notes
