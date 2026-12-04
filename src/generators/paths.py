"""
src/generators/paths.py — Single locality for application file paths, task keys, and CRM notes.
"""

from dataclasses import dataclass
from datetime import datetime
import os
import re


def slugify_segment(text: str, max_len: int = 30) -> str:
    s = (text or "").lower().strip()
    s = re.sub(r"[ä]", "ae", s)
    s = re.sub(r"[ö]", "oe", s)
    s = re.sub(r"[ü]", "ue", s)
    s = re.sub(r"[ß]", "ss", s)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:max_len].rstrip("-") or "unknown"


@dataclass(frozen=True)
class ApplicationPaths:
    base_name: str
    task_key: str
    out_dir: str
    cv_pdf: str
    cover_pdf: str
    meta_json: str

    @property
    def cv_rel(self) -> str:
        return self.cv_pdf.replace("\\", "/")

    @property
    def cover_rel(self) -> str:
        return self.cover_pdf.replace("\\", "/")

    @property
    def meta_rel(self) -> str:
        return self.meta_json.replace("\\", "/")


def resolve_application_paths(
    company: str,
    position: str,
    user_id: int = 1,
    date_str: str | None = None,
) -> ApplicationPaths:
    """Compute canonical output directory, filenames, and task_key for an application."""
    day = date_str or datetime.now().strftime("%Y-%m-%d")
    comp_slug = slugify_segment(company, max_len=20)
    pos_slug = slugify_segment(position, max_len=22)
    base_name = f"{comp_slug}_{pos_slug}"
    if len(base_name) > 42:
        base_name = base_name[:42].rstrip("-")
    task_key = f"u{user_id}_{base_name}" if user_id > 1 else base_name

    if user_id > 1:
        out_dir = os.path.join("applications", f"user_{user_id}", day)
    else:
        out_dir = os.path.join("applications", day)

    return ApplicationPaths(
        base_name=base_name,
        task_key=task_key,
        out_dir=out_dir,
        cv_pdf=os.path.join(out_dir, f"{base_name}_cv.pdf"),
        cover_pdf=os.path.join(out_dir, f"{base_name}_cover.pdf"),
        meta_json=os.path.join(out_dir, f"{base_name}.meta.json"),
    )


def format_ats_notes(
    keywords: list[str] | None = None,
    meta_path: str = "",
    prefix: str = "ATS-tailored",
) -> str:
    """Build standardized CRM notes string for a generated application."""
    notes = prefix
    if keywords:
        notes += " Keywords: " + ", ".join(str(k) for k in keywords[:6])
    if meta_path:
        notes += f" Meta: {meta_path.replace(chr(92), '/')}"
    return notes
