"""
scrapers/pipeline.py - Unified scrape filter, deduplication, and persistence pipeline.

Collapses the duplicated 9-stage filter + save_jobs_to_db logic shared across
portal scrapers (bund, xing, freehire, etc.) behind one testable interface.
"""

from typing import Callable
import pandas as pd

from src.core.logger import get_logger

logger = get_logger(__name__)


def run_filter_and_save(
    df: pd.DataFrame,
    portal: str,
    label: str | None = None,
    save_fn: Callable[[pd.DataFrame, str], int] | None = None,
    user_profile: dict | None = None,
) -> pd.DataFrame:
    """Apply standard date/noise/relevance/dedup filters and persist non-empty jobs.

    When a candidate profile is supplied, the tenant-aware filter engine is
    used instead of the global (admin) CS filter chain, so non-CS and
    non-admin tenants keep their own target roles and tech stacks.
    """
    tag = label or portal.capitalize()
    if df is None or df.empty:
        logger.info(f"[{tag}] No jobs found.")
        return pd.DataFrame() if df is None else df

    before = len(df)
    if user_profile:
        from src.scrapers.orchestrator import _apply_tenant_scrape_filters

        df = _apply_tenant_scrape_filters(df, user_profile, is_linkedin=False)
        logger.info(f"  {tag} Tenant Filter Pipeline: {len(df)} / {before} kept after dedup & filters.")
    else:
        from src.filters import (
            filter_cs_relevance,
            filter_date,
            filter_forbidden_tech,
            filter_job_type,
            filter_language,
            filter_noise,
            filter_seen_reposts,
            filter_seen_reposts_by_url,
            filter_seniority,
        )

        for fn in (
            filter_date,
            filter_noise,
            filter_seniority,
            filter_cs_relevance,
            filter_forbidden_tech,
            filter_language,
            filter_job_type,
            filter_seen_reposts,
            filter_seen_reposts_by_url,
        ):
            df = fn(df)

        logger.info(f"  {tag} Filter Pipeline: {len(df)} / {before} kept after dedup & filters.")
    if not df.empty:
        if save_fn is None:
            from src.db.database import save_jobs_to_db
            saved_cnt = save_jobs_to_db(df, portal=portal)
        else:
            saved_cnt = save_fn(df, portal)
        logger.info(f"  {tag}: Persisted {saved_cnt} fresh unique jobs to database.")
    return df
