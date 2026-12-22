"""
scrapers/bund.py - Service.bund.de & Interamt Job Scraper
Fetches official German public sector, research institutes (DLR, Fraunhofer, Max-Planck, FZ Jülich),
and state IT providers (TV-L / TVöD / TV-H).

Since the service.bund.de relaunch (7 Dec 2026) the old search RSS URL returns
HTTP 404. The portal now exposes a public JSON feed for a search query:

    https://service.bund.de/export/job.json?q=<query>

Each item has title, providerName, providerCity/State, publicationDate,
description (HTML), employmentType, workingTimeModel and detailUrl. The feed
also carries Interamt listings, so it covers both portals.
"""

import json
import re
import time
import requests
import pandas as pd
from bs4 import BeautifulSoup
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

from src.core.config import get_max_days
from src.core.logger import get_logger

logger = get_logger(__name__)

GERMAN_TZ = ZoneInfo("Europe/Berlin")

BUND_FEED_URL = "https://service.bund.de/export/job.json"

BUND_QUERIES = [
    "Data Engineer",
    "Python",
    "Wissenschaftlicher Mitarbeiter Informatik",
    "Research Software Engineer",
    "Cloud Engineer",
    "DevOps",
    "Softwareentwickler",
    "Datenanalyse",
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "application/json,text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
}

_EMPTY_COLS = [
    "title", "company", "location", "date_posted", "job_url",
    "description", "missing_keywords", "applicant_count", "scraped_at",
]


def _clean_text(html_text: str) -> str:
    if not html_text:
        return ""
    soup = BeautifulSoup(html_text, "html.parser")
    for s in soup(["script", "style", "nav", "footer", "header"]):
        s.extract()
    text = soup.get_text(separator="\n")
    # Soft hyphens (\xad / &shy;) are presentational - service.bund.de
    # breaks compound words with them (e.g. "Soft\xadwa\xadre\xadent").
    # Downstream regex in filters.py does not account for \xad, so every
    # keyword match silently fails. Strip them before normalising whitespace.
    text = text.replace("\u00ad", "").replace("&shy;", "").replace("\u00a0", " ")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _parse_bund_date(raw: str) -> datetime | None:
    """Parse ISO-8601 (new feed) or RFC-822 (legacy RSS) dates as aware UTC."""
    value = str(raw or "").strip()
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        pass
    try:
        dt = parsedate_to_datetime(value)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _absolute_bund_url(raw_url: str) -> str:
    url = str(raw_url or "").strip()
    if not url:
        return ""
    if url.startswith("/"):
        return f"https://service.bund.de{url}"
    return url


def _fetch_bund_feed(query: str, retries: int = 2):
    """GET the Bund.de JSON feed with backoff on transient 429/5xx responses."""
    last_exc = None
    for attempt in range(retries + 1):
        try:
            resp = requests.get(BUND_FEED_URL, params={"q": query}, headers=HEADERS, timeout=20)
            if getattr(resp, "status_code", None) in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            return resp
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
    if last_exc is not None:
        raise last_exc
    return None


def fetch_bund_job_detail(url: str) -> dict:
    """Fetch the public detail page and read its JobPosting JSON-LD."""
    clean_url = _absolute_bund_url(str(url or "").split("#")[0])
    if not clean_url:
        return {"job_url": "", "description": ""}
    try:
        resp = requests.get(clean_url, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            return {"job_url": clean_url, "description": ""}
        resp.encoding = "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")

        company = ""
        location = ""
        description = ""
        date_posted = ""
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string or "")
            except Exception:
                continue
            items = data if isinstance(data, list) else [data]
            for item in items:
                if not isinstance(item, dict) or item.get("@type") != "JobPosting":
                    continue
                org = item.get("hiringOrganization")
                if isinstance(org, dict):
                    company = str(org.get("name") or "").strip()
                loc_obj = item.get("jobLocation")
                locs = loc_obj if isinstance(loc_obj, list) else [loc_obj]
                for loc in locs:
                    if not isinstance(loc, dict):
                        continue
                    addr = loc.get("address") or {}
                    if isinstance(addr, dict):
                        bits = [addr.get("addressLocality"), addr.get("addressRegion")]
                        location = ", ".join(str(b).strip() for b in bits if b and str(b).strip())
                    if location:
                        break
                raw_desc = str(item.get("description") or "").strip()
                if raw_desc:
                    description = _clean_text(raw_desc)
                date_posted = str(item.get("datePosted") or "")[:10]
                break
            if description:
                break

        if not description:
            content_el = soup.find("main") or soup.find("div", class_="content") or soup.body
            description = _clean_text(str(content_el)) if content_el else ""

        return {
            "job_url": clean_url,
            "description": description,
            "company": company,
            "location": location,
            "date_posted": date_posted,
        }
    except Exception as e:
        logger.debug(f"[Bund.de] Failed fetching {clean_url}: {e}")
        return {"job_url": clean_url, "description": ""}


def scrape_bund(queries: list[str] = None, max_results_per_query: int = 40) -> pd.DataFrame:
    """Scrape the service.bund.de public JSON feed across search queries.

    Only postings inside the configured SCRAPE_WINDOW are kept. Dates are
    parsed from the feed (no \"today\" fallback), and rows without a parseable
    date or a usable description are skipped instead of stored with fake data.
    """
    search_queries = queries or BUND_QUERIES
    max_days = get_max_days()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max_days)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    now_stamp = datetime.now(GERMAN_TZ).strftime("%Y-%m-%d %H:%M:%S")

    logger.info(f"Starting Bund.de / Interamt scrape across {len(search_queries)} queries (window={max_days}d)...")

    seen_urls: set[str] = set()
    rows: list[dict] = []

    for q in search_queries:
        try:
            resp = _fetch_bund_feed(q)
            if resp is None or resp.status_code != 200:
                status = getattr(resp, "status_code", "no response")
                logger.warning(f"[Bund.de] Feed HTTP {status} for '{q}'")
                continue
            resp.encoding = "utf-8"
            items = resp.json()
        except Exception as exc:
            logger.warning(f"[Bund.de] Failed feed search for '{q}': {exc}")
            continue

        if not isinstance(items, list):
            logger.warning(f"[Bund.de] Unexpected feed payload for '{q}'")
            continue

        candidates: list[dict] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            posted_dt = _parse_bund_date(item.get("publicationDate"))
            if posted_dt is None or posted_dt < cutoff:
                continue

            job_url = _absolute_bund_url(item.get("detailUrl") or item.get("website") or "")
            if not job_url:
                slug = str(item.get("slug") or "").strip()
                if slug:
                    job_url = f"https://service.bund.de/stellenangebote/stellenangebote-detail/{slug}"
            if not job_url or job_url in seen_urls:
                continue

            company = str(item.get("providerName") or "").strip()
            loc_bits = [item.get("providerCity"), item.get("providerState")]
            location = ", ".join(str(b).strip() for b in loc_bits if b and str(b).strip())
            description = _clean_text(item.get("description") or "")

            if len(description) <= 50:
                detail = fetch_bund_job_detail(job_url)
                if len(detail.get("description") or "") > len(description):
                    description = detail["description"]
                if not company and detail.get("company"):
                    company = detail["company"]
                if not location and detail.get("location"):
                    location = detail["location"]
                if not description:
                    continue

            if len(description) <= 50:
                continue

            candidates.append({
                "title": title,
                "company": company,
                "location": location,
                "date_posted": posted_dt.strftime("%Y-%m-%d"),
                "job_url": job_url,
                "description": description,
                "missing_keywords": "",
                "applicant_count": None,
                "scraped_at": now_stamp,
            })

        candidates.sort(key=lambda r: r["date_posted"], reverse=True)
        fresh = [c for c in candidates if c["job_url"] not in seen_urls][: max(1, max_results_per_query)]
        for row in fresh:
            seen_urls.add(row["job_url"])
            rows.append(row)

    if not rows:
        logger.info("Bund.de scraping completed: 0 validated postings.")
        return pd.DataFrame(columns=_EMPTY_COLS)

    df = pd.DataFrame(rows)
    logger.info(f"Bund.de scraping completed: {len(df)} validated postings.")
    return df


def run_scrape_bund(window: str = None, queries: list[str] = None, user_profile: dict | None = None) -> pd.DataFrame:
    """Standard orchestrator runner for Bund.de."""
    from src.scrapers.pipeline import run_filter_and_save

    df = scrape_bund(queries=queries)
    return run_filter_and_save(df, portal="bund", label="Bund.de", user_profile=user_profile)
