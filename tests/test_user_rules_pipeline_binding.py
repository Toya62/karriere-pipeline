"""Tests for Binding User Custom Filter Rules to Scrapers and AI Pre-filters."""

import pytest
from src.core.dynamic_filters import UserFilterContext, filter_job_for_user
from src.scrapers.query_builder import build_portal_queries


def test_pipeline_uses_custom_user_filter_rules_over_static_catalogs():
    custom_profile = {
        "user_id": 105,
        "filter_rules": {
            "discipline": "Environmental Engineering",
            "target_titles": ["Umweltingenieur", "Klimaschutzmanager"],
            "inclusion_keywords": ["Klimaschutz", "Treibhausgas", "LCA"],
            "exclusion_keywords": ["Buchhalter", "Software"],
            "seniority_level": "Junior/Mid",
            "min_years_experience": 0,
            "max_years_experience": 3,
        },
    }

    # 1. Bund portal queries
    queries_bund = build_portal_queries(custom_profile, "bund")
    assert "Umweltingenieur" in queries_bund
    assert "Klimaschutzmanager" in queries_bund
    assert "Python Developer" not in queries_bund

    # 2. LinkedIn boolean queries
    queries_li = build_portal_queries(custom_profile, "linkedin")
    assert any("Umweltingenieur" in q for q in queries_li)
    assert not any("PyFlink" in q for q in queries_li)

    # 3. Dynamic Filter Context
    ctx = UserFilterContext.from_profile(custom_profile)
    assert ctx.target_title_pat.search("Senior Umweltingenieur") or ctx.target_title_pat.search("Umweltingenieur (m/w/d)")
    assert ctx.noise_pat.search("Buchhalter gesucht")
    assert not ctx.noise_pat.search("Umweltingenieur gesucht")

    # 4. Job filtering
    job_match = {
        "title": "Umweltingenieur (m/w/d) Nachhaltigkeit",
        "company": "EcoTech Solutions",
        "description": "Erstellung von Ökobilanzen (LCA) und Klimaschutz-Gutachten.",
    }
    approved, reason = filter_job_for_user(job_match, ctx)
    assert approved is True
    assert reason == ""

    job_excluded = {
        "title": "Buchhalter / Finance Specialist (m/w/d)",
        "company": "EcoTech Solutions",
        "description": "Finanzbuchhaltung und Rechnungsprüfung.",
    }
    approved_ex, reason_ex = filter_job_for_user(job_excluded, ctx)
    assert approved_ex is False
    assert "Buchhalter" in reason_ex


def test_screening_answers_citizenship_and_clearance_gating():
    base_profile = {
        "user_id": 201,
        "archetype": "backend_platform",
        "target_titles": ["Python Developer"],
        "skills": {"Languages": ["Python"]},
        "languages": {"German": "B2", "English": "C1"},
    }
    cit_job = {
        "title": "Python Developer (m/w/d)",
        "company": "Bund Corp",
        "description": "Python backend role. German citizenship required.",
    }
    clear_job = {
        "title": "Python Developer (m/w/d)",
        "company": "Defense GmbH",
        "description": "Python backend role. Sicherheitsüberprüfung Ü2 erforderlich.",
    }

    # Non-EU without clearance -> both rejected
    non_eu_ctx = UserFilterContext.from_profile({
        **base_profile,
        "screening_answers": {
            "citizenship_status": "non_eu",
            "security_clearance_eligible": False,
        },
    })
    ok_cit, reason_cit = filter_job_for_user(cit_job, non_eu_ctx)
    assert ok_cit is False and "citizenship" in reason_cit
    ok_clr, reason_clr = filter_job_for_user(clear_job, non_eu_ctx)
    assert ok_clr is False and "clearance" in reason_clr

    # EU citizen with clearance -> both pass
    eu_ctx = UserFilterContext.from_profile({
        **base_profile,
        "screening_answers": {
            "citizenship_status": "eu",
            "security_clearance_eligible": True,
        },
    })
    assert filter_job_for_user(cit_job, eu_ctx)[0] is True
    assert filter_job_for_user(clear_job, eu_ctx)[0] is True


def test_screening_answers_german_level_overrides_languages():
    profile = {
        "user_id": 202,
        "archetype": "backend_platform",
        "target_titles": ["Python Developer"],
        "skills": {"Languages": ["Python"]},
        "languages": {"German": "B2", "English": "C1"},
        "screening_answers": {"german_level": "C1"},
    }
    ctx = UserFilterContext.from_profile(profile)
    assert ctx.german_level == "C1"
    c1_job = {
        "title": "Python Developer (m/w/d)",
        "company": "Kanzlei AG",
        "description": "Python Backend. Verhandlungssicheres Deutsch (C1) zwingend erforderlich.",
    }
    assert filter_job_for_user(c1_job, ctx)[0] is True

