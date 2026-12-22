"""
src/scrapers/personio.py - High-performance Personio XML ATS Scraper

Directly queries public XML feeds of German companies hosted on Personio:
  https://{company}.jobs.personio.de/xml  OR  https://{company}.jobs.personio.com/xml

Features:
- Fast concurrency via curl_cffi / ThreadPoolExecutor (under 5s for 100+ companies)
- Extracts structured position details, departments, office locations, clean text descriptions
- Auto-harvests newly discovered Personio companies from database & links
- Filters jobs through pipeline core rules (seniority, tech mismatch)
"""

import os
import re
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor, as_completed
from bs4 import BeautifulSoup
import pandas as pd
from curl_cffi import requests

from src.core.logger import get_logger
from src.core.config import REJECT_JOB_TYPES, get_max_days, get_window_tag
from src.core.filters import apply_filters

logger = get_logger(__name__)
GERMAN_TZ = ZoneInfo("Europe/Berlin")
SEED_FILE = os.path.join(os.path.dirname(__file__), "seed_personio_companies.json")


# ── Regional gate: Germany, Netherlands, Luxembourg, Belgium ────────────────
_ALLOWED_GEO = (
    "germany", "deutschland",
    "berlin", "münchen", "munich", "hamburg", "köln", "cologne",
    "frankfurt", "dresden", "stuttgart", "düsseldorf", "leipzig",
    "dortmund", "essen", "bremen", "hannover", "nürnberg", "bonn",
    "freiburg", "karlsruhe", "augsburg", "ulm", "aachen", "erfurt",
    "potsdam", "mainz", "kiel", "heidelberg", "mannheim", "regensburg",
    "würzburg", "wuerzburg", "ingolstadt", "rostock", "kassel",
    "saarbrücken", "saarbruecken", "magdeburg", "chemnitz", "wiesbaden",
    "braunschweig", "göttingen", "goettingen", "bielefeld", "münster",
    "muenster", "osnabrück", "osnabrueck", "oldenburg", "paderborn", "siegen",
    "trier", "jena", "halle", "erlangen", "fürth", "fuerth", "wolfsburg",
    "wuppertal", "bochum", "duisburg", "gelsenkirchen", "mönchengladbach",
    "moenchengladbach", "krefeld", "oberhausen", "hagen", "lübeck", "luebeck",
    "kaiserslautern", "heilbronn", "pforzheim", "darmstadt", "offenbach",
    "hanau", "gießen", "giessen", "marburg", "fulda", "coburg", "bamberg",
    "bayreuth", "landshut", "passau", "konstanz",
    # Netherlands
    "netherlands", "niederlande", "amsterdam", "rotterdam", "utrecht",
    "den haag", "the hague", "eindhoven", "groningen",
    # Luxembourg
    "luxembourg", "luxemburg",
    # Belgium
    "belgium", "belgien", "brussels", "brussel", "bruxelles", "antwerp",
    "antwerpen", "ghent", "gent", "liège", "liege", "leuven",
)
_BLOCKED_GEO = (
    "united states", "usa", "u.s.a", "canada", "united kingdom", "england",
    "london", "ireland", "dublin", "spain", "españa", "madrid", "barcelona",
    "france", "paris", "italy", "milan", "rome", "poland", "warsaw",
    "portugal", "lisbon", "switzerland", "zurich", "zürich", "austria",
    "wien", "vienna", "india", "bangalore", "singapore", "australia",
    "sydney", "new york", "san francisco", "boston", "chicago", "austin",
    "seattle", "tokyo", "japan", "china", "beijing", "shanghai",
)
_REMOTE_MARKERS = ("remote", "home office", "homeoffice", "home-office", "hybrid")
_COUNTRY_CODE_DELIMITER = r"(?:^|[,(/;\-\s])\s*(?:{codes})\s*(?=$|[,)/;\-\u2013\u2014])"
_BLOCKED_COUNTRY_CODES = ("usa", "u\\.s\\.a?\\.?", "us", "uk", "gb", "ca", "in", "sg", "au", "ie", "es", "fr", "it", "pl", "pt", "ch", "at")
_ALLOWED_COUNTRY_CODES = ("de", "nl", "lu", "be")
_BLOCKED_COUNTRY_CODE_RE = re.compile(
    _COUNTRY_CODE_DELIMITER.format(codes="|".join(_BLOCKED_COUNTRY_CODES)),
    re.IGNORECASE,
)
_ALLOWED_COUNTRY_CODE_RE = re.compile(
    _COUNTRY_CODE_DELIMITER.format(codes="|".join(_ALLOWED_COUNTRY_CODES)),
    re.IGNORECASE,
)
_COUNTRY_NAMES_BY_CODE = {
    "de": "Germany", "nl": "Netherlands", "lu": "Luxembourg", "be": "Belgium",
    "us": "United States", "gb": "United Kingdom", "uk": "United Kingdom",
    "ca": "Canada", "in": "India", "sg": "Singapore", "au": "Australia",
    "ie": "Ireland", "es": "Spain", "fr": "France", "it": "Italy",
    "pl": "Poland", "pt": "Portugal", "ch": "Switzerland", "at": "Austria",
}


def _matches_location_term(location: str, term: str) -> bool:
    return re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", location) is not None


_GLOBAL_REMOTE_MARKERS = (
    "worldwide", "world wide", "global", "emea", "europe", "europa",
    "dach", "anywhere", "remote-first", "remote first",
)
_REMOTE_GENERIC_WORDS = {
    "100", "fully", "full", "remote", "home", "office", "homeoffice",
    "home-office", "hybrid", "job", "jobs", "position", "role", "work",
    "working", "from", "only", "or", "and", "in", "the", "a", "an",
    "first", "optional", "possible", "partially", "de", "ger",
}


def _is_remote_location_allowed(location: str) -> bool:
    """Positive region gate for remote roles.

    Accept a remote location when it names an allowed country/city, a global
    region marker (Worldwide, EMEA, Europe, DACH), or contains no place name
    at all ("Remote", "Home office"). Reject remote roles tied to an unknown
    foreign city ("Remote - Austin") instead of relying only on a blocklist.
    """
    loc = (location or "").strip().lower()
    if not loc:
        return False
    if any(_matches_location_term(loc, b) for b in _BLOCKED_GEO) or _BLOCKED_COUNTRY_CODE_RE.search(loc):
        return False
    if re.search(r"(?<!\d)\d{5}(?!\d)", loc):
        return True
    if _ALLOWED_COUNTRY_CODE_RE.search(loc) or any(_matches_location_term(loc, a) for a in _ALLOWED_GEO):
        return True
    if any(marker in loc for marker in _GLOBAL_REMOTE_MARKERS):
        return True
    tokens = [t for t in re.sub(r"[^a-z0-9äöüß]+", " ", loc).split() if t]
    remaining = [t for t in tokens if t not in _REMOTE_GENERIC_WORDS and not t.isdigit()]
    return not remaining


def _is_allowed_region(location: str) -> bool:
    """True if a location is inside Germany/Benelux, or is an unspecified
    remote role. Explicit out-of-region markers are always rejected, and an
    unknown location is rejected rather than assumed to be German.
    """
    loc = (location or "").strip().lower()
    if not loc:
        return False
    if any(_matches_location_term(loc, b) for b in _BLOCKED_GEO) or _BLOCKED_COUNTRY_CODE_RE.search(loc):
        return False
    # A 5-digit German PLZ is a strong in-region signal even when the city
    # name is not in the curated list (e.g. "14467 Potsdam" or "55116 Mainz").
    if re.search(r"(?<!\d)\d{5}(?!\d)", loc):
        return True
    if _ALLOWED_COUNTRY_CODE_RE.search(loc) or any(_matches_location_term(loc, a) for a in _ALLOWED_GEO):
        return True
    # Remote/home-office: require a positive region signal or no place name.
    if any(_matches_location_term(loc, r) for r in _REMOTE_MARKERS):
        return _is_remote_location_allowed(loc)
    return False


def _normalize_job_type(raw_type) -> str:
    values = raw_type if isinstance(raw_type, list) else [raw_type]
    normalized = []
    for value in values:
        job_type = str(value or "").strip().lower().replace(" ", "_")
        if job_type == "intern":
            job_type = "internship"
        if job_type:
            normalized.append(job_type)
    return next((job_type for job_type in normalized if job_type in REJECT_JOB_TYPES), normalized[0] if normalized else "")


def _extract_ld_location(loc_obj) -> str:
    """Normalize a JSON-LD ``jobLocation`` (dict or list) to a location string
    without inventing a country."""
    if isinstance(loc_obj, list):
        return " ".join(p for p in (_extract_ld_location(x) for x in loc_obj) if p)
    if not isinstance(loc_obj, dict):
        return ""
    addr = loc_obj.get("address")
    if isinstance(addr, str):
        return addr.strip()
    if not isinstance(addr, dict):
        return ""
    bits = [addr.get("addressLocality"), addr.get("addressRegion")]
    country = addr.get("addressCountry")
    if isinstance(country, dict):
        country = country.get("name") or country.get("addressCountry")
    if isinstance(country, str):
        country = _COUNTRY_NAMES_BY_CODE.get(country.strip().lower(), country.strip())
    bits.append(country)
    return ", ".join(str(b).strip() for b in bits if b and str(b).strip())


def load_company_pool() -> list[str]:
    """Loads curated company list from Supabase ats_seeds table, seed file, and historical job URLs."""
    companies = set()

    # 1. Primary: Load active seeds from central database
    try:
        from src.db.database import get_active_ats_seeds
        db_seeds = get_active_ats_seeds("personio")
        if db_seeds:
            companies.update(db_seeds)
    except Exception as e:
        logger.warning(f"Failed loading Personio seeds from database: {e}")

    # 2. Secondary fallback: Load local seed file if present
    if os.path.exists(SEED_FILE):
        try:
            with open(SEED_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                companies.update(c.strip().lower() for c in data if c.strip())
        except Exception as e:
            logger.warning(f"Failed loading {SEED_FILE}: {e}")

    # 3. Harvest from Database jobs table (PostgreSQL / SQLite)
    from src.db.database import get_db_connection, is_postgres
    db_path = "data/karriere.db"
    if is_postgres() or os.path.exists(db_path):
        try:
            conn = get_db_connection(db_path)
            c = conn.cursor()
            c.execute("SELECT url FROM jobs WHERE url LIKE '%personio%'")
            for (url,) in c.fetchall():
                m = re.search(r"https?://([a-zA-Z0-9\-]+)\.(?:jobs\.)?personio\.(?:de|com)", str(url))
                if m:
                    sub = m.group(1).lower().strip()
                    if sub and sub not in ("www", "app", "api", "support"):
                        companies.add(sub)
            conn.close()
        except Exception:
            pass

    return sorted(companies)


def fetch_company_xml(company_slug: str) -> list[dict]:
    """Fetches and parses a single company's Personio XML job feed."""
    jobs = []
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
        "Accept": "text/xml,application/xml,application/xhtml+xml,text/html;q=0.9,*/*;q=0.8",
    }

    # Try .de then .com domain
    for domain in ("jobs.personio.de", "jobs.personio.com"):
        feed_url = f"https://{company_slug}.{domain}/xml"
        try:
            resp = requests.get(feed_url, headers=headers, impersonate="chrome120", timeout=4)
            if resp.status_code != 200 or "<workzag-jobs>" not in resp.text:
                continue

            root = ET.fromstring(resp.content)
            for pos in root.findall("position"):
                job_id = pos.findtext("id") or ""
                name = (pos.findtext("name") or "").strip()
                office = (pos.findtext("office") or "").strip()
                dept = (pos.findtext("department") or "").strip()
                emp_type = (pos.findtext("employmentType") or "").strip()

                # Personio feeds expose <subcompany> for groups with multiple
                # subsidiaries - the slug-derived name is wrong for those
                # (e.g. "Acme Holding" slug would be "Acme Holding" but the
                # actual employer is the subsidiary listed in subcompany).
                subcompany = (pos.findtext("subcompany") or "").strip()
                if subcompany:
                    company_clean = subcompany
                else:
                    company_clean = company_slug.replace("-", " ").title()

                if not name:
                    continue

                # Construct clean direct application / job URL
                job_url = f"https://{company_slug}.{domain}/job/{job_id}"

                # Extract and clean multi-part HTML descriptions
                desc_parts = []
                desc_el = pos.find("jobDescriptions")
                if desc_el is not None:
                    for jd in desc_el.findall("jobDescription"):
                        jd_name = (jd.findtext("name") or "").strip()
                        jd_val = (jd.findtext("value") or "").strip()
                        if jd_val:
                            soup = BeautifulSoup(jd_val, "html.parser")
                            clean_val = soup.get_text(separator="\n").strip()
                            clean_val = re.sub(r"\n{3,}", "\n\n", clean_val)
                            if jd_name:
                                desc_parts.append(f"### {jd_name}\n{clean_val}")
                            else:
                                desc_parts.append(clean_val)

                full_desc = "\n\n".join(desc_parts).strip()
                if not full_desc:
                    try:
                        r_page = requests.get(job_url, headers=headers, impersonate="chrome120", timeout=4)
                        if r_page.status_code == 200:
                            s_page = BeautifulSoup(r_page.text, "html.parser")
                            for uw in s_page(["script", "style", "nav", "footer", "header"]):
                                uw.decompose()
                            lines = [ln.strip() for ln in s_page.get_text(separator="\n").splitlines() if ln.strip()]
                            full_desc = "\n".join(lines)
                    except Exception:
                        pass
                if not full_desc:
                    full_desc = f"{name} at {company_slug} in {office or 'n/a'}. Department: {dept}."

                # Date parsing: the XML feed has no public posting date.
                # Keep the real ATS creation date separately and leave
                # date_posted empty (unknown) instead of faking today.
                # filter_date then falls back to scraped_at so still-open
                # roles are not dropped, but the DB/UI can show honest dates.
                created_raw = (pos.findtext("createdAt") or "").strip()
                created_match = re.search(r"\d{4}-\d{2}-\d{2}", created_raw)
                source_created_at = created_match.group(0) if created_match else ""
                date_posted = ""

                # Regional location gate (Germany/Benelux + unspecified remote);
                # unknown locations are rejected, not assumed to be German.
                if not _is_allowed_region(office):
                    continue

                jobs.append({
                    "title": name,
                    "company": company_clean,
                    "location": office,
                    "job_type": _normalize_job_type(emp_type),
                    "date_posted": date_posted,
                    "source_created_at": source_created_at,
                    "job_url": job_url,
                    "description": full_desc,
                    "applicant_count": 0,
                    "scraped_at": datetime.now(GERMAN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                })
            # Break on first working domain
            if jobs:
                break
        except Exception:
            continue

    # Fallback for modern Personio 2.0 Karriereseite without XML feed (e.g. Datalogue)
    if not jobs:
        try:
            home_url = f"https://{company_slug}.jobs.personio.com/"
            r = requests.get(home_url, headers=headers, impersonate="chrome120", timeout=4)
            if r.status_code == 200:
                # Preserve page order and de-duplicate; fetch every discovered posting.
                found_job_ids = list(dict.fromkeys(re.findall(r"/job/(\d+)", r.text)))
                for j_id in found_job_ids:
                    detail_url = f"https://{company_slug}.jobs.personio.com/job/{j_id}"
                    r_det = requests.get(detail_url, headers=headers, impersonate="chrome120", timeout=4)
                    if r_det.status_code != 200:
                        continue
                    soup = BeautifulSoup(r_det.text, "html.parser")
                    for s in soup.find_all("script", type="application/ld+json"):
                        try:
                            data = json.loads(s.string)
                            if not (isinstance(data, dict) and data.get("@type") == "JobPosting"):
                                continue
                            title = str(data.get("title", "") or "").strip()
                            if not title:
                                continue
                            # Same regional gate as the XML branch; unknown
                            # locations are rejected (do not invent a country).
                            loc_str = _extract_ld_location(data.get("jobLocation"))
                            if not _is_allowed_region(loc_str):
                                continue
                            raw_desc = str(data.get("description", "") or "").strip()
                            clean_desc = BeautifulSoup(raw_desc, "html.parser").get_text(separator="\n").strip()
                            d_posted = str(data.get("datePosted", "") or "")[:10]
                            jobs.append({
                                "title": title,
                                "company": company_slug.replace("-", " ").title(),
                                "location": loc_str,
                                "job_type": _normalize_job_type(data.get("employmentType")),
                                "date_posted": d_posted,
                                "source_created_at": "",
                                "job_url": detail_url,
                                "description": clean_desc,
                                "applicant_count": 0,
                                "scraped_at": datetime.now(GERMAN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                            })
                        except Exception:
                            pass
        except Exception:
            pass

    return jobs


def scrape_personio_network(max_workers: int = 15) -> pd.DataFrame:
    """Scrapes all configured Personio company feeds in parallel."""
    companies = load_company_pool()
    logger.info(f"Checking Personio XML feeds for {len(companies)} companies...")

    all_jobs = []
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(fetch_company_xml, c): c for c in companies}
        for future in as_completed(futures):
            c_slug = futures[future]
            try:
                company_jobs = future.result()
                if company_jobs:
                    logger.info(f"  ✓ {c_slug}: found {len(company_jobs)} position(s)")
                    all_jobs.extend(company_jobs)
            except Exception as e:
                logger.debug(f"  Error fetching {c_slug}: {e}")

    logger.info(f"Total raw Personio jobs collected: {len(all_jobs)}")
    return pd.DataFrame(all_jobs) if all_jobs else pd.DataFrame()


def run_scrape_personio(user_profile: dict | None = None) -> None:
    """Orchestrator runner for Personio scraper."""
    from src.scrapers.orchestrator import _apply_tenant_scrape_filters, finalise

    max_days = get_max_days()
    window_tag = get_window_tag()

    logger.info("\n" + "=" * 46)
    logger.info("  Personio ATS Direct XML Scraper")
    logger.info(f"  Window : last {max_days} day(s) ({window_tag})")
    logger.info("  Output : Supabase PostgreSQL")
    logger.info("=" * 46 + "\n")

    df = scrape_personio_network()
    if not df.empty:
        logger.info(f"\n  Raw Personio jobs before filtering: {len(df)}")
        if user_profile:
            df = _apply_tenant_scrape_filters(df, user_profile, is_linkedin=False)
        else:
            df = apply_filters(df, max_days=max_days, is_linkedin=False)

    finalise(df, "Personio", is_linkedin=False)


if __name__ == "__main__":
    run_scrape_personio()
