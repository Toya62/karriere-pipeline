"""Dynamic Scraper Query Builder.

Translates candidate profile target titles and archetype defaults into
portal-specific search queries (LinkedIn booleans, Bund RSS terms, XING keywords).
"""

import re
from typing import Any, Optional
from src.core.archetypes import DomainArchetype, get_archetype
from src.scrapers.routing import (
    get_eligible_portals_for_countries,
    get_portal_geo_params,
    normalize_portal_slug,
)

# Deterministic German/bilingual query equivalents keyed strictly on explicit
# software/data/cloud/security title stems so German portals (BA, Bund.de, XING)
# find German postings while non-CS profiles remain completely untouched.
_GERMAN_PORTAL_SYNONYMS: dict[str, list[str]] = {
    "python developer": ["Python Entwickler", "Softwareentwickler Python", "Python"],
    "backend developer": ["Backend Entwickler", "Softwareentwickler Backend"],
    "backend engineer": ["Backend Entwickler", "Softwareentwickler Backend"],
    "software engineer": ["Softwareentwickler", "Systementwickler"],
    "software developer": ["Softwareentwickler"],
    "data engineer": ["Data Engineer", "Datenbankentwickler"],
    "junior data engineer": ["Junior Data Engineer", "Data Engineer"],
    "c++ developer": ["C++ Entwickler", "Softwareentwickler C++"],
    "c++ software engineer": ["C++ Entwickler", "Systementwickler C++"],
    "embedded software engineer": ["Embedded Softwareentwickler", "Embedded Entwickler"],
    "devops engineer": ["DevOps Engineer", "Cloud Engineer"],
    "devsecops engineer": ["DevSecOps", "IT Security Engineer"],
    "cloud engineer": ["Cloud Engineer", "AWS Engineer"],
    "security analyst": ["IT Security Analyst", "IT-Sicherheit"],
    "it security engineer": ["IT Security Engineer", "IT-Sicherheit"],
    "research software engineer": ["Wissenschaftlicher Mitarbeiter Informatik", "Research Software Engineer"],
    "ai engineer": ["AI Engineer", "KI Entwickler", "KI Engineer", "Data AI Engineer"],
    "applied ai engineer": ["KI Entwickler", "Data AI Engineer", "AI Engineer"],
    "software integration engineer": ["Software Integration Engineer", "Systementwickler"],
    "test automation engineer": ["Test Automation Engineer", "Software Test Engineer"],
    "machine learning engineer": ["Machine Learning Engineer", "ML Engineer", "KI Entwickler"],
    "site reliability engineer": ["Site Reliability Engineer", "DevOps Engineer"],
    "platform engineer": ["Platform Engineer", "Cloud Engineer"],
    "linux administrator": ["Linux Administrator", "Linux-Administrator", "Systemadministrator Linux"],
    "system engineer": ["System Engineer", "Systemingenieur"],
    "systems engineer": ["Systems Engineer", "Systemingenieur"],
    "observability engineer": ["Observability Engineer", "Cloud Engineer"],
    "database engineer": ["Database Engineer", "Datenbankentwickler"],
}

_CS_DISCIPLINE_MARKERS = (
    "software", "data", "system", "computer", "cs", "cloud", "devops",
    "devsecops", "security", "backend", "python", "embedded", "ai", "ml",
    "platform", "informatik",
)

_CS_ARCHETYPES = (
    "toyanath", "systems_engineering", "data_engineering",
    "backend_platform", "devsecops", "cpp_integration",
)

# Role-family expansion for BA. Triggers are checked against the candidate's
# own titles, custom BA queries, inclusion keywords, skills, and discipline.
# This covers live BA role families (DevOps, SRE, Linux, ML/AI, platform,
# security) without adding unrelated queries for non-CS profiles.
_BA_ROLE_QUERY_GROUPS: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (
        ("devops", "devsecops", "cloud", "platform", "infrastructure", "kubernetes",
         "docker", "terraform", "ansible", "ci/cd", "cicd", "site reliability", "sre",
         "linux", "aws", "azure", "gcp", "helm", "container"),
        ("DevOps Engineer", "Site Reliability Engineer", "Platform Engineer",
         "Cloud Engineer", "Infrastructure Engineer", "Kubernetes Engineer",
         "Observability Engineer", "MLOps Engineer"),
    ),
    (
        ("system", "systems", "embedded", "linux", "infrastructure", "hardware",
         "c++", "c/c++", "network", "devops", "cloud", "platform", "docker",
         "kubernetes", "aws"),
        ("System Engineer", "Systems Engineer", "Systemingenieur",
         "Linux Engineer", "Linux Administrator", "Systemadministrator Linux"),
    ),
    (
        ("ai", "artificial intelligence", "machine learning", "ml", "mlops",
         "ki", "deep learning", "llm", "pytorch", "tensorflow"),
        ("AI Engineer", "KI Entwickler", "Machine Learning Engineer",
         "ML Engineer", "MLOps Engineer", "Data AI Engineer"),
    ),
    (
        ("data", "sql", "database", "etl", "analytics", "big data", "spark",
         "kafka", "flink", "airflow", "postgres", "mysql", "mongodb"),
        ("Data Engineer", "Data Platform Engineer", "Database Engineer",
         "Analytics Engineer", "Datenbankentwickler"),
    ),
    (
        ("security", "devsecops", "owasp", "siem", "soc", "penetration",
         "pentest", "firewall", "it-sicherheit", "wireshark"),
        ("IT Security Engineer", "Security Engineer", "DevSecOps Engineer",
         "IT Security Analyst"),
    ),
    (
        ("embedded", "c++", "c/c++", "microcontroller", "firmware", "rtos",
         "can", "qt", "cmake", "hardware", "systems"),
        ("Embedded Softwareentwickler", "Systementwickler C++",
         "C++ Entwickler", "Embedded Software Engineer"),
    ),
    (
        ("backend", "python", "api", "microservice", "django", "fastapi",
         "flask", "java", "software", "data"),
        ("Backend Entwickler", "Softwareentwickler Python",
         "Softwareentwickler Backend", "Software Engineer Python"),
    ),
    (
        ("research", "forschung", "wissenschaft", "research software",
         "universität", "fraunhofer", "informatik"),
        ("Wissenschaftlicher Mitarbeiter Informatik", "Research Software Engineer"),
    ),
]


def _dedupe_queries(values: Any) -> list[str]:
    """Strip, drop empty values, and deduplicate queries case-insensitively."""
    result: list[str] = []
    seen: set[str] = set()
    for raw in values or []:
        query = " ".join(str(raw or "").strip().split())
        if not query:
            continue
        key = query.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(query)
    return result


def _term_present(text: str, term: str) -> bool:
    """Match a skill/role term as a word token inside lowercased profile text."""
    clean = str(term or "").strip().lower()
    if not clean:
        return False
    pattern = r"(?<![a-z0-9])" + re.escape(clean) + r"(?![a-z0-9])"
    return re.search(pattern, text, re.IGNORECASE) is not None


def _is_cs_profile(arch_slug: Optional[str], filter_rules: dict[str, Any]) -> bool:
    discipline = str(filter_rules.get("discipline") or "").lower().strip()
    cs_arch = (arch_slug or "") in ("", *_CS_ARCHETYPES)
    return (not discipline and cs_arch) or any(m in discipline for m in _CS_DISCIPLINE_MARKERS)


def _skill_values(profile: dict[str, Any]) -> list[str]:
    values: list[str] = []
    skills = profile.get("skills")
    if isinstance(skills, dict):
        for items in skills.values():
            if isinstance(items, list):
                values.extend(str(v) for v in items if v)
            elif isinstance(items, str) and items:
                values.append(items)
    elif isinstance(skills, list):
        values.extend(str(v) for v in skills if v)
    return values


def _collect_profile_titles(profile: dict[str, Any], filter_rules: dict[str, Any]) -> list[str]:
    """Union every saved title source so stale preference copies cannot hide a title."""
    prefs = profile.get("job_search_preferences") or {}
    saved_titles = (
        list(filter_rules.get("target_titles") or [])
        + list(profile.get("target_titles") or [])
        + list(prefs.get("titles") or [])
    )
    return _dedupe_queries(saved_titles)


def _expand_ba_role_queries(
    profile: dict[str, Any],
    titles: list[str],
    custom_ba: list[str],
    filter_rules: dict[str, Any],
) -> list[str]:
    parts: list[str] = [*titles, *custom_ba]
    parts.extend(str(v) for v in (filter_rules.get("inclusion_keywords") or []) if v)
    parts.append(str(filter_rules.get("discipline") or ""))
    parts.extend(_skill_values(profile))
    haystack = " \n ".join(parts).lower()
    if not haystack.strip():
        return []

    queries: list[str] = []
    for triggers, role_terms in _BA_ROLE_QUERY_GROUPS:
        if any(_term_present(haystack, trigger) for trigger in triggers):
            queries.extend(role_terms)
    return queries


def get_candidate_eligible_portals(profile: Optional[dict[str, Any]]) -> list[str]:
    """Determine which portals can be queried based on candidate's target countries."""
    if not profile:
        return get_eligible_portals_for_countries(["Germany"])
    prefs = profile.get("job_search_preferences") or {}
    countries = prefs.get("countries") or []
    return get_eligible_portals_for_countries(countries)


def build_portal_search_queries(portal: str, profile: Optional[dict[str, Any]]) -> list[str]:
    """Generate search queries for a portal given candidate profile (portal, profile signature)."""
    return build_portal_queries(profile, portal)


def build_portal_queries(profile: Optional[dict[str, Any]], portal: str) -> list[str]:
    """Generate search query strings tailored to candidate profile and portal syntax."""
    from src.config import BOOLEAN_QUERIES, BA_BROAD_QUERIES
    from src.scrapers.bund import BUND_QUERIES
    from src.scrapers.xing import XING_QUERIES

    portal_lower = normalize_portal_slug(portal)

    if not profile:
        if portal_lower in ("linkedin", "indeed"):
            return list(BOOLEAN_QUERIES) if BOOLEAN_QUERIES else ["Software Engineer"]
        elif portal_lower == "bund":
            return list(BUND_QUERIES)
        elif portal_lower == "xing":
            return list(XING_QUERIES)
        elif portal_lower == "ba":
            return list(BA_BROAD_QUERIES) if BA_BROAD_QUERIES else ["Softwareentwickler"]
        return ["Software Engineer"]

    arch_slug = profile.get("archetype")
    archetype: DomainArchetype = get_archetype(arch_slug)

    filter_rules = profile.get("filter_rules") or {}
    saved_titles = _collect_profile_titles(profile, filter_rules)
    prof_titles = saved_titles

    # If user provided explicit titles (or filter_rules), use them directly without polluting with static archetypes
    if prof_titles:
        titles = list(prof_titles)
    else:
        titles = list(dict.fromkeys(archetype.target_titles))

    if portal_lower in ("linkedin", "indeed"):
        # Format as boolean search terms
        if prof_titles:
            clean_titles = [f'"{t}"' if " " in t else t for t in prof_titles]
            # Group into chunks of 3-4 titles
            queries = []
            chunk_size = 3
            for i in range(0, len(clean_titles), chunk_size):
                chunk = clean_titles[i : i + chunk_size]
                queries.append(" OR ".join(chunk))
            return queries

        if archetype.domain_queries:
            return list(archetype.domain_queries)

        # Fallback to grouped booleans of titles
        queries = []
        chunk_size = 3
        for i in range(0, len(titles), chunk_size):
            chunk = titles[i : i + chunk_size]
            formatted = " OR ".join(f'"{t}"' if " " in t else t for t in chunk)
            queries.append(formatted)
        return queries or list(BOOLEAN_QUERIES)

    elif portal_lower in ("bund", "xing", "ba", "freehire"):
        expanded = list(titles)
        cs_profile = _is_cs_profile(arch_slug, filter_rules)

        if portal_lower == "ba":
            prefs = profile.get("job_search_preferences") or {}
            custom_ba = _dedupe_queries(prefs.get("ba_queries") or [])
            if cs_profile and custom_ba:
                expanded.extend(custom_ba)

            for t in titles:
                for syn in _GERMAN_PORTAL_SYNONYMS.get(str(t).strip().lower(), []):
                    expanded.append(syn)

            if cs_profile:
                expanded.extend(_expand_ba_role_queries(profile, titles, custom_ba, filter_rules))

            # BA accepts every profile title, custom query, and role expansion.
            # An arbitrary cap here silently dropped profile queries.
            return _dedupe_queries(expanded)

        for t in titles:
            for syn in _GERMAN_PORTAL_SYNONYMS.get(str(t).strip().lower(), []):
                expanded.append(syn)

        # Freehire scans its newest feed instead of using query strings.
        return _dedupe_queries(expanded)[:14]

    # Default portal queries
    return titles[:5]
