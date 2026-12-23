"""Tests for the ATS visibility pass: exact headline, keyword coverage,
one date format, contact info in extracted PDF text, layout guardrails.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from src.generators import application
from src.generators.ats_validation import extract_pdf_text, validate_cv_text
from src.generators.compiler import compile_single_tex
from src.generators.cv_template import (
    ARCHETYPE_HEADLINES,
    clean_job_title_for_headline,
    ensure_cv_headline,
    find_layout_violations,
    find_nonconforming_dates,
    normalize_cv_dates,
    resolve_cv_headline,
)
from src.generators.keyword_coverage import (
    TARGET_MAX_MATCHED_TERMS,
    TARGET_MIN_MATCHED_TERMS,
    compute_keyword_coverage,
    count_matched_terms,
    extract_posting_terms,
)

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = ROOT / "templates_example"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "ats_visibility"
SAMPLE_PROFILE = json.loads((FIXTURES_DIR / "sample_profile.json").read_text(encoding="utf-8"))

FULL_POSTING = (
    "Cloud Engineer role: Python FastAPI Flask Docker Kubernetes Terraform Ansible AWS Azure GCP Linux Bash Git "
    "GitLab Jenkins CI/CD PostgreSQL MySQL MongoDB Redis Kafka Spark Airflow GraphQL REST APIs Microservices "
    "Serverless Lambda S3 IAM Prometheus Grafana Splunk ELK OWASP SIEM Firewall Django React Angular TypeScript "
    "JavaScript Node.js Java Golang PHP SAP ABAP"
)


# ---------------------------------------------------------------------------
# 1. Exact job-title headline
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Cloud Engineer", "Cloud Engineer"),
        ("Cloud Engineer (m/w/d)", "Cloud Engineer"),
        ("Cloud Engineer (M/W/D)", "Cloud Engineer"),
        ("Software Engineer (w/m/d)", "Software Engineer"),
        ("Software Engineer m/w/d", "Software Engineer"),
        ("Entwickler*in", "Entwickler"),
        ("CLOUD ENGINEER", "Cloud Engineer"),
        ("Senior DevOps Engineer | Berlin", "Senior DevOps Engineer"),
        ("Cloud Engineer - 100% Remote", "Cloud Engineer"),
        ("Cloud Engineer (Remote)", "Cloud Engineer"),
        ("Cloud Engineer (Hybrid)", "Cloud Engineer"),
        ("Cloud Engineer (Remote) | Berlin", "Cloud Engineer"),
        ("Cloud Engineer | Berlin | Hybrid", "Cloud Engineer"),
        ("Cloud Engineer - Berlin, Germany", "Cloud Engineer"),
        ("Cloud Engineer (m/w/d) - 100% Remote", "Cloud Engineer"),
        ("Backend Engineer | React", "Backend Engineer | React"),
        ("REQ-12345 Cloud Engineer", "Cloud Engineer"),
        ("Cloud Engineer JR-1234", "Cloud Engineer"),
        ("(m/w/d)", ""),
        ("REQ-12345", ""),
        ("   ", ""),
        ("", ""),
    ],
)
def test_clean_job_title_for_headline(raw, expected):
    assert clean_job_title_for_headline(raw) == expected


def test_resolve_cv_headline_uses_exact_posting_title_without_seniority():
    headline, source = resolve_cv_headline("Cloud Engineer (m/w/d)", "DevOps Engineer | Linux")
    assert headline == "Cloud Engineer"
    assert source == "job_title"
    assert "Senior" not in headline
    assert "m/w/d" not in headline


def test_resolve_cv_headline_falls_back_for_missing_or_junk_titles():
    for junk in ("", "   ", "REQ-12345", "(m/w/d)", "///"):
        headline, source = resolve_cv_headline(junk, "Software Engineer | Python")
        assert headline == "Software Engineer | Python"
        assert source == "fallback"


def test_ensure_cv_headline_replaces_only_header_and_keeps_work_history():
    cv = (
        r"{\LARGE\bfseries Test Candidate}\\[3pt]" + "\n"
        + r"  {\large DevOps Engineer | Linux, Docker, CI/CD}\\[4pt]" + "\n"
        + r"\textbf{Beispiel GmbH}, Berlin | \textit{Junior Developer} | Jan 2020 -- Mar 2023\\[2pt]"
    )
    out = ensure_cv_headline(cv, "Cloud Engineer")
    assert r"{\large Cloud Engineer}\\[4pt]" in out
    assert "DevOps Engineer | Linux" not in out
    assert r"\textit{Junior Developer} | Jan 2020 -- Mar 2023" in out
    # Past job title must stay verbatim, even when the target title differs.
    out2 = ensure_cv_headline(cv, "Platform Engineer")
    assert r"\textit{Junior Developer}" in out2
    assert r"\textit{Platform Engineer}" not in out2
    # LaTeX-sensitive characters in the headline are escaped, not injected raw.
    out3 = ensure_cv_headline(cv, "C++ & Cloud Engineer")
    assert r"{\large C++ \& Cloud Engineer}\\[4pt]" in out3


def test_load_template_uses_exact_headline_and_localized_month_year_dates():
    profile = SAMPLE_PROFILE
    headline, _ = resolve_cv_headline("Cloud Engineer (m/w/d)", "DevOps Engineer")

    en = application._load_template(
        "cv_template_devsecops.tex", profile, user_id=42, language="en", headline=headline
    )
    assert r"{\large Cloud Engineer}\\[4pt]" in en
    assert r"{\large DevOps Engineer}" not in en
    assert "Jan 2023 -- Present" in en
    assert "Oct 2021 -- Feb 2025" in en
    assert "Dec 2022" in en
    assert "heute" not in en
    assert "Okt" not in en and "Dez" not in en
    assert find_nonconforming_dates(en, "en") == []

    de = application._load_template(
        "cv_template_devsecops.tex", profile, user_id=42, language="de", headline=headline
    )
    assert r"{\large Cloud Engineer}\\[4pt]" in de
    assert "Jan 2023 -- heute" in de
    assert "Okt 2021 -- Feb 2025" in de
    assert "Dez 2022" in de
    assert find_nonconforming_dates(de, "de") == []


def test_generation_prompt_requires_exact_headline_and_forbids_hidden_text():
    prompt = application._build_generation_prompt(
        company="Beispiel GmbH",
        position="Cloud Engineer (m/w/d)",
        description="Python Docker Kubernetes",
        cv_template="CV TEMPLATE",
        cl_template="CL TEMPLATE",
        language="de",
        agents_rules="",
        candidate_profile="profile",
        user_id=42,
        headline="Cloud Engineer",
    )
    assert "Headline (MANDATORY)" in prompt
    assert "Cloud Engineer" in prompt
    assert "never add seniority" in prompt
    assert "Never use white text, hidden text" in prompt
    assert "Jan 2020 -- Mär 2023" in prompt
    assert "25-35" in prompt
    assert "MM.YYYY" not in prompt


# ---------------------------------------------------------------------------
# 3. Date format consistency
# ---------------------------------------------------------------------------


def test_normalize_cv_dates_converts_mixed_formats_and_keeps_dob():
    mixed = (
        r"01.2023 -- 12.2023; 2019-01; January '19; 01/2019; 2020/03; "
        r"Januar 2021; Mar 2022; Geb. 01.01.1990"
    )
    de = normalize_cv_dates(mixed, "de")
    assert "Jan 2023 -- Dez 2023" in de
    assert "Jan 2019" in de
    assert "Mär 2020" in de
    assert "Jan 2021" in de
    assert "Mär 2022" in de
    assert "Geb. 01.01.1990" in de
    assert "01.2023" not in de and "2019-01" not in de
    assert "January '19" not in de and "01/2019" not in de
    assert find_nonconforming_dates(de, "de") == []

    en = normalize_cv_dates(mixed, "en")
    assert "Jan 2023 -- Dec 2023" in en
    assert "Jan 2019" in en
    assert "Mar 2020" in en
    assert "Jan 2021" in en
    assert "Mar 2022" in en
    assert "Geb. 01.01.1990" in en
    assert find_nonconforming_dates(en, "en") == []


def test_normalize_cv_dates_keeps_version_numbers_and_validator_ignores_them():
    text = "Version 10.2021 des Tools; Laufzeit Jan 2023 -- Dez 2023."
    out = normalize_cv_dates(text, "de")
    assert "Version 10.2021" in out
    assert "Jan 2023 -- Dez 2023" in out
    assert find_nonconforming_dates(out, "de") == []
    assert find_nonconforming_dates("Release 10.2021, v10.2021", "en") == []
    assert normalize_cv_dates("v10.2021", "en") == "v10.2021"


def test_load_template_keeps_cover_letter_date_but_normalizes_cv_dates(
    tmp_path, monkeypatch
):
    (tmp_path / "cv_template.tex").write_text(
        "\\begin{document}\n01.2023 -- 12.2023\n\\end{document}\n", encoding="utf-8"
    )
    (tmp_path / "cl_template_de.tex").write_text(
        "\\begin{document}\nBerlin, den 15. Dezember 2026\n\\end{document}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("KARRIERE_TEMPLATES_DIR", str(tmp_path))
    candidate = {"personal_info": {"name": "Test Person"}}
    cv = application._load_template("cv_template.tex", candidate, user_id=42, language="de")
    assert "Jan 2023 -- Dez 2023" in cv
    cl = application._load_template("cl_template_de.tex", candidate, user_id=42, language="de")
    assert "Dezember 2026" in cl
    assert "Dez 2026" not in cl


@pytest.mark.parametrize(
    "bad_token",
    ["2019-01", "January '19", "01/2019", "01.2019", "Januar 2021"],
)
def test_find_nonconforming_dates_flags_mixed_formats(bad_token):
    text = f"Work Experience | Jan 2020 -- Mar 2023 | {bad_token}"
    assert bad_token in find_nonconforming_dates(text, "en")
    assert bad_token in find_nonconforming_dates(text, "de")


def test_find_nonconforming_dates_is_language_specific_and_allows_dob():
    assert find_nonconforming_dates("Berufserfahrung Jan 2020 -- Mär 2023", "de") == []
    assert find_nonconforming_dates("Work Experience Jan 2020 -- Mar 2023", "en") == []
    # Wrong language month names are mixed formats.
    assert "Mar 2023" in find_nonconforming_dates("Jan 2020 -- Mar 2023", "de")
    assert "Mär 2023" in find_nonconforming_dates("Jan 2020 -- Mär 2023", "en")
    # DOB stays allowed only in the header form.
    assert find_nonconforming_dates("Geb. 01.01.1990", "de") == []
    assert find_nonconforming_dates("Born 01.01.1990", "en") == []
    assert "01.01.1990" in find_nonconforming_dates("Start 01.01.1990", "de")


def test_validate_cv_text_accepts_city_country_location_against_street_header():
    sample = (FIXTURES_DIR / "sample_cv_de.txt").read_text(encoding="utf-8")
    common = dict(
        name="Test Candidate",
        email="test.candidate@example.org",
        phone="+49 30 1234567",
        headline="Cloud Engineer",
        language="de",
        keywords=[],
    )
    # Profile location is city/country while the CV header shows street + zip + city.
    assert validate_cv_text(sample, location="Berlin, Germany", **common) == []
    assert validate_cv_text(sample, location="Berlin", **common) == []
    assert validate_cv_text(sample, location="10115 Berlin", **common) == []
    errors = validate_cv_text(sample, location="München, Germany", **common)
    assert any("candidate location not found" in err for err in errors)


def test_validate_cv_text_fails_on_mixed_date_formats():
    base = (
        "Test Candidate\n"
        "DevOps Engineer\n"
        "Musterstraße 1, 10115 Berlin | +49 30 1234567 | test.candidate@example.org\n"
        "Profil\n"
        "Kurzes Profil mit Python und Docker.\n"
        "Technische Kenntnisse\n"
        "Python, Docker, Linux\n"
        "Berufserfahrung\n"
        "Beispiel GmbH, Berlin | DevOps Engineer | {date}\n"
        "Docker und Linux betrieben.\n"
        "Ausbildung\n"
        "TU Musterstadt | M.Sc. Informatik | Okt 2021 -- Feb 2025\n"
        "Sprachen\n"
        "Deutsch: C2 | Englisch: C1\n"
    )
    ok = base.format(date="Jan 2023 -- Dez 2025")
    assert validate_cv_text(
        ok,
        name="Test Candidate",
        email="test.candidate@example.org",
        phone="+49 30 1234567",
        location="Musterstraße 1, 10115 Berlin",
        headline="DevOps Engineer",
        language="de",
        keywords=[],
    ) == []
    for bad in ("2019-01", "January '19", "01/2019", "01.2023"):
        errors = validate_cv_text(
            base.format(date=bad),
            name="Test Candidate",
            email="test.candidate@example.org",
            phone="+49 30 1234567",
            location="Musterstraße 1, 10115 Berlin",
            headline="DevOps Engineer",
            language="de",
            keywords=[],
        )
        joined = " ".join(errors)
        assert "date format" in joined, (bad, errors)
        assert bad in joined


# ---------------------------------------------------------------------------
# 2. Deterministic keyword coverage
# ---------------------------------------------------------------------------


def test_extract_posting_terms_is_deterministic_and_uses_existing_vocab():
    first = extract_posting_terms(FULL_POSTING, "Cloud Engineer (m/w/d)", SAMPLE_PROFILE)
    second = extract_posting_terms(FULL_POSTING, "Cloud Engineer (m/w/d)", SAMPLE_PROFILE)
    assert first == second
    lowered = {t.casefold() for t in first}
    assert {"cloud engineer", "python", "kubernetes", "ci/cd", "grafana"} <= lowered
    assert len(first) == len(lowered)  # distinct terms only
    assert len(first) >= 40


def test_count_matched_terms_is_verbatim_and_word_bounded():
    matched, missing = count_matched_terms(["Java", "Docker", "C++"], "JavaScript developer using Docker")
    assert matched == ["Docker"]
    assert missing == ["Java", "C++"]
    matched2, missing2 = count_matched_terms(["Java", "Docker"], "Java developer using Docker")
    assert matched2 == ["Java", "Docker"]
    assert missing2 == []


def test_coverage_ok_band_has_no_warning():
    posting = (
        "Cloud Engineer role: Python FastAPI Flask Docker Kubernetes Terraform Ansible AWS Azure GCP Linux Bash Git "
        "GitLab CI/CD PostgreSQL MySQL MongoDB Redis Kafka GraphQL REST APIs Microservices Lambda S3 IAM Prometheus Grafana"
    )
    terms = extract_posting_terms(posting, "Cloud Engineer", None)
    assert TARGET_MIN_MATCHED_TERMS <= 25 <= TARGET_MAX_MATCHED_TERMS
    cv_text = " ".join(terms[:25])
    coverage = compute_keyword_coverage(
        cv_text=cv_text, description=posting, position="Cloud Engineer", candidate_profile=None
    )
    assert coverage["status"] == "ok"
    assert coverage["matched_count"] == 25
    assert coverage["warnings"] == []
    assert coverage["missing_count"] == len(terms) - 25
    assert coverage["missing_terms"] and all(
        {"term", "in_profile"} <= set(item) for item in coverage["missing_terms"]
    )


def test_coverage_low_warning_names_top_missing_terms_and_profile_suggestions():
    posting = (
        "Cloud Engineer role: Python FastAPI Flask Docker Kubernetes Terraform Ansible AWS Azure GCP Linux Bash Git "
        "GitLab CI/CD PostgreSQL MySQL MongoDB Redis Kafka GraphQL REST APIs Microservices Lambda S3 IAM Prometheus Grafana"
    )
    profile = {"skills": {"languages": ["Python", "Kubernetes", "Terraform"]}}
    coverage = compute_keyword_coverage(
        cv_text="Python Docker Linux",
        description=posting,
        position="Cloud Engineer",
        candidate_profile=profile,
    )
    assert coverage["status"] == "low"
    assert coverage["matched_count"] == 3
    assert coverage["missing_count"] > 0
    assert len(coverage["warnings"]) == 1
    warning = coverage["warnings"][0]
    assert "Keyword coverage is low: 3 matched terms" in warning
    assert "target 25-35" in warning
    assert "Top missing terms:" in warning
    # Top missing terms are named and really absent from the CV.
    missing_names = [item["term"] for item in coverage["missing_terms"]]
    assert missing_names
    assert missing_names[0] in warning
    # Suggestions come only from real profile skills, never invented terms.
    assert set(coverage["suggested_from_profile"]) == {"Kubernetes", "Terraform"}
    assert set(coverage["suggested_from_profile"]) <= set(missing_names)
    for suggest in coverage["suggested_from_profile"]:
        assert suggest in " ".join(profile["skills"]["languages"])
    assert "Azure" not in coverage["suggested_from_profile"]


def test_coverage_scales_target_for_small_postings_and_dedupes_headline():
    posting = "Cloud Engineer role: Python, Kubernetes, CI/CD, AWS, Terraform."
    terms = extract_posting_terms(posting, "Cloud Engineer", None)
    lowered = [t.casefold() for t in terms]
    assert "cloud engineer" in lowered
    assert "cloud" not in lowered  # component deduped against full headline term
    assert len(lowered) == len(set(lowered))
    assert len(terms) < TARGET_MIN_MATCHED_TERMS

    # Matching every term in a short posting is ok, not low.
    full = compute_keyword_coverage(
        cv_text=" ".join(terms),
        description=posting,
        position="Cloud Engineer",
        candidate_profile=None,
    )
    assert full["target_min"] == len(terms)
    assert full["matched_count"] == len(terms)
    assert full["status"] == "ok"
    assert full["warnings"] == []

    # Partial coverage on a short posting still warns with the scaled target.
    partial = compute_keyword_coverage(
        cv_text="Python Kubernetes",
        description=posting,
        position="Cloud Engineer",
        candidate_profile=None,
    )
    assert partial["status"] == "low"
    assert len(partial["warnings"]) == 1
    assert f"the posting has {len(terms)} relevant terms" in partial["warnings"][0]
    assert f"target {len(terms)} matched terms" in partial["warnings"][0]


def test_coverage_high_band_emits_stuffing_warning():
    terms = extract_posting_terms(FULL_POSTING, "Cloud Engineer", None)
    assert len(terms) > TARGET_MAX_MATCHED_TERMS
    coverage = compute_keyword_coverage(
        cv_text=" ".join(terms),
        description=FULL_POSTING,
        position="Cloud Engineer",
        candidate_profile=None,
    )
    assert coverage["status"] == "high"
    assert coverage["matched_count"] > TARGET_MAX_MATCHED_TERMS
    assert len(coverage["warnings"]) == 1
    assert "stuffing" in coverage["warnings"][0].lower()
    assert "25-35" in coverage["warnings"][0]


def test_coverage_empty_posting_is_visible_error_not_silent():
    coverage = compute_keyword_coverage(cv_text="Python Docker", description="", position="")
    assert coverage["status"] == "error"
    assert coverage["posting_term_count"] == 0
    assert coverage["matched_count"] == 0
    assert len(coverage["warnings"]) == 1
    assert "Keyword coverage check failed" in coverage["warnings"][0]


def test_coverage_missing_terms_mark_profile_backing_without_inserting():
    posting = "Python Kubernetes Docker Terraform AWS Azure GCP Kafka"
    profile = {"skills": {"platform": ["Python", "Kubernetes", "Terraform"]}}
    coverage = compute_keyword_coverage(
        cv_text="Python", description=posting, position="", candidate_profile=profile
    )
    by_term = {item["term"]: item["in_profile"] for item in coverage["missing_terms"]}
    assert by_term["Kubernetes"] is True
    assert by_term["Terraform"] is True
    assert by_term["Azure"] is False
    assert coverage["suggested_from_profile"] == ["Kubernetes", "Terraform"]
    # Coverage is computed from given text only: nothing is added to the CV.
    assert "Docker" not in coverage["matched_terms"]
    assert "Docker" in [item["term"] for item in coverage["missing_terms"]]


# ---------------------------------------------------------------------------
# 5. Layout guardrails
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "snippet",
    [
        r"\begin{tabular}{ll}a & b\end{tabular}",
        r"\begin{tabularx}{\linewidth}{lX}a & b\end{tabularx}",
        r"\begin{multicols}{2}text\end{multicols}",
        r"\twocolumn",
        r"\begin{minipage}{0.5\textwidth}text\end{minipage}",
        r"\includegraphics{icon.png}",
        r"\begin{tikzpicture}\draw (0,0)--(1,1);\end{tikzpicture}",
        r"\usepackage{fontawesome5}\faCloud",
        r"\textcolor{white}{Kubernetes}",
        r"\color{white}Kubernetes",
        r"\colorbox{white}{Kubernetes}",
        r"\phantom{Kubernetes}",
        r"\hphantom{Kubernetes}",
        r"\iffalse Kubernetes \fi",
        r"\begin{comment}Kubernetes\end{comment}",
        r"\hfill Jan 2020 -- Mar 2023",
        r"\usepackage{fancyhdr}",
    ],
)
def test_find_layout_violations_detects_hazards(snippet):
    assert find_layout_violations(snippet), snippet


def test_all_shipped_cv_templates_are_clean_single_column_with_body_contact():
    templates = sorted(TEMPLATES_DIR.glob("cv_template*.tex"))
    assert len(templates) >= 5
    for template in templates:
        source = template.read_text(encoding="utf-8")
        assert find_layout_violations(source) == [], template.name
        for forbidden in (
            r"\begin{tabular",
            r"\begin{multicols",
            r"\includegraphics",
            r"\hfill",
            r"\textcolor{white}",
            r"\phantom",
            r"\usepackage{fancyhdr}",
            "fontawesome",
        ):
            assert forbidden not in source, (template.name, forbidden)
        # Contact fields sit in the document body (center block), not a header/footer.
        assert r"\pagestyle{empty}" in source
        assert r"\begin{document}" in source and r"\begin{center}" in source
        center_idx = source.index(r"\begin{center}")
        end_center_idx = source.index(r"\end{center}")
        assert source.index(r"\begin{document}") < center_idx < end_center_idx
        header_block = source[center_idx:end_center_idx]
        for field in ("{{USER_NAME}}", "{{USER_HEADLINE}}", "{{USER_EMAIL}}", "{{USER_PHONE}}"):
            assert field in header_block, (template.name, field)
        assert r"\section{Profil}" in source or r"\section{Professional Summary}" in source


def test_compile_single_tex_refuses_cv_with_hidden_text_or_table(tmp_path):
    bad_cv = tmp_path / "hidden_cv.tex"
    bad_cv.write_text(
        "\\documentclass{article}\n\\begin{document}\n"
        "Test Candidate\\n\\textcolor{white}{Kubernetes}\n"
        "\\end{document}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Layout violations"):
        compile_single_tex(
            str(bad_cv),
            compiler_type="tectonic",
            compiler_bin="/bin/false",
            raise_on_error=True,
        )
    # Without raise_on_error the compile still returns None, never a shippable PDF.
    assert (
        compile_single_tex(
            str(bad_cv), compiler_type="tectonic", compiler_bin="/bin/false"
        )
        is None
    )


# ---------------------------------------------------------------------------
# 4. Contact info and section reading order in extracted PDF text
# ---------------------------------------------------------------------------

SAMPLE_CONTACT = [
    "Test Candidate",
    "Cloud Engineer",
    "Musterstraße 1, 10115 Berlin",
    "+49 30 1234567",
    "test.candidate@example.org",
]

SAMPLE_SECTIONS = {
    "en": [
        "Professional Summary",
        "Technical Skills",
        "Work Experience",
        "Selected Projects",
        "Education",
        "Certifications",
        "Languages",
    ],
    "de": [
        "Profil",
        "Technische Kenntnisse",
        "Berufserfahrung",
        "Ausgewählte Projekte",
        "Ausbildung",
        "Zertifizierungen",
        "Sprachen",
    ],
}


def _flatten_text(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def _assert_heading_order(text: str, headings: list[str]) -> None:
    """Each heading must appear as its own line in the given reading order."""
    lines = [line.strip() for line in text.splitlines()]
    cursor = 0
    for heading in headings:
        while cursor < len(lines) and lines[cursor] != heading:
            cursor += 1
        assert cursor < len(lines), f"heading missing or out of order: {heading}"
        cursor += 1


@pytest.mark.parametrize("language", ["en", "de"])
def test_sample_cv_pdf_text_layer_has_contact_info_and_reading_order(language):
    pdf_path = FIXTURES_DIR / f"sample_cv_{language}.pdf"
    txt_path = FIXTURES_DIR / f"sample_cv_{language}.txt"
    assert pdf_path.exists(), "sample CV fixture PDF missing"
    assert txt_path.exists(), "pdftotext extraction fixture missing"

    text, pages = extract_pdf_text(str(pdf_path))
    flat = _flatten_text(text)
    assert 1 <= pages <= 2
    assert "{{" not in text and "Example Company" not in text
    assert "\\" not in text  # no raw LaTeX commands leaked into the PDF text layer

    dob = "Geb. 01.01.1990" if language == "de" else "Born 01.01.1990"
    assert dob in flat

    # Visibility: every contact field is in the body text layer, not only in markup.
    for expected in SAMPLE_CONTACT + SAMPLE_SECTIONS[language]:
        assert expected in flat, (language, expected)
    contact_positions = [flat.index(label) for label in SAMPLE_CONTACT]
    assert contact_positions == sorted(contact_positions)
    _assert_heading_order(text, SAMPLE_SECTIONS[language])

    # One localised Month Year format survives extraction; no mixed formats.
    if language == "de":
        for date in ("Jan 2023", "Okt 2021", "Feb 2025", "Dez 2022", "Jun 2021"):
            assert date in flat, date
        assert find_nonconforming_dates(flat, "de") == []
    else:
        for date in ("Jan 2023", "Oct 2021", "Feb 2025", "Dec 2022", "Jun 2021", "Present"):
            assert date in flat, date
        assert find_nonconforming_dates(flat, "en") == []

    # pdftotext output committed for proof keeps the same contact info and order.
    txt_raw = txt_path.read_text(encoding="utf-8")
    pdftotext = _flatten_text(txt_raw)
    for expected in SAMPLE_CONTACT + SAMPLE_SECTIONS[language]:
        assert expected in pdftotext, (language, expected)
    _assert_heading_order(txt_raw, SAMPLE_SECTIONS[language])
    assert dob in pdftotext


# ---------------------------------------------------------------------------
# Generation integration: deterministic guards, visible warnings, no silent pass
# ---------------------------------------------------------------------------

GERMAN_POSTING = (
    "Wir suchen einen Cloud Engineer (m/w/d) mit Python, FastAPI, Docker, Kubernetes, Terraform, AWS, "
    "Linux, CI/CD, PostgreSQL, Redis, Kafka, GitLab CI, Prometheus, Grafana, OWASP, SQL, Bash, Git, Go, "
    "TypeScript, React, Lambda, S3, Microservices und REST APIs in Berlin."
)

AI_CV_TEX = r"""\documentclass{article}
\begin{document}
\begin{center}
{\LARGE\bfseries Test Candidate}\\[3pt]
{\large Alter Titel | Irgendwas}\\[4pt]
\end{center}
\section{Profil}
Kurzes Profil mit Python und Docker.
\section{Berufserfahrung}
\textbf{Beispiel GmbH}, Berlin | \textit{Junior Developer} | 01.2023 -- 12.2023\\[2pt]
Python und Docker in Produktion betrieben.
\end{document}
"""

AI_COVER_TEX = r"""\documentclass{article}
\begin{document}
Sehr geehrte Damen und Herren, Bewerbung als Cloud Engineer.
\end{document}
"""


def _patch_gemini(monkeypatch, prompts: list[str]) -> None:
    def fake_call(prompt, user_id=1):
        prompts.append(prompt)
        return {
            "cv_tex": AI_CV_TEX,
            "cover_tex": AI_COVER_TEX,
            "ats_keywords_used": ["Python", "Docker", "Kubernetes"],
            "tailoring_summary": "Test summary",
            "template_archetype": "devsecops",
        }

    monkeypatch.setattr(application, "_call_gemini", fake_call)


def test_generate_application_enforces_headline_dates_and_reports_coverage(monkeypatch, tmp_path):
    prompts: list[str] = []
    _patch_gemini(monkeypatch, prompts)
    monkeypatch.setattr(application, "APPLICATIONS_DIR", str(tmp_path))
    monkeypatch.setattr("src.generators.compiler._sync_crm_csv", lambda *a, **k: None)
    cv_text = "Test Candidate Cloud Engineer Python Docker Linux"
    monkeypatch.setattr("src.generators.ats_validation.extract_pdf_text", lambda path: (cv_text, 1))
    seen_expectations: list[dict] = []

    def fake_compile(tex_path, ats_expectations=None):
        if ats_expectations is not None:
            seen_expectations.append(ats_expectations)
        pdf_path = tex_path[:-4] + ".pdf"
        Path(pdf_path).write_bytes(b"%PDF-1.4 dummy")
        return pdf_path

    monkeypatch.setattr(application, "_compile_tex_to_pdf", fake_compile)

    result = application.generate_application(
        company="Beispiel GmbH",
        position="Cloud Engineer (m/w/d)",
        description=GERMAN_POSTING,
        location="Berlin",
        language="de",
        compile_pdf=True,
        clean_tex=False,
        candidate_profile=SAMPLE_PROFILE,
        user_id=42,
    )

    assert result["success"] is True
    assert result["headline"] == "Cloud Engineer"
    assert result["headline_source"] == "job_title"
    # Coverage is computed and low here, so a visible warning must be returned.
    assert result["keyword_coverage"]["status"] == "low"
    assert result["warnings"] and "Keyword coverage is low" in result["warnings"][0]
    coverage_terms = [item["term"] for item in result["keyword_coverage"]["missing_terms"]]
    assert coverage_terms and coverage_terms[0] in result["warnings"][0]

    # Ship-gate expectations include the exact headline and the body location.
    assert seen_expectations and seen_expectations[0]["headline"] == "Cloud Engineer"
    assert seen_expectations[0]["location"] == SAMPLE_PROFILE["personal_info"]["location"]

    # Prompt carries the exact target-role headline, not the raw gender-marked title.
    assert prompts and "Cloud Engineer" in prompts[0]
    assert "m/w/d" in prompts[0]  # original title is shown for context
    assert "never add seniority" in prompts[0]

    # Deterministic guards rewrote the AI output: headline and date format fixed,
    # past job titles in work history untouched.
    cv_files = list(tmp_path.rglob("*_cv.tex"))
    assert len(cv_files) == 1
    saved_cv = cv_files[0].read_text(encoding="utf-8")
    assert r"{\large Cloud Engineer}\\[4pt]" in saved_cv
    assert "Alter Titel" not in saved_cv
    assert "Jan 2023 -- Dez 2023" in saved_cv
    assert "01.2023" not in saved_cv
    assert r"\textit{Junior Developer}" in saved_cv
    assert find_nonconforming_dates(saved_cv, "de") == []

    meta_files = list(tmp_path.rglob("*.meta.json"))
    assert len(meta_files) == 1
    meta = json.loads(meta_files[0].read_text(encoding="utf-8"))
    assert meta["headline"] == "Cloud Engineer"
    assert meta["keyword_coverage"]["status"] == "low"
    assert meta["warnings"] == result["warnings"]


def test_generate_application_coverage_exception_is_visible_not_silent(monkeypatch, tmp_path):
    prompts: list[str] = []
    _patch_gemini(monkeypatch, prompts)
    monkeypatch.setattr(application, "APPLICATIONS_DIR", str(tmp_path))
    monkeypatch.setattr("src.generators.compiler._sync_crm_csv", lambda *a, **k: None)

    def boom(**kwargs):
        raise RuntimeError("simulated coverage failure")

    monkeypatch.setattr("src.generators.keyword_coverage.compute_keyword_coverage", boom)

    result = application.generate_application(
        company="Beispiel GmbH",
        position="Cloud Engineer (m/w/d)",
        description=GERMAN_POSTING,
        language="de",
        compile_pdf=False,
        clean_tex=False,
        candidate_profile=SAMPLE_PROFILE,
        user_id=42,
    )

    assert result["success"] is True
    assert result["keyword_coverage"]["status"] == "error"
    assert result["warnings"] == ["Keyword coverage check failed: simulated coverage failure"]
    meta_files = list(tmp_path.rglob("*.meta.json"))
    assert len(meta_files) == 1
    meta = json.loads(meta_files[0].read_text(encoding="utf-8"))
    assert meta["warnings"] == result["warnings"]
    assert meta["keyword_coverage"]["status"] == "error"


def test_generate_application_failed_cv_compile_is_not_success(monkeypatch, tmp_path):
    prompts: list[str] = []
    _patch_gemini(monkeypatch, prompts)
    monkeypatch.setattr(application, "APPLICATIONS_DIR", str(tmp_path))
    monkeypatch.setattr("src.generators.compiler._sync_crm_csv", lambda *a, **k: None)

    def fail_compile(tex_path, ats_expectations=None):
        return None

    monkeypatch.setattr(application, "_compile_tex_to_pdf", fail_compile)

    result = application.generate_application(
        company="Beispiel GmbH",
        position="Cloud Engineer (m/w/d)",
        description=GERMAN_POSTING,
        language="de",
        compile_pdf=True,
        clean_tex=False,
        candidate_profile=SAMPLE_PROFILE,
        user_id=42,
    )

    assert result["success"] is False
    assert "PDF generation failed" in result["error"]
    assert result["warnings"] == []
