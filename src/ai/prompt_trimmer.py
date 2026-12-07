"""
src/ai/prompt_trimmer.py — Strip legal/EEO/privacy boilerplate and cap description length
while preserving Requirements / Qualifications / Tasks sections for LLM prompts.
"""

import re

_BOILERPLATE_HEADING_RE = re.compile(
    r"(?:^|\n)\s*(?:#{1,4}\s*)?(?:"
    r"equal\s+opportunity(?:\s+employer)?|"
    r"diversity\s*(?:&|and)\s*inclusion|"
    r"datenschutz(?:hinweise)?|"
    r"privacy\s+(?:notice|policy)|"
    r"what\s+we\s+offer|our\s+benefits|deine\s+benefits|wir\s+bieten|"
    r"about\s+the\s+company|über\s+uns"
    r")\s*:?\s*\n",
    re.I,
)

_PRIORITY_HEADING_RE = re.compile(
    r"(?:^|\n)\s*(?:#{1,4}\s*)?(?:"
    r"ihr\s+profil|dein\s+profil|anforderungen|qualifikationen|"
    r"requirements|qualifications|your\s+profile|must\s+have|"
    r"what\s+you\s+bring|skills|tasks|aufgaben|responsibilities"
    r")\b",
    re.I,
)


def trim_job_description(text: str, max_chars: int = 3000) -> str:
    """Trim noisy boilerplate and enforce `max_chars` while prioritizing requirements."""
    if not text:
        return ""
    cleaned = re.sub(r"\n{3,}", "\n\n", str(text).strip())

    # Drop trailing boilerplate blocks when high-signal text already precedes them
    m_bp = _BOILERPLATE_HEADING_RE.search(cleaned)
    if m_bp and m_bp.start() > 200:
        cleaned = cleaned[: m_bp.start()].rstrip()

    if len(cleaned) <= max_chars:
        return cleaned

    m_req = _PRIORITY_HEADING_RE.search(cleaned)
    if m_req and m_req.start() > 400:
        # Keep brief context header + full requirements slice
        head_budget = min(500, max_chars // 4)
        req_slice = cleaned[m_req.start() :]
        combined = cleaned[:head_budget].rstrip() + "\n...\n" + req_slice
        return combined[:max_chars].rstrip()

    return cleaned[:max_chars].rstrip()
