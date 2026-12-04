"""
src/dashboard/lookup_service.py — Tenant-scoped document & ATS slug lookup helpers.
"""

import os
import re
import urllib.parse

_ATS_SLUG_RE = re.compile(
    r"(?:boards\.greenhouse\.io|jobs\.lever\.co|jobs\.ashbyhq\.com|jobs\.smartrecruiters\.com|apply\.workable\.com)/([a-z0-9_-]+)"
    r"|([a-z0-9-]+)\.(?:jobs\.personio\.(?:de|com)|myworkdayjobs\.com|bamboohr\.com|recruitee\.com|teamtailor\.com)",
    re.I,
)

_DOC_ALIASES = {
    "degree_certificate": "master_urkunde",
    "certifications": "other_certificates",
}
_DOC_KEYS = (
    "master_cv",
    "cv",
    "master_urkunde",
    "degree_certificate",
    "job_references",
    "transcripts",
    "other_certificates",
    "certifications",
)


def extract_ats_company_slug(url: str) -> str:
    """Extract normalized company slug from common ATS URLs."""
    if not url:
        return ""
    try:
        parsed = urllib.parse.urlparse(url)
        target = f"{parsed.netloc}{parsed.path}"
    except Exception:
        target = url
    m = _ATS_SLUG_RE.search(target)
    if not m:
        return ""
    slug = (m.group(1) or m.group(2) or "").lower().strip()
    return re.sub(r"-(?:gmbh|ag|se|inc|corp)$", "", slug)


def get_extra_documents(user_id: int = 1, docs_dir: str = os.path.join("data", "documents")) -> dict[str, str]:
    """Return available credential document download URLs for the given tenant."""
    search_dirs: list[str] = []
    if user_id and user_id > 1:
        search_dirs.append(os.path.join(docs_dir, str(user_id)))
    else:
        search_dirs.append(docs_dir)

    res: dict[str, str] = {}
    for base in search_dirs:
        for key in _DOC_KEYS:
            fpath = os.path.join(base, f"{key}.pdf")
            if os.path.isfile(fpath) and os.path.getsize(fpath) > 0:
                url = f"/api/documents/download/{key}.pdf"
                res.setdefault(key, url)
                alias = _DOC_ALIASES.get(key)
                if alias:
                    res.setdefault(alias, url)

    if "master_cv" in res and "cv" not in res:
        res["cv"] = res["master_cv"]
    return res
