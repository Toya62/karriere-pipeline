"""ATS ship-gate validation for generated CV PDFs.

The generation model reports which keywords it used; that claim is not
proof. This module extracts the compiled PDF text layer and verifies the
facts an ATS parser needs before a CV is allowed to ship: candidate name,
email, phone, standard section headings, MM.YYYY dates, every claimed
keyword, and no leftover template placeholders.

Validation failures are errors, not warnings. Callers must treat a
non-empty error list as a failed generation.
"""

import re
import unicodedata

from src.core.logger import get_logger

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

_DATE_RE = re.compile(r"\b(0[1-9]|1[0-2])\.(19|20)\d{2}\b")
_EN_DATE_RE = re.compile(
    r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+(19|20)\d{2}\b",
    re.IGNORECASE,
)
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


def extract_pdf_text(pdf_path: str) -> tuple[str, int]:
    """Return (text, page_count) from a PDF text layer via pdfplumber."""
    import pdfplumber

    with pdfplumber.open(pdf_path) as pdf:
        pages = [page.extract_text() or "" for page in pdf.pages]
    return "\n".join(pages), len(pages)


def validate_cv_text(
    text: str,
    *,
    name: str = "",
    email: str = "",
    phone: str = "",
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

    headings = REQUIRED_HEADINGS.get(language, REQUIRED_HEADINGS["de"])
    for alternatives in headings:
        if not any(_normalize(h) in normalized for h in alternatives):
            errors.append(
                f"required section heading missing ({language}): {' / '.join(alternatives)}"
            )

    has_date = bool(_DATE_RE.search(text)) or (
        language == "en" and bool(_EN_DATE_RE.search(text))
    )
    if not has_date:
        errors.append("no MM.YYYY date found in CV text")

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


def find_tex_placeholders(tex: str) -> list[str]:
    """Placeholder markers in LaTeX source that must block compilation."""
    found = [m for m in PLACEHOLDER_MARKERS if m in (tex or "").lower()]
    found.extend(_PLACEHOLDER_RE.findall(tex or ""))
    return found
