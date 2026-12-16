from datetime import datetime, timedelta, timezone
from unittest.mock import patch, MagicMock
from src.scrapers.freehire import scrape_freehire, _resolve_apply_url


def test_resolve_apply_url_strips_utm_and_follows_302():
    resp = MagicMock(
        status_code=302,
        headers={"Location": "https://boards.greenhouse.io/wolt/jobs/123?utm_source=freehire.me&foo=1"},
    )
    with patch("src.scrapers.freehire.requests.head", return_value=resp):
        out = _resolve_apply_url("https://freehire.me/api/v1/go/wolt-123?src=web")
    assert out == "https://boards.greenhouse.io/wolt/jobs/123?foo=1"


def test_scrape_freehire_filters_country_and_stops_at_date_cutoff():
    now = datetime.now(timezone.utc)
    recent_iso = (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    recent_earlier_iso = (now - timedelta(days=2, hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old_iso = (now - timedelta(days=45)).strftime("%Y-%m-%dT%H:%M:%SZ")
    page1 = {
        "data": [
            {
                "title": "Python Backend Engineer",
                "company": "Clera",
                "location": "Berlin",
                "countries": ["de"],
                "source": "ashby",
                "posted_at": recent_iso,
                "apply_url": "https://freehire.me/api/v1/go/clera-1",
                "description": "<p>Python FastAPI PostgreSQL Docker</p>",
            },
            {
                "title": "Remote Global Python",
                "company": "GlobalCo",
                "location": "Remote",
                "countries": ["de", "us", "gb"],
                "source": "ashby",
                "posted_at": recent_earlier_iso,
                "apply_url": "https://freehire.me/api/v1/go/global-1",
                "description": "<p>Python</p>",
            },
            {
                "title": "Old Python Job",
                "company": "OldCo",
                "location": "Munich",
                "countries": ["de"],
                "source": "greenhouse",
                "posted_at": old_iso,
                "apply_url": "https://freehire.me/api/v1/go/old-1",
                "description": "<p>Old</p>",
            },
        ],
        "meta": {"total": 3, "limit": 100, "offset": 0},
    }
    mock_resp = MagicMock(ok=True)
    mock_resp.json.return_value = page1
    with patch("src.scrapers.freehire.requests.get", return_value=mock_resp), \
         patch("src.scrapers.freehire._resolve_apply_url", side_effect=lambda u: u), \
         patch("src.scrapers.freehire.get_max_days", return_value=14):
        df = scrape_freehire(days=14, max_pages=2)
    assert len(df) == 1
    assert df.iloc[0]["company"] == "Clera"
