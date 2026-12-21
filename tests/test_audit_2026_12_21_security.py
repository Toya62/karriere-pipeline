"""Regression tests for production-readiness audit 2026-12-21 P0/P1 fixes."""

import os
import uuid

import pytest
from fastapi.testclient import TestClient

from src.core.security import create_access_token
from src.dashboard.app import create_app
from src.db.database import create_user, get_db_connection, is_postgres


@pytest.fixture
def client():
    return TestClient(create_app())


def _user_headers(tier="pro", role="candidate"):
    email = f"audit_{uuid.uuid4().hex[:8]}@example.test"
    user = create_user(email, "pw", "Audit Tester", tier=tier, role=role, is_verified=True)
    token = create_access_token({"user_id": user["id"], "email": email, "role": role})
    return user, {"Authorization": f"Bearer {token}"}


def _make_app_row(user_id, company, position, tmp_path, url_suffix, cv_path=None):
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        url = f"https://example.test/job/{url_suffix}-{uuid.uuid4().hex[:6]}"
        if is_postgres():
            cur.execute(
                "INSERT INTO jobs (company, title, url) VALUES (?, ?, ?) RETURNING id",
                (company, position, url),
            )
            job_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO applications (user_id, job_id, cv_pdf_path, status) VALUES (?, ?, ?, 'Prepared') RETURNING id",
                (user_id, job_id, cv_path),
            )
            app_id = cur.fetchone()[0]
        else:
            cur.execute("INSERT INTO jobs (company, title, url) VALUES (?, ?, ?)", (company, position, url))
            job_id = cur.lastrowid
            cur.execute(
                "INSERT INTO applications (user_id, job_id, cv_pdf_path, status) VALUES (?, ?, ?, 'Prepared')",
                (user_id, job_id, cv_path),
            )
            app_id = cur.lastrowid
        conn.commit()
        return app_id, url
    finally:
        conn.close()


# ── Applications lookup: authentication + tenant isolation ────────────────


def test_lookup_requires_authentication(client):
    resp = client.get("/api/applications/lookup", params={"company": "Any"})
    assert resp.status_code == 401


def test_lookup_does_not_leak_other_tenant(client, tmp_path):
    user_a, headers_a = _user_headers()
    user_b, headers_b = _user_headers()
    cv = tmp_path / "b_cv.pdf"
    cv.write_bytes(b"%PDF-1.4 dummy")
    _make_app_row(user_b["id"], "Secret Tenant B Corp", "Backend Engineer", tmp_path, "b", os.path.relpath(str(cv), os.getcwd()))

    # User A asks for B's company by name: must not see B's record.
    resp_a = client.get("/api/applications/lookup", params={"company": "Secret Tenant B Corp"}, headers=headers_a)
    assert resp_a.status_code == 200
    assert resp_a.json()["found"] is False

    # User B still sees their own row.
    resp_b = client.get("/api/applications/lookup", params={"company": "Secret Tenant B Corp"}, headers=headers_b)
    assert resp_b.status_code == 200
    data_b = resp_b.json()
    assert data_b["found"] is True
    assert data_b["company"] == "Secret Tenant B Corp"


# ── Seeds discovery: authentication + validation ───────────────────────────


def test_seed_discover_requires_auth(client):
    resp = client.post("/api/seeds/discover", json={"url": "https://boards.greenhouse.io/acme/jobs/1"})
    assert resp.status_code == 401


def test_seed_discover_rejects_private_host_and_bad_slug(client):
    _user, headers = _user_headers()
    resp = client.post(
        "/api/seeds/discover",
        json={"url": "http://169.254.169.254/linkedin.com", "ats_type": "greenhouse", "slug": "acme"},
        headers=headers,
    )
    assert resp.status_code == 400

    resp_bad_slug = client.post(
        "/api/seeds/discover",
        json={"url": "https://boards.greenhouse.io/acme/jobs/1", "ats_type": "greenhouse", "slug": "../evil"},
        headers=headers,
    )
    assert resp_bad_slug.status_code == 400


# ── Sync endpoints: admin only ─────────────────────────────────────────────


def test_sync_endpoints_require_admin(client):
    assert client.get("/api/pull").status_code == 401
    _user, headers = _user_headers()
    assert client.get("/api/pull", headers=headers).status_code == 403
    assert client.get("/api/sync", headers=headers).status_code == 403


def test_health_hides_global_counts_from_guest(client):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert "status" in data
    assert "jobs_count" not in data.get("database", {})


# ── Downloads: auth, date validation, tenant-scoped export ─────────────────


def test_export_batch_requires_auth_and_valid_date(client):
    assert client.get("/api/applications/export-batch").status_code == 401
    _user, headers = _user_headers()
    resp = client.get("/api/applications/export-batch?date=../../etc", headers=headers)
    assert resp.status_code == 400


def test_export_dates_requires_auth(client):
    assert client.get("/api/applications/export-dates").status_code == 401


# ── Delete application: no cross-tenant file deletion ──────────────────────


def test_delete_cannot_touch_other_tenant_files(client, tmp_path):
    owner, _owner_headers = _user_headers()
    attacker, attacker_headers = _user_headers()

    apps_dir = tmp_path / "applications" / "2026-12-21"
    apps_dir.mkdir(parents=True)
    victim_cv = apps_dir / "victim_cv.pdf"
    victim_cv.write_bytes(b"%PDF-1.4 victim")
    rel_cv = str(victim_cv)
    app_id, _url = _make_app_row(owner["id"], "Victim Corp", "Engineer", tmp_path, "victim", rel_cv)

    resp = client.request(
        "DELETE",
        "/api/applications",
        json={"id": app_id, "cv_pdf_path": rel_cv},
        headers=attacker_headers,
    )
    assert resp.status_code == 200
    assert victim_cv.exists(), "Attacker must not delete another tenant's file"

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT id FROM applications WHERE id = ?", (app_id,))
        assert cur.fetchone() is not None
    finally:
        conn.close()


# ── Dismissals: authentication + per-user scope ────────────────────────────


def test_dismissals_require_auth_and_are_tenant_scoped(client):
    assert client.get("/api/dismissed").status_code == 401
    assert client.post("/api/dismissed", json={"company": "X", "position": "Y"}).status_code == 401

    _a, headers_a = _user_headers()
    _b, headers_b = _user_headers()
    suffix = uuid.uuid4().hex[:8]
    url = f"https://example.test/dismiss-{suffix}"
    resp = client.post(
        "/api/dismissed",
        json={"job_url": url, "company": f"Dismiss Co {suffix}", "position": f"Backend {suffix}"},
        headers=headers_a,
    )
    assert resp.status_code == 200
    a_urls = [r.get("job_url") for r in client.get("/api/dismissed", headers=headers_a).json()]
    b_urls = [r.get("job_url") for r in client.get("/api/dismissed", headers=headers_b).json()]
    assert url in a_urls
    assert url not in b_urls


# ── Template header injection escaping ─────────────────────────────────────


def test_load_template_escapes_header_latex_metacharacters(monkeypatch):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    monkeypatch.chdir(root)
    from src.generators.application import _load_template

    candidate = {
        "personal_info": {
            "name": r"Bad % Name \input{etc/passwd}",
            "email": "bad_name@example.test",
            "phone": "+49 1 {2}",
            "location": "Street & 1, 12345 Town",
        }
    }
    tex = _load_template("cv_template.tex", candidate, user_id=42, language="de")
    assert r"\input{etc/passwd}" not in tex
    assert r"\%" in tex
    assert r"\&" in tex
    assert "{{" not in tex
