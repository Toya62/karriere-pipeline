"""Cheap, title-only keyword pre-filter that rejects obvious mismatches without an AI call."""
from __future__ import annotations

import re

from src.core.logger import get_logger

logger = get_logger("ai_prefilter")

# (status, title patterns, summary). Patterns are regexes matched case-insensitively
# against the job TITLE only. Compound words (e.g. 'Teamleiter') are intentionally not
# matched to avoid false positives like 'Seniorenbetreuung'. Edit this list to add or remove rules.
_B = r"(?<![a-zäöüß])"
_E = r"(?![a-zäöüß])"
TITLE_RULES: list[tuple[str, list[str], str]] = [
    (
        "REJECTED_EMPLOYMENT_TYPE",
        [r"werkstudent(?:in)?(?:en)?", r"working\s+student", r"praktikum", r"praktikant(?:in)?(?:nen)?",
         r"intern(?:ship)?s?", r"mini-?job(?:ber)?", r"geringfügig\w*",
         r"master(?:\s*['']?s)?\s*thesis", r"masterarbeit", r"bachelor(?:\s*['']?s)?\s*thesis", r"bachelorarbeit",
         r"abschlussarbeit", r"diplomarbeit", r"post-?doc(?:toral)?\b", r"\bv\.?i\.?e\b", r"trainee\b"],
        "Title indicates a non-full-time/student/internship/thesis/postdoc/VIE role.",
    ),
    (
        "REJECTED_SENIORITY_EXP",
        [r"senior", r"lead", r"team\s*lead(?:er)?\w*", r"principal", r"head\s+of", r"architect", r"leiter(?:in)?"],
        "Title indicates a senior/lead/management-level role.",
    ),
    (
        "REJECTED_OUT_OF_PROFILE_DOMAIN",
        [r"consultant", r"inhouse\s+consultant", r"marketing", r"sales\b", r"recruiter\b",
         r"account\s+manager", r"business\s+analyst", r"controller\b", r"controlling\b", r"buchhalter\b",
         r"finance\b", r"financial\b", r"hr\s+analyst", r"management\s+consult\w*",
         r"java\s+cloud\s+developer", r"pure\s+java", r"\bdotnet\b", r"c#\s+developer",
         r"\bgolang\b", r"\bgo\s+developer\b", r"\bgo\s+backend\b"],
        "Title indicates non-engineering, consulting, marketing, finance, or disjoint tech stack.",
    ),
]

_FULL_TIME_HINT = re.compile(r"\b(vollzeit|full[\s-]?time)\b", re.I)

_COMPILED = [
    (status, re.compile(_B + "(?:" + "|".join(pats) + ")" + _E, re.I), summary)
    for status, pats, summary in TITLE_RULES
]


_STRICT_DE_LANG_RE = re.compile(
    r"(?:"
    r"verhandlungssicher\w*\s+(?:in\s+)?deutsch\w*|"
    r"sehr\s+gute[nrs]?\s+deutsch(?:kenntnisse)?|"
    r"flie(?:ss|ß)end(?:e[nrs]?)?\s+deutsch(?:kenntnisse)?|"
    r"deutsch\w*\s+flie(?:ss|ß)end|"
    r"deutsch\w*(?:(?!englisch|english).){0,40}\b(?:c1|c2|verhandlungssicher|muttersprach\w*)\b"
    r"(?!\s*(?:kenntnisse\s+)?(?:in\s+|im\s+)?(?:englisch|english))|"
    r"\b(?:c1|c2)\b[\s\-\u2013]*(?:niveau\s*)?(?:kenntnisse\s*)?(?:in\s+)?deutsch|"
    r"muttersprachler(?:in)?"
    r")",
    re.I,
)
_ENGLISH_ALT_RE = re.compile(
    r"(?:"
    r"oder\s+englisch|or\s+english|english[- ]first|"
    r"english\s+as\s+an?\s+alternative|working\s+language\s*(?:is\s*)?english|"
    r"englisch\s+als\s+alternative|english\s+(?:is\s+)?sufficient|"
    r"arbeitssprache.{0,20}englisch|"
    r"englisch\s+(?:ist\s+)?(?:die\s+|unsere\s+)?arbeitssprache|"
    r"englisch\s+(?:ist\s+)?(?:ausreichend|reicht|gen\u00fcgt)|"
    r"no\s+german\s+(?:required|needed|necessary)|"
    r"german\s+(?:is\s+)?not\s+(?:required|needed|necessary)|"
    r"german\s+(?:language\s+|skills?\s+)?(?:is\s+|are\s+)?(?:a\s+plus|optional|nice\s+to\s+have)|"
    r"deutsch\s+(?:ist\s+)?nicht\s+(?:erforderlich|notwendig|zwingend|vorausgesetzt)|"
    r"deutsch\w*\s*(?:kenntnisse\s+)?(?:sind\s+)?(?:von\s+vorteil|wünschenswert|hilfreich|optional|nicht\s+zwingend)|"
    r"kein\s+deutsch\s+(?:erforderlich|notwendig|nötig)"
    r")",
    re.I,
)


def prefilter_job(title: str, description: str = "") -> dict | None:
    """Return a rejection result dict if the title or strict language gate matches, else None."""
    title = (title or "").strip()
    if not title:
        return None
    for status, pattern, summary in _COMPILED:
        m = pattern.search(title)
        if not m:
            continue
        if status == "REJECTED_EMPLOYMENT_TYPE" and _FULL_TIME_HINT.search(f"{title} {description or ''}"):
            continue
        logger.debug(f"Prefilter {status}: '{title}' matched '{m.group(0)}'")
        return {
            "status": status,
            "is_approved": False,
            "interview_chance": "LOW",
            "match_score": 0,
            "recommended_doc_language": "GERMAN",
            "decision_summary": f"{summary} (matched '{m.group(0)}' in title)",
        }

    desc = description or ""
    m_lang = _STRICT_DE_LANG_RE.search(desc)
    if m_lang and not _ENGLISH_ALT_RE.search(desc):
        return {
            "status": "REJECTED_LANGUAGE",
            "is_approved": False,
            "interview_chance": "LOW",
            "match_score": 0,
            "recommended_doc_language": "GERMAN",
            "decision_summary": f"Requires German above B2 without English alternative (matched '{m_lang.group(0)}').",
        }
    return None
