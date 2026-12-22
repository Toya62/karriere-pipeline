"""Regression tests for the 2026-12-22 scraping data-quality audit.

Covers the defects verified with live portal probes:
- main.py geo params read job_search_preferences (not a missing key)
- dashboard "all" passes --portal all (valid argparse choice) + quota flag
- prechecked dashboard runs do not consume the user's quota twice
- auto-generation is scoped to the scraping user
- Bund.de uses the new public JSON feed and never fakes old dates
- Arbeitnow rejects world-wide remote roles and does not invent "(Germany)"
- Personio/ATS region gate keeps ordinary German cities and PLZ locations
- non-admin tenants get tenant-aware filtering on non-LinkedIn portals
- Ashby secondary locations are considered
- NBSP is normalised and scraped_at is never stored empty
"""

import argparse
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

import main as main_module
from src.core.text_norm import clean_text_block, clean_text_field
from src.db.database import create_user, save_jobs_to_db, setup_db


@pytest.fixture(autouse=True)
def _release_scrape_lock():
    yield
    main_module._release_scrape_lock()


CANADA_PROFILE = {
    "user_id": 77,
    "archetype": "backend_platform",
    "target_titles": ["Software Engineer"],
    "job_search_preferences": {
        "countries": ["Canada"],
        "cities": ["Toronto"],
        "titles": ["Software Engineer"],
    },
}

GERMANY_CIVIL_PROFILE = {
    "user_id": 78,
    "archetype": "civil_engineering",
    "target_titles": ["Bauingenieur"],
    "filter_rules": {
        "discipline": "Civil Engineering",
        "target_titles": ["Bauingenieur"],
        "inclusion_keywords": ["Statik", "Tragwerksplanung"],
        "seniority_level": "Junior/Mid",
        "max_years_experience": 3,
    },
    "job_search_preferences": {"countries": ["Germany"]},
}


def _scrape_args(portal: str, **overrides):
    data = dict(
        portal=portal,
        days=1,
        no_match=True,
        no_generate=True,
        user_id=None,
        run_id=None,
    )
    data.update(overrides)
    return argparse.Namespace(**data)


# ── main.py geo preferences ─────────────────────────────────────────────────

def test_main_single_portal_uses_job_search_preferences_for_geo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    seen = []

    def fake_run(portal_name, func, **kwargs):
        seen.append(kwargs)
        return {"scraped": 0, "approved": 0}

    for portal in ("linkedin", "indeed"):
        seen.clear()
        args = _scrape_args(portal, user_id=77)
        with patch("main.get_user_profile", return_value=CANADA_PROFILE), \
             patch("src.db.database.get_user_by_id", return_value=None), \
             patch("main._run_portal_and_ai", side_effect=fake_run), \
             patch("main._alert_telegram"), \
             patch("src.core.notifier.notify_scrape_summary", return_value=False):
            main_module.handle_scrape(args)
        kwargs = seen[0]
        assert "Toronto" in kwargs["location"]
        assert "Canada" in kwargs["location"]
        if portal == "indeed":
            assert kwargs["country_indeed"] == "canada"


def test_main_all_no_match_passes_tenant_profile_and_geo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    calls = []

    def fake_run(portal_name, func, **kwargs):
        calls.append((portal_name, kwargs))
        return {"scraped": 0, "approved": 0}

    args = _scrape_args("all", user_id=77)
    with patch("main.get_user_profile", return_value=CANADA_PROFILE), \
         patch("src.db.database.get_user_by_id", return_value=None), \
         patch("main._run_portal_and_ai", side_effect=fake_run), \
         patch("main._alert_telegram"), \
         patch("src.core.notifier.notify_scrape_summary", return_value=False):
        main_module.handle_scrape(args)

    assert calls, "no portal was executed"
    for portal_name, kwargs in calls:
        assert kwargs.get("user_profile") is CANADA_PROFILE
        if portal_name in ("LinkedIn", "Indeed"):
            assert "Toronto" in kwargs["location"]
    indeed = next(kwargs for name, kwargs in calls if name == "Indeed")
    assert indeed["country_indeed"] == "canada"


# ── Dashboard "all" and quota precheck ──────────────────────────────────────

def test_dashboard_all_portal_passes_valid_cli_portal_and_quota_flag(tmp_path):
    from fastapi.testclient import TestClient
    from src.core.security import create_access_token
    from src.dashboard.app import create_app

    import uuid

    setup_db()
    email = f"audit_all_{uuid.uuid4().hex[:8]}@test.local"
    user = create_user(email, "Audit All", auth_provider="email", tier="pro", is_verified=True)
    token = create_access_token({"user_id": user["id"], "email": email, "role": "candidate"})
    client = TestClient(create_app())
    profile = {
        "archetype": "backend_platform",
        "target_titles": ["Software Engineer"],
        "job_search_preferences": {"countries": ["Germany"]},
    }
    try:
        with patch("src.dashboard.routers.scraper.get_user_profile", return_value=profile), \
             patch("src.dashboard.routers.scraper.create_scraper_run", return_value=4242), \
             patch("src.dashboard.routers.scraper.subprocess.Popen") as popen, \
             patch("src.core.entitlements.record_usage"):
            proc = MagicMock()
            proc.poll.return_value = None
            popen.return_value = proc
            resp = client.post(
                "/api/run-scraper",
                json={"portal": "all", "days": 1, "auto_match": False},
                headers={"Authorization": f"Bearer {token}"},
            )
    finally:
        client.close()

    assert resp.status_code == 200, resp.text
    cmd = popen.call_args[0][0]
    assert cmd[cmd.index("--portal") + 1] == "all"
    assert "--quota-prechecked" in cmd


def test_handle_scrape_skips_quota_when_prechecked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    args = _scrape_args("linkedin", user_id=5, quota_prechecked=True)
    profile = {"target_titles": ["Software Engineer"], "job_search_preferences": {"countries": ["Germany"]}}

    with patch("main.get_user_profile", return_value=profile), \
         patch("src.db.database.get_user_by_id", return_value={"id": 5, "role": "candidate", "tier": "free"}), \
         patch("main._run_portal_and_ai", return_value={"scraped": 0, "approved": 0}), \
         patch("src.core.entitlements.check_rate_limit") as check_limit, \
         patch("src.core.entitlements.record_usage") as record_usage, \
         patch("main._alert_telegram"), \
         patch("src.core.notifier.notify_scrape_summary", return_value=False):
        main_module.handle_scrape(args)

    check_limit.assert_not_called()
    record_usage.assert_not_called()


# ── Auto-generation tenant scoping ──────────────────────────────────────────

def test_handle_scrape_autogenerate_uses_scraping_user(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    args = _scrape_args("linkedin", user_id=42, no_match=False, no_generate=False)
    profile = {"target_titles": ["Software Engineer"], "job_search_preferences": {"countries": ["Germany"]}}

    gen_result = {"generated_count": 0, "remaining_count": 0}
    with patch("main.get_user_profile", return_value=profile), \
         patch("src.db.database.get_user_by_id", return_value=None), \
         patch("main._run_portal_and_ai", return_value={"scraped": 0, "approved": 0}), \
         patch("src.generators.auto_generate.auto_generate_approved_applications", return_value=gen_result) as gen, \
         patch("main._alert_telegram"), \
         patch("src.core.notifier.notify_scrape_summary", return_value=False):
        main_module.handle_scrape(args)

    assert gen.call_args.kwargs["user_id"] == 42


# ── Arbeitnow region gate ───────────────────────────────────────────────────

def test_arbeitnow_remote_gate_rejects_foreign_remote_and_does_not_fake_germany():
    from src.scrapers import arbeitnow

    now_ts = int(datetime.now(timezone.utc).timestamp())
    old_ts = int((datetime.now(timezone.utc) - timedelta(days=10)).timestamp())
    payload = {
        "data": [
            {
                "title": "Backend Engineer Austin",
                "company_name": "US Co",
                "location": "Austin, TX",
                "remote": True,
                "created_at": now_ts,
                "url": "https://www.arbeitnow.com/jobs/us",
                "description": "<p>Python backend role in Austin.</p>",
                "job_types": ["full-time"],
            },
            {
                "title": "Backend Engineer Empty Remote",
                "company_name": "Remote Co",
                "location": "",
                "remote": True,
                "created_at": now_ts,
                "url": "https://www.arbeitnow.com/jobs/remote-empty",
                "description": "<p>Python backend role, fully remote.</p>",
                "job_types": ["full-time"],
            },
            {
                "title": "Backend Engineer Berlin",
                "company_name": "Berlin Co",
                "location": "Berlin",
                "remote": False,
                "created_at": now_ts,
                "url": "https://www.arbeitnow.com/jobs/berlin",
                "description": "<p>Python backend role in Berlin.</p>",
                "job_types": ["full-time"],
            },
            {
                "title": "Backend Engineer Old",
                "company_name": "Old Co",
                "location": "Berlin",
                "remote": False,
                "created_at": old_ts,
                "url": "https://www.arbeitnow.com/jobs/old",
                "description": "<p>Old Python backend role.</p>",
                "job_types": ["full-time"],
            },
        ]
    }
    resp = MagicMock(status_code=200)
    resp.json.return_value = payload

    with patch("src.scrapers.arbeitnow.requests.get", return_value=resp), \
         patch("src.scrapers.arbeitnow.time.sleep"):
        df = arbeitnow.fetch_arbeitnow_jobs(max_pages=1, max_days=1)

    titles = set(df["title"])
    assert "Backend Engineer Austin" not in titles
    assert "Backend Engineer Old" not in titles
    empty_remote = df[df["title"] == "Backend Engineer Empty Remote"].iloc[0]
    assert empty_remote["location"] == "Remote"
    assert "Backend Engineer Berlin" in titles


# ── Bund.de new JSON feed ───────────────────────────────────────────────────

def test_bund_uses_new_json_feed_and_skips_old_postings(monkeypatch):
    from src.scrapers import bund

    recent = datetime.now(timezone.utc) - timedelta(hours=2)
    old = recent - timedelta(days=10)
    long_desc = "<p>" + ("Python FastAPI PostgreSQL backend development and cloud deployment. " * 5) + "</p>"
    payload = [
        {
            "title": "Python Engineer (m/w/d)",
            "providerName": "Beispielamt",
            "providerCity": "Potsdam",
            "providerState": "Brandenburg",
            "publicationDate": recent.isoformat(),
            "description": long_desc,
            "detailUrl": "/stellenangebote/stellenangebote-detail/python-engineer",
            "employmentType": "Unbefristet",
            "workingTimeModel": "Vollzeit",
        },
        {
            "title": "Old Python Engineer",
            "providerName": "Altamt",
            "providerCity": "Berlin",
            "publicationDate": old.isoformat(),
            "description": long_desc,
            "detailUrl": "/stellenangebote/stellenangebote-detail/old",
        },
    ]
    resp = MagicMock(status_code=200)
    resp.json.return_value = payload

    with patch("src.scrapers.bund.requests.get", return_value=resp) as mock_get, \
         patch("src.scrapers.bund.get_max_days", return_value=1):
        df = bund.scrape_bund(queries=["Python"], max_results_per_query=5)

    assert len(df) == 1
    row = df.iloc[0]
    assert row["title"] == "Python Engineer (m/w/d)"
    assert row["company"] == "Beispielamt"
    assert row["location"] == "Potsdam, Brandenburg"
    assert row["date_posted"] == recent.strftime("%Y-%m-%d")
    assert row["job_url"].startswith("https://service.bund.de/stellenangebote/")
    assert "/export/job.json" in mock_get.call_args[0][0]


def test_bund_feed_retries_transient_503():
    from src.scrapers import bund

    recent = datetime.now(timezone.utc) - timedelta(hours=2)
    payload = [{
        "title": "Python Engineer",
        "providerName": "Amt",
        "providerCity": "Bonn",
        "publicationDate": recent.isoformat(),
        "description": "<p>" + ("Python backend development and cloud infrastructure. " * 5) + "</p>",
        "detailUrl": "/stellenangebote/stellenangebote-detail/python",
    }]
    bad = MagicMock(status_code=503)
    good = MagicMock(status_code=200)
    good.json.return_value = payload
    with patch("src.scrapers.bund.requests.get", side_effect=[bad, good]) as mock_get, \
         patch("src.scrapers.bund.time.sleep") as mock_sleep, \
         patch("src.scrapers.bund.get_max_days", return_value=1):
        df = bund.scrape_bund(queries=["Python"], max_results_per_query=5)
    assert len(df) == 1
    assert mock_get.call_count == 2
    mock_sleep.assert_called_once()


# ── Region gate and tenant filters ──────────────────────────────────────────

@pytest.mark.parametrize(
    ("location", "allowed"),
    [
        ("Potsdam", True),
        ("Mainz", True),
        ("Kiel", True),
        ("Heidelberg", True),
        ("14467 Potsdam", True),
        ("55116 Mainz", True),
        ("Winterthur", False),
        ("Toronto", False),
    ],
)
def test_region_gate_keeps_regular_german_cities(location, allowed):
    from src.scrapers.personio import _is_allowed_region

    assert _is_allowed_region(location) is allowed


def test_pipeline_uses_tenant_filters_for_non_cs_profile():
    from src.scrapers.pipeline import run_filter_and_save

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    df = pd.DataFrame([
        {
            "title": "Bauingenieur Konstruktion",
            "company": "Bau GmbH",
            "location": "Berlin, Germany",
            "date_posted": today,
            "job_url": "https://example.test/jobs/bau-1",
            "description": "Statik, Tragwerksplanung, Massivbau und Bauüberwachung. " * 5,
        }
    ])
    saved_global, saved_tenant = [], []

    with patch("src.filters.filter_seen_reposts", side_effect=lambda d: d), \
         patch("src.filters.filter_seen_reposts_by_url", side_effect=lambda d: d):
        out_global = run_filter_and_save(
            df.copy(), portal="bund",
            save_fn=lambda d, p: saved_global.append(len(d)) or len(d),
        )
        out_tenant = run_filter_and_save(
            df.copy(), portal="bund",
            save_fn=lambda d, p: saved_tenant.append(len(d)) or len(d),
            user_profile=GERMANY_CIVIL_PROFILE,
        )

    assert out_global.empty
    assert len(out_tenant) == 1
    assert saved_tenant == [1]


def test_ba_runner_uses_tenant_filters_when_profile_given():
    import src.scrapers.orchestrator as orch

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    job = {
        "title": "Bauingenieur Konstruktion",
        "company": "Bau GmbH",
        "location": "Berlin",
        "date_posted": today,
        "job_url": "https://www.arbeitsagentur.de/jobsuche/jobdetail/123",
        "description": "Statik, Tragwerksplanung, Massivbau und Bauüberwachung. " * 5,
    }
    captured = []
    with patch("src.scrapers.ba.scrape_arbeitsagentur", return_value=[job]), \
         patch("src.scrapers.orchestrator.finalise", side_effect=lambda df, label, **kw: captured.append(df)), \
         patch("src.scrapers.orchestrator.time.sleep"):
        orch.run_scrape_ba(queries=["Bauingenieur"], user_profile=GERMANY_CIVIL_PROFILE)

    assert len(captured) == 1
    assert len(captured[0]) == 1


def test_ashby_secondary_location_makes_job_eligible():
    from src.scrapers.ashby import parse_ashby_job

    raw = {
        "id": "job-1",
        "title": "Backend Engineer",
        "location": "New York, NY, United States",
        "isRemote": False,
        "workplaceType": "OnSite",
        "address": {"postalAddress": {"addressCountry": "United States", "addressLocality": "New York"}},
        "secondaryLocations": [
            {
                "location": "Berlin",
                "address": {"postalAddress": {"addressCountry": "Germany", "addressLocality": "Berlin"}},
            }
        ],
        "publishedAt": "2026-12-20T12:00:00.000Z",
        "jobUrl": "https://jobs.ashbyhq.com/acme/job-1",
        "applyUrl": "https://jobs.ashbyhq.com/acme/job-1/application",
        "descriptionPlain": "Python FastAPI backend role. " * 10,
    }
    job = parse_ashby_job(raw, company_slug="acme")
    assert job is not None
    assert "Berlin" in job["location"]


# ── Ingest normalisation ────────────────────────────────────────────────────

def test_ingest_normalises_nbsp_and_never_stores_empty_scraped_at(tmp_path, monkeypatch):
    assert clean_text_field("Berlin\u00a0Mitte") == "Berlin Mitte"
    assert clean_text_block("Line\u00a01\nLine\u00a02") == "Line 1\nLine 2"

    monkeypatch.chdir(tmp_path)
    db_path = str(tmp_path / "ingest.db")
    df = pd.DataFrame([
        {
            "company": "Acme GmbH",
            "title": "Dev",
            "job_url": "https://example.test/jobs/1",
            "location": "Berlin",
            "description": "Plain description.",
        }
    ])
    assert save_jobs_to_db(df, db_path=db_path, portal="ba") == 1
    conn = setup_db(db_path)
    try:
        row = conn.cursor().execute("SELECT scraped_at FROM jobs").fetchone()
    finally:
        conn.close()
    assert row and row[0]
