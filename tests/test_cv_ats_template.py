"""ATS CV template, ship gate, and degree-integrity tests."""

import hashlib
import os

from src.generators.application import _build_generation_prompt, _load_template
from src.generators.ats_validation import find_tex_placeholders, validate_cv_text
from src.generators.compiler import _sanitize_tex_file, compile_single_tex
from src.generators.cv_template import inject_contact_links, normalize_profile_url

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATES = os.path.join(ROOT, "templates_example")
CV_TEMPLATES = [
    "cv_template.tex",
    "cv_template_backend.tex",
    "cv_template_cpp.tex",
    "cv_template_data.tex",
    "cv_template_devsecops.tex",
]


def _read(name):
    with open(os.path.join(TEMPLATES, name), encoding="utf-8") as f:
        return f.read()


def test_archetype_templates_are_distinct():
    hashes = {
        hashlib.md5(_read(name).encode()).hexdigest() for name in CV_TEMPLATES
    }
    assert len(hashes) == len(CV_TEMPLATES)


def test_cv_templates_ats_structure():
    for name in CV_TEMPLATES:
        tex = _read(name)
        # fontspec only; inputenc/T1 corrupt ß in the text layer
        assert r"\usepackage{fontspec}" in tex
        assert "inputenc" not in tex
        assert "fontenc" not in tex
        # no hyphenation, no right-aligned dates, no skill tables
        assert r"\hyphenpenalty=10000" in tex
        assert r"\hfill" not in tex
        assert "tabularx" not in tex
        # headline + metadata placeholders, Geb. and street stay
        assert "{{USER_HEADLINE}}" in tex
        assert "{{PDF_TITLE}}" in tex and "{{PDF_AUTHOR}}" in tex
        assert "{{USER_STREET}}" in tex and "{{USER_DOB_LINE}}" in tex
        # section order: Profil, skills, experience, projects, education,
        # certifications, languages
        order = [
            tex.index(rf"\section{{{heading}}}")
            for heading in (
                "Profil",
                "Technische Kenntnisse",
                "Berufserfahrung",
                "Ausgewählte Projekte",
                "Ausbildung",
                "Zertifizierungen",
                "Sprachen",
            )
        ]
        assert order == sorted(order), name


def test_cover_letter_templates_languages():
    de = _read("cl_template_de.tex")
    en = _read("cl_template_en.tex")
    assert "Mit freundlichen Grüßen" in de
    assert "Bewerbung als" in de
    assert "Sincerely" in en
    assert "inputenc" not in de + en


def test_normalize_profile_url():
    assert normalize_profile_url("https://www.linkedin.com/in/x/") == "linkedin.com/in/x"
    assert normalize_profile_url("github.com/Toya62") == "github.com/Toya62"
    assert normalize_profile_url("") == ""


def test_inject_contact_links_omits_missing():
    template = (
        r"\href{https://{{USER_LINKEDIN}}}{{{USER_LINKEDIN}}}"
        r" \quad|\quad "
        r"\href{https://{{USER_GITHUB}}}{{{USER_GITHUB}}}"
    )
    both = inject_contact_links(template, "https://linkedin.com/in/x", "github.com/x")
    assert "https://linkedin.com/in/x" in both
    assert "https://github.com/x" in both
    assert "{{" not in both

    one = inject_contact_links(template, "", "github.com/x")
    assert "linkedin" not in one
    assert r"\href{https://}{}" not in one
    assert "github.com/x" in one

    none = inject_contact_links(template, "", "")
    assert "href" not in none
    assert "{{" not in none


def test_load_template_conditional_links_and_metadata(monkeypatch):
    monkeypatch.chdir(ROOT)
    candidate = {
        "personal_info": {
            "name": "Test Person",
            "email": "test@example.org",
            "phone": "+49 123 456",
            "location": "Musterstraße 1, 45144 Essen",
            "linkedin_url": "",
            "github_url": "https://github.com/testperson",
            "dob": "22.05.1997",
        }
    }
    tex = _load_template(
        "cv_template_backend.tex", candidate, user_id=42, language="de"
    )
    assert "Test Person" in tex
    assert "Musterstraße 1" in tex  # street stays
    assert "Geb. 22.05.1997" in tex  # Geb. stays
    assert "github.com/testperson" in tex
    assert "linkedin" not in tex.lower()
    assert r"\href{https://}{}" not in tex
    assert "{{" not in tex
    assert "pdftitle={Test Person - Lebenslauf}" in tex
    assert "pdfauthor={Test Person}" in tex
    assert "Backend Engineer" in tex  # archetype headline


def test_load_template_english_headings(monkeypatch):
    monkeypatch.chdir(ROOT)
    candidate = {"personal_info": {"name": "Test Person", "email": "t@example.org"}}
    tex = _load_template("cv_template.tex", candidate, user_id=42, language="en")
    for heading in (
        "Professional Summary",
        "Technical Skills",
        "Work Experience",
        "Selected Projects",
        "Education",
        "Certifications",
        "Languages",
    ):
        assert rf"\section{{{heading}}}" in tex
    assert "German: B2 (Active Development)" in tex


def test_sanitizer_never_renames_degrees(tmp_path):
    tex_path = tmp_path / "x_cv.tex"
    tex_path.write_text(
        "\\documentclass{article}\n\\begin{document}\n"
        "M.Sc. Computer and Systems Engineering, TU Ilmenau\n"
        "B.Tech Computer Science and Engineering, Lovely Professional University\n"
        "\\end{document}\n",
        encoding="utf-8",
    )
    _sanitize_tex_file(str(tex_path))
    out = tex_path.read_text(encoding="utf-8")
    assert "M.Sc. Computer and Systems Engineering" in out
    assert "B.Tech Computer Science and Engineering" in out
    assert "B.Sc. Computer Science" not in out
    assert r"\hyphenpenalty=10000" in out


GOOD_CV_TEXT = """
Toyanath Pandey
DevOps Engineer | Linux, Docker, CI/CD
Kerckhoffstraße 146, 45144 Essen | +49 159 063 77419 | pandeytoya22@gmail.com
linkedin.com/in/pandeytoya | github.com/Toya62 | Geb. 22.05.1997
Profil
DevOps Engineer mit Erfahrung in Linux, Docker und CI/CD Automatisierung
und Container Umgebungen auf Linux Servern in Produktion.
Technische Kenntnisse
Container und DevOps: Docker, Kubernetes, Terraform, Jenkins, GitLab CI
Berufserfahrung
Hochschule Koblenz, Koblenz | Wissenschaftlicher Mitarbeiter | 11.2025 -- 10.2026
Docker Laufzeitumgebungen betrieben und GitLab CI Pipelines aufgebaut.
Ausgewählte Projekte
Karriere-Pipeline | github.com/Toya62/karriere-pipeline
Ausbildung
Technische Universität Ilmenau | M.Sc. Computer and Systems Engineering | 10.2021 -- 02.2025
Lovely Professional University | B.Tech Computer Science and Engineering | 08.2017 -- 06.2021
Zertifizierungen
AWS Certified Security - Specialty (aktiv)
Sprachen
Englisch: C1 (Fließend) | Deutsch: B2 (aktiv in Entwicklung)
"""


def test_validate_cv_text_passes_good_cv():
    errors = validate_cv_text(
        GOOD_CV_TEXT,
        name="Toyanath Pandey",
        email="pandeytoya22@gmail.com",
        phone="+49 159 063 77419",
        language="de",
        keywords=["Docker", "CI/CD", "Kubernetes"],
        page_count=2,
    )
    assert errors == []


def test_validate_cv_text_catches_failures(caplog):
    bad = GOOD_CV_TEXT.replace("pandeytoya22@gmail.com", "wrong@example.org")
    bad = bad.replace("Kubernetes", "Containers")
    bad += "\nExample Company A {{USER_NAME}}\n"
    with caplog.at_level("WARNING"):
        errors = validate_cv_text(
            bad,
            name="Toyanath Pandey",
            email="pandeytoya22@gmail.com",
            phone="+49 159 063 77419",
            language="de",
            keywords=["Kubernetes"],
            page_count=3,
        )
    joined = " ".join(errors)
    assert "email" in joined
    assert "placeholder" in joined
    assert "3 pages" in joined
    assert "Kubernetes" not in joined
    assert "Kubernetes" in caplog.text


def test_validate_cv_text_missing_heading_and_date():
    errors = validate_cv_text(
        "Toyanath Pandey " + "word " * 100,
        name="Toyanath Pandey",
        language="de",
    )
    joined = " ".join(errors)
    assert "Berufserfahrung" in joined
    assert "MM.YYYY" in joined


def test_compile_refuses_placeholder_template(tmp_path):
    tex_path = tmp_path / "x_cv.tex"
    tex_path.write_text(_read("cv_template_backend.tex"), encoding="utf-8")
    assert find_tex_placeholders(tex_path.read_text(encoding="utf-8"))
    assert (
        compile_single_tex(
            str(tex_path), compiler_type="tectonic", compiler_bin="/mock/tectonic"
        )
        is None
    )


def test_generation_prompt_exact_degrees_and_structure():
    prompt = _build_generation_prompt(
        company="Example GmbH",
        position="DevOps Engineer",
        description="Linux Docker Kubernetes CI/CD",
        cv_template="CV TEMPLATE",
        cl_template="CL TEMPLATE",
        language="de",
        agents_rules="",
        candidate_profile="profile",
        user_id=1,
    )
    assert "M.Sc. Computer and Systems Engineering" in prompt
    assert "B.Tech Computer Science and Engineering" in prompt
    assert "B.Sc. Computer Science" not in prompt
    assert 'NEVER "B.Tech"' not in prompt
    # German level wording unchanged by decision
    assert "Deutsch: B2 (aktiv in Entwicklung)" in prompt
    # structure rules
    assert "directly after Profil" in prompt
    assert "LEFT-ALIGNED" in prompt
    assert "hyphenpenalty" in prompt
    assert "Zertifizierungen" in prompt
    assert "Headline" in prompt


def test_english_cv_dates_accepted_and_prompt_consistent():
    en_prompt = _build_generation_prompt(
        company="Example GmbH",
        position="Backend Engineer",
        description="Python FastAPI Docker",
        cv_template="CV TEMPLATE",
        cl_template="CL TEMPLATE",
        language="en",
        agents_rules="",
        candidate_profile="profile",
        user_id=42,
    )
    assert "10.2025 -- 09.2026" in en_prompt
    assert "Oct 2025 -- Sep 2026" not in en_prompt

    en_cv = (
        "Jane Doe\n"
        "jane@example.org | +49 170 1234567\n"
        "Professional Summary\n"
        "Backend engineer building Python services and APIs in production.\n"
        "Technical Skills\n"
        "Python, FastAPI, Docker, PostgreSQL\n"
        "Work Experience\n"
        "Acme Corp, Berlin | Software Engineer | Oct 2025 -- Sep 2026\n"
        "Built REST APIs with FastAPI and deployed services using Docker.\n"
        "Education\n"
        "TU Berlin | M.Sc. Computer Science | Oct 2021 -- Feb 2024\n"
        "Languages\n"
        "English: C1 | German: B2\n"
    )
    assert (
        validate_cv_text(
            en_cv,
            name="Jane Doe",
            email="jane@example.org",
            phone="+49 170 1234567",
            language="en",
            keywords=["Python", "FastAPI", "Docker"],
            page_count=2,
        )
        == []
    )
    # German CVs must still enforce numeric MM.YYYY dates.
    de_cv_with_en_date = en_cv.replace("Professional Summary", "Profil").replace(
        "Technical Skills", "Technische Kenntnisse"
    ).replace("Work Experience", "Berufserfahrung").replace(
        "Education", "Ausbildung"
    ).replace("Languages", "Sprachen")
    assert any(
        "MM.YYYY" in err
        for err in validate_cv_text(de_cv_with_en_date, language="de")
    )


def test_escape_latex_single_pass_no_double_brace_escape():
    from src.generators.cv_template import _escape_latex

    escaped = _escape_latex(r"A\B {C} & % $ # _ ~ ^")
    assert r"\textbackslash{}" in escaped
    assert r"\textbackslash\{\}" not in escaped
    assert r"\{C\}" in escaped
    assert r"\& \% \$ \# \_ \textasciitilde{} \textasciicircum{}" in escaped
