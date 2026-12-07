"""Tracker contact emails must come from the application's own job."""

import pytest
from fastapi.testclient import TestClient

from src.dashboard.app import create_app
from src.dashboard.routers.auth import get_current_user
from src.dashboard.state import clear_data_caches
from src.db.database import get_db_connection, setup_db


@pytest.fixture
def tracker_client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    db_path = str(tmp_path / "data" / "karriere.db")
    setup_db(db_path)
    with get_db_connection(db_path) as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO users (id, email, full_name, role) VALUES (2, 'second@example.com', 'Second', 'candidate')"
        )
        cur.executemany(
            "INSERT INTO jobs (id, company, title, url, description) VALUES (?, ?, ?, ?, ?)",
            [
                (11, "Shared Company", "First", "https://jobs.invalid/first", "Contact first@company.de for this position."),
                (10, "Shared-Company", "Second", "https://jobs.invalid/second", "Contact second@company.de for this position."),
                (12, "Shared Company", "No contact", "https://jobs.invalid/empty", ""),
                (13, "InnoGPT", "No fallback", "https://jobs.invalid/innogpt", ""),
                (14, "Other", "Mail", "mailto:direct@company.de", "Contact wrong@company.de instead."),
                (15, "Other", "Duplicate URL", "https://jobs.invalid/first", ""),
                (16, "Other", "Short description", "https://jobs.invalid/short", "short@company.de"),
            ],
        )
        cur.executemany(
            "INSERT INTO applications (user_id, job_id, status, applied_at) VALUES (?, ?, ?, ?)",
            [(1, 11, "Applied", "2020-01-01"), (2, 10, "Prepared", "2020-01-02"),
             (2, 12, "Prepared", "2020-01-03"), (2, 13, "Prepared", "2020-01-04"),
             (2, 14, "Prepared", "2020-01-05"), (2, 15, "Prepared", "2020-01-06"),
             (2, 16, "Prepared", "2020-01-07")],
        )
        conn.commit()
    clear_data_caches()
    app = create_app()
    user = {"id": 1}
    app.dependency_overrides[get_current_user] = lambda: user
    yield TestClient(app), user
    clear_data_caches()


def test_tracker_contacts_are_isolated_by_application_job(tracker_client):
    client, user = tracker_client
    first = client.get("/api/tracker").json()
    assert len(first) == 1
    assert first[0]["email_contact"] == "first@company.de"
    assert first[0]["is_ghosted_candidate"] is True

    user["id"] = 2
    response = client.get("/api/crm-data?limit=10&offset=0")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 6
    rows = {row["position"]: row for row in body["items"]}
    assert rows["Second"]["email_contact"] == "second@company.de"
    assert rows["No contact"].get("email_contact") is None
    assert rows["No fallback"].get("email_contact") is None
    assert rows["Mail"]["email_contact"] == "direct@company.de"
    assert rows["Duplicate URL"].get("email_contact") is None
    assert rows["Short description"]["email_contact"] == "short@company.de"
    assert all("description" not in row for row in rows.values())

    user["id"] = 0
    assert client.get("/api/tracker").json() == []
