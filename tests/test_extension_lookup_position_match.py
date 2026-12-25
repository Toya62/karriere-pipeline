"""Regression tests for browser-extension document lookup matching.

An old tailored CV for another position at the same company must never be
returned when the current job URL/title identifies a different opening.
"""

import json

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from src.dashboard.app import create_app
from src.dashboard.routers.auth import get_current_user


@pytest.fixture
def client():
    return TestClient(create_app())


@pytest.fixture
def admin_client(client):
    client.app.dependency_overrides[get_current_user] = lambda: {
        "id": 1,
        "role": "admin",
        "tier": "pro",
        "email": "admin@lookup.test",
    }
    try:
        yield client
    finally:
        client.app.dependency_overrides.pop(get_current_user, None)


def _write_pdf(root, rel_path: str) -> str:
    path = root / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"%PDF-1.4 dummy")
    return rel_path


def _write_meta(root, folder: str, base: str, payload: dict) -> None:
    path = root / "applications" / folder / f"{base}.meta.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _crm(cv_rel: str) -> pd.DataFrame:
    return pd.DataFrame([
        {
            "id": 11,
            "company": "Acme GmbH",
            "position": "Software Engineer",
            "job_url": "https://boards.greenhouse.io/acme/jobs/111111",
            "status": "Prepared",
            "cv_pdf_path": cv_rel,
            "cover_pdf_path": "",
        }
    ])


def _use_tmp_workspace(tmp_path, monkeypatch):
    import src.dashboard.routers.tracker as tracker_mod

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tracker_mod, "MASTER_CV_REL", str(tmp_path / "data/documents/master_cv.pdf"))
    monkeypatch.setattr(tracker_mod, "DOCS_DIR", str(tmp_path / "data/documents"))
    return tracker_mod


def test_crm_lookup_rejects_old_cv_for_different_position_and_job_id(
    admin_client, tmp_path, monkeypatch
):
    tracker_mod = _use_tmp_workspace(tmp_path, monkeypatch)
    old_cv = _write_pdf(tmp_path, "applications/2026-11-01/acme_software_cv.pdf")
    monkeypatch.setattr(tracker_mod, "load_tracker_df", lambda *args, **kwargs: _crm(old_cv))

    resp = admin_client.get(
        "/api/applications/lookup",
        params={
            "url": "https://boards.greenhouse.io/acme/jobs/222222",
            "company": "Acme",
            "position": "Data Engineer",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["found"] is False
    assert data["cv_path"] == ""
    assert data["cv_filename"] == ""


def test_crm_lookup_rejects_old_cv_on_generic_url_when_title_differs(
    admin_client, tmp_path, monkeypatch
):
    tracker_mod = _use_tmp_workspace(tmp_path, monkeypatch)
    old_cv = _write_pdf(tmp_path, "applications/2026-11-01/acme_software_cv.pdf")
    monkeypatch.setattr(tracker_mod, "load_tracker_df", lambda *args, **kwargs: _crm(old_cv))

    resp = admin_client.get(
        "/api/applications/lookup",
        params={
            "url": "https://acme.example/careers/apply",
            "company": "Acme",
            "position": "Data Engineer",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["found"] is False
    assert data["cv_path"] == ""


def test_crm_lookup_allows_company_and_matching_title_on_generic_apply_url(
    admin_client, tmp_path, monkeypatch
):
    tracker_mod = _use_tmp_workspace(tmp_path, monkeypatch)
    cv_rel = _write_pdf(tmp_path, "applications/2026-11-01/acme_software_cv.pdf")
    monkeypatch.setattr(tracker_mod, "load_tracker_df", lambda *args, **kwargs: _crm(cv_rel))

    resp = admin_client.get(
        "/api/applications/lookup",
        params={
            "url": "https://acme.example/careers/apply",
            "company": "Acme",
            "position": "Software Engineer (m/w/d)",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["found"] is True
    assert data["cv_filename"] == "acme_software_cv.pdf"
    assert data["position"] == "Software Engineer"


def test_crm_company_only_lookup_still_requires_matching_position_when_given(
    admin_client, tmp_path, monkeypatch
):
    tracker_mod = _use_tmp_workspace(tmp_path, monkeypatch)
    cv_rel = _write_pdf(tmp_path, "applications/2026-11-01/acme_software_cv.pdf")
    monkeypatch.setattr(tracker_mod, "load_tracker_df", lambda *args, **kwargs: _crm(cv_rel))

    wrong = admin_client.get(
        "/api/applications/lookup",
        params={"company": "Acme", "position": "Data Engineer"},
    )
    assert wrong.status_code == 200
    assert wrong.json()["found"] is False

    right = admin_client.get(
        "/api/applications/lookup",
        params={"company": "Acme", "position": "Software Engineer"},
    )
    assert right.status_code == 200
    assert right.json()["found"] is True


def test_disk_fallback_does_not_pick_newer_cv_for_other_position(
    admin_client, tmp_path, monkeypatch
):
    tracker_mod = _use_tmp_workspace(tmp_path, monkeypatch)
    monkeypatch.setattr(tracker_mod, "load_tracker_df", lambda *args, **kwargs: pd.DataFrame())

    good_cv = _write_pdf(tmp_path, "applications/2026-11-01/acme_data_cv.pdf")
    shortlist_cv = _write_pdf(tmp_path, "applications/2026-12-20/acme_software_cv.pdf")
    _write_meta(
        tmp_path,
        "2026-11-01",
        "acme_data",
        {
            "company": "Acme GmbH",
            "position": "Data Engineer",
            "job_url": "https://boards.greenhouse.io/acme/jobs/222222",
            "cv_path": good_cv,
            "status": "Prepared",
        },
    )
    _write_meta(
        tmp_path,
        "2026-12-20",
        "acme_software",
        {
            "company": "Acme GmbH",
            "position": "Software Engineer",
            "job_url": "https://boards.greenhouse.io/acme/jobs/111111",
            "cv_path": shortlist_cv,
            "status": "Prepared",
        },
    )

    resp = admin_client.get(
        "/api/applications/lookup",
        params={
            "url": "https://boards.greenhouse.io/acme/jobs/222222",
            "company": "Acme",
            "position": "Data Engineer",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["found"] is True
    assert data["cv_filename"] == "acme_data_cv.pdf"
    assert data["position"] == "Data Engineer"


def test_disk_fallback_rejects_company_match_for_unknown_different_job_id(
    admin_client, tmp_path, monkeypatch
):
    tracker_mod = _use_tmp_workspace(tmp_path, monkeypatch)
    monkeypatch.setattr(tracker_mod, "load_tracker_df", lambda *args, **kwargs: pd.DataFrame())

    wrong_cv = _write_pdf(tmp_path, "applications/2026-12-20/acme_software_cv.pdf")
    _write_meta(
        tmp_path,
        "2026-12-20",
        "acme_software",
        {
            "company": "Acme GmbH",
            "position": "Software Engineer",
            "job_url": "https://boards.greenhouse.io/acme/jobs/111111",
            "cv_path": wrong_cv,
            "status": "Prepared",
        },
    )

    resp = admin_client.get(
        "/api/applications/lookup",
        params={
            "url": "https://boards.greenhouse.io/acme/jobs/333333",
            "company": "Acme",
            "position": "Data Engineer",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["found"] is False
    assert data["cv_path"] == ""
