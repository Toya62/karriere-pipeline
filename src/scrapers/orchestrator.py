# orchestrator.py - Pipeline core orchestrator

import os
import time
from datetime import datetime, timezone
import pandas as pd

from src.config import (
    BA_BROAD_QUERIES, BA_MAX_RESULTS,
    BOOLEAN_QUERIES, LINKEDIN_RESULTS_WANTED, MAX_APPLICANTS,
    OUTPUT_COLS,
)
from src.config import get_indeed_hours_old, get_linkedin_hours_old, get_max_days, get_window_tag
from src.filters import (
    apply_filters, filter_noise, filter_reposts, filter_seen_reposts,
    filter_seen_reposts_by_url, filter_against_existing_catalog, RESEARCH_ROLE_PAT
)
from src.db.file_io import dedup
from src.core.utils import _clean_desc, _plain_url, _has_desc
from src.core.known_jobs import filter_known_jobs
from src.core.logger import get_logger
logger = get_logger(__name__)

_ALL_TIME_FILES = []


def _compute_score(v) -> int:
    """Compute date freshness score (0 to 50, fallback 0 for missing/invalid)."""
    s = str(v).strip() if v is not None else ""
    if not s or s.lower() in ("nan", "none", "nat", "", "invalid"):
        return 0
    try:
        dt = pd.to_datetime(s, utc=True, errors="coerce")
        if pd.isna(dt):
            return 0
        now = datetime.now(tz=timezone.utc)
        age_hours = (now - dt).total_seconds() / 3600.0
        if age_hours < 24:
            return max(0, min(50, int(50 - age_hours)))
        return 0
    except Exception:
        return 0



from src.db.database import save_jobs_to_db



def finalise(
    df: pd.DataFrame,
    label: str,
    drop_cols: set | None = None,
    is_linkedin: bool = False,
) -> None:
    """Persist a portal's filtered jobs into the database (PostgreSQL or SQLite).

    The pipeline no longer writes CSVs - scrapers call save_jobs_to_db and
    the dashboard reads from the database through the unified database layer. The latest/all-time CSV
    arguments and the filter_against_existing_catalog step are vestigial
    from the old CSV-first architecture and are removed here.
    """
    if df.empty:
        logger.info(f"  {label}: no jobs to save.")
        return

    df = dedup(df)
    df = filter_noise(df)

    if df.empty:
        logger.info(f"  {label}: all jobs filtered by noise gate.")
        return

    if drop_cols:
        df = df.drop(columns=[c for c in drop_cols if c in df.columns])

    for col in [c for c in df.columns if c.startswith("_")]:
        df = df.drop(columns=[col])

    for col in ("site_name", "applicant_count", "is_remote", "num_applicants",
                "applicants", "listing_type", "is_reposted"):
        if col in df.columns:
            df = df.drop(columns=[col])

    if "description" in df.columns:
        df["description"] = df["description"].apply(
            lambda v: _clean_desc(str(v)) if v and str(v).strip() else ""
        )

    try:
        df["date_posted"] = pd.to_datetime(df["date_posted"], utc=True, errors="coerce").dt.strftime("%Y-%m-%d")
        df["date_posted"] = df["date_posted"].fillna("")
    except Exception:
        pass
    if "source_created_at" in df.columns:
        df["source_created_at"] = df["source_created_at"].fillna("").astype(str).str.slice(0, 10)

    from src.core.utils import get_german_timestamp_str
    now_stamp = get_german_timestamp_str()
    if "scraped_at" not in df.columns or df["scraped_at"].isna().all():
        df["scraped_at"] = now_stamp
    else:
        df["scraped_at"] = df["scraped_at"].fillna(now_stamp).replace("", now_stamp)

    df = filter_reposts(df)
    df = filter_known_jobs(df)
    df = filter_seen_reposts_by_url(df)
    df = filter_seen_reposts(df)

    if "date_posted" in df.columns:
        df = df.sort_values("date_posted", ascending=False, na_position="last").reset_index(drop=True)

    if "score" in df.columns:
        df["score"] = pd.to_numeric(df["score"], errors="coerce").fillna(0).astype(int)
        df = df[df["score"] >= 20].reset_index(drop=True)

    # Promote direct ATS or uncloaked company URL if available
    if "job_url_direct" in df.columns:
        valid_direct = df["job_url_direct"].fillna("").astype(str).str.strip()
        has_direct = (valid_direct != "") & (valid_direct != "nan") & (~valid_direct.str.lower().str.startswith("mailto:"))
        if has_direct.any():
            df.loc[has_direct, "job_url"] = valid_direct[has_direct]

    # Passive ATS slug harvester: auto-discover new Personio/Ashby endpoints from incoming stream
    try:
        from scripts.harvest_ats_slugs import extract_ats_slug_from_url, append_slug_to_seed
        for col_name in ("job_url", "job_url_direct"):
            if col_name in df.columns:
                for u in df[col_name].dropna():
                    res = extract_ats_slug_from_url(str(u))
                    if res:
                        ats_t, slug = res
                        append_slug_to_seed(ats_t, slug)
    except Exception as e:
        logger.debug(f"Passive ATS harvest error: {e}")

    for col in OUTPUT_COLS:
        if col not in df.columns:
            df[col] = ""
    df = df[OUTPUT_COLS]

    from src.scrapers.routing import normalize_portal_slug
    p_slug = normalize_portal_slug(label)

    try:
        saved_cnt = save_jobs_to_db(df, portal=p_slug)
        logger.info(f"  {label}: Persisted {saved_cnt} fresh unique jobs directly into Supabase PostgreSQL")
    except Exception as db_err:
        logger.error(f"  {label}: Failed to persist scraped jobs directly to database: {db_err}")
        raise

    no_desc_count = (df["description"].fillna("").str.strip() == "").sum()
    logger.info(f"\n  {label}: {len(df)} jobs processed.")
    if no_desc_count:
        logger.info(f"  {no_desc_count} job(s) have no description")
    logger.info("")

    for _, r in df.iterrows():
        is_res   = bool(RESEARCH_ROLE_PAT.search(str(r.get("title", ""))))
        tag      = " [R]" if is_res else ""
        has_d    = _has_desc(str(r.get("description", "")))
        desc_tag = "" if has_d else "  [no desc - open link]"
        logger.info(f"  * {str(r['title'])[:55]}{tag}{desc_tag}")
        logger.info(f"    {str(r['company'])[:40]} | {str(r['location'])[:35]}")
        logger.info(f"    {_plain_url(str(r.get('job_url', ''))[:110])}")
        logger.info("")


def _apply_tenant_scrape_filters(
    df: pd.DataFrame,
    user_profile: dict,
    *,
    is_linkedin: bool = False,
) -> pd.DataFrame:
    """Apply baseline portal hygiene + dynamic per-user filters before DB save.

    Prevents LinkedIn/Indeed from flooding the DB with reposts, expired roles,
    high-applicant listings, staffing-agency ads, non-fulltime jobs, or
    senior/forbidden-tech mismatches while maintaining multi-tenant isolation.
    """
    if df.empty:
        return df

    from src.core.dynamic_filters import UserFilterContext, filter_job_for_user
    from src.core.filters import (
        filter_applicants,
        filter_date,
        filter_empty_description,
        filter_experience,
        filter_forbidden_tech,
        filter_job_type,
        filter_reposted,
    )

    if is_linkedin:
        df = filter_reposted(df)
    df = filter_date(df, is_linkedin=is_linkedin)
    df = filter_empty_description(df)
    if is_linkedin:
        df = filter_applicants(df)
    if df.empty:
        return df

    from src.ai.matcher import _is_admin_cs_profile
    ctx = UserFilterContext.from_profile(user_profile)
    if _is_admin_cs_profile(user_profile):
        # Apply global filter_config.yml tech/experience/job-type gates strictly for the
        # admin profile so non-admin SaaS tenants (e.g. React, .NET, Spring Boot, or
        # Werkstudent seekers) never get filtered by Toyanath's personal blacklist.
        if ctx.is_junior_mid:
            df = filter_experience(df)
        if ctx.reject_non_fulltime:
            df = filter_job_type(df)
        df = filter_forbidden_tech(df)

    if df.empty:
        return df

    approved_rows = []
    for _, row in df.iterrows():
        keep, _ = filter_job_for_user(row.to_dict(), ctx)
        if keep:
            approved_rows.append(row)
    return pd.DataFrame(approved_rows) if approved_rows else pd.DataFrame(columns=df.columns)


def run_scrape_linkedin(queries: list[str] = None, location: str = None, user_profile: dict = None):
    linkedin_hours_old = get_linkedin_hours_old()
    active_queries = queries or BOOLEAN_QUERIES
    target_loc = location or "Germany"
    logger.info("\n" + "=" * 46)
    logger.info(f"  LinkedIn Fast Scraper (Two-Phase) [{target_loc}]")
    logger.info("  Window : last 24h (LinkedIn always 24h)")
    logger.info(f"  Queries: {len(active_queries)} high-yield boolean terms")
    logger.info("  Output : Supabase PostgreSQL")
    logger.info(f"  Applicant cap: < {MAX_APPLICANTS}")
    logger.info("=" * 46 + "\n")

    from src.scrapers.linkedin import scrape_linkedin, hydrate_linkedin_jobs

    li_frames = []
    deep_mode = os.getenv("SCRAPE_DEEP", "false").lower() in ("true", "1", "yes")
    offsets = [0, 25] if deep_mode else [0]

    for offset in offsets:
        offset_tag = f" (offset {offset})" if offset else ""
        for query in active_queries:
            try:
                if offset == 0:
                    jobs = scrape_linkedin(query, results_wanted=LINKEDIN_RESULTS_WANTED, hours_old=linkedin_hours_old, location=target_loc)
                else:
                    jobs = scrape_linkedin(query, results_wanted=LINKEDIN_RESULTS_WANTED, hours_old=linkedin_hours_old, offset=offset, location=target_loc)
                count = 0 if jobs is None or jobs.empty else len(jobs)
                if count:
                    li_frames.append(jobs)
                logger.info(f"  '{query[:35]}...'{offset_tag}: {count} rows (metadata)")
            except Exception as exc:
                logger.info(f"  Warning: '{query[:35]}...' failed: {exc}")
            time.sleep(1)

    li_df = pd.concat(li_frames, ignore_index=True) if li_frames else pd.DataFrame()
    if not li_df.empty:
        raw_scraped_cnt = len(li_df)
        logger.info(f"\n  Raw LinkedIn jobs: {raw_scraped_cnt}")
        li_df = dedup(li_df)
        li_df = filter_known_jobs(li_df)
        li_df = filter_against_existing_catalog(li_df)
        unseen_cnt = len(li_df)
        skipped_seen = raw_scraped_cnt - unseen_cnt
        if skipped_seen > 0:
            logger.info(f"  ⚡ Skipped {skipped_seen} already-cataloged jobs before HTTP hydration!")

        # Only hydrate descriptions for fresh unseen jobs!
        if unseen_cnt > 0:
            li_df = hydrate_linkedin_jobs(li_df, max_workers=8)
            if user_profile:
                li_df = _apply_tenant_scrape_filters(li_df, user_profile, is_linkedin=True)
            else:
                li_df = apply_filters(li_df, is_linkedin=True)
        else:
            logger.info("  No fresh unseen LinkedIn jobs in this run - finished fast without network waste.")

    finalise(li_df, "LinkedIn", is_linkedin=True)


def run_scrape_indeed(queries: list[str] = None, location: str = None, country_indeed: str = None, user_profile: dict = None):
    from src.config import INDEED_RESULTS_WANTED
    indeed_hours_old = get_indeed_hours_old()
    active_queries = queries or BOOLEAN_QUERIES
    target_loc = location or "Germany"
    target_country = (country_indeed or "germany").lower()
    logger.info("\n" + "=" * 46)
    logger.info(f"  Indeed Scraper [{target_loc} ({target_country})]")
    logger.info(f"  Window : last {indeed_hours_old}h")
    logger.info(f"  Queries: {len(active_queries)} boolean terms")
    logger.info("  Output : Supabase PostgreSQL")
    logger.info("=" * 46 + "\n")

    from src.scrapers.indeed import scrape_indeed

    frames = []
    deep_mode = os.getenv("SCRAPE_DEEP", "false").lower() in ("true", "1", "yes")
    offsets = [0, 20] if deep_mode else [0]

    for offset in offsets:
        offset_tag = f" (offset {offset})" if offset else ""
        for query in active_queries:
            try:
                if offset == 0:
                    jobs = scrape_indeed(query, results_wanted=INDEED_RESULTS_WANTED, hours_old=indeed_hours_old, location=target_loc, country_indeed=target_country)
                else:
                    jobs = scrape_indeed(query, results_wanted=INDEED_RESULTS_WANTED, hours_old=indeed_hours_old, offset=offset, location=target_loc, country_indeed=target_country)
                count = 0 if jobs is None or jobs.empty else len(jobs)
                if count:
                    frames.append(jobs)
                logger.info(f"  '{query[:35]}...'{offset_tag}: {count} rows")
            except Exception as exc:
                logger.info(f"  Warning: '{query[:35]}...' failed: {exc}")
            time.sleep(2)

    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    if not df.empty:
        raw_cnt = len(df)
        logger.info(f"\n  Raw Indeed jobs: {raw_cnt}")
        df = dedup(df)
        df = filter_known_jobs(df)
        df = filter_against_existing_catalog(df)
        unseen_cnt = len(df)
        skipped = raw_cnt - unseen_cnt
        if skipped > 0:
            logger.info(f"  ⚡ Skipped {skipped} already-cataloged Indeed jobs!")
        if unseen_cnt > 0:
            if user_profile:
                df = _apply_tenant_scrape_filters(df, user_profile, is_linkedin=False)
            else:
                df = apply_filters(df, is_linkedin=False)
        else:
            logger.info("  No fresh unseen Indeed jobs in this run.")

    finalise(df, "Indeed", is_linkedin=False)


def run_scrape_ba(queries: list[str] = None, user_profile: dict = None):
    max_days = get_max_days()
    window_tag = get_window_tag()
    active_queries = queries or BA_BROAD_QUERIES
    logger.info("\n" + "=" * 46)
    logger.info("  Bundesagentur Scraper")
    logger.info(f"  Window : last {max_days} day(s)  ({window_tag})")
    logger.info(f"  Queries: {len(active_queries)} search terms")
    logger.info("  Output : Supabase PostgreSQL")
    logger.info("=" * 46 + "\n")

    import requests as _requests
    from src.scrapers.ba import scrape_arbeitsagentur

    ba_frames = []
    consecutive_net_errors = 0
    seen_ba_refs: set[str] = set()
    for query in active_queries:
        try:
            jobs = scrape_arbeitsagentur(query, max_results=BA_MAX_RESULTS, seen_refs=seen_ba_refs)
            consecutive_net_errors = 0
            count = len(jobs)
            if count:
                df = pd.DataFrame(jobs)
                ba_frames.append(df)
            logger.info(f"  '{query[:40]}...': {count} rows")
        except _requests.exceptions.RequestException as exc:
            consecutive_net_errors += 1
            logger.info(f"  Warning: '{query[:40]}...' network error: {exc}")
            if consecutive_net_errors >= 2:
                logger.warning("  [BA] Aborting remaining queries after 2 consecutive network/timeout failures.")
                break
        except Exception as exc:
            logger.info(f"  Warning: '{query[:40]}...' failed: {exc}")
        time.sleep(1)

    ba_df = pd.concat(ba_frames, ignore_index=True) if ba_frames else pd.DataFrame()
    if not ba_df.empty:
        logger.info(f"\n  Raw Bundesagentur jobs: {len(ba_df)}")
        if user_profile:
            ba_df = _apply_tenant_scrape_filters(ba_df, user_profile, is_linkedin=False)
        else:
            ba_df = apply_filters(ba_df, is_linkedin=False)

    finalise(ba_df, "Bundesagentur", is_linkedin=False)


from src.scrapers.bund import run_scrape_bund
from src.scrapers.xing import run_scrape_xing
from src.scrapers.personio import run_scrape_personio
from src.scrapers.arbeitnow import run_scrape_arbeitnow
from src.scrapers.ashby import run_scrape_ashby
from src.scrapers.greenhouse import run_scrape_greenhouse
from src.scrapers.freehire import run_scrape_freehire


def _run_safe(name: str, fn) -> bool:
    """Run a single portal scraper, logging and isolating any failure."""
    try:
        fn()
        return True
    except Exception as exc:
        logger.error(f"  [{name}] Scraper failed (continuing pipeline): {exc}", exc_info=True)
        return False


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Karriere Pipeline Scraper Orchestrator")
    parser.add_argument("--linkedin", action="store_true", help="Run LinkedIn scraper")
    parser.add_argument("--indeed", action="store_true", help="Run Indeed scraper")
    parser.add_argument("--ba", action="store_true", help="Run Bundesagentur scraper")
    parser.add_argument("--bund", action="store_true", help="Run Service.bund.de scraper")
    parser.add_argument("--xing", action="store_true", help="Run XING scraper")
    parser.add_argument("--personio", action="store_true", help="Run Personio scraper")
    parser.add_argument("--arbeitnow", action="store_true", help="Run Arbeitnow scraper")
    parser.add_argument("--ashby", action="store_true", help="Run Ashby scraper")
    parser.add_argument("--greenhouse", action="store_true", help="Run Greenhouse scraper")
    parser.add_argument("--freehire", action="store_true", help="Run Freehire ATS/DE scraper")
    args = parser.parse_args()

    if args.linkedin:
        run_scrape_linkedin()
    elif args.indeed:
        run_scrape_indeed()
    elif args.ba:
        run_scrape_ba()
    elif args.bund:
        run_scrape_bund()
    elif args.xing:
        run_scrape_xing()
    elif args.personio:
        run_scrape_personio()
    elif args.arbeitnow:
        run_scrape_arbeitnow()
    elif args.ashby:
        run_scrape_ashby()
    elif args.greenhouse:
        run_scrape_greenhouse()
    elif args.freehire:
        run_scrape_freehire()
    else:
        logger.info("  Running full scraper pipeline...")
        for _name, _fn in (
            ("LinkedIn", run_scrape_linkedin),
            ("Indeed", run_scrape_indeed),
            ("Bundesagentur", run_scrape_ba),
            ("Bund.de", run_scrape_bund),
            ("XING", run_scrape_xing),
            ("Personio", run_scrape_personio),
            ("Ashby", run_scrape_ashby),
            ("Greenhouse", run_scrape_greenhouse),
            ("Freehire", run_scrape_freehire),
            ("Arbeitnow", run_scrape_arbeitnow),
        ):
            _run_safe(_name, _fn)
