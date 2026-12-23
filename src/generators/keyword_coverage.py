"""Deterministic ATS keyword coverage for generated CVs.

No LLM call. Extracts distinct relevant terms from the job posting and counts
how many appear verbatim (case-insensitive, word-boundary) in the CV text.
Reuses the repo's existing vocabulary instead of a second taxonomy: the
candidate's profile skills, archetype relevance keywords, template archetype
keywords, CS relevance keywords and taxonomy include_skills.

Target band: roughly 25-35 matched terms. When a posting has fewer than
25 extractable terms, the minimum scales down to the number of terms in
the posting so a full match is never flagged low. A shorter term that is
only a component of a longer extracted term ("Cloud" inside "Cloud
Engineer") is counted once, not twice.
  - below: warning naming the top missing terms (+ profile-backed suggestions)
  - above: keyword-stuffing warning
  - empty/unreadable posting: visible "error" warning, never a silent pass

Coverage is a warning only. It never inserts keywords and never blocks a CV.
"""

from __future__ import annotations

import re
from typing import Any

from src.generators.cv_template import clean_job_title_for_headline
from src.generators.language import ENGLISH_STOPWORDS, GERMAN_STOPWORDS

TARGET_MIN_MATCHED_TERMS = 25
TARGET_MAX_MATCHED_TERMS = 35
MAX_MISSING_TERMS_LISTED = 8
MAX_MISSING_TERMS_DETAIL = 15

# Display casing only. Matching is always on the term itself (case-insensitive).
_DISPLAY_OVERRIDES = {
    "python": "Python", "java": "Java", "c++": "C++", "c/c++": "C/C++", "c#": "C#",
    "sql": "SQL", "nosql": "NoSQL", "aws": "AWS", "azure": "Azure", "gcp": "GCP",
    "docker": "Docker", "kubernetes": "Kubernetes", "k8s": "K8s", "terraform": "Terraform",
    "ansible": "Ansible", "jenkins": "Jenkins", "gitlab": "GitLab", "github": "GitHub",
    "git": "Git", "linux": "Linux", "bash": "Bash", "cmake": "CMake", "qt": "Qt",
    "fastapi": "FastAPI", "flask": "Flask", "django": "Django", "graphql": "GraphQL",
    "rest": "REST", "rest api": "REST API", "rest apis": "REST APIs", "api": "API",
    "apis": "APIs", "microservices": "Microservices", "microservice": "Microservices",
    "postgresql": "PostgreSQL", "mysql": "MySQL", "mongodb": "MongoDB", "redis": "Redis",
    "kafka": "Kafka", "flink": "Flink", "apache flink": "Apache Flink", "pyflink": "PyFlink",
    "spark": "Spark", "airflow": "Airflow", "etl": "ETL", "elt": "ELT",
    "data pipeline": "Data Pipeline", "data engineering": "Data Engineering",
    "data engineer": "Data Engineer", "machine learning": "Machine Learning",
    "deep learning": "Deep Learning", "nlp": "NLP", "llm": "LLM", "rag": "RAG",
    "devops": "DevOps", "devsecops": "DevSecOps", "sre": "SRE", "ci/cd": "CI/CD",
    "gitlab ci": "GitLab CI", "github actions": "GitHub Actions", "prometheus": "Prometheus",
    "grafana": "Grafana", "splunk": "Splunk", "elk": "ELK", "siem": "SIEM", "owasp": "OWASP",
    "penetration": "Penetration", "pentest": "Pentest", "firewall": "Firewall",
    "monitoring": "Monitoring", "observability": "Observability", "it security": "IT Security",
    "cloud engineer": "Cloud Engineer", "can bus": "CAN Bus", "socketcan": "SocketCAN",
    "ecu": "ECU", "ros": "ROS", "plc": "PLC", "sps": "SPS", "rtos": "RTOS",
    "javascript": "JavaScript", "typescript": "TypeScript", "node.js": "Node.js",
    "react": "React", "angular": "Angular", "vue.js": "Vue.js", "golang": "Golang",
    "php": "PHP", "sap": "SAP", "abap": "ABAP", "siem": "SIEM", "sso": "SSO",
    "elasticsearch": "Elasticsearch", "open-meteo": "Open-Meteo",
}

_EXTRA_STOPWORDS = {
    # Job-posting boilerplate (German + English) and location/company noise.
    "the", "a", "an", "and", "or", "for", "with", "you", "your", "our", "we", "will",
    "are", "is", "to", "in", "of", "on", "as", "at", "by", "be", "from", "this", "that",
    "have", "has", "it", "its", "their", "they", "who", "what", "which", "not", "but",
    "if", "can", "also", "more", "all", "any", "new", "use", "using", "used", "work",
    "working", "team", "teams", "role", "roles", "job", "jobs", "position", "positions",
    "company", "companies", "tasks", "requirements", "qualifications", "responsibilities",
    "benefits", "about", "apply", "application", "applications", "join", "looking",
    "seeking", "offer", "offers", "strong", "good", "very", "well", "plus", "nice",
    "must", "should", "would", "could", "may", "might", "one", "two", "three",
    "wir", "sie", "ihr", "ihre", "ihren", "ihrem", "ihrer", "ihres", "du", "dein",
    "deine", "deinen", "deinem", "deiner", "unser", "unsere", "unseren", "unserem",
    "unserer", "mit", "und", "oder", "für", "von", "im", "in", "zu", "den", "dem",
    "des", "ein", "eine", "einen", "einem", "einer", "eines", "auf", "ist", "sind",
    "nicht", "bei", "als", "auch", "nach", "aus", "durch", "über", "haben", "hat",
    "werden", "wird", "können", "bewerbung", "aufgaben", "anforderungen", "profil",
    "kenntnisse", "wünschenswert", "berufserfahrung", "standort", "entwickler",
    "vollzeit", "teilzeit", "abgeschlossenes", "studium", "mitarbeiter", "erfahrung",
    "bereich", "unternehmen", "bringen", "bietet", "stellen", "stelle", "stellenangebot",
    "gute", "guten", "sehr", "mehr", "alle", "sowie", "damit", "dabei", "dich", "dir",
    "uns", "zum", "zur", "vom", "beim", "ins", "man", "sich", "wirst", "kannst", "kann",
    "soll", "sollen", "muss", "müssen", "darf", "dürfen", "unter", "zwischen", "gegen",
    "ohne", "um", "bis", "seit", "vor", "wegen", "trotz", "während", "innerhalb",
    "außerhalb", "inklusive", "inkl", "ggf", "bzw", "ca", "usw", "etc", "gmbh", "ag",
    "se", "kg", "ug", "mbh", "co", "ltd", "inc", "corp", "group", "gruppe", "deutschland",
    "germany", "berlin", "münchen", "munich", "hamburg", "köln", "frankfurt", "stuttgart",
    "düsseldorf", "nürnberg", "österreich", "schweiz", "austria", "switzerland", "remote",
    "hybrid", "januar", "februar", "märz", "april", "mai", "juni", "juli", "august",
    "september", "oktober", "november", "dezember", "january", "february", "march",
    "may", "june", "july", "october", "december", "monday", "tuesday", "wednesday",
    "thursday", "friday", "saturday", "sunday", "montag", "dienstag", "mittwoch",
    "donnerstag", "freitag", "samstag", "sonntag", "deutsch", "englisch", "german",
    "english", "kenntnisse", "fähigkeiten", "skills", "skill", "excellent", "bonus",
    "start", "startdate", "fulltime", "parttime", "it", "hr", "pdf", "cv", "url",
    "http", "https", "www", "ceo", "cto", "cfo", "coo", "vp", "m/w/d", "w/m/d", "m/f/d",
    "m/w/x", "gn", "all", "genders", "gender", "divers", "diverse",
}

_STOPWORDS = {w.casefold() for w in (set(ENGLISH_STOPWORDS) | set(GERMAN_STOPWORDS) | _EXTRA_STOPWORDS)}

_GENERIC_TOKEN_RE = re.compile(
    r"(?<![\w-])(?:"
    r"\.[A-Z]{2,6}"                              # .NET
    r"|[A-Z]{2,8}(?:/[A-Z]{1,4})?"               # acronyms: AWS, REST, CI/CD, SQL
    r"|[A-Za-z][A-Za-z0-9]*(?:[.+#/-][A-Za-z0-9]+)+"  # Node.js, CI/CD, Python3
    r"|[A-Za-z]{1,8}(?:\+\+|#)"                  # C++, C#
    r"|[A-Z][a-z]+[A-Z][A-Za-z0-9]*"             # FastAPI, GraphQL
    r"|[a-z]{1,5}\d[a-z0-9]*"                    # k8s, s3
    r")(?![\w-])"
)


def _flatten_strings(value: Any) -> list[str]:
    out: list[str] = []
    if value is None:
        return out
    if isinstance(value, str):
        out.extend(p.strip() for p in re.split(r"[,;\n]", value) if p.strip())
    elif isinstance(value, dict):
        for item in value.values():
            out.extend(_flatten_strings(item))
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            out.extend(_flatten_strings(item))
    return out


def _display_term(term: str) -> str:
    raw = re.sub(r"\s+", " ", str(term or "")).strip(" .,;:()[]{}")
    if not raw:
        return ""
    key = raw.casefold()
    if key in _DISPLAY_OVERRIDES:
        return _DISPLAY_OVERRIDES[key]
    if raw.islower():
        if len(key) <= 4 and key.isalpha():
            return key.upper()
        return " ".join(w.capitalize() for w in key.split())
    return raw


def _term_pattern(term: str) -> re.Pattern:
    """Word-boundary, case-insensitive regex for one term (symbol-safe)."""
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(term.strip()) + r"(?![A-Za-z0-9])", re.IGNORECASE)


def _existing_vocabulary() -> list[str]:
    """Existing repo vocabularies used for posting-term extraction."""
    terms: list[str] = []
    try:
        from src.core.archetypes import ARCHETYPE_CATALOG
        for arch in ARCHETYPE_CATALOG.values():
            terms.extend(arch.relevance_keywords)
    except Exception:
        pass
    try:
        from src.generators.application import TEMPLATE_ARCHETYPES
        for cfg in TEMPLATE_ARCHETYPES.values():
            terms.extend(cfg.get("keywords", []))
    except Exception:
        pass
    try:
        from src.core.config import CS_RELEVANCE_KEYWORDS
        terms.extend(CS_RELEVANCE_KEYWORDS)
    except Exception:
        pass
    try:
        from src.core.taxonomy_defaults import DEFAULT_ROLE_FAMILIES
        for rules in DEFAULT_ROLE_FAMILIES.values():
            terms.extend(rules.get("include_skills", []))
    except Exception:
        pass
    return [t for t in terms if isinstance(t, str) and t.strip()]


def _profile_skill_terms(candidate_profile: dict | None) -> list[str]:
    if not isinstance(candidate_profile, dict):
        return []
    terms = _flatten_strings(candidate_profile.get("skills"))
    rules = candidate_profile.get("filter_rules")
    if isinstance(rules, dict):
        terms.extend(_flatten_strings(rules.get("inclusion_keywords")))
    return [t for t in terms if isinstance(t, str) and t.strip()]


def _profile_evidence_text(candidate_profile: dict | None) -> str:
    """Verified candidate profile text used to suggest real, backed skills."""
    if not isinstance(candidate_profile, dict):
        return ""
    pieces: list[str] = []
    for key in ("skills", "experience", "work_experience", "projects", "education",
                "experience_summary", "certifications", "languages"):
        if candidate_profile.get(key):
            pieces.extend(_flatten_strings(candidate_profile.get(key)))
    return " ".join(pieces)


def _vocabulary(candidate_profile: dict | None) -> dict[str, str]:
    """Map casefolded term -> display form from existing vocabulary + profile."""
    vocab: dict[str, str] = {}
    for term in [*_existing_vocabulary(), *_profile_skill_terms(candidate_profile)]:
        display = _display_term(term)
        key = display.casefold()
        if not display or key in _STOPWORDS or len(key) < 2:
            continue
        if not re.search(r"[a-zà-ÿ]", key):
            continue
        vocab.setdefault(key, display)
    return vocab


def _is_generic_term(token: str) -> bool:
    key = token.casefold()
    if len(token) < 2 or len(token) > 24 or key in _STOPWORDS:
        return False
    if re.fullmatch(r"\d+", token):
        return False
    if not re.search(r"[a-zà-ÿ]", key):
        return False
    # Require a tech signal: acronym, digit, symbol or internal capital.
    return bool(
        re.fullmatch(r"[A-Z]{2,8}(?:/[A-Z]{1,4})?", token)
        or re.search(r"[+#/.\d]", token)
        or re.search(r"[a-z][A-Z]", token)
    )


def extract_posting_terms(
    description: str | None,
    position: str | None = "",
    candidate_profile: dict | None = None,
) -> list[str]:
    """Extract distinct relevant terms from a job posting, in first-seen order."""
    desc = str(description or "")
    title = str(position or "")
    if len(desc.strip()) < 20 and not title.strip():
        return []

    text = f"{title}\n{desc}"
    found: dict[str, tuple[int, int, str]] = {}

    def _add(term: str, start: int, end: int) -> None:
        display = _display_term(term)
        key = display.casefold()
        if not display or key in _STOPWORDS or len(key) < 2:
            return
        if key not in found or start < found[key][0]:
            found[key] = (start, end, display)

    for key, display in _vocabulary(candidate_profile).items():
        match = _term_pattern(key).search(text)
        if match:
            _add(display, match.start(), match.end())

    headline = clean_job_title_for_headline(title)
    if headline:
        match = _term_pattern(headline).search(text)
        if match:
            _add(headline, match.start(), match.end())
        else:
            _add(headline, 0, len(headline))

    for match in _GENERIC_TOKEN_RE.finditer(text):
        token = match.group(0).strip(".,;:()[]{}")
        if _is_generic_term(token):
            _add(token, match.start(), match.end())

    # Drop components already covered by a longer extracted term at the same
    # occurrence: "Cloud" inside "Cloud Engineer", "REST" inside "REST APIs".
    kept: dict[str, tuple[int, int, str]] = {}
    for key, (start, end, display) in found.items():
        covered = False
        for other_key, (o_start, o_end, o_display) in found.items():
            if other_key == key or len(other_key) <= len(key):
                continue
            if o_start <= start and end <= o_end and _term_pattern(display).search(o_display):
                covered = True
                break
        if not covered:
            kept[key] = (start, end, display)

    ordered = sorted(kept.values(), key=lambda item: (item[0], len(item[2]), item[2]))
    return [term for _, _, term in ordered]


def count_matched_terms(posting_terms: list[str], cv_text: str | None) -> tuple[list[str], list[str]]:
    """Split posting terms into (matched, missing) by verbatim presence in CV text."""
    cv = re.sub(r"\s+", " ", str(cv_text or ""))
    matched: list[str] = []
    missing: list[str] = []
    for term in posting_terms:
        if _term_pattern(term).search(cv):
            matched.append(term)
        else:
            missing.append(term)
    return matched, missing


def compute_keyword_coverage(
    *,
    cv_text: str | None,
    description: str | None,
    position: str | None = "",
    candidate_profile: dict | None = None,
) -> dict:
    """Compute deterministic keyword coverage and warnings for a generated CV."""
    posting_terms = extract_posting_terms(description, position, candidate_profile)
    posting_count = len(posting_terms)
    # Scale the minimum to the posting: a posting with 7 extractable terms
    # cannot reach 25, so a full match must count as ok.
    target_min = (
        min(TARGET_MIN_MATCHED_TERMS, posting_count)
        if posting_count
        else TARGET_MIN_MATCHED_TERMS
    )
    base = {
        "target_min": target_min,
        "target_max": TARGET_MAX_MATCHED_TERMS,
        "posting_term_count": posting_count,
        "matched_count": 0,
        "missing_count": 0,
        "coverage_ratio": 0.0,
        "matched_terms": [],
        "missing_terms": [],
        "suggested_from_profile": [],
        "status": "error",
        "warnings": [],
    }
    if not posting_terms:
        base["warnings"] = [
            "Keyword coverage check failed: no relevant terms could be extracted from the job posting."
        ]
        return base

    matched, missing = count_matched_terms(posting_terms, cv_text)
    profile_text = _profile_evidence_text(candidate_profile)
    missing_detail = []
    suggested: list[str] = []
    for term in missing:
        in_profile = bool(profile_text and _term_pattern(term).search(profile_text))
        if in_profile:
            suggested.append(term)
        if len(missing_detail) < MAX_MISSING_TERMS_DETAIL:
            missing_detail.append({"term": term, "in_profile": in_profile})

    matched_count = len(matched)
    warnings: list[str] = []
    status = "ok"
    if posting_count < TARGET_MIN_MATCHED_TERMS:
        band_text = (
            f"target {target_min} matched terms "
            f"(the posting has {posting_count} relevant terms)"
        )
    else:
        band_text = f"target {TARGET_MIN_MATCHED_TERMS}-{TARGET_MAX_MATCHED_TERMS}"
    if matched_count < target_min:
        status = "low"
        top_missing = missing[:MAX_MISSING_TERMS_LISTED]
        if top_missing:
            message = (
                f"Keyword coverage is low: {matched_count} matched terms "
                f"({band_text}). "
                f"Top missing terms: {', '.join(top_missing)}."
            )
        else:
            message = (
                f"Keyword coverage is low: {matched_count} matched terms "
                f"({band_text})."
            )
        profile_suggestions = suggested[:MAX_MISSING_TERMS_LISTED]
        if profile_suggestions:
            message += (
                " Terms in your profile but not in the CV: "
                + ", ".join(profile_suggestions)
                + "."
            )
        warnings.append(message)
    elif matched_count > TARGET_MAX_MATCHED_TERMS:
        status = "high"
        warnings.append(
            f"Keyword coverage looks like stuffing: {matched_count} matched terms "
            f"(target {TARGET_MIN_MATCHED_TERMS}-{TARGET_MAX_MATCHED_TERMS}). "
            "Remove generic or repeated posting terms."
        )

    base.update(
        {
            "matched_count": matched_count,
            "missing_count": len(missing),
            "coverage_ratio": round(matched_count / len(posting_terms), 3),
            "matched_terms": matched,
            "missing_terms": missing_detail,
            "suggested_from_profile": suggested[:MAX_MISSING_TERMS_DETAIL],
            "status": status,
            "warnings": warnings,
        }
    )
    return base


def latex_to_plain_text(tex: str | None) -> str:
    """Rough CV text from LaTeX source, for coverage when no PDF exists yet."""
    text = str(tex or "")
    text = re.sub(r"(?<!\\)%.*", "", text)
    text = re.sub(r"\\href\{[^}]*\}\{([^}]*)\}", r"\1", text)
    text = re.sub(r"\\(?:begin|end)\{[^}]*\}", "\n", text)
    text = text.replace("\\\\", "\n").replace("~", " ")
    for cmd in (
        "textbf", "textit", "texttt", "textrm", "textsf", "emph", "underline",
        "section", "subsection", "large", "LARGE", "small", "bfseries", "centering",
        "item", "needspace", "clearpage", "newpage", "vspace", "hspace", "titleformat",
        "titlespacing", "hypersetup", "setlength", "definecolor", "documentclass",
        "usepackage", "pagestyle", "raggedright", "quad",
    ):
        text = re.sub(rf"\\{cmd}\b\*?", " ", text)
    text = re.sub(r"\\[a-zA-Z]+\*?", " ", text)
    for escaped, plain in (
        (r"\&", "&"), (r"\_", "_"), (r"\%", "%"), (r"\#", "#"),
        (r"\$", "$"), (r"\{", "{"), (r"\}", "}"),
    ):
        text = text.replace(escaped, plain)
    text = re.sub(r"[{}]", " ", text)
    return re.sub(r"\s+", " ", text).strip()
