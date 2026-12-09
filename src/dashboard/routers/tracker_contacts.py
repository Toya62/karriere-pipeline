"""Contact emails for CRM rows, scoped to that application's own job.

Registered ahead of the legacy tracker routes so /api/tracker and /api/crm-data
no longer use the process-global company-slug email map.
"""

from __future__ import annotations

import time

import pandas as pd
from fastapi import APIRouter, Depends, Query

from src.core.logger import get_logger
from src.dashboard.crm import load_tracker_df
from src.dashboard.routers.auth import get_current_user
from src.dashboard.routers.jobs import page_records
from src.dashboard.routers.tracker import _get_ghosted_candidate_keys
from src.dashboard.state import CACHE, CACHE_TTL_SECONDS
from src.generators.email import extract_email

logger = get_logger(__name__)

router = APIRouter(prefix="/api", tags=["tracker"])


def contact_from_own_job(job_url: str | None, description: str | None) -> str | None:
    """Return an email only from this job URL or this job description."""
    url = str(job_url or "").strip()
    text = str(description or "")
    if not url and not text.strip():
        return None
    return extract_email(url) or extract_email(text)


@router.get("/tracker")
@router.get("/crm-data")
def get_scoped_tracker(
    limit: int | None = Query(None, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    current_user: dict = Depends(get_current_user),
):
    """CRM rows for the current user, with a contact email from that row's job only."""
    user_id = current_user.get("id", 0)
    if not user_id or user_id <= 0:
        return page_records([], limit, offset)

    now = time.time()
    tracker_cache_key = f"tracker_{user_id}"
    if tracker_cache_key in CACHE and (now - CACHE[tracker_cache_key]["time"]) < CACHE_TTL_SECONDS:
        return page_records(CACHE[tracker_cache_key]["data"], limit, offset)

    df = load_tracker_df(user_id=user_id, include_job_description=True)
    if not df.empty:
        df = df.astype(object).where(pd.notnull(df), None)
        records = df.to_dict(orient="records")
        for idx, rec in enumerate(records):
            rec["_csv_index"] = idx
            description = rec.pop("description", None)
            email = contact_from_own_job(rec.get("job_url"), description)
            if email:
                rec["email_contact"] = email
    else:
        records = []

    records.sort(key=lambda x: (x.get("date_applied", "") or "", x.get("_csv_index", 0)), reverse=True)
    ghosted_keys = _get_ghosted_candidate_keys(user_id)
    for rec in records:
        rec["is_ghosted_candidate"] = (
            rec.get("status") == "Applied"
            and (
                str(rec.get("company") or ""),
                str(rec.get("position") or ""),
                str(rec.get("job_url") or ""),
            )
            in ghosted_keys
        )
    CACHE[tracker_cache_key] = {"data": records, "time": time.time()}
    return page_records(records, limit, offset)
