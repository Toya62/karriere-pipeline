"""CRM contact emails must come from the application's own job."""

import pandas as pd

from src.dashboard.routers.tracker_contacts import contact_from_own_job, get_scoped_tracker
from src.dashboard.state import CACHE


def test_contact_ignores_other_company_text():
    assert contact_from_own_job("https://jobs.invalid/mine", "Write to mine@company.de") == "mine@company.de"
    assert contact_from_own_job("mailto:direct@company.de", "Write to wrong@company.de") == "direct@company.de"
    assert contact_from_own_job("https://jobs.invalid/empty", "") is None


def test_tracker_does_not_attach_another_users_company_email(monkeypatch):
    frame = pd.DataFrame([
        {
            "company": "Shared Company",
            "position": "Mine",
            "job_url": "https://jobs.invalid/mine",
            "description": "Write to mine@company.de",
            "status": "Prepared",
            "date_applied": "2020-01-02",
        }
    ])
    monkeypatch.setattr(
        "src.dashboard.routers.tracker_contacts.load_tracker_df",
        lambda user_id, include_job_description=False: frame,
    )
    monkeypatch.setattr(
        "src.dashboard.routers.tracker_contacts._get_ghosted_candidate_keys",
        lambda user_id: set(),
    )
    CACHE.clear()
    rows = get_scoped_tracker(limit=None, offset=0, current_user={"id": 2})
    assert rows[0]["email_contact"] == "mine@company.de"
    assert "description" not in rows[0]
    assert rows[0]["email_contact"] != "other@company.de"
