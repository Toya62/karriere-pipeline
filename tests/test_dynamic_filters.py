"""Unit tests for UserFilterContext and dynamic per-user job filtering."""

import pytest
from src.core.dynamic_filters import UserFilterContext, filter_job_for_user, extract_language_level


@pytest.fixture
def civil_engineer_profile():
    return {
        "user_id": 101,
        "archetype": "civil_engineering",
        "current_title": "Bauingenieur",
        "target_titles": ["Bauingenieur", "Tragwerksplaner", "Statiker"],
        "skills": {
            "core": ["Statik", "Tragwerksplanung", "AutoCAD", "BIM"],
        },
        "german_level": "B2",
    }


@pytest.fixture
def data_engineer_profile():
    return {
        "user_id": 102,
        "archetype": "data_engineering",
        "current_title": "Data Engineer",
        "target_titles": ["Data Engineer", "Python Developer"],
        "skills": {
            "core": ["Python", "SQL", "Kafka", "PyFlink"],
        },
        "german_level": "B2",
    }


def test_civil_engineer_passes_civil_jobs_and_rejects_cs_noise(civil_engineer_profile):
    ctx = UserFilterContext.from_profile(civil_engineer_profile)

    civil_job = {
        "title": "Tragwerksplaner / Statiker (m/w/d)",
        "description": "Wir suchen einen Tragwerksplaner mit Kenntnissen in Statik und AutoCAD.",
        "company": "Ingenieurbüro Schmidt",
    }
    approved, reason = filter_job_for_user(civil_job, ctx)
    assert approved is True
    assert reason == ""

    # Should NOT require Python or CS keywords
    assert "python" not in [k.lower() for k in ctx.relevance_keywords]


def test_civil_engineer_does_not_reject_statik_or_bauingenieur_as_noise(civil_engineer_profile):
    ctx = UserFilterContext.from_profile(civil_engineer_profile)
    # Ensure statik and bauingenieur are NOT in noise regex
    assert not ctx.noise_pat.search("Statiker gesucht")
    assert not ctx.noise_pat.search("Bauingenieur Hochbau")


def test_data_engineer_passes_data_jobs_and_rejects_unrelated(data_engineer_profile):
    ctx = UserFilterContext.from_profile(data_engineer_profile)

    data_job = {
        "title": "Junior Data Engineer (Python / SQL)",
        "description": "Entwicklung von ETL-Pipelines mit Kafka und Python.",
        "company": "Tech Corp",
    }
    approved, reason = filter_job_for_user(data_job, ctx)
    assert approved is True

    irrelevant_job = {
        "title": "Zahnarztassistent (m/w/d)",
        "description": "Praxisunterstützung in Berlin.",
        "company": "Zahnarztpraxis",
    }
    approved, reason = filter_job_for_user(irrelevant_job, ctx)
    assert approved is False
    assert "target_title" in reason or "relevance" in reason


def test_universal_spam_rejected_for_all_candidates(civil_engineer_profile, data_engineer_profile):
    civil_ctx = UserFilterContext.from_profile(civil_engineer_profile)
    data_ctx = UserFilterContext.from_profile(data_engineer_profile)

    spam_job = {
        "title": "Initiativbewerbung (m/w/d) - Talents Wanted!",
        "description": "Wir suchen immer Talente für alle Bereiche.",
        "company": "Generic Corp",
    }
    app_civil, reason_civil = filter_job_for_user(spam_job, civil_ctx)
    app_data, reason_data = filter_job_for_user(spam_job, data_ctx)

    assert app_civil is False
    assert "noise" in reason_civil.lower()
    assert app_data is False
    assert "noise" in reason_data.lower()


def test_seniority_rejected_when_candidate_is_junior(civil_engineer_profile):
    ctx = UserFilterContext.from_profile(civil_engineer_profile)

    senior_job = {
        "title": "Head of Construction / Director Bauwesen",
        "description": "Führung von 40 Bauleitern und Budgetverantwortung.",
        "company": "MegaBau AG",
    }
    approved, reason = filter_job_for_user(senior_job, ctx)
    assert approved is False
    assert "seniority" in reason.lower()


def test_extract_language_level_handles_list_and_dict():
    # List of dicts (user_profile.yml format)
    list_langs = [
        {"language": "English", "level": "C1", "proficiency": "C1 (Fluent)"},
        {"language": "German", "level": "B2", "proficiency": "B2 (aktiv in Entwicklung)"},
    ]
    assert extract_language_level(list_langs, "German", "B1") == "B2"
    assert extract_language_level(list_langs, "English", "B2") == "C1"
    assert extract_language_level(list_langs, "French", "A1") == "A1"

    # Dict format
    dict_langs = {"German": "B2", "English": "C1"}
    assert extract_language_level(dict_langs, "German", "B1") == "B2"
    assert extract_language_level(dict_langs, "French", "A1") == "A1"

    # Empty or None
    assert extract_language_level(None, "German", "B2") == "B2"
    assert extract_language_level([], "German", "B2") == "B2"


def test_user_filter_context_from_profile_with_list_languages():
    profile = {
        "user_id": 1,
        "archetype": "data_engineering",
        "target_titles": ["Data Engineer"],
        "languages": [
            {"language": "English", "level": "C1", "proficiency": "C1 (Fluent)"},
            {"language": "German", "level": "B2", "proficiency": "B2 (aktiv in Entwicklung)"},
        ],
    }
    ctx = UserFilterContext.from_profile(profile)
    assert ctx.german_level == "B2"


@pytest.mark.parametrize(
    "text",
    [
        "Deutschkenntnisse: C1 erforderlich. Gute Englischkenntnisse von Vorteil. Internationales Team.",
        "Fließend Deutsch (C1) in Wort und Schrift. Sehr gute Englischkenntnisse.",
        "Verhandlungssichere Deutschkenntnisse (C1/C2) erforderlich. Englischkenntnisse wünschenswert.",
        "Sehr gute Deutschkenntnisse erforderlich. Englisch: B2.",
        "Sehr gute Deutsch- und Englischkenntnisse für die Zusammenarbeit.",
        "Fließende Deutschkenntnisse (min. C1-Niveau) und gute Englischkenntnisse.",
        "Deutschkenntnisse auf C1-Niveau erforderlich. Arbeitsumfeld: internationales Team.",
        "C1 Deutschkenntnisse erforderlich, kein Englisch nötig.",
        "German language skills C1 required. Good English is a plus.",
    ],
)
def test_language_gate_rejects_c1_requirements_despite_english_mentions(text):
    from src.core.filters import should_reject_language

    assert should_reject_language(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "Deutsch C1 oder Englisch.",
        "No German required. English is sufficient.",
        "We work in English, German is not required.",
        "Arbeitssprache ist Englisch.",
        "English is a plus. Deutsch B2 erforderlich.",
    ],
)
def test_language_gate_allows_explicit_english_alternative(text):
    from src.core.filters import should_reject_language

    assert should_reject_language(text) is False


@pytest.mark.parametrize(
    "text",
    [
        "Englisch ist Arbeitssprache.",
        "Englisch ist Arbeitssprache. Deutsch C1 erforderlich.",
        "Englisch ist unsere Arbeitssprache. Arbeitsumfeld: international.",
    ],
)
def test_language_gate_allows_german_english_working_language(text):
    from src.core.filters import should_reject_language

    assert should_reject_language(text) is False


@pytest.mark.parametrize(
    "text",
    [
        "Gute Deutschkenntnisse (B2) und Englisch C1 erforderlich.",
        "Deutschkenntnisse auf B2-Niveau, Englisch C1.",
        "Englisch C1 und Deutsch B2 erforderlich.",
        "German B2 and English C1 required.",
    ],
)
def test_language_gate_allows_b2_german_with_english_c1(text):
    from src.core.filters import should_reject_language

    assert should_reject_language(text) is False


def test_hatz_it_security_engineer_c2_rejected_for_b2_profile():
    """Regression: Motorenfabrik Hatz IT Security Engineer (BA ref 12514-202612mhc1its01-S).

    The BA description has flattened bullets and a truncated fragment still
    contains the C2 German requirement. A B2 profile must be rejected even
    though the ad also asks for "gute Englischkenntnisse".
    """
    from src.core.dynamic_filters import UserFilterContext, filter_job_for_user
    from src.core.filters import should_reject_language

    description = (
        "Eigeninitiative und Interesse an der kontinuierlichen Weiterentwicklung "
        "unserer IT-Sicherheitslandschaft- Kommunikationsstärke und die Fähigkeit, "
        "komplexe sicherheitsrelevante Sachverhalte verständlich zu vermitteln- "
        "Deutschkenntnisse auf C2-Niveau sowie gute Englischkenntnisse in Wort und "
        "Schrift- Bereitschaft zur Teilnahme an der Rufbereitschaft - Flache Hiera"
    )
    assert should_reject_language(description) is True

    profile = {
        "user_id": 1,
        "german_level": "B2",
        "target_titles": ["IT Security Engineer", "Software Engineer"],
        "skills": {"Languages": ["Python", "C++"], "Tools": ["Linux", "Docker"]},
        "filter_rules": {},
    }
    ctx = UserFilterContext.from_profile(profile, user_id=1)
    row = {
        "title": "IT Security Engineer (m/w/d)",
        "company": "Motorenfabrik Hatz GmbH & Co. KG",
        "location": "Ruhstorf an der Rott",
        "description": description,
        "url": "https://www.arbeitsagentur.de/jobsuche/jobdetail/12514-202612mhc1its01-S",
    }
    approved, reason = filter_job_for_user(row, ctx)
    assert approved is False
    assert "language" in reason.lower()


def test_filter_tenant_language_treats_b2_label_as_b2_even_with_fluent_word():
    import pandas as pd
    from src.core.dynamic_filters import filter_tenant_language

    df = pd.DataFrame([
        {
            "title": "Software Engineer",
            "description": "C1 Deutschkenntnisse erforderlich. Gute Englischkenntnisse von Vorteil.",
        }
    ])
    b2_out = filter_tenant_language(
        df, {"countries": ["Germany"]}, german_level="German: B2 (fließend)"
    )
    assert b2_out.empty

    c1_out = filter_tenant_language(df, {"countries": ["Germany"]}, german_level="C1 (Fluent)")
    assert len(c1_out) == 1


def test_cv_profile_keywords_drive_filter_not_archetype_defaults():
    profile = {
        "user_id": 1,
        "archetype": "systems_engineering",
        "target_titles": ["Backend Engineer"],
        "skills": {"Languages": ["Python", "SQL"], "Tools": ["Docker", "Kubernetes"]},
        "languages": {"German": "B2", "English": "C1"},
        "filter_rules": {
            "target_titles": ["Backend Engineer"],
            "inclusion_keywords": ["Python", "SQL", "Docker", "Kubernetes"],
            "exclusion_keywords": ["Sales"],
        },
        "job_search_preferences": {"countries": ["Germany"]},
    }
    ctx = UserFilterContext.from_profile(profile, user_id=1)
    relevance = {k.lower() for k in ctx.relevance_keywords}
    assert "java" not in relevance
    assert "kafka" not in relevance
    assert {"python", "sql", "docker", "kubernetes"} <= relevance

    unrelated = {
        "title": "Java-Entwickler (m/w/d)",
        "company": "Acme GmbH",
        "location": "Berlin, Germany",
        "description": "Java, Python und Docker Kenntnisse von Vorteil.",
    }
    ok, reason = filter_job_for_user(unrelated, ctx)
    assert ok is False
    assert "target_title" in reason

    single_keyword = {
        "title": "Account Manager",
        "company": "Acme GmbH",
        "location": "Berlin, Germany",
        "description": "Python nice to have. Kundenbetreuung.",
    }
    ok, reason = filter_job_for_user(single_keyword, ctx)
    assert ok is False

    relevant_non_target_title = {
        "title": "Python Analytics Developer",
        "company": "Acme GmbH",
        "location": "Berlin, Germany",
        "description": "Python, SQL und Docker Pipelines.",
    }
    ok, reason = filter_job_for_user(relevant_non_target_title, ctx)
    assert ok is True, reason


def test_get_user_profile_merges_filter_rules_column(tmp_path):
    from src.db.database import get_user_profile, setup_db

    conn = setup_db(str(tmp_path / "profile.db"))
    try:
        conn.execute(
            "INSERT INTO users (id, email, full_name, auth_provider, role, tier, is_verified) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (42, "profile-rules@example.local", "Test", "email", "candidate", "pro", 1),
        )
        conn.execute(
            "INSERT INTO candidate_profiles (user_id, profile_json, filter_rules) VALUES (?, ?, ?)",
            (42, '{"personal_info": {"name": "Test"}}', '{"target_titles": ["Data Engineer"]}'),
        )
        conn.commit()
        profile = get_user_profile(42, conn=conn)
    finally:
        conn.close()
    assert profile["filter_rules"]["target_titles"] == ["Data Engineer"]


def test_get_user_profile_logs_filter_rules_failure(tmp_path, caplog):
    import logging
    from src.db.database import get_user_profile, setup_db

    conn = setup_db(str(tmp_path / "profile.db"))
    try:
        conn.execute(
            "INSERT INTO users (id, email, full_name, auth_provider, role, tier, is_verified) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (43, "broken-rules@example.local", "Test", "email", "candidate", "pro", 1),
        )
        conn.execute(
            "INSERT INTO candidate_profiles (user_id, profile_json, filter_rules) VALUES (?, ?, ?)",
            (43, '{"personal_info": {"name": "Test"}}', 'not-json'),
        )
        conn.commit()
        with caplog.at_level(logging.WARNING):
            profile = get_user_profile(43, conn=conn)
    finally:
        conn.close()
    assert profile["personal_info"]["name"] == "Test"
    assert "filter_rules" not in profile
    assert "failed to load filter_rules" in caplog.text

