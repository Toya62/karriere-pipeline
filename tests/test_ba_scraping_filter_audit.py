"""Regression tests for the BA scraping and filter audit fixes."""

from datetime import datetime, timedelta
import sqlite3

import pytest

from src.ai.prefilter import prefilter_job
from src.core.dynamic_filters import UserFilterContext, filter_job_for_user
from src.core.filters import should_reject_language
from src.db.database import pending_age_sql
from src.scrapers.query_builder import build_portal_queries
from src.scrapers.routing import build_portal_filter_sql


def _cs_profile(target_titles, inclusion_keywords=None, ba_queries=None):
    return {
        "user_id": 1,
        "archetype": "systems_engineering",
        "filter_rules": {
            "discipline": "Software, Systems & Data Engineering",
            "target_titles": target_titles,
            "inclusion_keywords": inclusion_keywords or [
                "Python", "SQL", "Docker", "Kubernetes", "Linux", "AWS",
                "DevOps", "Data", "Security", "OWASP",
            ],
            "exclusion_keywords": [],
            "seniority_level": "Junior/Mid",
            "max_years_experience": 3,
        },
        "skills": {
            "languages": ["Python", "SQL"],
            "tools": ["Docker", "Kubernetes", "Linux"],
        },
        "languages": {"German": "B2", "English": "C1"},
        "job_search_preferences": {
            "countries": ["Germany"],
            "titles": ["AI Engineer", "KI Entwickler"],
            "ba_queries": ba_queries or [],
        },
    }


def test_ba_queries_keep_all_profile_titles_custom_queries_and_missing_role_families():
    dropped_titles = [
        "Analytics Engineer",
        "Research Software Engineer",
        "Wissenschaftlicher Mitarbeiter Informatik",
        "AI Engineer",
        "KI Entwickler",
    ]
    first_titles = [f"Role {i}" for i in range(22)]
    custom_queries = [
        "Software Integration Engineer",
        "Software Integration Engineer",  # duplicate from old live profile
        "Technical Data Analyst",
        "Software Engineer Python",
        "Softwareentwickler Python",
        "Softwareentwickler Backend",
        "Systementwickler C++",
        "Data AI Engineer",
        "Junior Cloud Engineer",
        "AWS Engineer",
    ]
    profile = _cs_profile(first_titles + dropped_titles, ba_queries=custom_queries)

    queries = build_portal_queries(profile, "Bundesagentur (BA)")

    assert len(queries) > 22
    assert queries.count("Software Integration Engineer") == 1
    for title in dropped_titles:
        assert title in queries
    for query in custom_queries:
        assert query in queries

    # Role families that live BA approved jobs actually use.
    for role_query in (
        "DevOps Engineer",
        "Site Reliability Engineer",
        "System Engineer",
        "Systemingenieur",
        "Linux Engineer",
        "Linux Administrator",
        "Infrastructure Engineer",
        "Kubernetes Engineer",
        "Observability Engineer",
        "Machine Learning Engineer",
        "ML Engineer",
        "MLOps Engineer",
        "Data Platform Engineer",
        "Database Engineer",
    ):
        assert role_query in queries


def test_ba_queries_union_titles_from_rules_and_search_preferences():
    profile = {
        "archetype": "systems_engineering",
        "filter_rules": {
            "discipline": "Software Engineering",
            "target_titles": ["Data Engineer"],
        },
        "job_search_preferences": {
            "countries": ["Germany"],
            "titles": ["AI Engineer", "KI Entwickler"],
        },
    }
    queries = build_portal_queries(profile, "ba")
    assert "Data Engineer" in queries
    assert "AI Engineer" in queries
    assert "KI Entwickler" in queries


def test_ba_role_expansion_stays_isolated_for_non_cs_profiles():
    civil_profile = {
        "user_id": 202,
        "archetype": "civil_engineering",
        "filter_rules": {
            "discipline": "Civil Engineering",
            "target_titles": ["Bauingenieur", "Statiker"],
            "inclusion_keywords": ["Statik", "BIM"],
        },
        "job_search_preferences": {
            "countries": ["Germany"],
            "ba_queries": ["Python Entwickler"],
        },
    }
    assert build_portal_queries(civil_profile, "ba") == ["Bauingenieur", "Statiker"]


def test_portal_filter_matches_combined_portal_tags():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE jobs (id INTEGER, portal TEXT, url TEXT)")
    conn.executemany(
        "INSERT INTO jobs VALUES (?, ?, ?)",
        [
            (1, "ba, linkedin", "https://www.linkedin.com/jobs/view/1"),
            (2, "linkedin, ba", "https://example.org/job/2"),
            (3, "arbeitnow", "https://arbeitnow.com/job/3"),
            (4, "ba", "https://www.arbeitsagentur.de/jobsuche/jobdetail/4"),
            (5, None, "https://www.arbeitsagentur.de/jobsuche/jobdetail/5"),
            (6, "ba, indeed", "https://de.indeed.com/viewjob?jk=6"),
        ],
    )
    sql, params = build_portal_filter_sql(
        "ba", fallback_sql="j.url LIKE '%arbeitsagentur.de%'"
    )
    ids = [row[0] for row in conn.execute(f"SELECT id FROM jobs j WHERE {sql} ORDER BY id", params)]
    assert ids == [1, 2, 4, 5, 6]
    assert 3 not in ids  # "arbeitnow" must not match the "ba" token

    sql_linkedin, params_linkedin = build_portal_filter_sql(
        "linkedin", fallback_sql="(j.url LIKE '%linkedin.com%' OR j.url LIKE '%licdn%')"
    )
    li_ids = [
        row[0]
        for row in conn.execute(
            f"SELECT id FROM jobs j WHERE {sql_linkedin} ORDER BY id", params_linkedin
        )
    ]
    assert li_ids == [1, 2]
    conn.close()


def test_pending_age_sql_includes_legacy_undated_rows_and_excludes_old_dated_rows():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE jobs (id INTEGER, scraped_at TEXT)")
    conn.executemany(
        "INSERT INTO jobs VALUES (?, ?)",
        [
            (1, "2026-12-24 10:00:00"),
            (2, None),
            (3, ""),
            (4, "2020-01-01 10:00:00"),
        ],
    )
    ids = [
        row[0]
        for row in conn.execute(
            f"SELECT id FROM jobs j WHERE {pending_age_sql()} ORDER BY id",
            ("2026-12-20 00:00:00",),
        )
    ]
    assert ids == [1, 2, 3]
    conn.close()


def test_matcher_age_batch_evaluates_legacy_undated_jobs(monkeypatch, tmp_path):
    from src.ai import matcher
    from src.db.database import setup_db

    (tmp_path / "data").mkdir()
    path = tmp_path / "data" / "karriere.db"
    conn = setup_db(path)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    old = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
    rows = [
        ("Recent", now),
        ("Legacy NULL", None),
        ("Legacy empty", ""),
        ("Old dated", old),
    ]
    for i, (title, ts) in enumerate(rows):
        conn.execute(
            "INSERT INTO jobs (company, title, url, description, scraped_at) VALUES (?, ?, ?, ?, ?)",
            ("C", title, f"https://example.org/audit-{i}", "A job description long enough to evaluate.", ts),
        )
    conn.commit()
    conn.close()

    seen = []
    monkeypatch.setattr(matcher, "get_gemini_client", lambda: None)
    monkeypatch.setattr(matcher, "get_router_status", lambda: {"providers": {"groq": 1}})
    monkeypatch.setattr(
        matcher,
        "evaluate_single_job",
        lambda row, **k: (seen.append(row["title"]), {"gemini_status": "REJECTED_TECH_MISMATCH"})[1],
    )
    monkeypatch.setattr(matcher.time, "sleep", lambda *_: None)

    matcher.run_gemini_matcher_on_db(
        rate_limit_delay=0, db_path=str(path), max_age_days=1, concurrency=1
    )
    assert set(seen) == {"Recent", "Legacy NULL", "Legacy empty"}
    assert "Old dated" not in seen


@pytest.mark.parametrize(
    "title",
    [
        "DevOps Engineer (m/w/d)",
        "Observability Engineer / Distributed Cloud - STACKIT (m/w/d)",
        "Machine Learning Engineer (m/w/d)",
        "Linux Administrator (m/w/d)",
        "Database Engineer (Redshift)",
        "Systemingenieur:in (m/w/d) Netzwerk",
        "Wissenschaftliche/r Mitarbeiter/in (m/w/d) - Informatik, Modellierung",
    ],
)
def test_systems_profile_accepts_core_cs_roles_missed_by_strict_relevance_gate(title):
    profile = _cs_profile(["Data Engineer", "Python Developer", "AI Engineer"])
    ctx = UserFilterContext.from_profile(profile)
    job = {
        "title": title,
        "company": "Acme Tech GmbH",
        "location": "Berlin, Germany",
        "description": "Python, SQL, Docker and Kubernetes on Linux in an English-first team.",
    }
    approved, reason = filter_job_for_user(job, ctx)
    assert approved is True, reason


def test_teamlead_title_is_rejected_for_junior_mid_profile():
    profile = _cs_profile(["Backend Developer", "Python Developer"])
    ctx = UserFilterContext.from_profile(profile)
    job = {
        "title": "Teamlead Backend Developer (m/w/d)",
        "company": "Acme Tech GmbH",
        "location": "Berlin, Germany",
        "description": "Python, SQL, Docker and Kubernetes.",
    }
    approved, reason = filter_job_for_user(job, ctx)
    assert approved is False
    assert "seniority" in reason
    assert prefilter_job(job["title"], job["description"])["status"] == "REJECTED_SENIORITY_EXP"


def test_optional_german_requirement_is_not_rejected():
    assert should_reject_language("Sehr gute Deutschkenntnisse von Vorteil. Englisch C1.") is False
    assert should_reject_language("Gute Deutschkenntnisse sind wünschenswert. Python, SQL.") is False
    assert prefilter_job(
        "Python Developer", "Sehr gute Deutschkenntnisse von Vorteil. Englisch C1."
    ) is None
    assert prefilter_job(
        "Python Developer", "Gute Deutschkenntnisse sind wünschenswert. Python, SQL."
    ) is None

    # Mandatory German above B2 must still be rejected.
    assert should_reject_language("Sehr gute Deutschkenntnisse erforderlich. Englisch: B2.") is True
    assert prefilter_job(
        "Python Developer", "Sehr gute Deutschkenntnisse erforderlich. Englisch: B2."
    ) is not None


def test_ba_scraper_shared_seen_refs_skips_duplicate_detail_fetches(monkeypatch):
    from src.scrapers import ba

    monkeypatch.setattr(ba.time, "sleep", lambda *_: None)
    detail_calls = []

    class SearchResp:
        ok = True
        status_code = 200

        @staticmethod
        def json():
            return {
                "ergebnisliste": [
                    {
                        "referenznummer": "REF-DUP-1",
                        "stellenangebotsTitel": "Python Entwickler (m/w/d)",
                        "firma": {"name": "Acme GmbH"},
                        "arbeitsort": {"ort": "Berlin", "plz": "10115"},
                    }
                ]
            }

    class DetailResp:
        ok = True
        status_code = 200

        @staticmethod
        def json():
            return {"stellenangebotsBeschreibung": "Python Docker SQL " * 20}

    def fake_get(url, **kwargs):
        if "/pc/v6/jobs" in url:
            return SearchResp()
        detail_calls.append(url)
        return DetailResp()

    monkeypatch.setattr(ba.requests, "get", fake_get)
    seen_refs = set()
    first = ba.scrape_arbeitsagentur("Python", max_results=5, seen_refs=seen_refs)
    second = ba.scrape_arbeitsagentur("Python Entwickler", max_results=5, seen_refs=seen_refs)

    assert len(first) == 1
    assert second == []
    assert len(detail_calls) == 1
