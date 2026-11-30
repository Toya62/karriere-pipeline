from unittest.mock import patch, MagicMock
from src.generators.auto_generate import auto_generate_approved_applications


def test_auto_generate_paces_and_retries_on_rate_limit():
    rows = [
        (1, "Acme", "Python Dev", "https://example.com/1", "Berlin", "desc1", 78, "APPROVED", "backend"),
        (2, "Beta", "Data Eng", "https://example.com/2", "Munich", "desc2", 90, "APPROVED", "data"),
    ]
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.fetchall.return_value = rows
    mock_conn.cursor.return_value = mock_cursor

    gen_calls = []

    def fake_generate(**kwargs):
        gen_calls.append(kwargs["company"])
        if len(gen_calls) == 1:
            return {"success": False, "error": "429 ResourceExhausted: quota exceeded"}
        return {"success": True, "cv_path": "cv.pdf", "cover_path": "cov.pdf"}

    with patch("src.generators.auto_generate.get_db_connection", return_value=mock_conn), \
         patch("src.generators.auto_generate.generate_application", side_effect=fake_generate), \
         patch("src.generators.auto_generate.register_application_in_crm"), \
         patch("src.generators.auto_generate.git_sync_async"), \
         patch("src.generators.auto_generate.time.sleep") as mock_sleep:
        res = auto_generate_approved_applications(
            min_score=0, max_age_days=1, limit=50, notify_telegram=False, pace_seconds=5.0
        )

    assert res["generated_count"] == 2
    assert res["failed_count"] == 0
    assert gen_calls == ["Acme", "Acme", "Beta"]
    # 60s rate-limit backoff + 5.0s inter-job pacing
    sleep_args = [c.args[0] for c in mock_sleep.call_args_list]
    assert 60 in sleep_args
    assert 5.0 in sleep_args
