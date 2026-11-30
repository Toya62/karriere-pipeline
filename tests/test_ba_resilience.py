from unittest.mock import patch
import requests
import src.scrapers.orchestrator as orch


def test_run_scrape_ba_aborts_after_consecutive_timeouts():
    calls = 0

    def fake_get(*args, **kwargs):
        nonlocal calls
        calls += 1
        raise requests.exceptions.ConnectTimeout("timed out")

    with patch("src.scrapers.ba.requests.get", side_effect=fake_get), \
         patch("src.scrapers.ba.time.sleep", return_value=None), \
         patch("src.scrapers.orchestrator.finalise") as mock_finalise:
        orch.run_scrape_ba(queries=["q1", "q2", "q3", "q4", "q5"])

    # Should abort after 2 failed queries, not hammer all 5
    assert calls < 5 * 6
    mock_finalise.assert_called_once()
