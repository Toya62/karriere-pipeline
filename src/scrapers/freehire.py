"""
scrapers/freehire.py — Supplemental German ATS, BA, and EURES scraper via Freehire REST API.

Targets unmapped German ATS boards (softgarden, dvinci, teamtailor, workable,
bamboohr, successfactors), wider ashby/greenhouse/personio coverage, eures, and
arbeitsagentur while excluding noisy aggregators (jobleads, whatjobs-de).
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import pandas as pd
import requests

from src.config import get_max_days
from src.core.logger import get_logger

logger = get_logger(__name__)

GERMAN_TZ = ZoneInfo("Europe/Berlin")
FREEHIRE_SEARCH_URL = "https://freehire.me/api/v1/jobs/search"
FREEHIRE_SOURCES = (
    "ashby,greenhouse,personio,softgarden,dvinci,"
    "teamtailor,workable,bamboohr,successfactors,eures,arbeitsagentur"
)
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; karriere-pipeline/1.0)",
    "Accept": "application/json",
}
_EMPTY_COLS = [
    "title", "company", "location", "date_posted", "job_url",
    "description", "missing_keywords", "applicant_count", "scraped_at",
]


def _strip_html(raw_html: str) -> str:
    """Convert Freehire HTML description to clean plain text."""
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    return soup.get_text(separator="\n", strip=True)


def _strip_utm(url: str) -> str:
    """Remove utm_source=freehire.me tracking parameter from resolved URLs."""
    parsed = urlparse(url)
    query_pairs = [
        (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not (k == "utm_source" and v == "freehire.me")
    ]
    return urlunparse(parsed._replace(query=urlencode(query_pairs)))


def _resolve_apply_url(apply_url: str) -> str:
    """Resolve Freehire /api/v1/go/... 302 redirect to the direct ATS URL."""
    if not apply_url:
        return ""
    try:
        resp = requests.head(apply_url, headers=HEADERS, allow_redirects=False, timeout=8)
        if resp.status_code in (301, 302, 303, 307, 308):
            location = (resp.headers.get("Location") or "").strip()
            if location:
                return _strip_utm(location)
    except Exception as exc:
        logger.debug(f"[Freehire] Redirect resolution failed for {apply_url}: {exc}")
    return apply_url


def _parse_posted_at(raw_val: str | None) -> datetime | None:
    if not raw_val:
        return None
    try:
        dt = datetime.fromisoformat(str(raw_val).replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def scrape_freehire(days: int | None = None, max_pages: int = 10) -> pd.DataFrame:
    """Fetch recent German tech ATS/BA/EURES postings from Freehire search API."""
    window_days = days if days is not None else get_max_days()
    cutoff = (datetime.now(tz=timezone.utc) - timedelta(days=window_days)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    logger.info(f"🔎 Starting Freehire ATS/DE scrape (window={window_days}d, max_pages={max_pages})...")

    candidates: list[dict] = []
    seen_urls: set[str] = set()
    now_stamp = datetime.now(GERMAN_TZ).strftime("%Y-%m-%d %H:%M:%S")

    for page_idx in range(max_pages):
        params = {
            "countries": "de",
            "is_tech": "tech",
            "source": FREEHIRE_SOURCES,
            "sort": "newest",
            "limit": 100,
            "offset": page_idx * 100,
        }
        try:
            resp = requests.get(FREEHIRE_SEARCH_URL, params=params, headers=HEADERS, timeout=15)
            if not resp.ok:
                logger.warning(f"[Freehire] HTTP {resp.status_code} on offset={params['offset']}")
                break
            payload = resp.json()
        except Exception as exc:
            logger.warning(f"[Freehire] Request failed on offset={params['offset']}: {exc}")
            break

        items = payload.get("data") or []
        if not items:
            break

        hit_cutoff = False
        for item in items:
            posted_dt = _parse_posted_at(item.get("posted_at"))
            if posted_dt is not None and posted_dt < cutoff:
                hit_cutoff = True
                break

            if item.get("countries") != ["de"]:
                continue

            apply_url = (item.get("apply_url") or item.get("url") or "").strip()
            if not apply_url or apply_url in seen_urls:
                continue
            seen_urls.add(apply_url)

            candidates.append({
                "title": (item.get("title") or "").strip(),
                "company": (item.get("company") or "").strip(),
                "location": (item.get("location") or "Germany").strip(),
                "date_posted": posted_dt.strftime("%Y-%m-%d") if posted_dt else "",
                "job_url": apply_url,
                "description": _strip_html(item.get("description") or ""),
                "missing_keywords": "",
                "applicant_count": None,
                "scraped_at": now_stamp,
            })

        if hit_cutoff or len(items) < 100:
            break

    if not candidates:
        return pd.DataFrame(columns=_EMPTY_COLS)

    with ThreadPoolExecutor(max_workers=6) as pool:
        future_map = {
            pool.submit(_resolve_apply_url, row["job_url"]): idx
            for idx, row in enumerate(candidates)
        }
        for future in as_completed(future_map):
            idx = future_map[future]
            try:
                resolved = future.result()
                if resolved:
                    candidates[idx]["job_url"] = resolved
            except Exception:
                pass

    df = pd.DataFrame(candidates)
    df = df.drop_duplicates(subset=["job_url"]).reset_index(drop=True)
    logger.info(f"✅ Freehire scrape completed: {len(df)} candidate postings.")
    return df


def run_scrape_freehire(days: int | None = None) -> pd.DataFrame:
    """Standard orchestrator runner for Freehire."""
    from src.filters import (
        filter_date, filter_seniority, filter_noise,
        filter_cs_relevance, filter_forbidden_tech,
        filter_language, filter_job_type, filter_seen_reposts, filter_seen_reposts_by_url,
    )
    from src.db.database import save_jobs_to_db

    df = scrape_freehire(days=days)
    if df.empty:
        logger.info("[Freehire] No jobs found.")
        return df

    before = len(df)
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

    logger.info(f"🔎 Freehire Filter Pipeline: {len(df)} / {before} kept after dedup & filters.")
    if not df.empty:
        saved_cnt = save_jobs_to_db(df, portal="freehire")
        logger.info(f"🔎 Freehire: Persisted {saved_cnt} fresh unique jobs to database.")
    return df
