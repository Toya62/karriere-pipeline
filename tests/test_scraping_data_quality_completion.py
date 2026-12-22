"""Regression tests for the remaining 2026-12-22 scraping data-quality issues.

Covers:
- date_posted/source_created_at schema migration and persistence
- honest missing dates (Personio, XING, Ashby, Greenhouse, Arbeitnow)
- Greenhouse first_published and company_name usage
- positive remote-region gate (no unknown foreign city accepted)
- LinkedIn/Indeed no server-side fulltime filter + tenant job-type filter
- location-scoped entity dedup (same title in Berlin vs Munich stays 2 jobs)
- Freehire wired into portal routing, tiers, CLI, dashboard sources and main
- Indeed unsupported-country routing (Nepal must not map to Germany)
- run job counts scoped by portal/run/user (not global MAX(id))
- merged portal tags split in source stats
- dashboard jobs endpoint returns real posting date
"""

import argparse
import uuid
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

import main as main_module
from src.core.dedup import build_entity_key, dedup_job_dataframe
from src.core.filters import filter_against_existing_catalog
from src.db.database import (
    create_scraper_run,
    create_user,
    dedup_database,
    get_db_connection,
    save_jobs_to_db,
    setup_db,
)


@pytest.fixture(autouse=True)
def _release_scrape_lock():
    yield
    main_module._release_scrape_lock()


# ── Schema and date persistence ─────────────────────────────────────────────

def test_setup_db_adds_job_date_columns_and_is_idempotent(tmp_path):
    db_path = str(tmp_path / "dates_schema.db")
    setup_db(db_path)
    setup_db(db_path)  # idempotent re-run must not fail
    conn = get_db_connection(db_path)
    try:
        cols = {row[1] for row in conn.cursor().execute("PRAGMA table_info(jobs)").fetchall()}
    finally:
        conn.close()
    assert "date_posted" in cols
    assert "source_created_at" in cols


def test_save_jobs_persists_real_date_and_unknown_date_without_faking_today(tmp_path):
    db_path = str(tmp_path / "dates_save.db")
    df = pd.DataFrame([
        {
            "company": "Real Date GmbH",
            "title": "Backend Engineer",
            "job_url": "https://example.test/jobs/real-date",
            "location": "Berlin",
            "description": "Python backend role.",
            "scraped_at": "2026-12-22 09:00:00",
            "date_posted": "2026-12-01T12:30:00+00:00",
            "source_created_at": "2026-11-20",
        },
        {
            "company": "Unknown Date GmbH",
            "title": "Backend Engineer",
            "job_url": "https://example.test/jobs/unknown-date",
            "location": "München",
            "description": "Python backend role.",
            "scraped_at": "2026-12-22 09:00:00",
            "date_posted": "",
            "source_created_at": "",
        },
    ])
    assert save_jobs_to_db(df, db_path=db_path, portal="personio") == 2
    conn = get_db_connection(db_path)
    try:
        rows = conn.cursor().execute(
            "SELECT company, date_posted, source_created_at FROM jobs ORDER BY company"
        ).fetchall()
    finally:
        conn.close()
    by_company = {r[0]: (r[1], r[2]) for r in rows}
    assert by_company["Real Date GmbH"] == ("2026-12-01", "2026-11-20")
    assert by_company["Unknown Date GmbH"] == ("", "")


def test_duplicate_ingest_fills_unknown_date_but_never_overwrites_known_date(tmp_path):
    db_path = str(tmp_path / "dates_enrich.db")
    base = {
        "company": "Acme GmbH",
        "title": "Data Engineer",
        "job_url": "https://example.test/jobs/data-1",
        "location": "Berlin",
        "description": "Python data role.",
        "scraped_at": "2026-12-22 09:00:00",
    }
    assert save_jobs_to_db(pd.DataFrame([{**base, "date_posted": ""}]), db_path=db_path, portal="ba") == 1
    # Later source knows the real date: fill the empty value.
    assert save_jobs_to_db(pd.DataFrame([{**base, "date_posted": "2026-12-10"}]), db_path=db_path, portal="ba") == 0
    # A later different date must not overwrite the known date.
    assert save_jobs_to_db(pd.DataFrame([{**base, "date_posted": "2026-12-20"}]), db_path=db_path, portal="ba") == 0
    conn = get_db_connection(db_path)
    try:
        row = conn.cursor().execute("SELECT date_posted FROM jobs").fetchone()
    finally:
        conn.close()
    assert row[0] == "2026-12-10"


# ── Honest scraper dates ────────────────────────────────────────────────────

def test_personio_xml_uses_created_at_separately_and_never_fakes_today():
    from src.scrapers import personio

    xml_bytes = b"""<?xml version="1.0" encoding="utf-8"?>
    <workzag-jobs>
      <position>
        <id>101</id>
        <name>Bauingenieur Konstruktion</name>
        <office>Berlin</office>
        <department>Bau</department>
        <employmentType>permanent</employmentType>
        <createdAt>2025-01-15T10:00:00+01:00</createdAt>
        <jobDescriptions>
          <jobDescription>
            <name>Aufgaben</name>
            <value>&lt;p&gt;Statik und Tragwerksplanung im Hochbau.&lt;/p&gt;</value>
          </jobDescription>
        </jobDescriptions>
      </position>
    </workzag-jobs>"""
    resp = MagicMock(status_code=200, text=xml_bytes.decode("utf-8"), content=xml_bytes)
    with patch.object(personio.requests, "get", return_value=resp):
        jobs = personio.fetch_company_xml("acme")
    assert len(jobs) == 1
    assert jobs[0]["date_posted"] == ""
    assert jobs[0]["source_created_at"] == "2025-01-15"


def test_personio_jsonld_without_dateposted_keeps_date_unknown():
    from src.scrapers import personio

    home = MagicMock(status_code=200, text='<a href="/job/123">Bauingenieur</a>')
    html = (
        '<html><head><script type="application/ld+json">'
        '{"@type":"JobPosting","title":"Bauingenieur","description":"<p>Statik</p>",'
        '"jobLocation":{"address":{"addressLocality":"Berlin","addressCountry":"DE"}}}'
        "</script></head></html>"
    )
    detail = MagicMock(status_code=200, text=html)

    def fake_get(url, **kwargs):
        if url.endswith("/xml"):
            return MagicMock(status_code=404)
        if url.rstrip("/").endswith("personio.com"):
            return home
        return detail

    with patch.object(personio.requests, "get", side_effect=fake_get):
        jobs = personio.fetch_company_xml("modern")
    assert len(jobs) == 1
    assert jobs[0]["date_posted"] == ""


def test_xing_without_dateposted_does_not_invent_today():
    from src.scrapers import xing

    desc = "Python backend development with FastAPI, PostgreSQL and Docker. " * 5
    html = (
        '<html><head><script type="application/ld+json">'
        '{"@type":"JobPosting","title":"Data Engineer",'
        '"hiringOrganization":{"name":"Acme GmbH"},'
        '"jobLocation":{"address":{"addressLocality":"Berlin"}},'
        f'"description":"<p>{desc}</p>"}}'
        "</script></head></html>"
    )
    resp = MagicMock(status_code=200, text=html)
    with patch.object(xing.requests, "get", return_value=resp):
        job = xing.fetch_xing_job_detail("/jobs/data-engineer-123", max_days=1)
    assert job.get("title") == "Data Engineer"
    assert job.get("date_posted") == ""


def test_ashby_missing_published_at_keeps_date_unknown():
    from src.scrapers.ashby import parse_ashby_job

    raw = {
        "id": "ash-1",
        "title": "Backend Engineer",
        "location": "Berlin",
        "isRemote": False,
        "workplaceType": "OnSite",
        "jobUrl": "https://jobs.ashbyhq.com/acme/ash-1",
        "descriptionPlain": "Python FastAPI backend role. " * 5,
    }
    job = parse_ashby_job(raw, company_slug="acme")
    assert job is not None
    assert job["date_posted"] == ""
    assert job["source_created_at"] == ""


def test_greenhouse_uses_first_published_and_company_name_not_updated_at():
    from src.scrapers.greenhouse import parse_greenhouse_job

    raw = {
        "title": "Backend Engineer",
        "location": {"name": "Berlin"},
        "absolute_url": "https://boards.greenhouse.io/n26/jobs/1",
        "content": "<p>Python backend role.</p>",
        "company_name": "N26 Bank GmbH",
        "first_published": "2026-12-10T08:00:00-05:00",
        "updated_at": "2026-12-20T08:00:00-05:00",
    }
    job = parse_greenhouse_job(raw, company_slug="n26")
    assert job is not None
    assert job["date_posted"] == "2026-12-10"
    assert job["source_created_at"] == "2026-12-10"
    assert job["company"] == "N26 Bank GmbH"

    no_first = {k: v for k, v in raw.items() if k not in ("first_published", "updated_at", "company_name")}
    job2 = parse_greenhouse_job(no_first, company_slug="n26")
    assert job2 is not None
    assert job2["date_posted"] == ""
    assert job2["company"] == "N26"


# ── Positive remote region gate ─────────────────────────────────────────────

@pytest.mark.parametrize(
    ("location", "allowed"),
    [
        ("Remote - Austin", False),
        ("Remote - Toronto", False),
        ("Remote - SomeNewCity", False),
        ("Remote - EMEA", True),
        ("Remote - Europe", True),
        ("Remote - Berlin", True),
        ("Remote", True),
        ("Home office", True),
        ("Worldwide", True),
    ],
)
def test_remote_location_requires_positive_region_signal(location, allowed):
    from src.scrapers.personio import _is_allowed_region, _is_remote_location_allowed

    assert _is_remote_location_allowed(location) is allowed
    if "austin" in location.lower():
        assert _is_allowed_region(location) is False


def test_ashby_and_greenhouse_reject_unknown_foreign_remote_city():
    from src.scrapers.ashby import parse_ashby_job
    from src.scrapers.greenhouse import parse_greenhouse_job

    ashby_raw = {
        "id": "ash-remote",
        "title": "Backend Engineer",
        "location": "Remote - Austin",
        "isRemote": True,
        "workplaceType": "Remote",
        "jobUrl": "https://jobs.ashbyhq.com/acme/ash-remote",
        "descriptionPlain": "Python backend role. " * 5,
    }
    assert parse_ashby_job(ashby_raw, company_slug="acme") is None

    gh_raw = {
        "title": "Backend Engineer",
        "location": {"name": "Remote - Austin"},
        "absolute_url": "https://boards.greenhouse.io/acme/jobs/1",
        "content": "<p>Python role.</p>",
        "updated_at": "2026-12-20T08:00:00-05:00",
    }
    assert parse_greenhouse_job(gh_raw, company_slug="acme") is None

    # A positive global-region marker is still accepted.
    gh_emea = {**gh_raw, "location": {"name": "Remote - EMEA"}}
    parsed = parse_greenhouse_job(gh_emea, company_slug="acme")
    assert parsed is not None and "EMEA" in parsed["location"]


# ── LinkedIn / Indeed job type ──────────────────────────────────────────────

def test_linkedin_and_indeed_do_not_hardcode_fulltime():
    from src.scrapers.indeed import scrape_indeed
    from src.scrapers.linkedin import scrape_linkedin

    with patch("src.scrapers.linkedin.scrape_jobs", return_value=pd.DataFrame()) as mock_li:
        scrape_linkedin("Software Engineer")
    assert "job_type" not in mock_li.call_args.kwargs

    with patch("src.scrapers.indeed.scrape_jobs", return_value=pd.DataFrame()) as mock_in:
        scrape_indeed("Software Engineer", country_indeed="germany")
    assert "job_type" not in mock_in.call_args.kwargs

    with patch("src.scrapers.indeed.scrape_jobs") as mock_in:
        empty = scrape_indeed("Software Engineer", country_indeed="")
    assert empty.empty
    mock_in.assert_not_called()


def test_tenant_job_type_filter_blocks_parttime_for_fulltime_but_allows_werkstudent():
    from src.core.dynamic_filters import UserFilterContext, filter_job_for_user

    full_ctx = UserFilterContext.from_profile({
        "archetype": "backend_platform",
        "target_titles": ["Software Engineer"],
        "skills": {"languages": ["Python"]},
        "german_level": "C2",
        "job_search_preferences": {"countries": ["Germany"]},
    })
    base_job = {
        "title": "Software Engineer",
        "company": "Acme GmbH",
        "location": "Berlin",
        "description": "Python backend development.",
        "job_type": "fulltime",
    }
    assert filter_job_for_user(base_job, full_ctx)[0] is True
    keep_parttime, reason = filter_job_for_user({**base_job, "job_type": "parttime"}, full_ctx)
    assert keep_parttime is False
    assert "employment_type" in reason
    keep_parttime2, _ = filter_job_for_user({**base_job, "job_type": "part-time"}, full_ctx)
    assert keep_parttime2 is False

    ws_ctx = UserFilterContext.from_profile({
        "archetype": "backend_platform",
        "target_titles": ["Werkstudent Softwareentwicklung"],
        "skills": {"languages": ["Python"]},
        "german_level": "C2",
        "job_search_preferences": {"countries": ["Germany"]},
    })
    ws_job = {
        "title": "Werkstudent Softwareentwicklung",
        "company": "Acme GmbH",
        "location": "Berlin",
        "description": "Python backend development.",
        "job_type": "parttime",
    }
    assert filter_job_for_user(ws_job, ws_ctx)[0] is True


# ── Location-scoped deduplication ───────────────────────────────────────────

def test_entity_key_includes_location_token():
    berlin = build_entity_key("Siemens AG", "Software Engineer (m/w/d)", "Berlin")
    munich = build_entity_key("Siemens AG", "Software Engineer", "München")
    berlin_alt = build_entity_key("Siemens AG", "Software Engineer", "Berlin, Deutschland")
    assert berlin != munich
    assert berlin == berlin_alt


def test_dataframe_dedup_keeps_same_role_in_two_cities():
    df = pd.DataFrame([
        {
            "company": "Siemens AG",
            "title": "Software Engineer",
            "job_url": "https://jobs.siemens.test/berlin-1",
            "location": "Berlin",
            "description": "Python backend team Berlin.",
        },
        {
            "company": "Siemens AG",
            "title": "Software Engineer",
            "job_url": "https://jobs.siemens.test/munich-1",
            "location": "München",
            "description": "Python backend team Munich.",
        },
    ])
    out = dedup_job_dataframe(df)
    assert len(out) == 2


def test_save_jobs_keeps_same_role_in_two_cities(tmp_path):
    db_path = str(tmp_path / "city_dedup.db")
    df = pd.DataFrame([
        {
            "company": "Siemens AG",
            "title": "Software Engineer",
            "job_url": "https://jobs.siemens.test/berlin-2",
            "location": "Berlin",
            "description": "Berlin backend role.",
            "scraped_at": "2026-12-22 09:00:00",
        },
        {
            "company": "Siemens AG",
            "title": "Software Engineer",
            "job_url": "https://jobs.siemens.test/munich-2",
            "location": "München",
            "description": "Munich backend role.",
            "scraped_at": "2026-12-22 09:00:00",
        },
    ])
    assert save_jobs_to_db(df, db_path=db_path, portal="ba") == 2
    conn = setup_db(db_path)
    try:
        count = conn.cursor().execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    finally:
        conn.close()
    assert count == 2


def test_dedup_database_merges_same_city_but_not_two_cities(tmp_path):
    db_path = str(tmp_path / "dedup_city.db")
    conn = setup_db(db_path)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO jobs (company, title, url, location, description, scraped_at) VALUES (?,?,?,?,?,?)",
        ("Siemens AG", "Software Engineer", "https://a.test/1", "Berlin", "Desc", "2026-12-01"),
    )
    cur.execute(
        "INSERT INTO jobs (company, title, url, location, description, scraped_at) VALUES (?,?,?,?,?,?)",
        ("Siemens AG", "Software Engineer", "https://a.test/2", "München", "Desc", "2026-12-01"),
    )
    conn.commit()
    conn.close()

    stats = dedup_database(db_path)
    assert stats["merged"] == 0
    assert stats["remaining"] == 2

    conn = get_db_connection(db_path)
    try:
        conn.cursor().execute(
            "INSERT INTO jobs (company, title, url, location, description, scraped_at) VALUES (?,?,?,?,?,?)",
            ("Siemens AG", "Software Engineer", "https://a.test/3", "Berlin, Deutschland", "Desc", "2026-12-01"),
        )
        conn.commit()
    finally:
        conn.close()
    stats2 = dedup_database(db_path)
    assert stats2["merged"] == 1
    assert stats2["remaining"] == 2


def test_catalog_filter_keeps_other_city_but_filters_same_city(tmp_path):
    db_path = str(tmp_path / "catalog_city.db")
    conn = setup_db(db_path)
    conn.cursor().execute(
        "INSERT INTO jobs (company, title, url, location, description, scraped_at) VALUES (?,?,?,?,?,?)",
        ("Siemens AG", "Software Engineer", "https://siemens.test/berlin", "Berlin", "Desc", "2026-12-01"),
    )
    conn.commit()
    conn.close()

    new_jobs = pd.DataFrame([
        {
            "company": "Siemens AG",
            "title": "Software Engineer",
            "job_url": "https://portal.test/munich",
            "location": "München",
            "description": "Munich opening",
        },
        {
            "company": "Siemens AG",
            "title": "Software Engineer",
            "job_url": "https://portal.test/berlin-dup",
            "location": "Berlin, Deutschland",
            "description": "Berlin duplicate",
        },
        {
            "company": "Siemens AG",
            "title": "Software Engineer",
            "job_url": "https://portal.test/no-location",
            "description": "Location unknown duplicate",
        },
        {
            "company": "Siemens AG",
            "title": "Data Engineer",
            "job_url": "https://portal.test/berlin-data",
            "location": "Berlin",
            "description": "Different role",
        },
    ])
    filtered = filter_against_existing_catalog(new_jobs, catalog_files=[], db_path=db_path)
    urls = set(filtered["job_url"])
    assert "https://portal.test/munich" in urls
    assert "https://portal.test/berlin-data" in urls
    assert "https://portal.test/berlin-dup" not in urls
    assert "https://portal.test/no-location" not in urls


# ── Freehire portal wiring ──────────────────────────────────────────────────

def test_freehire_is_wired_into_portals_tiers_and_cli():
    from src.core.entitlements import TIER_ENTITLEMENTS, check_feature_entitlement
    from src.scrapers.routing import ALL_PORTALS, get_eligible_portals_for_countries, normalize_portal_slug
    from src.scrapers.query_builder import build_portal_queries

    assert "freehire" in ALL_PORTALS
    assert "freehire" in get_eligible_portals_for_countries(["Germany"])
    assert "freehire" not in get_eligible_portals_for_countries(["Canada"])
    assert normalize_portal_slug("Freehire") == "freehire"

    assert "freehire" in TIER_ENTITLEMENTS["pro"]["allowed_portals"]
    assert "freehire" not in TIER_ENTITLEMENTS["free"]["allowed_portals"]
    pro_ok, _ = check_feature_entitlement({"id": 2, "role": "user", "tier": "pro"}, "portal:freehire")
    free_ok, msg = check_feature_entitlement({"id": 2, "role": "user", "tier": "free"}, "portal:freehire")
    assert pro_ok is True
    assert free_ok is False
    assert "10 portals" in msg

    assert "freehire" in main_module.PORTAL_URL_PATTERNS
    assert "freehire" in main_module.ALLOWED_PORTAL_SLUGS

    from src.dashboard.routers.scraper import ALLOWED_PORTALS
    assert "freehire" in ALLOWED_PORTALS

    profile = {
        "archetype": "backend_platform",
        "target_titles": ["Bauingenieur"],
        "job_search_preferences": {"countries": ["Germany"]},
    }
    queries = build_portal_queries(profile, "freehire")
    assert queries and "Bauingenieur" in queries


def test_main_handle_scrape_dispatches_freehire(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    args = argparse.Namespace(
        portal="freehire",
        days=1,
        no_match=True,
        no_generate=True,
        user_id=None,
        run_id=None,
    )
    seen = []
    with patch(
        "main._run_portal_and_ai",
        side_effect=lambda name, func, **kw: seen.append((name, func, kw)) or {"scraped": 0, "approved": 0},
    ), patch("src.db.database.get_user_by_id", return_value=None), \
         patch("main._alert_telegram"), \
         patch("src.core.notifier.notify_scrape_summary", return_value=False):
        main_module.handle_scrape(args)
    assert seen
    assert seen[0][0] == "Freehire"
    assert seen[0][1] is main_module.run_scrape_freehire


def test_pro_lookback_entitlement_matches_ui_30d_option():
    from src.core.entitlements import TIER_ENTITLEMENTS

    assert TIER_ENTITLEMENTS["free"]["allowed_lookback_days"] == [1]
    assert 30 in TIER_ENTITLEMENTS["pro"]["allowed_lookback_days"]


def test_dashboard_sources_include_freehire():
    from src.dashboard.routers.scraper import get_scraper_sources

    profile = {
        "job_search_preferences": {"countries": ["Germany"], "cities": []},
    }
    with patch("src.dashboard.routers.scraper.get_user_profile", return_value=profile):
        data = get_scraper_sources({"id": 1, "role": "admin", "tier": "pro"})
    ids = {s["id"] for s in data["sources"]}
    assert "freehire" in ids


# ── Indeed unsupported countries ────────────────────────────────────────────

def test_indeed_is_not_routed_or_mapped_to_germany_for_nepal():
    from src.scrapers.routing import (
        get_eligible_portals_for_countries,
        get_portal_geo_params,
        is_indeed_supported,
    )

    nepal_portals = get_eligible_portals_for_countries(["Nepal"])
    assert "linkedin" in nepal_portals
    assert "indeed" not in nepal_portals
    assert is_indeed_supported(["Nepal"]) is False
    assert is_indeed_supported(["Canada"]) is True

    nepal = get_portal_geo_params("indeed", {"countries": ["Nepal"], "cities": ["Kathmandu"]})
    assert nepal["country_indeed"] == ""
    assert nepal["country"] == "np"

    canada = get_portal_geo_params("indeed", {"countries": ["Canada"], "cities": ["Toronto"]})
    assert canada["country_indeed"] == "canada"

    france = get_portal_geo_params("indeed", {"countries": ["France"], "cities": ["Paris"]})
    assert france["country"] == "fr"
    assert france["country_indeed"] == "france"


def test_main_blocks_single_portal_indeed_for_unsupported_country(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CURRENT_USER_ID", raising=False)
    monkeypatch.delenv("CURRENT_RUN_ID", raising=False)
    profile = {
        "target_titles": ["Software Engineer"],
        "job_search_preferences": {"countries": ["Nepal"], "cities": ["Kathmandu"]},
    }
    args = argparse.Namespace(
        portal="indeed",
        days=1,
        no_match=True,
        no_generate=True,
        user_id=77,
        run_id=None,
    )
    with patch("main.get_user_profile", return_value=profile), \
         patch("src.db.database.get_user_by_id", return_value=None), \
         patch("main._run_portal_and_ai") as run_mock, \
         patch("main._alert_telegram"), \
         pytest.raises(SystemExit):
        main_module.handle_scrape(args)
    run_mock.assert_not_called()


# ── Run counts and source stats ─────────────────────────────────────────────

def test_run_job_count_is_scoped_to_portal_run_and_user(tmp_path, monkeypatch):
    monkeypatch.delenv("CURRENT_USER_ID", raising=False)
    monkeypatch.delenv("CURRENT_RUN_ID", raising=False)
    db_path = str(tmp_path / "run_counts.db")
    conn = setup_db(db_path)
    cur = conn.cursor()
    since = "2026-12-22 10:00:00"
    rows = [
        ("A", "Dev", "https://a.test/1", "2026-12-22 10:05:00", "bund", 11, 2),
        ("B", "Dev", "https://a.test/2", "2026-12-22 10:06:00", "bund", 12, 2),
        ("C", "Dev", "https://a.test/3", "2026-12-22 10:07:00", "bund", 11, 3),
        ("D", "Dev", "https://a.test/4", "2026-12-22 10:08:00", "ba", 11, 2),
        ("E", "Dev", "https://a.test/5", "2026-12-21 10:00:00", "bund", 11, 2),
    ]
    for comp, title, url, scraped, portal, run_id, uid in rows:
        cur.execute(
            "INSERT INTO jobs (company, title, url, location, description, scraped_at, portal, run_id, scraped_by_user_id) "
            "VALUES (?, ?, ?, 'Berlin', 'Desc', ?, ?, ?, ?)",
            (comp, title, url, scraped, portal, run_id, uid),
        )
    conn.commit()
    conn.close()

    # user 2 has two fresh Bund.de jobs and one BA job; other users are excluded
    assert main_module._count_jobs_for_portal_since("Bund.de", since, user_id=2, db_path=db_path) == 2
    assert main_module._count_jobs_for_portal_since("Bund.de", since, user_id=2, run_id=11, db_path=db_path) == 1
    assert main_module._count_jobs_for_portal_since("Bund.de", since, user_id=3, db_path=db_path) == 1
    assert main_module._count_jobs_for_portal_since("Bund.de", since, db_path=db_path) == 3
    assert main_module._count_jobs_for_portal_since("Bundesagentur", since, user_id=2, db_path=db_path) == 1


def test_portal_source_stats_split_merged_portal_tags():
    from src.dashboard.routers.scraper import _aggregate_portal_stats

    stats = _aggregate_portal_stats([
        ("ba, linkedin", 3, "2026-12-20 10:00:00"),
        ("ba", 2, "2026-12-21 10:00:00"),
        ("xing", 1, "2026-12-19 08:00:00"),
        ("", 9, "2026-12-21 00:00:00"),
        (None, 4, None),
    ])
    assert stats["ba"]["jobs_count"] == 5
    assert stats["ba"]["last_scraped_at"] == "2026-12-21 10:00:00"
    assert stats["linkedin"]["jobs_count"] == 3
    assert stats["linkedin"]["last_scraped_at"] == "2026-12-20 10:00:00"
    assert stats["xing"]["jobs_count"] == 1


# ── Dashboard returns real posting date ─────────────────────────────────────

def test_dashboard_jobs_endpoint_returns_real_date_posted_not_scraped_at():
    from fastapi.testclient import TestClient
    from src.core.security import create_access_token
    from src.dashboard.app import create_app

    setup_db()
    uid = uuid.uuid4().hex[:8]
    email = f"date_api_{uid}@test.local"
    user = create_user(email, "Date API User", auth_provider="email", tier="pro", is_verified=True)
    user_id = user["id"]
    run_id = create_scraper_run(user_id=user_id, portal="ba", days=1, queries="Dev")
    company = f"Date API Co {uid}"
    url = f"https://example.test/date-api/{uid}"
    job_id = None
    try:
        saved = save_jobs_to_db(
            pd.DataFrame([{
                "company": company,
                "title": "Backend Engineer",
                "job_url": url,
                "location": "Berlin",
                "description": "Python backend role.",
                "scraped_at": "2026-12-22 09:00:00",
                "date_posted": "2026-12-01",
            }]),
            portal="ba",
            run_id=run_id,
            user_id=user_id,
        )
        assert saved == 1
        conn = get_db_connection()
        try:
            job_id = conn.cursor().execute("SELECT id FROM jobs WHERE url = ?", (url,)).fetchone()[0]
        finally:
            conn.close()

        token = create_access_token({"user_id": user_id, "email": email, "role": "candidate", "tier": "pro"})
        client = TestClient(create_app())
        try:
            res = client.get(f"/api/jobs?run_id={run_id}", headers={"Authorization": f"Bearer {token}"})
        finally:
            client.close()
        assert res.status_code == 200, res.text
        jobs = res.json()
        row = next(j for j in jobs if j["company"] == company)
        assert row["date_posted"] == "2026-12-01"
        assert str(row["first_seen"]).startswith("2026-12-22")
    finally:
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            if job_id is None:
                found = cur.execute("SELECT id FROM jobs WHERE url = ?", (url,)).fetchone()
                job_id = found[0] if found else None
            if job_id:
                cur.execute("DELETE FROM user_jobs WHERE job_id = ?", (job_id,))
                cur.execute("DELETE FROM evaluations WHERE job_id = ?", (job_id,))
                cur.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            cur.execute("DELETE FROM scraper_runs WHERE id = ?", (run_id,))
            cur.execute("DELETE FROM user_usage WHERE user_id = ?", (user_id,))
            cur.execute("DELETE FROM users WHERE id = ?", (user_id,))
            conn.commit()
        finally:
            conn.close()
