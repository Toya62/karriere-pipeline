"""Shared CV template injection helpers.

One place owns header rendering so the AI generation path and the CLI
package path cannot drift: conditional LinkedIn/GitHub links, URL
normalisation, PDF metadata, and the no-hyphenation ATS guard.
"""

import re

# Inserted into every CV preamble. Hyphenation splits compound words at
# line breaks and PDF text extraction then glues them back without the
# hyphen (Container-Umgebungen -> ContainerUmgebungen), which breaks
# exact-match ATS keyword search. Disable it and let lines stretch.
ATS_TEX_GUARD = (
    "\\hyphenpenalty=10000\n"
    "\\exhyphenpenalty=10000\n"
    "\\sloppy\n"
    "\\emergencystretch=3em\n"
    "\\spaceskip=3.8pt plus 1.2pt minus 0pt\\relax\n"
    "\\xspaceskip=3.8pt plus 1.2pt minus 0pt\\relax\n"
)

ARCHETYPE_HEADLINES = {
    "cv_template_backend.tex": "Backend Engineer | Python, FastAPI, APIs",
    "cv_template_data.tex": "Data Engineer | Streaming, ETL, Apache Flink",
    "cv_template_cpp.tex": "C++ Software Engineer | Embedded Linux, Automotive",
    "cv_template_devsecops.tex": "DevOps Engineer | Linux, Docker, CI/CD",
    "cv_template.tex": "Software Engineer",
}


def normalize_profile_url(url: str) -> str:
    """Strip scheme/www/trailing slash so templates can prefix https://."""
    value = str(url or "").strip()
    value = re.sub(r"^https?://", "", value, flags=re.IGNORECASE)
    value = re.sub(r"^www\.", "", value, flags=re.IGNORECASE)
    return value.rstrip("/")


_LATEX_ESCAPE_MAP = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}
_LATEX_ESCAPE_RE = re.compile(r"[\\{}&%$#_~^]")


def _escape_latex(value: str) -> str:
    """Escape plain text for LaTeX in a single pass without double-escaping braces."""
    return _LATEX_ESCAPE_RE.sub(lambda m: _LATEX_ESCAPE_MAP[m.group(0)], str(value or ""))


def inject_contact_links(content: str, linkedin: str, github: str) -> str:
    """Fill LinkedIn/GitHub placeholders, omitting links the user lacks.

    Supports the current {{USER_LINKS_LINE}} placeholder and the legacy
    per-link \\href{https://{{USER_LINKEDIN}}}{{{USER_LINKEDIN}}} form
    used by private templates, including separator cleanup when a link
    is missing.
    """
    linkedin = normalize_profile_url(linkedin)
    github = normalize_profile_url(github)

    if "{{USER_LINKS_LINE}}" in content:
        links = [
            rf"\href{{https://{url}}}{{{_escape_latex(url)}}}"
            for url in (linkedin, github)
            if url
        ]
        line = r" \quad|\quad ".join(links)
        content = content.replace("{{USER_LINKS_LINE}}", line)

    for placeholder, url in (
        ("{{USER_LINKEDIN}}", linkedin),
        ("{{USER_GITHUB}}", github),
    ):
        if placeholder not in content:
            continue
        if url:
            content = content.replace(placeholder, _escape_latex(url))
            continue
        # Remove the whole \href{https://{{...}}}{{{...}}} construct,
        # then any separator or line break it leaves behind.
        href_re = re.compile(
            r"\\href\{https?://" + re.escape(placeholder) + r"\}\{"
            + re.escape(placeholder) + r"\}"
        )
        content = href_re.sub("", content)
        content = content.replace(placeholder, "")

    # Clean separators orphaned by removed links.
    content = re.sub(r"(\\quad\|\s*\\quad\s*){2,}", r"\\quad|\\quad ", content)
    content = re.sub(r"^\s*\\quad\|\s*\\quad\s*", "", content, flags=re.MULTILINE)
    content = re.sub(r"\\quad\|\s*\\quad\s*(\\\\|\n\s*\n)", r"\1", content)
    content = re.sub(r"[ \t]+\\\\", r"\\\\", content)
    return content


def inject_pdf_metadata(content: str, name: str, title: str) -> str:
    """Fill metadata placeholders or add a hypersetup block if absent."""
    content = content.replace("{{PDF_AUTHOR}}", _escape_latex(name))
    content = content.replace("{{PDF_TITLE}}", _escape_latex(title))
    if "pdftitle" in content or not name:
        return content
    setup = (
        "\\hypersetup{pdftitle={"
        + _escape_latex(title or name)
        + "}, pdfauthor={"
        + _escape_latex(name)
        + "}}\n"
    )
    if r"\begin{document}" in content:
        return content.replace(r"\begin{document}", setup + r"\begin{document}", 1)
    return content


def ensure_ats_tex_guard(content: str) -> str:
    """Add the no-hyphenation guard to a CV tex source if missing.

    Idempotent: a source that already carries the spacing guard only
    gains the hyphenation lines, never a second copy of the guard.
    """
    if r"\hyphenpenalty" in content:
        return content
    if r"\begin{document}" not in content:
        return content
    guard = ATS_TEX_GUARD
    if r"\spaceskip" in content:
        guard = "\\hyphenpenalty=10000\n\\exhyphenpenalty=10000\n"
    return content.replace(r"\begin{document}", guard + r"\begin{document}", 1)


# ---------------------------------------------------------------------------
# Target-role headline (ATS visibility)
# ---------------------------------------------------------------------------

# Gender markers used in German job postings: (m/w/d), (w/m/d), (m/f/d), etc.
_GENDER_MARKER_BRACKETED_RE = re.compile(
    r"[\(\[]\s*(?:"
    r"m\s*/\s*[wf]\s*/\s*[dx]"
    r"|w\s*/\s*m\s*/\s*[dx]"
    r"|f\s*/\s*m\s*/\s*[dx]"
    r"|d\s*/\s*m\s*/\s*[dw]"
    r"|m\s*/\s*f\s*/\s*[dx]"
    r"|m\s*/\s*w\s*/\s*x"
    r"|all\s+genders?"
    r"|any\s+gender"
    r"|gn"
    r")\s*[\)\]]",
    re.IGNORECASE,
)
_TRAILING_GENDER_RE = re.compile(
    r"(?:\s*[-–—|/,]\s*|\s+)(?:m|w|f|d|x)\s*/\s*(?:[mwfdx]\s*/\s*)*[mwfdx]\.?\s*$",
    re.IGNORECASE,
)
_GENDER_STAR_SUFFIX_RE = re.compile(r"(?<=[A-Za-zÄÖÜäöüß])(?:\*|:|_)in\b", re.IGNORECASE)

# Trailing location / work-mode suffixes that job boards append to titles:
# "Senior DevOps Engineer | Berlin", "Cloud Engineer - 100% Remote",
# "Cloud Engineer (Hybrid)". Only stripped at the end of the title.
_LOCATION_SUFFIX_WORDS = frozenset({
    "berlin", "hamburg", "münchen", "muenchen", "munich", "köln", "koeln", "cologne",
    "frankfurt", "frankfurt am main", "stuttgart", "düsseldorf", "duesseldorf", "dortmund",
    "essen", "leipzig", "bremen", "dresden", "hannover", "hanover", "nürnberg", "nuernberg",
    "nuremberg", "duisburg", "bochum", "wuppertal", "bielefeld", "bonn", "münster",
    "muenster", "karlsruhe", "mannheim", "augsburg", "wiesbaden", "aachen", "kiel",
    "freiburg", "erfurt", "magdeburg", "rostock", "potsdam", "saarbrücken", "saarbruecken",
    "jena", "ulm", "heidelberg", "regensburg", "würzburg", "wuerzburg", "ingolstadt",
    "braunschweig", "chemnitz", "halle", "mainz", "lübeck", "luebeck", "krefeld",
    "oberhausen", "gelsenkirchen", "hagen", "kassel", "hamm", "mönchengladbach",
    "oldenburg", "osnabrück", "osnabrueck", "leverkusen", "solingen", "darmstadt",
    "herne", "neuss", "pforzheim", "vienna", "wien", "zurich", "zürich", "basel", "bern",
    "geneva", "genf", "london", "paris", "amsterdam", "rotterdam", "brussels", "brüssel",
    "luxembourg", "luxemburg", "madrid", "barcelona", "lisbon", "lissabon", "rome", "rom",
    "milan", "mailand", "warsaw", "warschau", "prague", "prag", "budapest", "stockholm",
    "oslo", "copenhagen", "kopenhagen", "helsinki", "dublin", "tallinn", "riga", "vilnius",
    "new york", "san francisco", "boston", "chicago", "seattle", "austin", "toronto",
    "vancouver", "singapore", "bangalore", "bengaluru", "pune", "hyderabad", "chennai",
    "delhi", "mumbai",
    "germany", "deutschland", "austria", "österreich", "oesterreich", "switzerland",
    "schweiz", "suisse", "netherlands", "niederlande", "france", "frankreich", "uk",
    "united kingdom", "usa", "united states", "poland", "polen", "czech republic",
    "tschechien", "spain", "spanien", "italy", "italien", "portugal", "sweden", "schweden",
    "denmark", "dänemark", "daenemark", "norway", "norwegen", "finland", "finnland",
    "europe", "europa", "emea", "dach", "eu",
})

_WORK_MODE = (
    r"(?:\d{1,3}\s*%\s*)?(?:remote|hybrid|on[- ]?site|vor\s+ort|home[- ]?office|homeoffice|"
    r"mobile\s+office|mobiles\s+arbeiten|full[- ]?remote|fully\s+remote)"
)
_WORK_MODE_RE = re.compile(
    rf"{_WORK_MODE}(?:\s*(?:/|&|\+|-|,)\s*{_WORK_MODE})*",
    re.IGNORECASE,
)
_TRAILING_BRACKET_RE = re.compile(r"\s*[\(\[]([^()\[\]]+)[\)\]]\s*$")
_TRAILING_SUFFIX_SEP_RE = re.compile(r"\s+[-–—]\s+|\s*\|\s*|\s*,\s*|\s+/\s+")


def _is_work_mode(text: str) -> bool:
    return bool(_WORK_MODE_RE.fullmatch(text.strip()))


def _is_location_like_suffix(text: str) -> bool:
    """True when a trailing title segment is a city/country or work mode."""
    tail = re.sub(r"\s+", " ", text).strip(" \t-–—|/,;:")
    if not tail:
        return True
    match = _TRAILING_BRACKET_RE.search(tail)
    if match and (
        _is_work_mode(match.group(1)) or _is_location_like_suffix(match.group(1))
    ):
        return _is_location_like_suffix(tail[: match.start()])
    if _is_work_mode(tail):
        return True
    for part in [p.strip(" \t.,;") for p in tail.split(",")]:
        low = part.casefold()
        if not low or _is_work_mode(part):
            continue
        if low in _LOCATION_SUFFIX_WORDS:
            continue
        if all(
            tok in _LOCATION_SUFFIX_WORDS or re.fullmatch(r"\d{4,5}", tok)
            for tok in low.split()
        ):
            continue
        return False
    return True


def _strip_trailing_location_suffixes(text: str) -> str:
    """Strip trailing location/work-mode suffixes, e.g. '| Berlin', '- 100% Remote'."""
    while text:
        match = _TRAILING_BRACKET_RE.search(text)
        if match and (
            _is_work_mode(match.group(1)) or _is_location_like_suffix(match.group(1))
        ):
            text = text[: match.start()].rstrip(" \t-–—|/,;:")
            continue
        separators = list(_TRAILING_SUFFIX_SEP_RE.finditer(text))
        if separators:
            last = separators[-1]
            if _is_location_like_suffix(text[last.end():]):
                text = text[: last.start()].rstrip(" \t-–—|/,;:")
                continue
        break
    return text

# Requisition codes and internal posting IDs: REQ-12345, JR-123, R-1234, (ID 1234).
_INTERNAL_CODE_BRACKETED_RE = re.compile(
    r"[\(\[]\s*(?:(?:req|ref|id|job|jr|code|pos|vac)[\s.:#_-]*)?"
    r"(?:[A-Za-z]{0,6}[-_# ]?)?\d{2,}\s*[\)\]]",
    re.IGNORECASE,
)
_INTERNAL_CODE_PREFIX_RE = re.compile(
    r"\b(?:req|ref|job|jr|code|pos|vac)[\s._-]*[A-Za-z0-9-]*\d[A-Za-z0-9-]*\b",
    re.IGNORECASE,
)
_INTERNAL_CODE_TOKEN_RE = re.compile(r"\b[A-Z]{2,6}[-_]?\d{2,}\b|\b\d{4,}\b")

# Common tech words keep their real casing when an ALL-CAPS title is title-cased.
_HEADLINE_CASING = {
    r"\bDevops\b": "DevOps",
    r"\bDevsecops\b": "DevSecOps",
    r"\bAws\b": "AWS",
    r"\bGcp\b": "GCP",
    r"\bApi\b": "API",
    r"\bApis\b": "APIs",
    r"\bRest\b": "REST",
    r"\bGraphql\b": "GraphQL",
    r"\bFastapi\b": "FastAPI",
    r"\bNosql\b": "NoSQL",
    r"\bPostgresql\b": "PostgreSQL",
    r"\bMysql\b": "MySQL",
    r"\bMongodb\b": "MongoDB",
    r"\bGithub\b": "GitHub",
    r"\bGitlab\b": "GitLab",
    r"\bCi/Cd\b": "CI/CD",
    r"\bSre\b": "SRE",
    r"\bK8s\b": "K8s",
    r"\bCmake\b": "CMake",
    r"\bPyflink\b": "PyFlink",
    r"\bJavascript\b": "JavaScript",
    r"\bTypescript\b": "TypeScript",
    r"\bNode\.Js\b": "Node.js",
    r"\bVue\.Js\b": "Vue.js",
    r"\bIt\b": "IT",
    r"\bQa\b": "QA",
    r"\bUi\b": "UI",
    r"\bUx\b": "UX",
    r"\bMl\b": "ML",
    r"\bAi\b": "AI",
    r"\bLlm\b": "LLM",
    r"\bRag\b": "RAG",
    r"\bNlp\b": "NLP",
    r"\bEtl\b": "ETL",
    r"\bElt\b": "ELT",
    r"\bOwasp\b": "OWASP",
    r"\bSiem\b": "SIEM",
    r"\bElk\b": "ELK",
    r"\bSql\b": "SQL",
    r"\bSap\b": "SAP",
    r"\bAbap\b": "ABAP",
    r"\bPhp\b": "PHP",
    r"\bRos2?\b": "ROS",
    r"\bEcu\b": "ECU",
    r"\bDtc\b": "DTC",
    r"\bCan\b": "CAN",
    r"\bSps\b": "SPS",
    r"\bPlc\b": "PLC",
    r"\b\.Net\b": ".NET",
}


def _strip_gender_markers(text: str) -> str:
    """Remove (m/w/d)-style markers and German *in/:in suffixes."""
    text = _GENDER_MARKER_BRACKETED_RE.sub(" ", text)
    text = _TRAILING_GENDER_RE.sub(" ", text)
    text = _GENDER_STAR_SUFFIX_RE.sub("", text)
    text = re.sub(r"\(\s*in\s*\)\s*$", "", text, flags=re.IGNORECASE)
    return text


def _title_case_all_caps_title(text: str) -> str:
    """Title-case an ALL-CAPS job title and restore real tech word casing."""
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 2 or text != text.upper():
        return text
    text = text.title()
    for pattern, replacement in _HEADLINE_CASING.items():
        text = re.sub(pattern, replacement, text)
    return text


def clean_job_title_for_headline(position: str | None) -> str:
    """Return a clean target-role headline from a posting title, or '' if junk.

    Removes gender markers, internal requisition codes, URLs and e-mail
    addresses; title-cases ALL-CAPS titles; never adds seniority or other
    words the posting did not contain.
    """
    text = re.sub(r"\s+", " ", str(position or "")).strip()
    if not text:
        return ""
    text = re.sub(r"^(?:job\s*title|position|role)\s*[:\-]\s*", "", text, flags=re.IGNORECASE)
    text = _strip_gender_markers(text)
    text = _INTERNAL_CODE_BRACKETED_RE.sub(" ", text)
    text = _INTERNAL_CODE_PREFIX_RE.sub(" ", text)
    text = _INTERNAL_CODE_TOKEN_RE.sub(" ", text)
    text = re.sub(r"(?:https?://|www\.)\S+|\S+@\S+", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"^[\s\-–—|/:,;]+|[\s\-–—|/:,;]+$", "", text)
    text = re.sub(r"(?:\s*[-–—|/:]\s*){2,}", " - ", text).strip()
    text = _strip_trailing_location_suffixes(text)
    text = re.sub(r"^[\s\-–—|/:,;]+|[\s\-–—|/:,;]+$", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(re.findall(r"[A-Za-zÀ-ÿ]{2,}", text)) == 0:
        return ""
    text = _title_case_all_caps_title(text)
    if len(text) > 90 or len(text.split()) > 14 or any(ch in text for ch in "\n\r{}"):
        return ""
    alpha = sum(1 for c in text if c.isalpha())
    if alpha < 3 or alpha / max(1, len(text)) < 0.35:
        return ""
    return text


def resolve_cv_headline(
    position: str | None,
    fallback_headline: str = "Software Engineer",
) -> tuple[str, str]:
    """Resolve the CV headline and its source: exact posting title or fallback."""
    clean = clean_job_title_for_headline(position)
    if clean:
        return clean, "job_title"
    fallback = re.sub(r"\s+", " ", _strip_gender_markers(str(fallback_headline or ""))).strip()
    fallback = re.sub(r"^[\s\-–—|/:,;]+|[\s\-–—|/:,;]+$", "", fallback).strip()
    return (fallback or "Software Engineer"), "fallback"


def ensure_cv_headline(content: str, headline: str) -> str:
    """Deterministically set the header target-role headline, leaving work history as is.

    The header headline is the line directly below the candidate name. Only
    that line is replaced; past job titles in work history are never touched.
    """
    if not content or not headline:
        return content
    escaped = _escape_latex(headline)
    if "{{USER_HEADLINE}}" in content:
        return content.replace("{{USER_HEADLINE}}", escaped)
    lines = content.splitlines(keepends=True)
    for idx, line in enumerate(lines):
        if r"\LARGE\bfseries" not in line:
            continue
        j = idx + 1
        while j < len(lines) and not lines[j].strip():
            j += 1
        if j < len(lines) and r"\large" in lines[j]:
            indent = lines[j][: len(lines[j]) - len(lines[j].lstrip())]
            ending = "\n" if lines[j].endswith("\n") else ""
            lines[j] = indent + r"{\large " + escaped + r"}\\[4pt]" + ending
        break
    return "".join(lines)


# ---------------------------------------------------------------------------
# Date format: one Month Year format everywhere in generated CVs
# ---------------------------------------------------------------------------

MONTH_ABBREVIATIONS = {
    "de": ("Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"),
    "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
}

_MONTH_ALIASES = {
    "jan": 1, "january": 1, "januar": 1,
    "feb": 2, "february": 2, "februar": 2,
    "mar": 3, "march": 3, "mär": 3, "märz": 3, "maerz": 3, "mrz": 3,
    "apr": 4, "april": 4,
    "may": 5, "mai": 5,
    "jun": 6, "june": 6, "juni": 6,
    "jul": 7, "july": 7, "juli": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "okt": 10, "oktober": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12, "dez": 12, "dezember": 12,
}

_MONTH_ALT = "|".join(sorted((re.escape(k) for k in _MONTH_ALIASES), key=len, reverse=True))
_MONTH_YEAR_NAME_RE = re.compile(
    r"(?i)\b(?P<month>" + _MONTH_ALT + r")\.?\s+"
    r"(?:(?P<ap>['’])\s*(?P<yy>\d{2})|(?P<year>(?:19|20)\d{2}))\b"
)
_ISO_YEAR_MONTH_RE = re.compile(r"(?<![\d./-])((?:19|20)\d{2})[-/](0[1-9]|1[0-2])(?![\d./-])")
_SLASH_MONTH_YEAR_RE = re.compile(r"(?<![\d./-])(0[1-9]|1[0-2])/((?:19|20)\d{2})(?![\d./-])")
_DOT_MONTH_YEAR_RE = re.compile(r"(?<![\d./-])(0[1-9]|1[0-2])\.((?:19|20)\d{2})(?![\d.])")
_DOT_FULL_DATE_RE = re.compile(r"(?<![\d.])(\d{1,2}\.\d{1,2}\.(?:19|20)\d{2})\b")
_DOB_PROTECT_RE = re.compile(r"(?i)\b(Geb\.|Geboren|Born)\s*\d{1,2}\.\d{1,2}\.\d{4}")
_VERSION_PROTECT_RE = re.compile(
    r"(?i)\b(?:version|ver\.?|release|build|stand)\s*[:#]?\s*v?\d+(?:\.\d+)+|\bv\d+(?:\.\d+)+"
)
_VERSION_PREFIX_RE = re.compile(
    r"(?i)(?:\bversion|\bver\.?|\brelease|\bbuild|\bstand|\bv)\s*[:#]?[vV]?\s*$"
)
_ISO_FULL_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_DATE_DASH = "--"


def _month_lang(language: str) -> str:
    return "en" if str(language or "").lower().startswith("en") else "de"


def format_cv_month_year(month: int, year: int, language: str = "de") -> str:
    """Format month/year as localised short Month Year (Jan 2020 / Mär 2020)."""
    months = MONTH_ABBREVIATIONS[_month_lang(language)]
    if 1 <= int(month) <= 12:
        return f"{months[int(month) - 1]} {int(year)}"
    return f"{months[0]} {int(year)}"


def normalize_cv_dates(tex: str, language: str = "de") -> str:
    """Rewrite every CV date to the single Month Year format.

    Converts 2020-01, 01/2020, 01.2020, January '20, Januar 2020 and full
    month names to localised short Month Year (Jan 2020 / Mär 2020).
    The protected date of birth line (Geb. / Born DD.MM.YYYY) stays as is.
    """
    if not tex:
        return tex
    lang = _month_lang(language)
    protected: list[str] = []

    def _protect(match: re.Match) -> str:
        protected.append(match.group(0))
        return f"@@ATS_KEEP_{len(protected) - 1}@@"

    text = _DOB_PROTECT_RE.sub(_protect, tex)
    # Version numbers such as "Version 10.2021" are not dates.
    text = _VERSION_PROTECT_RE.sub(_protect, text)

    def _repl_iso(m: re.Match) -> str:
        return format_cv_month_year(int(m.group(2)), int(m.group(1)), lang)

    def _repl_slash(m: re.Match) -> str:
        return format_cv_month_year(int(m.group(1)), int(m.group(2)), lang)

    def _repl_dot(m: re.Match) -> str:
        return format_cv_month_year(int(m.group(1)), int(m.group(2)), lang)

    def _repl_name(m: re.Match) -> str:
        month = _MONTH_ALIASES.get(m.group("month").lower())
        if not month:
            return m.group(0)
        if m.group("yy"):
            yy = int(m.group("yy"))
            year = 1900 + yy if yy >= 70 else 2000 + yy
        else:
            year = int(m.group("year"))
        return format_cv_month_year(month, year, lang)

    text = _ISO_YEAR_MONTH_RE.sub(_repl_iso, text)
    text = _SLASH_MONTH_YEAR_RE.sub(_repl_slash, text)
    text = _DOT_MONTH_YEAR_RE.sub(_repl_dot, text)
    text = _MONTH_YEAR_NAME_RE.sub(_repl_name, text)

    for idx, value in enumerate(protected):
        text = text.replace(f"@@ATS_KEEP_{idx}@@", value)
    return text


def find_nonconforming_dates(text: str, language: str = "de") -> list[str]:
    """Return date tokens that are not in the localised short Month Year format.

    DD.MM.YYYY is allowed only directly after Geb. / Geboren / Born (date of
    birth, kept in the header by decision). Everything else is mixed format.
    """
    if not text:
        return []
    lang = _month_lang(language)
    allowed_months = {m.casefold() for m in MONTH_ABBREVIATIONS[lang]}
    found: list[str] = []

    def _add(token: str) -> None:
        token = token.strip()
        if token and token not in found:
            found.append(token)

    def _in_version_context(match_start: int) -> bool:
        return bool(_VERSION_PREFIX_RE.search(text[max(0, match_start - 24):match_start]))

    for regex in (_DOT_MONTH_YEAR_RE, _SLASH_MONTH_YEAR_RE, _ISO_YEAR_MONTH_RE, _ISO_FULL_DATE_RE):
        for m in regex.finditer(text):
            if not _in_version_context(m.start()):
                _add(m.group(0))

    for m in _DOT_FULL_DATE_RE.finditer(text):
        if _in_version_context(m.start()):
            continue
        prefix = text[max(0, m.start() - 16):m.start()]
        if not re.search(r"(?:Geb\.|Geboren|Born)\s*$", prefix, flags=re.IGNORECASE):
            _add(m.group(0))

    for m in _MONTH_YEAR_NAME_RE.finditer(text):
        month_token = m.group("month").casefold()
        if m.group("yy") or month_token not in allowed_months:
            _add(m.group(0))

    return found


# ---------------------------------------------------------------------------
# Layout guardrails: single column, no tables/graphics/icons/hidden text
# ---------------------------------------------------------------------------

_LAYOUT_VIOLATION_PATTERNS = (
    ("table layout", re.compile(r"\\begin\{[^}]*(?:tabular|longtable|tabu|array)[^}]*\}|\\begin\{tabular\*?\}", re.IGNORECASE)),
    ("multi-column layout", re.compile(r"\\begin\{multicols?\*?\}|\\twocolumn\b|\\begin\{minipage\}|\\begin\{multicol\}", re.IGNORECASE)),
    (
        "graphics or icons",
        re.compile(
            r"\\includegraphics|\\begin\{tikzpicture\}|\\begin\{picture\}"
            r"|\\fontawesome|\\usepackage(?:\[[^\]]*\])?\{fontawesome\d*\}"
            r"|\\fa(?:Icon|Cloud|Phone|Envelope|Home|User|Github|Linkedin|MapMarker|Globe|Code|Briefcase|GraduationCap|Calendar|Check|Star|Circle|Square|Arrow)\b"
            r"|\\icon\b",
            re.IGNORECASE,
        ),
    ),
    (
        "white or hidden text",
        re.compile(
            r"\\(?:textcolor|color)\s*\{\s*white\s*\}|\\colorbox\s*\{\s*white\s*\}"
            r"|\\phantom\b|\\hphantom\b|\\vphantom\b"
            r"|\\fontsize\s*\{\s*0(?:\.0+)?\s*(?:pt)?\s*\}"
            r"|\\begin\{comment\}|\\iffalse\b|\\catcode",
            re.IGNORECASE,
        ),
    ),
    ("right-aligned dates", re.compile(r"\\hfill\b")),
    (
        "page header/footer",
        re.compile(r"\\usepackage(?:\[[^\]]*\])?\{fancyhdr\}|\\pagestyle\s*\{fancy\}|\\thispagestyle\s*\{fancy\}", re.IGNORECASE),
    ),
)


def _strip_latex_comments(tex: str) -> str:
    """Remove unescaped %... comments line by line without disturbing \\%."""
    cleaned_lines: list[str] = []
    for line in (tex or "").splitlines():
        if line.lstrip().startswith("%"):
            continue
        cleaned_lines.append(re.sub(r"(?<!\\)%.*$", "", line))
    return "\n".join(cleaned_lines)


def find_layout_violations(tex: str) -> list[str]:
    """Return layout/visibility hazards in CV LaTeX source (empty = clean)."""
    scannable = _strip_latex_comments(tex)
    violations: list[str] = []
    for label, pattern in _LAYOUT_VIOLATION_PATTERNS:
        match = pattern.search(scannable)
        if match:
            violations.append(f"{label}: {match.group(0).strip()[:48]!r}")
    return violations


# ---------------------------------------------------------------------------
# De-slop sanitization & cover-letter cliché detection
# ---------------------------------------------------------------------------

_INVISIBLE_UNICODE_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
_PROSE_EM_DASH_RE = re.compile(r"\s*\u2014\s*")
_BANNED_COVER_OPENINGS = (
    "mit großem interesse",
    "i am writing to express",
    "hiermit bewerbe ich mich",
    "i would like to apply for",
    "sehr geehrte damen und herren, ich bewerbe mich hiermit",
)
_SLOP_BODY_RE = re.compile(
    r"\b("
    r"delve|tapestry|testament|elevate|empower|harness|unlock|streamline|revolutionize|"
    r"leverage|embark|seamless|seamlessly|pivotal|paramount|multifaceted|cutting-edge|"
    r"meticulous|transformative|ever-evolving|vibrant|myriad|synergy|paradigm|"
    r"passionate|thrilled|proven track record|results-driven|detail-oriented|team player|"
    r"hit the ground running|"
    r"leidenschaftlich|nahtlos|ganzheitlich|zukunftsorientiert|synergien|"
    r"stets bestrebt|mit begeisterung|überzeugender leistungsnachweis"
    r")\b",
    re.IGNORECASE,
)


def deslop_latex_text(tex: str) -> str:
    """Strip invisible AI watermarks, ellipsis glyphs, NBSP, curly apostrophes, and prose em-dashes.

    Preserves German quotation marks („...“) and LaTeX structural commands.
    """
    if not tex:
        return tex
    out = _INVISIBLE_UNICODE_RE.sub("", tex)
    out = out.replace("\u00a0", " ")
    out = out.replace("\u2026", "...")
    out = out.replace("\u2018", "'").replace("\u2019", "'")
    # Preserve German „...“ quotation pairs; only straighten standalone English curly quotes.
    if "\u201e" not in out:
        out = out.replace("\u201c", '"').replace("\u201d", '"')
    out = _PROSE_EM_DASH_RE.sub(" - ", out)
    # Fix common German ß corruption in cover letters.
    out = out.replace("GrüSSen", "Grüßen").replace("groSSem", "großem")
    return out


def find_cover_slop_issues(tex: str) -> list[str]:
    """Return banned opening phrases, ß corruptions, or AI-slop terms in cover letter LaTeX."""
    scannable = _strip_latex_comments(tex)
    # Ignore locked thesis title containing "seamless".
    scannable_filtered = re.sub(
        r"a\s+seamless\s+mapping\s+of\s+stream\s+processing",
        "",
        scannable,
        flags=re.IGNORECASE,
    )
    low_raw = scannable_filtered.lower()
    low = scannable_filtered.casefold()
    issues: list[str] = []
    for phrase in _BANNED_COVER_OPENINGS:
        if phrase.casefold() in low:
            issues.append(f"banned opening: {phrase!r}")
    if "grüssen" in low_raw or "grüss" in low_raw:
        issues.append("german spelling: use 'Grüßen' (ß), not 'SS/ss'")
    slop_hits = sorted({m.group(0).lower() for m in _SLOP_BODY_RE.finditer(scannable_filtered)})
    if slop_hits:
        issues.append("ai-slop terms: " + ", ".join(slop_hits[:8]))
    return issues
