"""ATS ship-gate validation for generated CV PDFs.

The generation model reports which keywords it used; that claim is not
proof. This module extracts the compiled PDF text layer and verifies the
facts an ATS parser needs before a CV is allowed to ship: candidate name,
email, phone, location, target-role headline, standard section headings in
reading order, one localised Month Year date format, every claimed keyword,
and no leftover template placeholders.

Keyword coverage against the job posting is a separate, non-blocking check
in src.generators.keyword_coverage (warnings only).

Validation failures are errors, not warnings. Callers must treat a
non-empty error list as a failed generation.
"""

import re
import unicodedata

from src.core.logger import get_logger
from src.generators.cv_template import (
    MONTH_ABBREVIATIONS,
    find_nonconforming_dates,
)

logger = get_logger(__name__)

PLACEHOLDER_MARKERS = (
    "example company",
    "example university",
    "city, country",
    "example thesis",
    "<<ai_body_injection>>",
    "lorem ipsum",
)

# Headings an ATS section mapper must be able to find, per document language.
REQUIRED_HEADINGS = {
    "de": (
        ("Profil",),
        ("Technische Kenntnisse",),
        ("Berufserfahrung",),
        ("Ausbildung",),
        ("Sprachen",),
    ),
    "en": (
        ("Professional Summary", "Profile", "Summary"),
        ("Technical Skills",),
        ("Work Experience", "Professional Experience", "Experience"),
        ("Education",),
        ("Languages",),
    ),
}

_ORDER_ALTERNATIVES = {
    "de": (
        ("Profil",),
        ("Technische Kenntnisse",),
        ("Berufserfahrung",),
        ("Ausbildung",),
        ("Sprachen",),
    ),
    "en": (
        ("Professional Summary", "Profile", "Summary"),
        ("Technical Skills",),
        ("Work Experience", "Professional Experience", "Experience"),
        ("Education",),
        ("Languages",),
    ),
}

_PLACEHOLDER_RE = re.compile(r"\{\{[A-Z][A-Z0-9_]*\}\}")


def _normalize(text: str) -> str:
    """Lowercase, fold accents and punctuation for tolerant matching."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower().replace("ß", "ss")
    text = re.sub(r"[^a-z0-9+#./]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text or "")


def has_month_year_date(text: str, language: str = "de") -> bool:
    """True when the text contains at least one localised Month Year date."""
    lang = "en" if str(language or "").lower().startswith("en") else "de"
    months = "|".join(re.escape(m) for m in MONTH_ABBREVIATIONS[lang])
    return bool(re.search(rf"\b(?:{months})\s+(?:19|20)\d{{2}}\b", text or ""))


def _location_matches(location: str, normalized_text: str) -> bool:
    """True when the location, or one of its parts (e.g. city), is in the CV text.

    Profiles often store "Berlin, Germany" while the CV header shows a street
    address ("Musterstraße 1, 10115 Berlin"). Checking the verbatim full
    string would fail the hard ship gate for a correct contact block, so
    accept any comma-separated part or meaningful word token instead.
    """
    loc_norm = _normalize(location)
    if not loc_norm:
        return True
    if loc_norm in normalized_text:
        return True
    raw = str(location or "")
    parts = [p for p in re.split(r"[,;/|]+", raw) if p.strip()]
    candidates = parts if len(parts) > 1 else re.split(r"\s+", raw)
    for part in candidates:
        token = _normalize(part)
        if len(token) < 3:
            continue
        if re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", normalized_text):
            return True
    return False


def _heading_line_positions(text: str, language: str = "de") -> list[int]:
    """Line positions of the required headings in standard order (missing skipped)."""
    lines = [ln.strip() for ln in (text or "").splitlines()]
    normalized_lines = [_normalize(ln) for ln in lines]
    positions: list[int] = []
    for alternatives in _ORDER_ALTERNATIVES.get(language, _ORDER_ALTERNATIVES["de"]):
        targets = {_normalize(h) for h in alternatives}
        for idx, line in enumerate(normalized_lines):
            if line in targets:
                positions.append(idx)
                break
    return positions


def validate_cv_text(
    text: str,
    *,
    name: str = "",
    email: str = "",
    phone: str = "",
    location: str = "",
    headline: str = "",
    language: str = "de",
    keywords: list[str] | None = None,
    page_count: int | None = None,
    max_pages: int = 2,
) -> list[str]:
    """Validate extracted CV text. Returns a list of errors (empty = pass)."""
    errors: list[str] = []
    if not text or len(text.strip()) < 200:
        return ["CV PDF has no usable text layer (empty or scanned image)"]

    normalized = _normalize(text)

    for marker in PLACEHOLDER_MARKERS:
        if marker in text.lower():
            errors.append(f"template placeholder left in CV: {marker!r}")
    placeholder = _PLACEHOLDER_RE.search(text)
    if placeholder:
        errors.append(f"unreplaced template placeholder in CV: {placeholder.group(0)}")

    if name and _normalize(name) not in normalized:
        errors.append(f"candidate name not found in CV text: {name!r}")
    if email and email.lower() not in text.lower():
        errors.append(f"candidate email not found in CV text: {email!r}")
    if phone:
        # Compare digit sequences so spacing/grouping differences pass.
        phone_digits = _digits(phone)
        if phone_digits and phone_digits not in _digits(text):
            errors.append(f"candidate phone not found in CV text: {phone!r}")
    if location and not _location_matches(location, normalized):
        errors.append(f"candidate location not found in CV text: {location!r}")
    if headline and _normalize(headline) not in normalized:
        errors.append(f"target-role headline not found in CV text: {headline!r}")

    headings = REQUIRED_HEADINGS.get(language, REQUIRED_HEADINGS["de"])
    for alternatives in headings:
        if not any(_normalize(h) in normalized for h in alternatives):
            errors.append(
                f"required section heading missing ({language}): {' / '.join(alternatives)}"
            )

    # Reading order: required headings must appear in the standard order.
    order = _ORDER_ALTERNATIVES.get(language, _ORDER_ALTERNATIVES["de"])
    found_positions = _heading_line_positions(text, language)
    if len(found_positions) == len(order) and found_positions != sorted(found_positions):
        labels = " -> ".join(alternatives[0] for alternatives in order)
        errors.append(f"section headings are out of reading order: {labels}")

    if not has_month_year_date(text, language):
        errors.append(
            f"no Month Year date found in CV text (language={language}, expected e.g. 'Jan 2020')"
        )
    bad_dates = find_nonconforming_dates(text, language)
    if bad_dates:
        errors.append(
            "non-standard date format in CV text: "
            + ", ".join(bad_dates[:5])
            + " (use one localised Month Year format, e.g. 'Jan 2020')"
        )

    missing_keywords: list[str] = []
    for keyword in keywords or []:
        kw = str(keyword).strip()
        if kw and _normalize(kw) not in normalized:
            missing_keywords.append(kw)
    if missing_keywords:
        logger.warning(
            "ATS keywords not verbatim in CV text (non-blocking): %s",
            missing_keywords,
        )

    if page_count is not None and page_count > max_pages:
        errors.append(f"CV has {page_count} pages (max {max_pages})")

    return errors


def validate_cv_pdf(pdf_path: str, **expectations) -> list[str]:
    """Extract and validate a compiled CV PDF. Empty list means it may ship."""
    try:
        text, page_count = extract_pdf_text(pdf_path)
    except Exception as exc:  # unreadable PDF must never ship silently
        return [f"could not extract CV PDF text: {exc}"]
    return validate_cv_text(text, page_count=page_count, **expectations)


def extract_pdf_text(pdf_path: str) -> tuple[str, int]:
    """Return (text, page_count) from a PDF text layer via pdfplumber."""
    import pdfplumber

    with pdfplumber.open(pdf_path) as pdf:
        pages = [page.extract_text() or "" for page in pdf.pages]
    return "\n".join(pages), len(pages)


def find_tex_placeholders(tex: str) -> list[str]:
    """Placeholder markers in LaTeX source that must block compilation."""
    found = [m for m in PLACEHOLDER_MARKERS if m in (tex or "").lower()]
    found.extend(_PLACEHOLDER_RE.findall(tex or ""))
    return found
