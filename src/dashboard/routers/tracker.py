"""CRM tracker endpoints: applications CRUD and tracker views."""

import json
import os
import re
import time
from typing import Any

import pandas as pd
from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse

from src.core.logger import get_logger
from src.dashboard.routers.auth import get_current_user
from src.dashboard.routers.jobs import page_records
from src.db.database import get_db_connection, is_postgres
from src.dashboard.applications import autoresolve_cv_pdf, get_newest_cv_pdf
from src.dashboard.crm import (
    UNSET,
    clean_cell,
    load_tracker_df,
    upsert_tracker_row,
)
from src.dashboard.dismissals import add_to_dismissed
from src.dashboard.git_ops import git_sync_async
from src.dashboard.schemas import (
    ApplicationDeleteRequest,
    ApplicationPatchRequest,
    ApplicationSubmitRequest,
    ApplicationUpsertRequest,
    MessageResponse,
    SuccessResponse,
)
from src.dashboard.cache import cache_get_json, cache_set_json
from src.dashboard.state import CACHE, CACHE_TTL_SECONDS, clear_data_caches

logger = get_logger(__name__)

router = APIRouter(prefix="/api", tags=["tracker"])

DB_PATH = os.path.join('data', 'karriere.db')

_EMAIL_MAP_CACHE = None


def _get_email_map():
    global _EMAIL_MAP_CACHE
    if _EMAIL_MAP_CACHE is not None:
        return _EMAIL_MAP_CACHE
    try:
        from src.generators.email import _get_jobs_df, extract_email
        jobs_df = _get_jobs_df()
        m = {}
        if jobs_df is not None and not jobs_df.empty:
            for _, r in jobs_df.iterrows():
                em = extract_email(str(r.get('job_url', ''))) or extract_email(str(r.get('description', '')))
                if em:
                    u = str(r.get('job_url', '')).strip()
                    c = re.sub(r'[^a-z0-9]', '', str(r.get('company', '')).lower())
                    if u:
                        m[u] = em
                    if c:
                        m[c] = em
        _EMAIL_MAP_CACHE = m
    except Exception as e:
        logger.warning(f"Failed to build email map cache: {e}")
        _EMAIL_MAP_CACHE = {}
    return _EMAIL_MAP_CACHE


@router.get("/tracker")
@router.get("/crm-data")
def get_tracker(
    # Bug #3: opt-in server-side pagination (see page_records in jobs.py).
    limit: int | None = Query(None, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    current_user: dict = Depends(get_current_user),
):
    """Return CRM tracker rows, newest application first, with contact emails."""
    try:
        user_id = current_user.get("id", 0)
        if not user_id or user_id <= 0:
            return page_records([], limit, offset)

        tracker_cache_key = f"tracker_{user_id}"
        cached_records = cache_get_json(tracker_cache_key, ttl=CACHE_TTL_SECONDS)
        if cached_records is not None:
            return page_records(cached_records, limit, offset)

        df = load_tracker_df(user_id=user_id)
        if not df.empty:
            df = df.astype(object).where(pd.notnull(df), None)
            records = df.to_dict(orient='records')
            email_map = _get_email_map()
            from src.generators.email import extract_email
            for idx, rec in enumerate(records):
                rec['_csv_index'] = idx
                job_u = str(rec.get('job_url') or '').strip()
                comp_c = re.sub(r'[^a-z0-9]', '', str(rec.get('company') or '').lower())
                if job_u and ('@' in job_u or job_u.lower().startswith('mailto:')):
                    rec['email_contact'] = extract_email(job_u)
                elif job_u and job_u in email_map:
                    rec['email_contact'] = email_map[job_u]
                elif comp_c and comp_c in email_map:
                    rec['email_contact'] = email_map[comp_c]
                elif 'innogpt' in comp_c:
                    rec['email_contact'] = 'hello@innogpt.de'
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
        cache_set_json(tracker_cache_key, records, ttl=CACHE_TTL_SECONDS)
        return page_records(records, limit, offset)
    except Exception as e:
        logger.error(f"  [tracker] Unhandled error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/tracker/refresh", response_model=MessageResponse)
def refresh_tracker():
    """Clear the in-memory tracker/job caches."""
    try:
        clear_data_caches()
        logger.info("[refresh] Cleared in-memory cache")
        return {"success": True, "message": "Cache cleared."}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/applied-urls")
def applied_urls(current_user: dict = Depends(get_current_user)):
    """Return every job URL already present in the CRM tracker for the current user."""
    try:
        user_id = current_user.get("id", 0)
        if not user_id or user_id <= 0:
            return []
        urls = []
        df = load_tracker_df(user_id=user_id)
        if not df.empty and 'job_url' in df.columns:
            urls = df['job_url'].dropna().tolist()
        return urls
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


DOCS_DIR = os.path.join("data", "documents")
MASTER_CV_REL = os.path.join(DOCS_DIR, "master_cv.pdf")


def _get_extra_documents(user_id: int = 1) -> dict[str, str]:
    """Return dictionary of available credential documents for ATS form upload."""
    from src.dashboard.lookup_service import get_extra_documents
    return get_extra_documents(user_id=user_id, docs_dir=DOCS_DIR)


import urllib.parse


from src.core.dedup import (
    canonical_job_url as _canonical_job_url,
    extract_title_tokens,
    normalize_title_entity,
)

_JOB_ID_RE = re.compile(
    r"(?:gh_jid=|/jobs?/|/job/|(?:_|/))([A-Za-z]{1,4}\d{4,}|\d{5,})"
)
_TITLE_MATCH_THRESHOLD = 0.65


def _extract_job_ids(*texts: str) -> set[str]:
    """Extract concrete posting IDs from job URLs (Greenhouse, Workday, Personio, etc.)."""
    ids: set[str] = set()
    for text in texts:
        if not text:
            continue
        for match in _JOB_ID_RE.finditer(str(text)):
            ids.add(match.group(1).lower())
    return ids


def _position_similarity(target_position: str, candidate_position: str) -> float:
    """Return 0..1 similarity for two job titles after role normalization."""
    target = str(target_position or "").strip()
    candidate = str(candidate_position or "").strip()
    if not target or not candidate:
        return 0.0
    target_norm = normalize_title_entity(target)
    candidate_norm = normalize_title_entity(candidate)
    if not target_norm or not candidate_norm:
        return 0.0
    if target_norm == candidate_norm:
        return 1.0
    target_tokens = extract_title_tokens(target)
    candidate_tokens = extract_title_tokens(candidate)
    if not target_tokens or not candidate_tokens:
        return 0.0
    overlap = len(target_tokens & candidate_tokens)
    if overlap == 0:
        return 0.0
    jaccard = overlap / len(target_tokens | candidate_tokens)
    smaller = min(len(target_tokens), len(candidate_tokens))
    containment = overlap / smaller if overlap >= 2 and smaller >= 2 else 0.0
    return max(jaccard, containment)


def _company_signal_score(
    target_co_lower: str,
    target_co_slug: str,
    ats_slugs: set[str],
    row_company: str,
) -> int:
    """Score company-name / ATS-slug agreement without matching tiny substrings."""
    row_co = str(row_company or "").strip().lower()
    if not row_co:
        return 0
    row_slug = re.sub(r"[^a-z0-9]+", "-", row_co).strip("-")
    score = 0
    if target_co_lower and (
        target_co_lower == row_co
        or (len(row_co) >= 3 and target_co_lower in row_co)
        or (len(target_co_lower) >= 3 and row_co in target_co_lower)
    ):
        score = max(score, 60)
    if target_co_slug and row_slug and (
        target_co_slug == row_slug
        or (len(row_slug) >= 3 and target_co_slug in row_slug)
        or (len(target_co_slug) >= 3 and row_slug in target_co_slug)
    ):
        score = max(score, 55)
    if ats_slugs and row_slug:
        for slug in ats_slugs:
            if slug == row_slug or (len(row_slug) >= 3 and (slug in row_slug or row_slug in slug)):
                score = max(score, 70)
                break
    return score


def _score_lookup_candidate(
    *,
    canon_candidates: list[str],
    target_ids: set[str],
    ats_slugs: set[str],
    target_url_present: bool,
    target_co_lower: str,
    target_co_slug: str,
    target_position: str,
    row_url: str,
    row_company: str,
    row_position: str,
    has_file: bool,
) -> tuple[bool, int]:
    """Return (is_acceptable, score) for one CRM row or application meta file.

    A company name alone is not enough when the browser is on a job URL: the
    current posting must match by URL/job ID, or by company plus a matching
    role title with no conflicting job ID. This keeps an older CV for another
    position at the same company from being selected.
    """
    row_url = str(row_url or "").strip()
    row_canon = _canonical_job_url(row_url) if row_url else ""
    row_ids = _extract_job_ids(row_url)
    url_exact = bool(row_canon and canon_candidates and row_canon in canon_candidates)
    id_match = bool(target_ids and row_ids and (target_ids & row_ids))
    id_conflict = bool(target_ids and row_ids and not (target_ids & row_ids))
    company_score = _company_signal_score(
        target_co_lower, target_co_slug, ats_slugs, row_company
    )
    title_sim = _position_similarity(target_position, row_position)
    title_match = title_sim >= _TITLE_MATCH_THRESHOLD

    if url_exact:
        tier = 3
    elif id_match:
        tier = 2
    else:
        if id_conflict:
            return False, 0
        if target_url_present:
            if not (company_score > 0 and title_match):
                return False, 0
        else:
            # Company-only or position lookup without a URL from the client.
            if company_score <= 0:
                return False, 0
            if target_position and not title_match:
                return False, 0
        tier = 1

    score = tier * 1000 + int(round(title_sim * 100)) + company_score + (15 if has_file else 0)
    return True, score


@router.get("/applications/lookup")
def lookup_application(
    url: str = Query(""),
    referrer: str = Query(""),
    company: str = Query(""),
    position: str = Query(""),
    current_user: dict[str, Any] = Depends(get_current_user),
):
    """Find tailored application documents by job URL, title and company for the extension."""
    target_url = url.strip()
    target_referrer = referrer.strip()
    target_co = company.strip()
    target_position = position.strip()
    user_id = current_user.get("id", 0)
    if not user_id or user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required.")
    is_admin = current_user.get("role") == "admin" or user_id == 1
    extra_docs = _get_extra_documents(user_id=user_id) if user_id > 0 else {}

    # Build the ordered candidate URL chain: current URL first, then each
    # referrer hop so redirect chains (CRM → LinkedIn → final ATS page) can
    # be matched against the CRM row's stored job_url.
    candidate_urls = []
    for raw in (target_url, target_referrer):
        if raw and raw not in candidate_urls:
            candidate_urls.append(raw)

    canon_candidates = [_canonical_job_url(u) for u in candidate_urls]
    canon_candidates = [c for c in canon_candidates if c]

    # Extract ATS company subdomain slugs (e.g. "ckm-group" from Personio, "mesalvo" from Workday)
    ats_slugs = set()
    for cand in candidate_urls:
        try:
            p = urllib.parse.urlparse(cand)
            host = p.netloc.lower()
            decoded_path = urllib.parse.unquote(p.path).lower()
            m = re.match(r'^([a-z0-9\-]+)\.(?:jobs\.personio\.de|personio\.de|recruitee\.com|join\.com)$', host)
            if m and m.group(1) not in ('jobs', 'www', 'apply', 'career', 'careers'):
                ats_slugs.add(m.group(1))
            m2 = re.match(r'^(?:apply\.workable\.com|jobs\.lever\.co|boards\.greenhouse\.io)/([a-z0-9\-]+)', f"{host}{decoded_path}")
            if m2:
                ats_slugs.add(m2.group(1))
            m3 = re.match(r'^([a-z0-9\-]+)\.(?:[a-z0-9\-]+\.)?myworkdayjobs\.com$', host)
            if m3 and m3.group(1) not in ('jobs', 'www', 'apply'):
                ats_slugs.add(m3.group(1))
            m4 = re.match(r'^/(?:[a-z]{2}(?:-[a-z]{2})?/)?([a-z0-9\-]+)/', decoded_path)
            if m4 and m4.group(1) not in ('job', 'jobs', 'apply', 'careers', 'career'):
                ats_slugs.add(m4.group(1))
        except Exception:
            pass

    target_ids = _extract_job_ids(*candidate_urls)

    target_co_lower = target_co.lower().strip()
    target_co_slug = re.sub(r'[^a-z0-9]+', '-', target_co_lower).strip('-')

    try:
        df = load_tracker_df(user_id=user_id)
        match = None
        if not df.empty:
            # Score candidates across CRM applications to find the most accurate row
            scored_candidates = []
            if candidate_urls or target_co_lower or target_position:
                for _, r in df.iterrows():
                    cv_rel = str(r.get('cv_pdf_path') or '').lstrip('/')
                    cover_rel = str(r.get('cover_pdf_path') or '').lstrip('/')
                    has_file = bool(
                        (cv_rel and os.path.isfile(os.path.join(os.getcwd(), cv_rel)))
                        or (cover_rel and os.path.isfile(os.path.join(os.getcwd(), cover_rel)))
                    )
                    acceptable, score = _score_lookup_candidate(
                        canon_candidates=canon_candidates,
                        target_ids=target_ids,
                        ats_slugs=ats_slugs,
                        target_url_present=bool(candidate_urls),
                        target_co_lower=target_co_lower,
                        target_co_slug=target_co_slug,
                        target_position=target_position,
                        row_url=str(r.get('job_url', '') or ''),
                        row_company=str(r.get('company', '') or ''),
                        row_position=str(r.get('position', '') or ''),
                        has_file=has_file,
                    )
                    if acceptable:
                        scored_candidates.append((score, r))

            if scored_candidates:
                scored_candidates.sort(key=lambda x: x[0], reverse=True)
                match = scored_candidates[0][1]

        if match is not None:
            cv_rel = str(match.get('cv_pdf_path') or '').lstrip('/')
            cover_rel = str(match.get('cover_pdf_path') or '').lstrip('/')
            cv_exists = bool(cv_rel and os.path.isfile(os.path.join(os.getcwd(), cv_rel)))
            cover_exists = bool(cover_rel and os.path.isfile(os.path.join(os.getcwd(), cover_rel)))
            cv_filename = os.path.basename(cv_rel) if cv_exists else ""
            cover_filename = os.path.basename(cover_rel) if cover_exists else ""
            cover_text = ""
            if cover_exists:
                try:
                    import pdfplumber
                    with pdfplumber.open(os.path.join(os.getcwd(), cover_rel)) as pdf:
                        cover_text = "\n\n".join(page.extract_text() or "" for page in pdf.pages).strip()
                except Exception:
                    pass
            if cv_exists or cover_exists:
                return {
                    "found": True,
                    "is_tailored": True,
                    "company": str(match.get('company', '')),
                    "position": str(match.get('position', '')),
                    "job_url": str(match.get('job_url', '')),
                    "status": str(match.get('status', 'Prepared')),
                    "cv_path": f"/{cv_rel}" if cv_exists else "",
                    "cv_rel_path": cv_rel if cv_exists else "",
                    "cover_path": f"/{cover_rel}" if cover_exists else "",
                    "cover_rel_path": cover_rel if cover_exists else "",
                    "cv_filename": cv_filename,
                    "cover_filename": cover_filename,
                    "cover_text": cover_text,
                    "extra_documents": extra_docs,
                }

        # Filesystem Fallback: Scan applications/*.meta.json and score them with the
        # same URL/job-ID/position rules as CRM rows. Never pick the newest file for
        # a company when it belongs to a different position (Admin only).
        apps_dir = "applications"
        if is_admin and os.path.isdir(apps_dir):
            disk_matches = []
            for folder in os.listdir(apps_dir):
                folder_path = os.path.join(apps_dir, folder)
                if not (os.path.isdir(folder_path) and re.match(r'^\d{4}-\d{2}-\d{2}', folder)):
                    continue

                for f in os.listdir(folder_path):
                    if not f.endswith('.meta.json'):
                        continue
                    mpath = os.path.join(folder_path, f)
                    try:
                        with open(mpath, 'r', encoding='utf-8') as mf:
                            meta = json.load(mf)
                        meta_url = str(meta.get('job_url') or meta.get('apply_url') or '')
                        raw_cv = str(meta.get('cv_path') or '').strip()
                        raw_cov = str(meta.get('cover_path') or '').strip()
                        if not raw_cv:
                            raw_cv = os.path.join(folder_path, f.replace('.meta.json', '_cv.pdf'))
                        if not raw_cov:
                            raw_cov = os.path.join(folder_path, f.replace('.meta.json', '_cover.pdf'))

                        cv_abs = raw_cv if os.path.isabs(raw_cv) else os.path.join(os.getcwd(), raw_cv.lstrip('/'))
                        cov_abs = raw_cov if os.path.isabs(raw_cov) else os.path.join(os.getcwd(), raw_cov.lstrip('/'))
                        cv_ex = bool(os.path.isfile(cv_abs))
                        cov_ex = bool(os.path.isfile(cov_abs))
                        if not (cv_ex or cov_ex):
                            continue

                        acceptable, score = _score_lookup_candidate(
                            canon_candidates=canon_candidates,
                            target_ids=target_ids,
                            ats_slugs=ats_slugs,
                            target_url_present=bool(candidate_urls),
                            target_co_lower=target_co_lower,
                            target_co_slug=target_co_slug,
                            target_position=target_position,
                            row_url=meta_url,
                            row_company=str(meta.get('company') or ''),
                            row_position=str(meta.get('position') or meta.get('title') or ''),
                            has_file=True,
                        )
                        if not acceptable:
                            continue
                        disk_matches.append({
                            "score": score,
                            "folder": folder,
                            "meta": meta,
                            "meta_url": meta_url,
                            "cv_abs": cv_abs,
                            "cov_abs": cov_abs,
                            "cv_ex": cv_ex,
                            "cov_ex": cov_ex,
                        })
                    except Exception:
                        continue

            if disk_matches:
                # Score first; newest folder breaks ties.
                disk_matches.sort(key=lambda item: (item["score"], item["folder"]), reverse=True)
                chosen = disk_matches[0]
                meta = chosen["meta"]
                cv_abs = chosen["cv_abs"]
                cov_abs = chosen["cov_abs"]
                cv_ex = chosen["cv_ex"]
                cov_ex = chosen["cov_ex"]
                cv_p = os.path.relpath(cv_abs, os.getcwd()) if cv_ex else ""
                cov_p = os.path.relpath(cov_abs, os.getcwd()) if cov_ex else ""
                c_text = ""
                if cov_ex:
                    try:
                        import pdfplumber
                        with pdfplumber.open(cov_abs) as pdf:
                            c_text = "\n\n".join(page.extract_text() or "" for page in pdf.pages).strip()
                    except Exception:
                        pass
                return {
                    "found": True,
                    "is_tailored": True,
                    "company": str(meta.get('company') or target_co),
                    "position": str(meta.get('position') or meta.get('title') or ""),
                    "job_url": chosen["meta_url"] or target_url,
                    "status": str(meta.get('status', 'Prepared')),
                    "cv_path": f"/{cv_p}" if cv_ex else "",
                    "cv_rel_path": cv_p if cv_ex else "",
                    "cover_path": f"/{cov_p}" if cov_ex else "",
                    "cover_rel_path": cov_p if cov_ex else "",
                    "cv_filename": os.path.basename(cv_p) if cv_ex else "",
                    "cover_filename": os.path.basename(cov_p) if cov_ex else "",
                    "cover_text": c_text,
                    "extra_documents": extra_docs,
                }

        # Untracked URL / Not in CRM: provide clean single Master CV fallback (no unrelated company documents)
        master_cv_rel = MASTER_CV_REL
        has_master = os.path.isfile(master_cv_rel) and os.path.getsize(master_cv_rel) > 0
        master_cv_fn = "master_cv.pdf" if has_master else ""
        master_cv_url = "/api/documents/download/master_cv.pdf" if has_master else ""

        suggested_slug = ""
        if target_co:
            clean_co = re.sub(r'[^a-zA-Z0-9]+', '-', target_co).strip('-').lower()
            suggested_slug = f"{clean_co}_cv.pdf"

        return {
            "found": False,
            "is_tailored": False,
            "company": target_co,
            "position": "",
            "job_url": target_url,
            "status": "Not Prepared",
            "cv_path": master_cv_url,
            "cv_rel_path": master_cv_rel if has_master else "",
            "cv_filename": master_cv_fn,
            "suggested_cv_filename": suggested_slug,
            "cover_path": "",
            "cover_rel_path": "",
            "cover_filename": "",
            "cover_text": "",
            "extra_documents": extra_docs,
        }
    except Exception as e:
        logger.error(f"Error looking up application: {e}")
        return {
            "found": False,
            "error": str(e),
            "cv_path": "",
            "cover_path": "",
            "cv_filename": "",
            "cover_filename": "",
            "extra_documents": extra_docs,
        }


class AutoMarkAppliedRequest(BaseModel):
    job_url: str = ""
    referrer: str = ""
    company: str = ""
    page_title: str = ""


class UndoAutoAppliedRequest(BaseModel):
    application_id: int
    previous_status: str = ""
    previous_applied_at: str = ""


_AUTO_MARK_ALLOWED_STATUSES = {"", "prepared", "draft", "not applied"}


def _auto_mark_url_hints(job_url: str, referrer: str):
    """Extract canonical URLs, job IDs, and ATS company slugs for matching."""
    urls = [u for u in (job_url.strip(), referrer.strip()) if u]
    canon_candidates: list[str] = []
    target_ids: list[str] = []
    ats_slugs: set[str] = set()
    for raw in urls:
        canon = _canonical_job_url(raw)
        if canon and canon not in canon_candidates:
            canon_candidates.append(canon)
        m = re.search(r"(?:gh_jid=|/jobs?/|/job/|(?:_|/))([A-Za-z]{1,4}\d{4,}|\d{5,})", raw)
        if m and m.group(1) not in target_ids:
            target_ids.append(m.group(1))
        try:
            p = urllib.parse.urlparse(raw)
            host = p.netloc.lower()
            decoded_path = urllib.parse.unquote(p.path).lower()
            m1 = re.match(r"^([a-z0-9\-]+)\.(?:jobs\.personio\.de|personio\.de|recruitee\.com|join\.com)$", host)
            if m1 and m1.group(1) not in ("jobs", "www", "apply", "career", "careers"):
                ats_slugs.add(m1.group(1))
            m2 = re.match(
                r"^(?:apply\.workable\.com|jobs\.lever\.co|boards\.greenhouse\.io|jobs\.ashbyhq\.com|jobs\.smartrecruiters\.com)/([a-z0-9\-]+)",
                f"{host}{decoded_path}",
            )
            if m2:
                ats_slugs.add(m2.group(1))
            m3 = re.match(r"^([a-z0-9\-]+)\.(?:[a-z0-9\-]+\.)?myworkdayjobs\.com$", host)
            if m3 and m3.group(1) not in ("jobs", "www", "apply"):
                ats_slugs.add(m3.group(1))
            m4 = re.match(r"^/(?:[a-z]{2}(?:-[a-z]{2})?/)?([a-z0-9\-]+)/", decoded_path)
            if m4 and m4.group(1) not in ("job", "jobs", "apply", "careers", "career"):
                ats_slugs.add(m4.group(1))
        except Exception:
            pass
    return canon_candidates, target_ids, ats_slugs


def _find_auto_mark_match(user_id: int, body: AutoMarkAppliedRequest):
    """Find one clear CRM application for a submitted form, or None when unsure."""
    try:
        df = load_tracker_df(user_id=user_id)
    except Exception as e:
        logger.warning(f"[auto-mark] Could not load applications: {e}")
        return None
    if df is None or df.empty:
        return None

    canon_candidates, target_ids, ats_slugs = _auto_mark_url_hints(body.job_url, body.referrer)
    company_lower = body.company.strip().lower()
    if len(company_lower) < 3:
        company_lower = ""
    company_slug = re.sub(r"[^a-z0-9]+", "-", company_lower).strip("-") if company_lower else ""
    page_title_lower = body.page_title.strip().lower()

    scored = []
    for _, row in df.iterrows():
        r_url = clean_cell(row.get("job_url"))
        r_canon = _canonical_job_url(r_url) if r_url else ""
        r_co_lower = clean_cell(row.get("company")).lower()
        r_co_slug = re.sub(r"[^a-z0-9]+", "-", r_co_lower).strip("-")
        r_pos_lower = clean_cell(row.get("position")).lower()

        url_score = 0
        if r_canon and r_canon in canon_candidates:
            url_score = 100
        elif target_ids and r_url and any(tid in r_url for tid in target_ids):
            url_score = 40

        company_score = 0
        if company_lower and r_co_lower:
            if company_lower == r_co_lower:
                company_score = max(company_score, 60)
            elif len(r_co_lower) >= 4 and (company_lower in r_co_lower or r_co_lower in company_lower):
                company_score = max(company_score, 50)
        if company_slug and r_co_slug:
            if company_slug == r_co_slug:
                company_score = max(company_score, 60)
            elif len(r_co_slug) >= 4 and (company_slug in r_co_slug or r_co_slug in company_slug):
                company_score = max(company_score, 45)
        if ats_slugs and r_co_slug and any(
            s == r_co_slug or (len(r_co_slug) >= 4 and (s in r_co_slug or r_co_slug in s))
            for s in ats_slugs
        ):
            company_score = max(company_score, 70)

        position_score = 0
        if r_pos_lower and len(r_pos_lower) >= 4 and page_title_lower and r_pos_lower in page_title_lower:
            position_score = 30

        # Exact URL match is strong. Otherwise require a second signal (company or role)
        # so a shared ATS company slug never marks the wrong role as Applied.
        acceptable = (
            url_score >= 100
            or (url_score >= 40 and (company_score > 0 or position_score > 0))
            or (company_score >= 55 and position_score > 0)
        )
        if acceptable:
            scored.append((url_score + company_score + position_score, row))

    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None
    return scored[0][1]


@router.post("/applications/auto-mark-applied")
def auto_mark_applied(
    body: AutoMarkAppliedRequest,
    current_user: dict = Depends(get_current_user),
):
    """Mark Prepared/Draft/Not applied -> Applied after a confirmed form submit.

    Never overwrites later stages (Interview, Offer, Rejected, Interviewed, etc.).
    """
    from datetime import datetime

    user_id = int(current_user.get("id") or 0)
    if user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required.")

    try:
        match = _find_auto_mark_match(user_id, body)
        if match is None:
            return {
                "success": True,
                "marked": False,
                "reason": "not_found",
                "status": None,
                "previous_status": None,
                "application_id": None,
                "company": "",
                "position": "",
                "job_url": "",
            }

        raw_id = match.get("id")
        application_id = int(raw_id) if raw_id is not None and not pd.isna(raw_id) else None
        company = clean_cell(match.get("company"))
        position = clean_cell(match.get("position"))
        job_url = clean_cell(match.get("job_url"))
        current_status = clean_cell(match.get("status"))
        previous_date = clean_cell(match.get("date_applied"))
        base = {
            "success": True,
            "marked": False,
            "application_id": application_id,
            "status": current_status or "Applied",
            "previous_status": current_status,
            "company": company,
            "position": position,
            "job_url": job_url,
        }

        norm = current_status.lower()
        if application_id is None:
            return {**base, "reason": "not_found"}
        if norm in ("applied", "sent"):
            return {**base, "reason": "already_applied", "status": current_status or "Applied"}
        if norm not in _AUTO_MARK_ALLOWED_STATUSES:
            return {**base, "reason": "status_kept", "status": current_status}

        today = datetime.now().strftime("%Y-%m-%d")
        with get_db_connection(DB_PATH) as conn:
            cur = conn.cursor()
            cur.execute(
                """
                UPDATE applications
                SET status = 'Applied', applied_at = ?
                WHERE id = ? AND user_id = ?
                  AND LOWER(COALESCE(status, '')) IN ('', 'prepared', 'draft', 'not applied')
                """,
                (today, application_id, user_id),
            )
            if cur.rowcount == 0:
                cur.execute(
                    "SELECT status FROM applications WHERE id = ? AND user_id = ? LIMIT 1",
                    (application_id, user_id),
                )
                latest_row = cur.fetchone()
                latest = clean_cell(latest_row[0]) if latest_row else current_status
                conn.rollback()
                if latest.lower() in ("applied", "sent"):
                    return {**base, "reason": "already_applied", "status": latest or "Applied"}
                return {**base, "reason": "status_kept", "status": latest}
            conn.commit()

        clear_data_caches()
        git_sync_async("feat: extension auto-mark application applied [auto]")
        return {
            **base,
            "marked": True,
            "reason": "marked_applied",
            "status": "Applied",
            "previous_status": current_status or "Prepared",
            "previous_applied_at": previous_date,
            "applied_at": today,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[auto-mark] Failed to mark application applied: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/applications/undo-auto-applied")
def undo_auto_applied(
    body: UndoAutoAppliedRequest,
    current_user: dict = Depends(get_current_user),
):
    """Undo an automatic Prepared -> Applied change while the row is still Applied."""
    user_id = int(current_user.get("id") or 0)
    if user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required.")

    try:
        app_id = int(body.application_id)
        prev = clean_cell(body.previous_status)
        if prev.lower() not in ("prepared", "draft", "not applied"):
            prev = "Prepared"
        prev_date = clean_cell(body.previous_applied_at)

        with get_db_connection(DB_PATH) as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT status FROM applications WHERE id = ? AND user_id = ? LIMIT 1",
                (app_id, user_id),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Application not found.")
            current = clean_cell(row[0])
            if current.lower() != "applied":
                return {
                    "success": True,
                    "restored": False,
                    "reason": "status_changed",
                    "status": current,
                    "application_id": app_id,
                }

            if prev_date:
                cur.execute(
                    """
                    UPDATE applications
                    SET status = ?, applied_at = ?
                    WHERE id = ? AND user_id = ? AND LOWER(COALESCE(status, '')) = 'applied'
                    """,
                    (prev, prev_date, app_id, user_id),
                )
            else:
                cur.execute(
                    """
                    UPDATE applications
                    SET status = ?
                    WHERE id = ? AND user_id = ? AND LOWER(COALESCE(status, '')) = 'applied'
                    """,
                    (prev, app_id, user_id),
                )
            if cur.rowcount == 0:
                cur.execute(
                    "SELECT status FROM applications WHERE id = ? AND user_id = ? LIMIT 1",
                    (app_id, user_id),
                )
                latest_row = cur.fetchone()
                latest = clean_cell(latest_row[0]) if latest_row else ""
                conn.rollback()
                return {
                    "success": True,
                    "restored": False,
                    "reason": "status_changed",
                    "status": latest,
                    "application_id": app_id,
                }
            conn.commit()

        clear_data_caches()
        git_sync_async("feat: extension undo auto-mark applied [auto]")
        return {
            "success": True,
            "restored": True,
            "reason": "restored",
            "status": prev,
            "application_id": app_id,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[auto-mark] Failed to undo application status: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/applications")
def create_or_update_application(
    body: ApplicationUpsertRequest,
    current_user: dict = Depends(get_current_user),
):
    """Insert or update a CRM application row."""
    from src.core.entitlements import check_rate_limit, record_usage
    user_id = int(current_user.get("id") or 0)
    if user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required.")
    has_quota, quota_msg, quota_stats = check_rate_limit(current_user, "crm_jobs", increment=1)
    if not has_quota:
        return JSONResponse(
            status_code=403,
            content={
                "success": False,
                "error": "tier_limit_reached",
                "tier": current_user.get("tier", "free"),
                "message": f"CRM capacity limit reached ({quota_stats['used']}/{quota_stats['limit']} jobs). Upgrade to PRO for unlimited job tracking.",
                "stats": quota_stats,
                "upgrade_url": "/upgrade",
            },
        )

    try:
        if not body.cv_pdf_path:
            resolved = autoresolve_cv_pdf(body.company, body.position, user_id=user_id)
            if resolved:
                body.cv_pdf_path = resolved

        notes_val = body.notes if "notes" in body.model_fields_set else UNSET
        upsert_tracker_row(
            company=body.company,
            position=body.position,
            job_url=body.job_url,
            cv_path=body.cv_pdf_path or UNSET,
            cover_path=body.cover_pdf_path or UNSET,
            notes=notes_val,
            date_applied=clean_cell(body.date_applied) or UNSET,
            user_id=user_id,
        )
        record_usage(current_user.get("id", 0), "crm_jobs", 1)
        clear_data_caches()
        git_sync_async("feat: crm add/update application [auto]")
        return {"success": True}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.patch("/applications")
@router.patch("/applications/notes")
def patch_application(body: ApplicationPatchRequest, current_user: dict = Depends(get_current_user)):
    """Update only the matched CRM row (notes, status, sent fields, follow up)."""
    try:
        user_id = int(current_user.get("id") or 0)
        if user_id <= 0:
            raise HTTPException(status_code=401, detail="Authentication required.")
        notes_val = body.notes if "notes" in body.model_fields_set else UNSET
        status_val = body.status if "status" in body.model_fields_set else UNSET
        sent_at_val = body.sent_at if "sent_at" in body.model_fields_set else UNSET
        sent_method_val = body.sent_method if "sent_method" in body.model_fields_set else UNSET
        sent_to_val = body.sent_to if "sent_to" in body.model_fields_set else UNSET
        follow_up_val = body.follow_up_at if "follow_up_at" in body.model_fields_set else UNSET

        updated = upsert_tracker_row(
            company=body.company or "",
            position=body.position or "",
            job_url=body.job_url or "",
            notes=notes_val,
            status=status_val,
            sent_at=sent_at_val,
            sent_method=sent_method_val,
            sent_to=sent_to_val,
            follow_up_at=follow_up_val,
            create=False,
            user_id=user_id,
        )
        if updated:
            clear_data_caches()
            git_sync_async("feat: crm update application status [auto]")
            return {"success": True}
        return JSONResponse(
            status_code=404,
            content={"error": "Application record not found.", "job_url": body.job_url, "company": body.company},
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/applications/submit")
def submit_application(body: ApplicationSubmitRequest, current_user: dict = Depends(get_current_user)):
    """Submit an application: moves status Prepared -> Applied, records sent_at, logs email if present."""
    from datetime import datetime, timedelta
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    follow_up_str = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d")
    user_id = int(current_user.get("id") or 0)
    if user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required.")

    try:
        updated = upsert_tracker_row(
            company=body.company or "",
            position=body.position or "",
            job_url=body.job_url or "",
            status="Applied",
            date_applied=now_str[:10],
            sent_at=now_str,
            sent_method=body.sent_method or "email",
            sent_to=body.sent_to,
            follow_up_at=follow_up_str,
            notes=body.notes or UNSET,
            create=False,
            user_id=user_id,
        )
        if not updated:
            return JSONResponse(status_code=404, content={"error": "Application record not found"})

        # Record email log if body and subject are present
        if body.sent_to and (body.body or body.subject):
            from src.db.database import get_db_connection, is_postgres
            db_p = "data/karriere.db"
            if is_postgres() or os.path.exists(db_p):
                with get_db_connection(db_p) as conn:
                    cur = conn.cursor()
                    cur.execute(
                        """
                        SELECT a.id FROM applications a
                        JOIN jobs j ON a.job_id = j.id
                        WHERE (j.url = ? OR (j.company = ? AND j.title = ?)) AND a.user_id = ?
                        LIMIT 1
                        """,
                        (body.job_url or "", body.company or "", body.position or "", user_id)
                    )
                    r = cur.fetchone()
                    if r:
                        app_id = r[0]
                        cur.execute(
                            """
                            INSERT INTO sent_emails (application_id, recipient, subject, body, sent_at, status)
                            VALUES (?, ?, ?, ?, ?, 'SENT')
                            """,
                            (app_id, body.sent_to, body.subject or "", body.body or "", now_str)
                        )
                        conn.commit()

        clear_data_caches()
        git_sync_async("feat: crm submit application [auto]")
        return {
            "success": True,
            "status": "Applied",
            "sent_at": now_str,
            "follow_up_at": follow_up_str
        }
    except Exception as e:
        logger.error(f"Failed submitting application: {e}")
        raise HTTPException(status_code=500, detail=str(e))


def _delete_related_files(path_str: str) -> None:
    """Safely delete generated application artifacts (.pdf, .tex, .meta.json) from disk."""
    if not path_str or str(path_str).strip() in ("N/A", "", "null"):
        return
    clean_p = str(path_str).replace("\\", "/").strip().lstrip('/')
    if ".." in clean_p or not clean_p.startswith("applications/"):
        return
    candidates = [
        clean_p,
        clean_p.replace("_cv.pdf", "_cover.pdf"),
        clean_p.replace("_cv.pdf", ".meta.json"),
        clean_p.replace("_cv.pdf", "_cv.tex"),
        clean_p.replace("_cv.pdf", "_cover.tex"),
        clean_p.replace("_cover.pdf", "_cv.pdf"),
        clean_p.replace("_cover.pdf", ".meta.json"),
        clean_p.replace("_cover.pdf", "_cv.tex"),
        clean_p.replace("_cover.pdf", "_cover.tex"),
    ]
    for rel_file in set(candidates):
        if os.path.exists(rel_file):
            try:
                os.remove(rel_file)
            except Exception as del_err:
                logger.error(f"Failed to delete {rel_file}: {del_err}")


@router.delete("/applications")
def delete_application(
    payload: ApplicationDeleteRequest | None = None,
    keep_job: bool = False,
    current_user: dict = Depends(get_current_user),
):
    """Delete an application's files and CRM rows.

    By default the job is also recorded as dismissed (legacy behaviour). With
    ``keep_job=true`` only the CRM row and its files are removed: the ``jobs``
    row is untouched and nothing is dismissed, so the job stays in Job Finder.
    """
    try:
        user_id = int(current_user.get("id") or 0)
        if user_id <= 0:
            raise HTTPException(status_code=401, detail="Authentication required.")
        app_id = getattr(payload, 'id', None)
        raw_ids = getattr(payload, 'ids', None) or []
        target_ids = [int(i) for i in raw_ids if str(i).isdigit()]
        if app_id is not None and str(app_id).isdigit():
            aid = int(app_id)
            if aid not in target_ids:
                target_ids.append(aid)

        cv_pdf_path = getattr(payload, 'cv_pdf_path', None)
        company = getattr(payload, 'company', None)
        position = getattr(payload, 'position', None)
        job_url = getattr(payload, 'job_url', None)

        # Files are deleted only after an owned database row is found below.
        # A raw path from the request body is never trusted on its own.

        # 1. Database deletion & file discovery by ID
        if is_postgres() or os.path.exists(DB_PATH):
            try:
                conn = get_db_connection(DB_PATH)
                cur = conn.cursor()

                # Clean by application IDs if supplied
                if target_ids:
                    for aid in target_ids:
                        try:
                            cur.execute(
                                "SELECT cv_pdf_path, cover_pdf_path FROM applications WHERE id = ? AND user_id = ?",
                                (aid, user_id),
                            )
                            row = cur.fetchone()
                            if row:
                                for p in row:
                                    if p:
                                        _delete_related_files(str(p))
                            cur.execute(
                                "DELETE FROM applications WHERE id = ? AND user_id = ?",
                                (aid, user_id),
                            )
                        except Exception as ide:
                            logger.error(f"Failed deleting application id {aid}: {ide}")

                # Clean by cv_pdf_path
                if cv_pdf_path and str(cv_pdf_path).strip() not in ("N/A", "", "null"):
                    clean_cv = str(cv_pdf_path).replace("\\", "/").strip().lstrip('/')
                    cur.execute(
                        "DELETE FROM applications WHERE ltrim(replace(cv_pdf_path, '\\', '/'), '/') = ? AND user_id = ?",
                        (clean_cv, user_id),
                    )

                # Clean by company and position
                if company and position:
                    cur.execute(
                        "DELETE FROM applications WHERE user_id = ? AND job_id IN "
                        "(SELECT id FROM jobs WHERE company = ? AND title = ?)",
                        (user_id, str(company).strip(), str(position).strip()),
                    )
                # Clean by job URL
                elif job_url and str(job_url).strip() not in ("N/A", "", "null"):
                    cur.execute(
                        "DELETE FROM applications WHERE user_id = ? AND job_id IN (SELECT id FROM jobs WHERE url = ?)",
                        (user_id, str(job_url).strip()),
                    )

                conn.commit()
                conn.close()
            except Exception as dbe:
                logger.error(f"Failed deleting application from DB: {dbe}")

        if not keep_job:
            add_to_dismissed(job_url=job_url, company=company, position=position)
        clear_data_caches()
        git_sync_async("feat: crm delete application [auto]")
        return {"success": True}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Delete application error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/funnel-stats")
def get_funnel_stats(
    start_date: str = Query(None, description="Start date (YYYY-MM-DD)"),
    end_date: str = Query(None, description="End date (YYYY-MM-DD)"),
    days: int = Query(None, description="Preset days (e.g. 7, 30)"),
    current_user: dict = Depends(get_current_user),
):
    """Return operational command-center metrics, action inbox queues, and pipeline intelligence."""
    try:
        from collections import defaultdict, Counter
        from datetime import datetime, timedelta, timezone
        from urllib.parse import urlparse

        if days is not None and days > 0:
            now_dt = datetime.now()
            end_date = now_dt.strftime("%Y-%m-%d")
            start_date = (now_dt - timedelta(days=days - 1)).strftime("%Y-%m-%d")

        if start_date:
            start_date = start_date[:10]
        if end_date:
            end_date = end_date[:10]

        user_id = current_user.get("id", 0)
        if not user_id or user_id <= 0:
            return {
                "computed_at": datetime.now(timezone.utc).isoformat(),
                "counts": {
                    "total_jobs": 0,
                    "total_jobs_all_time": 0,
                    "pending_evaluations": 0,
                    "total_evaluated": 0,
                    "total_evaluated_all_time": 0,
                    "total_approved": 0,
                    "total_approved_all_time": 0,
                    "total_applied": 0,
                    "total_applied_all_time": 0,
                    "ready_to_submit_count": 0,
                    "uncompiled_approved_count": 0,
                },
                "ready_to_submit": [],
                "ready_to_generate": [],
                "portal_harvest": {},
                "ai_rejections": {},
                "archetype_distribution": {},
                "stages": {
                    "draft": 0,
                    "applied": 0,
                    "screening": 0,
                    "interview": 0,
                    "offer": 0,
                    "rejected": 0,
                    "total": 0,
                },
                "conversions": {
                    "applied_to_interview": 0.0,
                    "interview_to_offer": 0.0,
                },
                "weekly_activity": [],
                "top_recommendations": [],
            }

        full_df = load_tracker_df(user_id=user_id)
        df = full_df
        if not full_df.empty and (start_date or end_date):
            def _in_date_range(row):
                dt_str = str(row.get("date_applied") or row.get("applied_at") or "").strip()[:10]
                if not dt_str or len(dt_str) < 10:
                    return False
                if start_date and dt_str < start_date:
                    return False
                if end_date and dt_str > end_date:
                    return False
                return True
            df = full_df[full_df.apply(_in_date_range, axis=1)].copy()

        # Bug #2: one counting function for both windows - the windowed stages
        # (df) and the all-time stages (full_df) come from the same snapshot,
        # so the windowed figure can never exceed the all-time figure.
        def _stage_counts(frame) -> dict:
            counts = {
                "draft": 0,
                "applied": 0,
                "screening": 0,
                "interview": 0,
                "offer": 0,
                "rejected": 0,
                "total": 0,
            }
            if frame.empty:
                return counts
            counts["total"] = len(frame)
            for _, r in frame.iterrows():
                st = str(r.get("status", "")).strip().lower()
                if st in ("prepared", "draft", "not applied"):
                    counts["draft"] += 1
                elif st in ("applied", "sent"):
                    counts["applied"] += 1
                elif st in ("screening", "assessment"):
                    counts["screening"] += 1
                elif st in ("interview", "technical interview"):
                    counts["interview"] += 1
                elif st in ("offer", "accepted"):
                    counts["offer"] += 1
                elif st in ("rejected", "declined", "user_dismissed", "ghosted"):
                    counts["rejected"] += 1
                else:
                    counts["draft"] += 1
            return counts

        stages = _stage_counts(df)
        stages_all_time = _stage_counts(full_df)
        ready_to_submit = []
        if not df.empty:

            # Extract prepared drafts waiting to be submitted
            draft_df = df[df["status"].fillna("").astype(str).str.lower().isin(["prepared", "draft", "not applied"])].copy()
            for _, r in draft_df.iterrows():
                app_id = r.get("id")
                ready_to_submit.append({
                    "id": int(app_id) if app_id is not None and str(app_id).isdigit() else None,
                    "company": str(r.get("company", "") or ""),
                    "position": str(r.get("position", "") or ""),
                    "status": str(r.get("status", "prepared") or "prepared"),
                    "date_applied": str(r.get("date_applied", "") or ""),
                    "cv_pdf_path": str(r.get("cv_pdf_path", "") or ""),
                    "cover_pdf_path": str(r.get("cover_pdf_path", "") or ""),
                    "job_url": str(r.get("job_url", "") or ""),
                    "notes": str(r.get("notes", "") or ""),
                })

        active_funnel = stages["applied"] + stages["screening"] + stages["interview"] + stages["offer"] + stages["rejected"]
        applied_to_interview = round(((stages["interview"] + stages["offer"]) / max(1, active_funnel)) * 100, 1)
        interview_to_offer = round((stages["offer"] / max(1, stages["interview"] + stages["offer"])) * 100, 1)

        # Weekly Activity trend across all-time history sorted chronologically by (ISO Year, ISO Week)
        weekly_map = defaultdict(lambda: {"applied": 0, "prepared": 0, "label": ""})
        if not full_df.empty:
            for _, r in full_df.iterrows():
                dt_str = str(r.get("date_applied") or r.get("applied_at") or "").strip()
                if dt_str and len(dt_str) >= 10:
                    try:
                        d = datetime.strptime(dt_str[:10], "%Y-%m-%d")
                        iso_year, iso_week, _ = d.isocalendar()
                        sort_key = (iso_year, iso_week)
                        w_key = f"W{iso_week} '{str(iso_year)[2:]} ({d.strftime('%b')})"
                        st = str(r.get("status", "")).strip().lower()
                        if st in ("applied", "sent", "interview", "offer"):
                            weekly_map[sort_key]["applied"] += 1
                        else:
                            weekly_map[sort_key]["prepared"] += 1
                        weekly_map[sort_key]["label"] = w_key
                    except Exception:
                        pass

        sorted_weeks = sorted(weekly_map.keys())
        weekly_activity = [
            {"week": weekly_map[k]["label"], "applied": weekly_map[k]["applied"], "prepared": weekly_map[k]["prepared"]}
            for k in sorted_weeks[-6:]
        ]

        # DB Engine Metrics & Action Queue (Scoped to user_id)
        is_admin = current_user.get("role") == "admin"
        total_jobs = 0
        total_jobs_all_time = 0
        pending_evaluations = 0
        total_evaluated = 0
        total_evaluated_all_time = 0
        total_approved = 0
        total_approved_all_time = 0
        portal_harvest = {}
        ai_rejections = {}
        archetype_distribution = {}
        ready_to_generate = []
        uncompiled_count = 0

        try:
            conn = get_db_connection(DB_PATH)
            cur = conn.cursor()

            # Check if user_jobs table exists
            has_user_jobs = False
            try:
                cur.execute("SELECT 1 FROM user_jobs LIMIT 1")
                has_user_jobs = True
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass

            job_date_sql = ""
            job_date_params = []
            if start_date:
                job_date_sql += " AND j.scraped_at >= ?"
                job_date_params.append(f"{start_date} 00:00:00")
            if end_date:
                job_date_sql += " AND j.scraped_at <= ?"
                job_date_params.append(f"{end_date} 23:59:59")

            uj_date_sql = ""
            uj_date_params = []
            if start_date:
                uj_date_sql += " AND uj.evaluated_at >= ?"
                uj_date_params.append(f"{start_date} 00:00:00")
            if end_date:
                uj_date_sql += " AND uj.evaluated_at <= ?"
                uj_date_params.append(f"{end_date} 23:59:59")

            # 1. Total jobs: global harvest for admin, strictly own user_jobs for candidates
            if is_admin:
                cur.execute(f"SELECT COUNT(*) FROM jobs j WHERE 1=1 {job_date_sql}", job_date_params)
                row = cur.fetchone()
                total_jobs = row[0] if row else 0
            else:
                if has_user_jobs:
                    cur.execute(f"SELECT COUNT(*) FROM user_jobs uj JOIN jobs j ON uj.job_id = j.id WHERE uj.user_id = ? {job_date_sql}", [user_id] + job_date_params)
                    row = cur.fetchone()
                    total_jobs = row[0] if row else 0
                else:
                    total_jobs = 0

            # Bug #2: all-time twin of the query above - same table, same
            # scope, no date window - so both numbers come from one snapshot.
            if is_admin:
                cur.execute("SELECT COUNT(*) FROM jobs j")
                row = cur.fetchone()
                total_jobs_all_time = row[0] if row else 0
            elif has_user_jobs:
                cur.execute("SELECT COUNT(*) FROM user_jobs uj JOIN jobs j ON uj.job_id = j.id WHERE uj.user_id = ?", [user_id])
                row = cur.fetchone()
                total_jobs_all_time = row[0] if row else 0

            if has_user_jobs:
                # 2. Pending evaluations: global un-evaluated for admin, 0 for new candidate accounts
                if is_admin:
                    cur.execute("SELECT COUNT(*) FROM jobs j LEFT JOIN user_jobs uj ON j.id = uj.job_id AND uj.user_id = ? WHERE uj.id IS NULL", (user_id,))
                    row = cur.fetchone()
                    pending_evaluations = row[0] if row else 0
                else:
                    pending_evaluations = 0

                # 3. Total evaluated & approved for user
                cur.execute(f"SELECT COUNT(*) FROM user_jobs uj WHERE uj.user_id = ? {uj_date_sql}", [user_id] + uj_date_params)
                row = cur.fetchone()
                total_evaluated = row[0] if row else 0

                cur.execute(f"SELECT COUNT(*) FROM user_jobs uj WHERE uj.user_id = ? AND uj.status LIKE 'APPROVED%' {uj_date_sql}", [user_id] + uj_date_params)
                row = cur.fetchone()
                total_approved = row[0] if row else 0

                # Bug #2: all-time twins (same scope, no evaluated_at window).
                cur.execute("SELECT COUNT(*) FROM user_jobs uj WHERE uj.user_id = ?", [user_id])
                row = cur.fetchone()
                total_evaluated_all_time = row[0] if row else 0

                cur.execute("SELECT COUNT(*) FROM user_jobs uj WHERE uj.user_id = ? AND uj.status LIKE 'APPROVED%'", [user_id])
                row = cur.fetchone()
                total_approved_all_time = row[0] if row else 0

                # 4. AI Rejections breakdown for user
                cur.execute("SELECT status, COUNT(*) FROM user_jobs WHERE user_id = ? AND status LIKE 'REJECTED%' GROUP BY status", (user_id,))
                rej_raw = dict(cur.fetchall())

                # 5. Archetype distribution for approved
                cur.execute("""
                    SELECT LOWER(archetype) AS arch, COUNT(*) 
                    FROM user_jobs 
                    WHERE user_id = ? AND status LIKE 'APPROVED%' AND archetype IS NOT NULL AND archetype != '' 
                    GROUP BY LOWER(archetype)
                    ORDER BY COUNT(*) DESC
                """, (user_id,))
                archetype_distribution = dict(cur.fetchall())

                # 6. Uncompiled Approved Jobs for user
                cur.execute("""
                    SELECT COUNT(*) FROM jobs j
                    JOIN user_jobs uj ON j.id = uj.job_id AND uj.user_id = ?
                    LEFT JOIN applications a ON j.id = a.job_id AND a.user_id = ?
                    WHERE uj.status LIKE 'APPROVED%' AND a.id IS NULL
                """, (user_id, user_id))
                row = cur.fetchone()
                uncompiled_count = row[0] if row else 0

                cur.execute("""
                    SELECT j.id, j.company, j.title, j.location, uj.score, uj.archetype, uj.matched_skills, uj.gaps, j.url, j.scraped_at, j.date_posted
                    FROM jobs j
                    JOIN user_jobs uj ON j.id = uj.job_id AND uj.user_id = ?
                    LEFT JOIN applications a ON j.id = a.job_id AND a.user_id = ?
                    WHERE uj.status LIKE 'APPROVED%' AND a.id IS NULL
                    ORDER BY uj.score DESC, j.id DESC
                    LIMIT 30
                """, (user_id, user_id))
                for row in cur.fetchall():
                    ready_to_generate.append({
                        "id": row[0],
                        "company": row[1],
                        "title": row[2],
                        "location": row[3],
                        "score": row[4],
                        "archetype": row[5],
                        "matched_skills": row[6],
                        "gaps": row[7],
                        "url": row[8],
                        "job_url": row[8],
                        "scraped_at": row[9],
                        "date_posted": row[10] or row[9],
                    })
            else:
                # Fallback to evaluations if legacy DB
                cur.execute("SELECT COUNT(*) FROM jobs j LEFT JOIN evaluations e ON j.id = e.job_id WHERE e.id IS NULL")
                row = cur.fetchone()
                pending_evaluations = row[0] if row else 0

                cur.execute("SELECT COUNT(*) FROM evaluations")
                row = cur.fetchone()
                total_evaluated = row[0] if row else 0

                cur.execute("SELECT COUNT(*) FROM evaluations WHERE status LIKE 'APPROVED%'")
                row = cur.fetchone()
                total_approved = row[0] if row else 0

                # Legacy branch applies no date window, so windowed == all-time.
                total_evaluated_all_time = total_evaluated
                total_approved_all_time = total_approved

                cur.execute("SELECT status, COUNT(*) FROM evaluations WHERE status LIKE 'REJECTED%' GROUP BY status")
                rej_raw = dict(cur.fetchall())

                cur.execute("""
                    SELECT LOWER(archetype) AS arch, COUNT(*) 
                    FROM evaluations 
                    WHERE status LIKE 'APPROVED%' AND archetype IS NOT NULL AND archetype != '' 
                    GROUP BY LOWER(archetype)
                    ORDER BY COUNT(*) DESC
                """)
                archetype_distribution = dict(cur.fetchall())

            # Portal distribution from URLs: all jobs for admin, strictly user's jobs for candidates
            if is_admin:
                cur.execute("SELECT url FROM jobs WHERE url IS NOT NULL")
            else:
                if has_user_jobs:
                    cur.execute("""
                        SELECT j.url FROM jobs j
                        JOIN user_jobs uj ON j.id = uj.job_id
                        WHERE uj.user_id = ? AND j.url IS NOT NULL
                    """, (user_id,))
                else:
                    cur.execute("SELECT url FROM jobs WHERE 1=0")
            domains = [urlparse(r[0]).netloc.replace("www.", "") for r in cur.fetchall() if r[0]]
            portal_map = {
                "linkedin.com": "LinkedIn",
                "arbeitsagentur.de": "Bundesagentur",
                "de.indeed.com": "Indeed",
                "indeed.com": "Indeed",
                "xing.com": "Xing",
                "arbeitnow.com": "Arbeitnow",
                "arbeitnow.nl": "Arbeitnow",
                "service.bund.de": "Bund.de",
                "stepstone.de": "StepStone",
            }
            p_counts = Counter()
            for d in domains:
                p_counts[portal_map.get(d, "Direct / Company")] += 1
            portal_harvest = dict(p_counts.most_common(7))

            rej_map = {
                "REJECTED_LANGUAGE": "German B2/C1 Gate",
                "REJECTED_SENIORITY_EXP": "Seniority / Niche Gate",
                "REJECTED_TECH_MISMATCH": "Central Tech Mismatch",
                "REJECTED_STAFFING_AGENCY": "Staffing Agency",
                "REJECTED_NATIVE_EXCLUSIVE": "Native / Gov Security Gate",
                "REJECTED_ROLE_MISMATCH": "Role Mismatch",
            }
            ai_rejections = {rej_map.get(k, k): v for k, v in rej_raw.items()}
        except Exception as e_engine:
            logger.warning(f"Engine stats calculation warning: {e_engine}")
        finally:
            try:
                conn.close()
            except Exception:
                pass

        return {
            # Bug #2: every windowed count ships with its all-time twin from
            # the same snapshot, plus the computation time, so a stale or
            # inconsistent number is visible as such.
            "computed_at": datetime.now(timezone.utc).isoformat(),
            "counts": {
                "total_jobs": total_jobs,
                "total_jobs_all_time": total_jobs_all_time,
                "pending_evaluations": pending_evaluations,
                "total_evaluated": total_evaluated,
                "total_evaluated_all_time": total_evaluated_all_time,
                "total_approved": total_approved,
                "total_approved_all_time": total_approved_all_time,
                "total_applied": stages["applied"],
                "total_applied_all_time": stages_all_time["applied"],
                "ready_to_submit_count": len(ready_to_submit),
                "uncompiled_approved_count": uncompiled_count,
            },
            "ready_to_submit": ready_to_submit[:30],
            "ready_to_generate": ready_to_generate,
            "portal_harvest": portal_harvest,
            "ai_rejections": ai_rejections,
            "archetype_distribution": archetype_distribution,
            # Backwards compatibility
            "stages": stages,
            "conversions": {
                "applied_to_interview": applied_to_interview,
                "interview_to_offer": interview_to_offer,
            },
            "weekly_activity": weekly_activity,
            "top_recommendations": ready_to_generate[:5],
        }
    except Exception as e:
        logger.error(f"Failed to calculate funnel stats: {e}")
        raise HTTPException(status_code=500, detail=str(e))


def _get_ghosted_candidate_keys(user_id: int) -> set[tuple[str, str, str]]:
    """Return (company, title, url) keys for Applied apps >= 28d old without an APPROVED review item."""
    from datetime import datetime, timedelta, timezone
    from src.db.database import get_db_connection, is_postgres

    db_p = "data/karriere.db"
    if not (is_postgres() or os.path.exists(db_p)):
        return set()

    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=28)
    keys: set[tuple[str, str, str]] = set()
    try:
        with get_db_connection(db_p) as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT a.id, COALESCE(a.sent_at, a.applied_at), j.company, j.title, j.url
                FROM applications a
                JOIN jobs j ON a.job_id = j.id
                WHERE a.user_id = ? AND a.status = 'Applied'
                """,
                (user_id,),
            )
            candidates = cur.fetchall()
            if not candidates:
                return set()

            cur.execute(
                """
                SELECT DISTINCT application_id
                FROM email_review_queue
                WHERE user_id = ?
                  AND review_state = 'APPROVED'
                  AND application_id IS NOT NULL
                  AND raw_category IN ('INTERVIEWED', 'REJECTED', 'ACTION_REQUIRED')
                """,
                (user_id,),
            )
            approved_app_ids = {int(r[0]) for r in cur.fetchall() if r and r[0] is not None}

            for app_id, ts_str, company, title, url in candidates:
                if int(app_id) in approved_app_ids or not ts_str:
                    continue
                raw_ts = str(ts_str).strip()
                parsed = None
                for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
                    try:
                        parsed = datetime.strptime(raw_ts[:19] if len(raw_ts) >= 19 and fmt.endswith("%S") else raw_ts[:10], fmt).replace(tzinfo=timezone.utc)
                        break
                    except ValueError:
                        continue
                if parsed and parsed <= cutoff_dt:
                    keys.add((str(company or ""), str(title or ""), str(url or "")))
    except Exception as exc:
        logger.debug(f"Ghosted flag calculation skipped: {exc}")
    return keys


from pydantic import BaseModel


class EmailReviewApproveRequest(BaseModel):
    application_id: int | None = None


@router.get("/email-reviews")
def list_email_reviews(
    state: str = Query("PENDING"),
    current_user: dict = Depends(get_current_user),
):
    """List Gmail review queue items for the current user."""
    user_id = int(current_user.get("id") or 0)
    if user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required.")

    from src.db.database import get_db_connection, is_postgres
    db_p = "data/karriere.db"
    if not (is_postgres() or os.path.exists(db_p)):
        return {"items": []}

    with get_db_connection(db_p) as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT q.id, q.application_id, q.raw_category, q.suggested_status,
                   q.confidence, q.extracted_company, q.extracted_role, q.reason,
                   q.email_snippet, q.review_state, q.created_at,
                   pe.sender, pe.subject, pe.received_at,
                   j.company, j.title, a.status
            FROM email_review_queue q
            JOIN processed_emails pe ON q.processed_email_id = pe.id
            LEFT JOIN applications a ON q.application_id = a.id
            LEFT JOIN jobs j ON a.job_id = j.id
            WHERE q.user_id = ? AND q.review_state = ?
            ORDER BY q.id DESC
            """,
            (user_id, state.upper()),
        )
        items = []
        for row in cur.fetchall():
            items.append(
                {
                    "id": int(row[0]),
                    "application_id": row[1],
                    "raw_category": row[2],
                    "suggested_status": row[3],
                    "confidence": float(row[4] or 0.0),
                    "extracted_company": row[5],
                    "extracted_role": row[6],
                    "reason": row[7],
                    "email_snippet": row[8],
                    "review_state": row[9],
                    "created_at": row[10],
                    "sender": row[11],
                    "subject": row[12],
                    "received_at": row[13],
                    "matched_company": row[14],
                    "matched_role": row[15],
                    "current_status": row[16],
                }
            )
    return {"items": items}


@router.post("/email-reviews/{review_id}/approve")
def approve_email_review(
    review_id: int,
    body: EmailReviewApproveRequest | None = None,
    current_user: dict = Depends(get_current_user),
):
    """Approve an email review queue item and apply its CRM update."""
    from datetime import datetime, timezone
    from src.db.database import get_db_connection

    user_id = int(current_user.get("id") or 0)
    if user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required.")

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with get_db_connection("data/karriere.db") as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT id, application_id, raw_category, suggested_status, reason, review_state
            FROM email_review_queue
            WHERE id = ? AND user_id = ?
            LIMIT 1
            """,
            (review_id, user_id),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Review item not found")

        _, existing_app_id, raw_cat, suggested_status, reason, review_state = row
        if review_state != "PENDING":
            raise HTTPException(status_code=409, detail=f"Review item already {review_state}")

        target_app_id = (body.application_id if body and body.application_id is not None else existing_app_id)
        if raw_cat in ("INTERVIEWED", "REJECTED") and not target_app_id:
            raise HTTPException(status_code=400, detail="application_id is required to apply status update")

        if target_app_id is not None:
            cur.execute(
                "SELECT notes FROM applications WHERE id = ? AND user_id = ? LIMIT 1",
                (int(target_app_id), user_id),
            )
            app_row = cur.fetchone()
            if not app_row:
                raise HTTPException(status_code=404, detail="Target application not found")
            existing_notes = (app_row[0] or "").strip()

            if raw_cat in ("INTERVIEWED", "REJECTED"):
                note_line = f"[{today_str} Gmail] {reason or suggested_status}".strip()
                new_notes = f"{existing_notes}\n{note_line}".strip() if existing_notes else note_line
                cur.execute(
                    "UPDATE applications SET status = ?, notes = ? WHERE id = ? AND user_id = ?",
                    (suggested_status, new_notes, int(target_app_id), user_id),
                )
            elif raw_cat == "ACTION_REQUIRED":
                note_line = f"[{today_str} Gmail Action] {reason or 'Action required'}".strip()
                new_notes = f"{existing_notes}\n{note_line}".strip() if existing_notes else note_line
                cur.execute(
                    "UPDATE applications SET notes = ?, follow_up_at = ? WHERE id = ? AND user_id = ?",
                    (new_notes, today_str, int(target_app_id), user_id),
                )

        now_iso = datetime.now(timezone.utc).isoformat()
        cur.execute(
            """
            UPDATE email_review_queue
            SET review_state = 'APPROVED', application_id = ?, resolved_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (int(target_app_id) if target_app_id is not None else None, now_iso, review_id, user_id),
        )
        conn.commit()

    clear_data_caches()
    return {"approved": True, "review_id": review_id, "application_id": target_app_id}


@router.post("/email-reviews/{review_id}/dismiss")
def dismiss_email_review(
    review_id: int,
    current_user: dict = Depends(get_current_user),
):
    """Dismiss an email review queue item without touching applications."""
    from datetime import datetime, timezone
    from src.db.database import get_db_connection

    user_id = int(current_user.get("id") or 0)
    if user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required.")

    now_iso = datetime.now(timezone.utc).isoformat()
    with get_db_connection("data/karriere.db") as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT review_state FROM email_review_queue WHERE id = ? AND user_id = ? LIMIT 1",
            (review_id, user_id),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Review item not found")
        cur.execute(
            """
            UPDATE email_review_queue
            SET review_state = 'DISMISSED', resolved_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (now_iso, review_id, user_id),
        )
        conn.commit()

    return {"dismissed": True, "review_id": review_id}
