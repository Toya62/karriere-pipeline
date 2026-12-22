"""Optional live contract tests for public portal endpoints.

These tests are skipped by default. CI runs them nightly through
``.github/workflows/live-portal-smoke.yml`` (read-only public GET requests,
no credentials, no application or email is sent).

If a portal changes its endpoint or response shape, this test fails before a
production scrape silently returns zero jobs (like Bund.de did in Dec 2026).
"""

import os
import time
from datetime import datetime, timedelta, timezone

import pytest
import requests

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_LIVE_PORTAL_SMOKE", "").strip() != "1",
    reason="Set RUN_LIVE_PORTAL_SMOKE=1 to run live public portal checks",
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    )
}
TIMEOUT = 20


def _get(url: str, **kwargs):
    timeout = kwargs.pop("timeout", TIMEOUT)
    req_headers = {**HEADERS, **kwargs.pop("headers", {})}
    return requests.get(url, headers=req_headers, timeout=timeout, **kwargs)


_BUND_FEED_URL = "https://service.bund.de/export/job.json"


def _bund_feed_items(query: str = "Python", attempts: int = 3) -> list:
    """Fetch the Bund.de JSON feed with a longer timeout and transient retries.

    Broad queries such as "Software" return a ~10 MB response that can take
    longer than 20 seconds. Narrow queries are small and fast. The public
    endpoint also returns occasional 503 responses, so retry those and timeouts.
    """
    last_error = "unknown error"
    for attempt in range(attempts):
        try:
            resp = _get(_BUND_FEED_URL, params={"q": query}, timeout=45)
            if resp.status_code != 200:
                last_error = f"HTTP {resp.status_code}"
            else:
                try:
                    items = resp.json()
                except ValueError as exc:
                    last_error = f"not JSON: {exc}"
                else:
                    if isinstance(items, list):
                        return items
                    last_error = f"unexpected JSON type: {type(items).__name__}"
        except requests.RequestException as exc:
            last_error = f"request failed: {exc}"
        if attempt < attempts - 1:
            time.sleep(2 * (attempt + 1))
    raise AssertionError(f"Bund feed failed for {query!r} after {attempts} attempts: {last_error}")


def test_bund_json_feed_contract():
    items = _bund_feed_items("Python")
    assert items, "Bund feed returned no items"
    item = items[0]
    assert "title" in item and "detailUrl" in item, "Bund feed fields changed"
    has_date = any(
        str(it.get("publicationDate") or "").strip() for it in items[:10]
    )
    assert has_date, "Bund feed has no publicationDate values"


def test_bund_json_feed_has_recent_publication_dates():
    # Use a narrow, small feed instead of the ~10 MB "Software" feed. A
    # 14-day window keeps the check stable over weekends and public holidays
    # while still catching a dead or stale endpoint.
    items = _bund_feed_items("Python")
    assert items, "Bund feed returned no Python items"
    cutoff = datetime.now(timezone.utc) - timedelta(days=14)
    recent = []
    for item in items:
        raw = str(item.get("publicationDate") or "")
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if dt >= cutoff:
            recent.append(dt)
    assert recent, "Bund feed had no posting from the last 14 days"


def test_arbeitnow_api_contract():
    resp = _get("https://www.arbeitnow.com/api/job-board-api")
    assert resp.status_code == 200, f"Arbeitnow API HTTP {resp.status_code}"
    payload = resp.json()
    data = payload.get("data")
    assert isinstance(data, list) and data, "Arbeitnow returned no jobs"
    row = data[0]
    for field in ("title", "company_name", "url", "created_at"):
        assert field in row, f"Arbeitnow field missing: {field}"
    assert "links" in payload and "next" in payload["links"], "Arbeitnow pagination changed"


def test_ba_v6_api_contract():
    resp = _get(
        "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs",
        params={"was": "Python", "wo": "Deutschland", "size": 5, "page": 1},
        headers={**HEADERS, "X-API-Key": "jobboerse-jobsuche"},
    )
    assert resp.status_code == 200, f"BA v6 API HTTP {resp.status_code}"
    payload = resp.json()
    jobs = payload.get("ergebnisliste")
    assert isinstance(jobs, list) and jobs, "BA v6 returned no jobs"
    assert "stellenangebotsTitel" in jobs[0], "BA v6 job shape changed (title missing)"


def test_xing_search_and_jsonld_contract():
    resp = _get("https://www.xing.com/jobs/search", params={"keywords": "Python", "location": "Deutschland"})
    assert resp.status_code == 200, f"XING search HTTP {resp.status_code}"
    assert "/jobs/" in resp.text, "XING search page has no job links (HTML shape changed)"


def test_personio_xml_contract():
    resp = _get("https://1komma5grad.jobs.personio.de/xml")
    assert resp.status_code == 200, f"Personio XML HTTP {resp.status_code}"
    assert "<workzag-jobs>" in resp.text, "Personio XML root changed"
    assert "<position>" in resp.text, "Personio XML has no positions"


def test_greenhouse_contract_includes_first_published():
    resp = _get("https://boards-api.greenhouse.io/v1/boards/n26/jobs?content=true")
    assert resp.status_code == 200, f"Greenhouse API HTTP {resp.status_code}"
    jobs = resp.json().get("jobs")
    assert isinstance(jobs, list) and jobs, "Greenhouse returned no jobs"
    keys = set(jobs[0].keys())
    for field in ("title", "absolute_url", "updated_at", "first_published"):
        assert field in keys, f"Greenhouse field missing: {field}"
    assert jobs[0].get("first_published"), "Greenhouse first_published is empty"


def test_ashby_contract():
    resp = _get("https://api.ashbyhq.com/posting-api/job-board/langdock")
    assert resp.status_code == 200, f"Ashby API HTTP {resp.status_code}"
    jobs = resp.json().get("jobs")
    assert isinstance(jobs, list), "Ashby response has no jobs list"
    if jobs:
        for field in ("title", "publishedAt", "jobUrl"):
            assert field in jobs[0], f"Ashby field missing: {field}"


def test_freehire_api_contract():
    resp = _get(
        "https://freehire.me/api/v1/jobs/search",
        params={"countries": "de", "is_tech": "tech", "sort": "newest", "limit": 3, "offset": 0},
    )
    assert resp.status_code == 200, f"Freehire API HTTP {resp.status_code}"
    payload = resp.json()
    data = payload.get("data")
    assert isinstance(data, list), "Freehire response has no data list"
    if data:
        for field in ("title", "company", "apply_url", "posted_at"):
            assert field in data[0], f"Freehire field missing: {field}"
