"""Job dataset, candidate profile, and AI auto-tune filter endpoints.

Provides database-backed job views (approved, ungenerated, best jobs),
candidate profile retrieval, resume PDF parsing with AI, and dynamic
filter rules regeneration with keyword exclusion guardrails.
"""

import hashlib
import json
import os
import time
from typing import Any

import pandas as pd
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel

from src.ai.resume_parser import (
    ResumeParseError,
    _fallback_filter_rules,
    extract_filter_rules_with_ai,
    parse_resume_with_ai,
)
from src.core.logger import get_logger
from src.dashboard.cache import cache_get_json, cache_set_json
from src.dashboard.dismissals import sync_dismissals_from_json
from src.dashboard.routers.auth import get_current_user, require_authenticated_user
from src.dashboard.schemas import (
    ApprovedIndexEntry,
    CustomFieldsRequest,
    FilterRulesPayload,
)
from src.db.database import (
    get_db_connection,
    get_user_filter_rules,
    get_user_learned_fields,
    get_user_profile,
    is_postgres,
    save_user_filter_rules,
    save_user_learned_fields,
    save_user_profile,
)

logger = get_logger(__name__)

router = APIRouter(prefix="/api", tags=["jobs"])

DB_PATH = os.path.join('data', 'karriere.db')

CANDIDATE_DATASET_VIEWS = [
    'ungenerated_approved',
    'ai_approved',
    'best_jobs',
    'pre_ai',
    'filtered_out',
    'all_combined',
]

PORTAL_DATASET_VIEWS = [
    'linkedin',
    'indeed',
    'xing',
    'bund',
    'ba',
    'personio',
    'ashby',
    'greenhouse',
    'arbeitnow',
    'freehire',
]

DATASET_VIEWS = CANDIDATE_DATASET_VIEWS + PORTAL_DATASET_VIEWS


_SCHEMA_FLAGS_CACHE: dict[str, tuple[bool, bool, bool, bool]] = {}
_LAST_DISMISSAL_SYNC_AT: float = 0.0
_DISMISSAL_SYNC_INTERVAL_S: float = 60.0


def _reset_jobs_perf_caches() -> None:
    """Clear schema flag cache and dismissal sync throttle (used by tests)."""
    global _LAST_DISMISSAL_SYNC_AT
    _SCHEMA_FLAGS_CACHE.clear()
    _LAST_DISMISSAL_SYNC_AT = 0.0


def _maybe_sync_dismissals(db_path: str) -> None:
    """Run dismissal JSON sync at most once per minute on the hot read path."""
    global _LAST_DISMISSAL_SYNC_AT
    now = time.monotonic()
    if now - _LAST_DISMISSAL_SYNC_AT < _DISMISSAL_SYNC_INTERVAL_S:
        return
    _LAST_DISMISSAL_SYNC_AT = now
    sync_dismissals_from_json(db_path)


def _get_schema_flags(conn) -> tuple[bool, bool, bool, bool]:
    """Probe optional tables/columns once per backend target instead of per request."""
    cache_key = f"pg:{os.environ.get('DATABASE_URL', '')[:40]}" if is_postgres() else f"sqlite:{os.path.abspath(DB_PATH)}"
    cached = _SCHEMA_FLAGS_CACHE.get(cache_key)
    if cached is not None:
        return cached
    has_user_jobs = False
    has_portal_col = False
    has_run_id_col = False
    has_date_posted_col = False
    try:
        chk = conn.cursor()
        chk.execute("SELECT 1 FROM user_jobs LIMIT 1")
        has_user_jobs = True
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
    try:
        chk = conn.cursor()
        chk.execute("SELECT portal, run_id FROM jobs LIMIT 1")
        has_portal_col = True
        has_run_id_col = True
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
    try:
        chk = conn.cursor()
        chk.execute("SELECT date_posted FROM jobs LIMIT 1")
        has_date_posted_col = True
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
    flags = (has_user_jobs, has_portal_col, has_run_id_col, has_date_posted_col)
    _SCHEMA_FLAGS_CACHE[cache_key] = flags
    return flags


def _rows_to_dicts(cursor) -> list[dict[str, Any]]:
    cols = [d[0] for d in cursor.description] if cursor.description else []
    rows = cursor.fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        if isinstance(r, dict):
            out.append(dict(r))
        else:
            out.append(dict(zip(cols, r)))
    return out


def _normalize_single_job_row(row: dict[str, Any]) -> dict[str, Any]:
    """Normalize one job record dict without pandas overhead."""
    fs = str(row.get("first_seen") or "").strip()
    dp = str(row.get("date_posted") or "").strip()
    if not fs and dp:
        fs = dp
    if not dp and fs:
        dp = fs
    raw_score = row.get("score")
    if raw_score is None or raw_score == "":
        raw_score = row.get("match_score")
    try:
        score = int(float(raw_score)) if raw_score not in (None, "") else 0
    except (TypeError, ValueError):
        score = 0
    return {
        "company": row.get("company") or "Unknown Company",
        "title": row.get("title") or "",
        "job_url": row.get("job_url") or "",
        "location": row.get("location") or "Germany",
        "scraped_at": row.get("scraped_at") if row.get("scraped_at") is not None else "",
        "portal": row.get("portal") if row.get("portal") is not None else "",
        "date_posted": dp,
        "first_seen": fs,
        "gemini_status": row.get("gemini_status") or "UNMATCHED",
        "score": score,
        "gemini_score": score,
        "gemini_interview_chance": row.get("gemini_interview_chance") or "LOW",
        "target_archetype": row.get("target_archetype") or "",
        "gemini_matched_skills": row.get("gemini_matched_skills") or "",
        "gemini_gaps": row.get("gemini_gaps") or "",
        "gemini_summary": row.get("gemini_summary") or "",
        "evaluated_at": row.get("evaluated_at"),
        "matched_skills": row.get("matched_skills") or "",
        "ai_score": row.get("ai_score") or "",
        "ai_reason": row.get("ai_reason") or "",
        "description": row.get("description") or "",
    }


def _fast_clean_jobs_rows(rows: list[dict[str, Any]], *, dedup: bool = True) -> list[dict[str, Any]]:
    """Fast pure-Python replacement for pandas clean_jobs_df() on /api/jobs hot path.

    Avoids DataFrame construction, groupby().apply(), and merge() on 10K+ rows.
    """
    if not rows:
        return []
    normalized = [_normalize_single_job_row(r) for r in rows]
    if not dedup or len(normalized) <= 1:
        return normalized

    from src.core.dedup import normalize_company_entity, normalize_title_entity

    # Single-pass O(N) canonical dedup + portal aggregation (preserves input order).
    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    portals_by_key: dict[tuple[str, str], set[str]] = {}
    seen_urls: set[str] = set()
    result: list[dict[str, Any]] = []
    for item in normalized:
        url = str(item.get("job_url") or "").strip().lower().rstrip("/")
        c_norm = normalize_company_entity(item.get("company") or "")
        t_norm = normalize_title_entity(item.get("title") or "")
        p_raw = str(item.get("portal") or "").strip()
        if c_norm and t_norm:
            key = (c_norm, t_norm)
            if p_raw and p_raw.lower() != "none":
                portals_by_key.setdefault(key, set()).update(
                    tok.strip() for tok in p_raw.split(",") if tok.strip() and tok.strip().lower() != "none"
                )
            if key in by_key:
                continue
            by_key[key] = item
            if url:
                seen_urls.add(url)
            result.append(item)
        elif url and url in seen_urls:
            continue
        else:
            if url:
                seen_urls.add(url)
            result.append(item)

    for key, item in by_key.items():
        pset = portals_by_key.get(key)
        if pset:
            item["portal"] = ", ".join(sorted(pset))
    return result


def page_records(records: list, limit: int | None, offset: int):
    """Bug #3: opt-in server-side pagination for list endpoints.

    Without `limit` the endpoint keeps returning the plain list, so existing
    consumers (which filter client-side) are unaffected. With `limit` it
    returns a {total, limit, offset, items} envelope over the same filtered,
    ordered result, so a caller can page to the last row and `total` always
    matches the underlying count.
    """
    if limit is None:
        return records
    return {
        "total": len(records),
        "limit": limit,
        "offset": offset,
        "items": records[offset:offset + limit],
    }


def clean_jobs_df(df):
    """Normalize columns, fill missing dates (LinkedIn fallback), and cast types."""
    from datetime import datetime

    if df.empty:
        return df

    standard_cols = {
        "title": "",
        "company": "Unknown Company",
        "location": "Germany",
        "date_posted": "",
        "first_seen": "",
        "scraped_at": "",
        "score": 0,
        "matched_skills": "",
        "ai_score": "",
        "ai_reason": "",
        "job_url": "",
        "description": "",
    }

    if "match_score" in df.columns:
        if "score" in df.columns:
            df["score"] = df["score"].fillna(df["match_score"])
            df = df.drop(columns=["match_score"])
        else:
            df = df.rename(columns={"match_score": "score"})

    # Cross-fill first_seen <-> date_posted only when the other column has a
    # real value. Never invent today's date for a job that has no timestamp
    # at all - doing so made 1,189 un-dated rows appear under "Today Only".
    if "first_seen" in df.columns:
        df["first_seen"] = df["first_seen"].replace(r'^\s*$', pd.NA, regex=True)
    else:
        df["first_seen"] = pd.NA
    if "date_posted" in df.columns:
        df["date_posted"] = df["date_posted"].replace(r'^\s*$', pd.NA, regex=True)
    else:
        df["date_posted"] = pd.NA
    df["first_seen"] = df["first_seen"].fillna(df["date_posted"])
    df["date_posted"] = df["date_posted"].fillna(df["first_seen"])

    for col, default_val in standard_cols.items():
        if col not in df.columns:
            df[col] = default_val
        else:
            df[col] = df[col].fillna(default_val)

    df["score"] = pd.to_numeric(df["score"], errors="coerce").fillna(0).astype(int)

    # Cross-portal deduplication via 5-tier canonical dedup engine
    from src.core.dedup import dedup_job_dataframe, normalize_company_entity, normalize_title_entity

    if "portal" in df.columns and len(df) > 1:
        comp_col = "company" if "company" in df.columns else None
        title_col = "title" if "title" in df.columns else None
        if comp_col and title_col:
            df["_c_norm"] = df[comp_col].apply(normalize_company_entity)
            df["_t_norm"] = df[title_col].apply(normalize_title_entity)
            valid_keys = (df["_c_norm"] != "") & (df["_t_norm"] != "")
            if valid_keys.any():
                portal_agg = (
                    df[valid_keys].groupby(["_c_norm", "_t_norm"])["portal"]
                    .apply(lambda s: ", ".join(sorted({str(p).strip() for p in s if p and str(p).strip() and str(p).lower() != "none"})))
                    .reset_index()
                    .rename(columns={"portal": "_combined_portals"})
                )
                df = df.merge(portal_agg, on=["_c_norm", "_t_norm"], how="left")
                df["portal"] = df["_combined_portals"].where(df["_combined_portals"].notna() & (df["_combined_portals"].str.len() > 0), df["portal"])
                df = df.drop(columns=["_combined_portals"], errors="ignore")
            df = df.drop(columns=["_c_norm", "_t_norm"], errors="ignore")

    df = dedup_job_dataframe(df, keep_longest_desc=True)

    return df.astype(object).where(pd.notnull(df), None)


@router.get("/files", response_model=list[str])
@router.get("/datasets", response_model=list[str])
def list_datasets(current_user: dict[str, Any] = Depends(get_current_user)):
    """Return the queryable dataset view names scoped to authentication state."""
    user_id = current_user.get("id", 0)
    if user_id <= 0:
        return PORTAL_DATASET_VIEWS
    return DATASET_VIEWS


@router.get("/approved-index", response_model=list[ApprovedIndexEntry])
def approved_index():
    """Lightweight index of approved jobs for client-side lookups."""
    conn = None
    try:
        if not is_postgres() and not os.path.exists(DB_PATH):
            return []
        conn = get_db_connection(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("""
            SELECT j.title, j.company, j.url
            FROM jobs j
            JOIN evaluations e ON e.job_id = j.id
            WHERE e.status LIKE 'APPROVED%' AND e.status != 'USER_DISMISSED'
        """)
        rows = [{"title": r[0], "company": r[1], "job_url": r[2]} for r in cursor.fetchall()]
        conn.close()
        return rows
    except Exception as e:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/job-descriptions")
def job_descriptions(
    urls: str = Query(""),
    company: str = Query(""),
    position: str = Query(""),
):
    """Resolve job descriptions by URL, falling back to (company, position)."""
    try:
        from src.db.repositories import JobsRepository
        company = company.strip()
        position = position.strip()
        target_urls = [u.strip() for u in urls.split(',') if u.strip()]
        fallback = [(company, position)] if (company and position) else []
        raw_map = JobsRepository.fetch_descriptions(target_urls, fallback_pairs=fallback, db_path=DB_PATH)
        desc_map = {u: raw_map[u] for u in target_urls if u in raw_map}
        if (not desc_map or not any(desc_map.values())) and company and position:
            comp_desc = raw_map.get(f"{company}|{position}")
            if comp_desc:
                desc_map['_found_by_comp_pos'] = comp_desc
                if urls:
                    desc_map[urls] = comp_desc
        return desc_map
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/jobs")
def list_jobs(
    file: str | None = Query(None),
    dataset: str | None = Query(None),
    portal: str | None = Query(None),
    stage: str | None = Query(None),
    verdict: str | None = Query(None),
    min_score: int | None = Query(None),
    run_id: int | None = Query(None),
    # Bug #3: opt-in server-side pagination. Without `limit` the endpoint
    # returns the full list as before; with it, a {total, limit, offset,
    # items} envelope. (No response_model: the envelope is a dict, not a list.)
    limit: int | None = Query(None, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    current_user: dict[str, Any] = Depends(get_current_user),
):
    """Return job records for a named SQLite/Postgres view, scoped to calling user.
    Supports both legacy dataset names and orthogonal portal/stage/verdict/run_id filters.
    """
    if not is_postgres() and not os.path.exists(DB_PATH):
        return page_records([], limit, offset)

    conn = None
    try:
        _maybe_sync_dismissals(DB_PATH)
        raw_dataset = (file or dataset or "").lower().strip()
        user_id = current_user.get("id", 0)

        cache_sig = json.dumps(
            {
                "u": user_id,
                "d": raw_dataset,
                "p": (portal or "").lower().strip(),
                "s": (stage or "").lower().strip(),
                "v": (verdict or "").lower().strip(),
                "m": min_score,
                "r": run_id,
            },
            sort_keys=True,
        )
        sig_hash = hashlib.sha256(cache_sig.encode('utf-8')).hexdigest()[:16]
        jobs_cache_key = f"jobs:{user_id}:{sig_hash}"
        page_cache_key = f"jobs:pg:{user_id}:{sig_hash}:{limit}:{offset}" if limit is not None else ""
        count_cache_key = f"jobs:cnt:{user_id}:{sig_hash}"

        if limit is not None:
            cached_page = cache_get_json(page_cache_key)
            if cached_page is not None:
                return cached_page
        else:
            cached_jobs = cache_get_json(jobs_cache_key)
            if cached_jobs is not None:
                return cached_jobs

        conn = get_db_connection(DB_PATH)

        has_user_jobs, has_portal_col, has_run_id_col, has_date_posted_col = _get_schema_flags(conn)

        from src.scrapers.routing import normalize_portal_slug, build_portal_filter_sql
        portal_select = "j.portal" if has_portal_col else "'' as portal"
        date_posted_select = "j.date_posted" if has_date_posted_col else "''"

        # In multi-tenant SaaS mode, unauthenticated guests see zero evaluated/approved feeds
        if has_user_jobs and user_id <= 0:
            eval_only_datasets = (
                'ungenerated_approved',
                'pending_generation',
                'ai_approved',
                'all_combined',
                'best_jobs',
                'filtered_out',
                'disqualified',
            )
            if any(k in raw_dataset for k in eval_only_datasets) or verdict or min_score:
                conn.close()
                return page_records([], limit, offset)

            # Public unauthenticated view: raw scraped jobs, no private match scores
            base_select = f'''
            SELECT j.company, j.title, j.url as job_url, j.location, j.scraped_at,
                   {portal_select},
                   {date_posted_select} as date_posted, j.scraped_at as first_seen,
                   'UNMATCHED' as gemini_status,
                   0 as score,
                   0 as gemini_score,
                   'LOW' as gemini_interview_chance,
                   '' as target_archetype,
                   '' as gemini_matched_skills,
                   '' as gemini_gaps,
                   '' as gemini_summary,
                   NULL as evaluated_at
            FROM jobs j
            '''
            target_p = normalize_portal_slug(portal or raw_dataset)
            guest_url_fallbacks = {
                'linkedin': "(j.url LIKE '%linkedin.com%' OR j.url LIKE '%licdn%')",
                'indeed': "j.url LIKE '%indeed.%'",
                'xing': "j.url LIKE '%xing.com%'",
                'ba': "j.url LIKE '%arbeitsagentur.de%'",
                'bund': "(j.url LIKE '%bund.de%' OR j.url LIKE '%interamt.de%')",
                'personio': "j.url LIKE '%personio%'",
                'ashby': "j.url LIKE '%ashbyhq%'",
                'greenhouse': "(j.url LIKE '%greenhouse.io%' OR j.url LIKE '%gh_jid%')",
                'arbeitnow': "j.url LIKE '%arbeitnow%'",
                'freehire': "j.url LIKE '%freehire%'",
            }
            if target_p in guest_url_fallbacks:
                portal_cond, portal_params = build_portal_filter_sql(
                    target_p, fallback_sql=guest_url_fallbacks[target_p]
                )
            elif target_p and target_p != 'all':
                portal_cond, portal_params = build_portal_filter_sql(
                    target_p, fallback_sql="j.url LIKE ?", fallback_params=[f"%{target_p}%"]
                )
            else:
                portal_cond, portal_params = "1=1", []

            q = base_select + f" WHERE {portal_cond} ORDER BY j.id DESC LIMIT 100"
            cur = conn.cursor()
            cur.execute(q, portal_params or [])
            rows = _rows_to_dicts(cur)
            conn.close()
            records = _fast_clean_jobs_rows(rows)
            cache_set_json(jobs_cache_key, records)
            return page_records(records, limit, offset)

        is_admin = current_user.get("role") == "admin"
        eval_alias = "uj" if has_user_jobs else "e"
        base_select = f'''
        SELECT j.company, j.title, j.url as job_url, j.location, j.scraped_at,
               {portal_select},
               {date_posted_select} as date_posted, j.scraped_at as first_seen,
               COALESCE({eval_alias}.status, 'UNMATCHED') as gemini_status,
               COALESCE({eval_alias}.score, 0) as score,
               COALESCE({eval_alias}.score, 0) as gemini_score,
               COALESCE({eval_alias}.chance, 'LOW') as gemini_interview_chance,
               COALESCE({eval_alias}.archetype, '') as target_archetype,
               COALESCE({eval_alias}.matched_skills, '') as gemini_matched_skills,
               COALESCE({eval_alias}.gaps, '') as gemini_gaps,
               COALESCE({eval_alias}.summary, '') as gemini_summary,
               {eval_alias}.evaluated_at
        FROM jobs j
        '''

        eval_join_inner = f"JOIN user_jobs uj ON uj.job_id = j.id AND uj.user_id = ?" if has_user_jobs else "JOIN evaluations e ON e.job_id = j.id"
        eval_join_left = f"LEFT JOIN user_jobs uj ON uj.job_id = j.id AND uj.user_id = ?" if has_user_jobs else "LEFT JOIN evaluations e ON e.job_id = j.id"

        # Special Case: ungenerated_approved / pending_generation
        if ('ungenerated_approved' in raw_dataset or 'pending_generation' in raw_dataset or stage == 'ungenerated') and not (portal or run_id):
            cur = conn.cursor()
            app_user_filter = "WHERE a.user_id = ?" if has_user_jobs else "WHERE 1=1"
            app_params = [user_id] if has_user_jobs else []
            cur.execute(f"""
                SELECT LOWER(j.url), LOWER(SUBSTR(j.company, 1, 15)), LOWER(SUBSTR(j.title, 1, 20))
                FROM applications a
                JOIN jobs j ON a.job_id = j.id
                {app_user_filter}
                AND a.cv_pdf_path IS NOT NULL AND a.cv_pdf_path != ''
            """, app_params)
            applied_urls = set()
            applied_keys = set()
            for r in cur.fetchall():
                if r[0]:
                    applied_urls.add(r[0].strip().lower())
                if r[1] and r[2]:
                    applied_keys.add((r[1].strip().lower(), r[2].strip().lower()))

            app_join_cond = "AND a.user_id = ?" if has_user_jobs else ""
            q = base_select + f'''
            {eval_join_inner}
            LEFT JOIN applications a ON a.job_id = j.id {app_join_cond}
            WHERE {eval_alias}.status LIKE 'APPROVED%' 
              AND {eval_alias}.score >= 85
              AND {eval_alias}.status != 'USER_DISMISSED'
              AND (a.id IS NULL OR a.cv_pdf_path IS NULL OR a.cv_pdf_path = '')
            ORDER BY {eval_alias}.score DESC, j.id DESC
            '''
            params = ([user_id] if has_user_jobs else []) + ([user_id] if has_user_jobs else [])
            cur.execute(q, params)
            rows = _rows_to_dicts(cur)
            conn.close()

            if rows:
                filtered_rows = []
                for row in rows:
                    u = str(row.get('job_url') or '').strip().lower()
                    co = str(row.get('company') or '').strip().lower()[:15]
                    ti = str(row.get('title') or '').strip().lower()[:20]
                    if u in applied_urls or (co, ti) in applied_keys:
                        continue
                    filtered_rows.append(row)
                rows = filtered_rows

            records = _fast_clean_jobs_rows(rows)
            cache_set_json(jobs_cache_key, records)
            return page_records(records, limit, offset)

        # Orthogonal Query Builder
        params = [user_id] if has_user_jobs else []
        q_where: list[str] = []

        is_pre_ai = (stage in ('pre_ai', 'inbox')) or (raw_dataset == 'pre_ai')
        is_approved_only = (verdict == 'approved') or (raw_dataset in ('ai_approved', 'best_jobs'))
        is_rejected_only = (verdict == 'rejected') or (raw_dataset in ('filtered_out', 'disqualified'))

        if is_pre_ai:
            q_join = eval_join_left
            q_where.append(f"{eval_alias}.id IS NULL")
            if has_user_jobs and not is_admin:
                q_where.append("""(
                    j.scraped_by_user_id = ? 
                    OR j.run_id IN (SELECT id FROM scraper_runs WHERE user_id = ?)
                )""")
                params.extend([user_id, user_id])
        elif is_approved_only:
            q_join = eval_join_inner
            q_where.append(f"{eval_alias}.status LIKE 'APPROVED%' AND {eval_alias}.status != 'USER_DISMISSED'")
            if raw_dataset == 'best_jobs' or (min_score is not None and min_score > 0):
                score_cutoff = int(min_score) if (min_score is not None and min_score > 0) else 40
                q_where.append(f"COALESCE({eval_alias}.score, 0) >= ?")
                params.append(score_cutoff)
        elif is_rejected_only:
            q_join = eval_join_inner
            q_where.append(f"{eval_alias}.status LIKE 'REJECTED%' AND {eval_alias}.status != 'USER_DISMISSED'")
        else:
            # Default / Portal / All combined / Run ID view
            q_join = eval_join_left
            q_where.append(f"COALESCE({eval_alias}.status, '') != 'USER_DISMISSED'")
            if has_user_jobs and not is_admin and not (portal or raw_dataset in PORTAL_DATASET_VIEWS or run_id):
                q_where.append(f"{eval_alias}.id IS NOT NULL")
            elif has_user_jobs and not is_admin:
                q_where.append("""(
                    uj.id IS NOT NULL 
                    OR j.scraped_by_user_id = ? 
                    OR j.run_id IN (SELECT id FROM scraper_runs WHERE user_id = ?)
                )""")
                params.extend([user_id, user_id])

        # Portal filter
        raw_portal = (portal or "").lower().strip()
        if not raw_portal and raw_dataset in PORTAL_DATASET_VIEWS:
            raw_portal = raw_dataset
        target_portal = normalize_portal_slug(raw_portal) if raw_portal and raw_portal != "all" else raw_portal

        if target_portal and target_portal != "all":
            url_fallbacks = {
                "linkedin": "(j.url LIKE '%linkedin.com%' OR j.url LIKE '%licdn%')",
                "indeed": "j.url LIKE '%indeed.%'",
                "xing": "j.url LIKE '%xing.com%'",
                "bund": "(j.url LIKE '%bund.de%' OR j.url LIKE '%interamt.de%')",
                "ba": "j.url LIKE '%arbeitsagentur.de%'",
                "personio": "j.url LIKE '%personio%'",
                "ashby": "j.url LIKE '%ashbyhq%'",
                "greenhouse": "(j.url LIKE '%greenhouse.io%' OR j.url LIKE '%gh_jid%')",
                "arbeitnow": "j.url LIKE '%arbeitnow%'",
                "freehire": "j.url LIKE '%freehire%'",
            }
            if target_portal in url_fallbacks:
                fallback_cond = url_fallbacks[target_portal]
                if has_portal_col:
                    portal_sql, portal_params = build_portal_filter_sql(
                        target_portal, fallback_sql=fallback_cond
                    )
                    q_where.append(portal_sql)
                    params.extend(portal_params)
                else:
                    q_where.append(fallback_cond)
            else:
                if has_portal_col:
                    portal_sql, portal_params = build_portal_filter_sql(
                        target_portal, fallback_sql="j.url LIKE ?",
                        fallback_params=[f"%{target_portal}%"],
                    )
                    q_where.append(portal_sql)
                    params.extend(portal_params)
                else:
                    q_where.append("j.url LIKE ?")
                    params.append(f"%{target_portal}%")

        # Run ID filter
        if has_run_id_col and run_id is not None and run_id > 0:
            q_where.append("(j.run_id = ? OR uj.run_id = ?)")
            params.extend([run_id, run_id])

        # Min score filter
        if min_score is not None and min_score > 0 and not is_approved_only:
            q_where.append(f"COALESCE({eval_alias}.score, 0) >= ?")
            params.append(int(min_score))

        where_clause = " AND ".join(q_where) if q_where else "1=1"
        order_clause = f"ORDER BY COALESCE({eval_alias}.score, 0) DESC, j.id DESC"
        if is_pre_ai:
            order_clause = "ORDER BY j.id DESC LIMIT 200"

        # Fast SQL-level pagination path (caches small ~45 KB page instead of 9+ MB full dump).
        if limit is not None and not is_pre_ai:
            cached_total = cache_get_json(count_cache_key)
            if isinstance(cached_total, int):
                total = cached_total
            else:
                cnt_cur = conn.cursor()
                cnt_cur.execute(f"SELECT COUNT(*) FROM jobs j\n{q_join}\nWHERE {where_clause}", params)
                cnt_row = cnt_cur.fetchone()
                total = int(cnt_row[0]) if cnt_row else 0
                cache_set_json(count_cache_key, total, ttl=60)
            q_page = f"{base_select}\n{q_join}\nWHERE {where_clause}\n{order_clause}\nLIMIT ? OFFSET ?"
            page_cur = conn.cursor()
            page_cur.execute(q_page, params + [int(limit), int(offset)])
            rows = _rows_to_dicts(page_cur)
            conn.close()
            items = _fast_clean_jobs_rows(rows, dedup=False)
            payload = {
                "total": total,
                "limit": limit,
                "offset": offset,
                "items": items,
            }
            cache_set_json(page_cache_key, payload, ttl=60)
            return payload

        q = f"{base_select}\n{q_join}\nWHERE {where_clause}\n{order_clause}"
        cur = conn.cursor()
        cur.execute(q, params)
        rows = _rows_to_dicts(cur)
        conn.close()
        records = _fast_clean_jobs_rows(rows)
        cache_set_json(jobs_cache_key, records)
        return page_records(records, limit, offset)
    except Exception as e:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        raise HTTPException(status_code=500, detail=str(e))


class JobSearchPreferencesPayload(BaseModel):
    branch: str = ""
    titles: list[str] = []
    countries: list[str] = ["Germany"]
    cities: list[str] = []
    remote: str = "hybrid"


@router.get("/profile")
def get_candidate_profile(current_user: dict[str, Any] = Depends(get_current_user)):
    """Return candidate profile facts, verified projects, and skills taxonomy for current user."""
    try:
        user_id = current_user.get("id", 0)
        is_admin = current_user.get("role") == "admin" or user_id == 1
        saved = get_user_profile(user_id) if user_id > 0 else None

        if saved:
            p = saved
            has_profile = True
        elif is_admin:
            from src.core import config
            loaded = config.load_candidate_profile()
            if loaded and loaded.get("personal_info", {}).get("name"):
                p = loaded
                has_profile = True
                if user_id > 0:
                    try:
                        save_user_profile(user_id, p)
                    except Exception:
                        pass
            else:
                has_profile = False
                p = {}
        else:
            has_profile = False
            p = {}

        if not p:
            # Blank starter template for guest or new SaaS user
            p = {
                "personal_info": {
                    "name": current_user.get("full_name", "") if user_id > 0 else "",
                    "email": current_user.get("email", "") if user_id > 0 else "",
                },
                "education": [],
                "experience": [],
                "skills": {},
                "languages": {},
                "projects": [],
                "experience_summary": "",
                "job_search_preferences": {},
                "screening_answers": {},
                "target_titles": [],
                "archetype": "",
            }

        # 1. Normalize structured work experience so both schema formats (title/employer vs role/company) are standardized
        raw_experiences = p.get("experience", [])
        raw_summary = p.get("experience_summary", "")
        experiences = []
        if raw_experiences:
            for exp in raw_experiences:
                if isinstance(exp, dict):
                    role = exp.get("role") or exp.get("title") or exp.get("position") or ""
                    company = exp.get("company") or exp.get("employer") or exp.get("organization") or ""
                    period = exp.get("period") or exp.get("dates") or ""
                    desc = exp.get("description") or ""
                    if not desc and exp.get("responsibilities"):
                        resps = exp.get("responsibilities")
                        if isinstance(resps, list):
                            desc = " • ".join(resps)
                        else:
                            desc = str(resps)
                    experiences.append({
                        "role": role,
                        "company": company,
                        "period": period,
                        "description": desc,
                    })
        elif raw_summary:
            import re
            for line in raw_summary.split("\n"):
                line = line.strip()
                if line.startswith("- "):
                    m = re.match(r"^-\s*([^,]+),\s*([^(]+)\s*\(([^)]+)\):\s*(.+)$", line)
                    if m:
                        role, company, period, desc = m.groups()
                        experiences.append({
                            "role": role.strip(),
                            "company": company.strip(),
                            "period": period.strip(),
                            "description": desc.strip(),
                        })

        # 2. Normalize education so both formats (institution/period/thesis vs university/graduation_year/details) are standardized
        raw_education = p.get("education", [])
        education = []
        if raw_education:
            for edu in raw_education:
                if isinstance(edu, dict):
                    degree = edu.get("degree") or ""
                    university = edu.get("university") or edu.get("institution") or ""
                    grad_year = edu.get("graduation_year") or edu.get("period") or edu.get("year") or ""
                    details = edu.get("details") or edu.get("thesis") or ""
                    if not details and edu.get("coursework_highlights"):
                        cw = edu.get("coursework_highlights")
                        details = " • ".join(cw) if isinstance(cw, list) else str(cw)
                    education.append({
                        "degree": degree,
                        "university": university,
                        "graduation_year": grad_year,
                        "details": details,
                    })

        return {
            "user_id": user_id,
            "has_profile": has_profile,
            "personal_info": p.get("personal_info", {}),
            "target_titles": p.get("target_titles", []),
            "archetype": p.get("archetype", ""),
            "education": education,
            "experience": experiences,
            "skills": p.get("skills", {}),
            "languages": p.get("languages", {}),
            "projects": p.get("projects", []),
            "experience_summary": raw_summary,
            "job_search_preferences": p.get("job_search_preferences", {}),
            "screening_answers": p.get("screening_answers") if isinstance(p.get("screening_answers"), dict) else {},
            "integrity_status": "Verified Candidate Profile • Authenticated" if is_admin else "AI-Extracted Candidate Profile",
        }
    except Exception as e:
        logger.error(f"Failed to load candidate profile: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/profile")
@router.put("/profile")
def update_candidate_profile(
    body: dict[str, Any],
    current_user: dict[str, Any] = Depends(require_authenticated_user),
):
    """Save or update candidate profile facts for current user."""
    user_id = current_user.get("id")
    if not user_id or user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required")
    success = save_user_profile(user_id, body)
    if not success:
        raise HTTPException(status_code=500, detail="Failed to save profile")
    return {"success": True, "user_id": user_id, "profile": body}


@router.post("/profile/parse-resume")
async def parse_candidate_resume(
    file: UploadFile = File(...),
    current_user: dict[str, Any] = Depends(require_authenticated_user),
):
    """Accept uploaded PDF resume, extract candidate background via AI, and persist to user profile."""
    user_id = int(current_user.get("id") or 0)
    if user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required.")
    filename = (file.filename or "").lower()
    if not filename.endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF resumes (.pdf) are supported.")

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded PDF file is empty.")

    if b"%PDF" not in content[:1024]:
        raise HTTPException(status_code=400, detail="Uploaded file header does not match valid PDF magic bytes.")

    try:
        parsed = parse_resume_with_ai(content, user_id=user_id)
    except ResumeParseError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error parsing resume: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to parse resume: {e}")

    # Automatically extract/tune domain filter rules grounded in parsed profile facts
    try:
        raw_text_summary = parsed.get("experience_summary") or ""
        filter_rules = extract_filter_rules_with_ai(
            resume_text=raw_text_summary,
            candidate_profile=parsed,
            user_id=user_id,
        )
    except Exception as e:
        logger.error(f"Failed to auto-tune filter rules on resume upload: {e}")
        filter_rules = _fallback_filter_rules("", parsed)

    parsed["filter_rules"] = filter_rules
    if filter_rules.get("target_titles") and not parsed.get("target_titles"):
        parsed["target_titles"] = filter_rules["target_titles"]

    user_id = current_user.get("id", 0)
    is_admin = current_user.get("role") == "admin" or user_id == 1

    parsed["has_profile"] = True
    parsed["integrity_status"] = "Verified Candidate Profile • Authenticated" if is_admin else "AI-Extracted Candidate Profile"

    if user_id > 0:
        if not parsed.get("job_search_preferences"):
            parsed["job_search_preferences"] = parsed.get("recommended_filters", {})
        save_user_profile(user_id, parsed)
        save_user_filter_rules(user_id, filter_rules)

    return {
        "success": True,
        "has_profile": True,
        "profile": parsed,
        "filter_rules": filter_rules,
        "recommendations": parsed.get("recommended_filters", {}),
    }


@router.post("/profile/preferences")
def save_candidate_preferences(
    payload: dict[str, Any],
    current_user: dict[str, Any] = Depends(require_authenticated_user),
):
    """Save job search/scraping preferences for current user."""
    user_id = current_user.get("id")
    if not user_id or user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required")
    pref_dict = payload if isinstance(payload, dict) else payload.model_dump()
    p = get_user_profile(user_id) or {}
    p["job_search_preferences"] = pref_dict
    if pref_dict.get("titles"):
        p["target_titles"] = pref_dict["titles"]
    save_user_profile(user_id, p)
    return {"success": True, "preferences": pref_dict}


@router.get("/profile/filter-rules")
def get_candidate_filter_rules(current_user: dict[str, Any] = Depends(get_current_user)):
    """Return active search & matching filter rules for current user."""
    user_id = current_user.get("id", 0)
    rules = get_user_filter_rules(user_id) if user_id > 0 else None
    return rules or {
        "discipline": "General Engineering",
        "target_titles": [],
        "inclusion_keywords": [],
        "exclusion_keywords": [],
        "seniority_level": "Junior/Mid",
        "min_years_experience": 0,
        "max_years_experience": 3,
        "summary": "",
    }


@router.post("/profile/filter-rules")
def save_candidate_filter_rules(
    payload: FilterRulesPayload,
    current_user: dict[str, Any] = Depends(require_authenticated_user),
):
    """Save custom search & matching filter rules for current user."""
    user_id = current_user.get("id")
    if not user_id or user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required")
    rules_dict = payload.model_dump()
    success = save_user_filter_rules(user_id, rules_dict)
    if not success:
        raise HTTPException(status_code=500, detail="Failed to save filter rules.")
    return {"success": True, "filter_rules": rules_dict}


@router.post("/profile/filter-rules/ai-generate")
def ai_generate_candidate_filter_rules(
    current_user: dict[str, Any] = Depends(require_authenticated_user),
):
    """Trigger AI extraction from candidate's profile facts and save new filter rules."""
    user_id = current_user.get("id")
    if not user_id or user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required")
    p = get_user_profile(user_id) or {}

    # Construct textual summary of candidate profile for extraction
    text_parts = []
    if p.get("experience_summary"):
        text_parts.append(f"Summary: {p['experience_summary']}")
    for exp in p.get("experience", []):
        if isinstance(exp, dict):
            text_parts.append(f"Role: {exp.get('role')} at {exp.get('company')}. {exp.get('description')}")
    for edu in p.get("education", []):
        if isinstance(edu, dict):
            text_parts.append(f"Education: {edu.get('degree')} at {edu.get('university') or edu.get('institution')}")
    raw_skills = p.get("skills")
    if isinstance(raw_skills, dict):
        for cat, skills in raw_skills.items():
            if isinstance(skills, list):
                text_parts.append(f"{cat}: {', '.join(str(s) for s in skills)}")
    elif isinstance(raw_skills, list):
        text_parts.append(f"Skills: {', '.join(str(s) for s in raw_skills)}")

    resume_context = "\n".join(text_parts).strip()
    generated = extract_filter_rules_with_ai(resume_context, candidate_profile=p)

    p["filter_rules"] = generated
    if generated.get("target_titles"):
        p["target_titles"] = generated["target_titles"]
    if user_id > 0:
        save_user_profile(user_id, p)
        save_user_filter_rules(user_id, generated)

    return {"success": True, "filter_rules": generated}


import tempfile
import threading

LEARNED_FIELDS_PATH = os.path.join("data", "learned_fields.json")
_LEARNED_FIELDS_LOCK = threading.Lock()


def _load_learned_fields() -> dict[str, str]:
    with _LEARNED_FIELDS_LOCK:
        if os.path.exists(LEARNED_FIELDS_PATH):
            try:
                with open(LEARNED_FIELDS_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        return data
            except Exception as e:
                logger.warning(f"Could not read learned fields from disk: {e}")
        return {}


def _save_learned_fields(fields: dict[str, str]) -> dict[str, str]:
    with _LEARNED_FIELDS_LOCK:
        target_dir = os.path.dirname(LEARNED_FIELDS_PATH) or "data"
        os.makedirs(target_dir, exist_ok=True)
        current = {}
        if os.path.exists(LEARNED_FIELDS_PATH):
            try:
                with open(LEARNED_FIELDS_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        current = data
            except Exception:
                current = {}

        for k, v in fields.items():
            k_clean = str(k).strip().lower()
            v_clean = str(v).strip()
            if k_clean and v_clean:
                current[k_clean] = v_clean

        tmp_fd, tmp_path = tempfile.mkstemp(dir=target_dir, prefix="learned_", suffix=".tmp")
        try:
            with open(tmp_fd, "w", encoding="utf-8") as f:
                json.dump(current, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, LEARNED_FIELDS_PATH)
        except Exception:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise

        return current


@router.get("/profile/custom-fields")
def get_custom_fields(current_user: dict[str, Any] = Depends(get_current_user)):
    """Return all saved and learned form fields for the current user."""
    user_id = current_user.get("id", 0)
    is_admin = current_user.get("role") == "admin"
    if not user_id or user_id <= 0:
        return {"fields": {}}
    if is_admin and LEARNED_FIELDS_PATH != os.path.join("data", "learned_fields.json"):
        return {"fields": _load_learned_fields()}
    db_fields = get_user_learned_fields(user_id)
    if not db_fields and is_admin:
        # Fallback to file for legacy local single-user mode
        disk_fields = _load_learned_fields()
        if disk_fields:
            save_user_learned_fields(user_id, disk_fields)
            return {"fields": disk_fields}
    return {"fields": db_fields}


@router.post("/profile/custom-fields")
def save_custom_fields(
    body: CustomFieldsRequest,
    current_user: dict[str, Any] = Depends(require_authenticated_user),
):
    """Store or update newly learned form fields scoped to current user."""
    user_id = current_user.get("id", 0)
    is_admin = current_user.get("role") == "admin"
    if not user_id or user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required")
    if is_admin and LEARNED_FIELDS_PATH != os.path.join("data", "learned_fields.json"):
        updated = _save_learned_fields(body.fields)
        return {"success": True, "count": len(updated), "fields": updated}
    updated = save_user_learned_fields(user_id, body.fields)
    if is_admin:
        _save_learned_fields(body.fields)
    return {"success": True, "count": len(updated), "fields": updated}


@router.delete("/profile/custom-fields")
def clear_custom_fields(current_user: dict[str, Any] = Depends(require_authenticated_user)):
    """Clear all saved learned form fields for the current user."""
    user_id = current_user.get("id", 0)
    is_admin = current_user.get("role") == "admin"
    if not user_id or user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required")
    from src.db.database import clear_user_learned_fields
    clear_user_learned_fields(user_id)
    if is_admin and os.path.exists(LEARNED_FIELDS_PATH):
        try:
            with open(LEARNED_FIELDS_PATH, "w", encoding="utf-8") as f:
                json.dump({}, f)
        except Exception:
            pass
    return {"success": True, "message": "All custom learned fields cleared."}



