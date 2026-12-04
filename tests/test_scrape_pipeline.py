from datetime import datetime, timezone
import pandas as pd
from unittest.mock import patch
from src.scrapers.pipeline import run_filter_and_save


def test_run_filter_and_save_empty_skips_save():
    saved_calls = []
    out = run_filter_and_save(pd.DataFrame(), portal="bund", save_fn=lambda df, p: saved_calls.append((df, p)) or 0)
    assert out.empty
    assert saved_calls == []


def test_run_filter_and_save_filters_and_persists():
    today = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")
    raw = pd.DataFrame([
        {
            "title": "Python Backend Engineer",
            "company": "Acme GmbH",
            "location": "Berlin",
            "date_posted": today,
            "job_url": "https://example.com/jobs/1",
            "description": "Python FastAPI PostgreSQL Docker backend role in Berlin.",
        }
    ])
    saved = []
    with patch("src.filters.filter_seen_reposts", side_effect=lambda d: d), \
         patch("src.filters.filter_seen_reposts_by_url", side_effect=lambda d: d):
        out = run_filter_and_save(raw, portal="freehire", save_fn=lambda d, p: saved.append((len(d), p)) or len(d))
    assert len(out) == 1
    assert saved == [(1, "freehire")]
