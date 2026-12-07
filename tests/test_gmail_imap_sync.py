"""Tests for Phase 1 Gmail IMAP sync, pre-filter, classifier mapping, and review queue."""

from __future__ import annotations

from unittest.mock import patch

from src.db.database import get_db_connection, setup_db
from src.integrations.gmail_imap import (
    load_open_applications,
    prefilter_email,
    resolve_sync_user_id,
    run_gmail_sync,
    strip_html_and_quotes,
)


def _seed_db(tmp_path):
    db_path = str(tmp_path / "test_gmail_sync.db")
    setup_db(db_path)
    with get_db_connection(db_path) as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT OR IGNORE INTO users (id, email, full_name, role) VALUES (1, 'pandeytoya22@gmail.com', 'Toya', 'admin')"
        )
        cur.execute(
            """
            INSERT INTO jobs (id, title, company, url) VALUES
                (10, 'Backend Engineer', 'Acme GmbH', 'https://acme-tech.de/jobs/1'),
                (11, 'Data Engineer', 'TIB', 'https://linkedin.com/jobs/view/11'),
                (12, 'ML Engineer', 'nan', 'https://linkedin.com/jobs/view/12'),
                (13, 'Draft Role', 'DraftCorp', 'https://draftcorp.de/jobs/13'),
                (14, 'Fuzzy Corp Role', 'FuzzyWorks GmbH', 'https://linkedin.com/jobs/view/14')
            """
        )
        cur.execute(
            """
            INSERT INTO applications (id, user_id, job_id, status, sent_to, notes) VALUES
                (100, 1, 10, 'Applied', 'hr@acme-tech.de', ''),
                (101, 1, 11, 'Applied', '', ''),
                (102, 1, 12, 'Applied', '', ''),
                (103, 1, 13, 'Prepared', 'draft@draftcorp.de', ''),
                (104, 1, 14, 'Applied', '', '')
            """
        )
        conn.commit()
    return db_path


def test_prefilter_ats_domains_and_prepared_excluded(tmp_path):
    db_path = _seed_db(tmp_path)
    with get_db_connection(db_path) as conn:
        open_apps = load_open_applications(conn, 1)

    app_ids = {a["application_id"] for a in open_apps}
    assert 103 not in app_ids  # Prepared must be excluded
    assert 100 in app_ids

    assert prefilter_email({"message_id": "m1", "sender": "Recruiting <no-reply@davinci.de>", "subject": "Update"}, open_apps, set()) == "MATCHED_ATS"
    assert prefilter_email({"message_id": "m2", "sender": "HITS <noreply@ats.eu3.factorial.app>", "subject": "Update"}, open_apps, set()) == "MATCHED_ATS"
    assert prefilter_email({"message_id": "m3", "sender": "Jobs <noreply@softgarden.io>", "subject": "Update"}, open_apps, set()) == "MATCHED_ATS"


def test_prefilter_company_guards_short_and_nan(tmp_path):
    db_path = _seed_db(tmp_path)
    with get_db_connection(db_path) as conn:
        open_apps = load_open_applications(conn, 1)

    # 'TIB' (<4 chars) and 'nan' must NOT trigger company substring match
    assert prefilter_email({"message_id": "m4", "sender": "news@random.de", "subject": "TIB newsletter nan"}, open_apps, set()) == "SKIPPED"
    # 'DraftCorp' is Prepared, must NOT match
    assert prefilter_email({"message_id": "m5", "sender": "hr@draftcorp.de", "subject": "DraftCorp"}, open_apps, set()) == "SKIPPED"
    # 'FuzzyWorks GmbH' (>=4 chars, Applied) matches
    assert prefilter_email({"message_id": "m6", "sender": "recruiting@external.de", "subject": "Update from FuzzyWorks GmbH"}, open_apps, set()) == "MATCHED_COMPANY"


def test_strip_html_and_quotes():
    raw = "<html><body><p>Hello Toya,</p><p>We invite you to an interview.</p><div>On Mon, 1 Dec wrote:<br>&gt; old quote</div></body></html>"
    cleaned = strip_html_and_quotes(raw, is_html=True)
    assert "Hello Toya, We invite you to an interview." in cleaned
    assert "old quote" not in cleaned


def test_dryrun_vs_enqueue_dedupe_and_ack_guard(tmp_path):
    db_path = _seed_db(tmp_path)
    emails = [
        {
            "message_id": "<msg-interview@acme-tech.de>",
            "sender": "HR <hr@acme-tech.de>",
            "reply_to": "",
            "subject": "Einladung zum Gespräch",
            "received_at": "Mon, 7 Dec 2026 10:00:00 +0100",
            "body_excerpt": "Wir möchten Sie gerne kennenlernen.",
        },
        {
            "message_id": "<msg-ack-exact@acme-tech.de>",
            "sender": "HR <hr@acme-tech.de>",
            "reply_to": "",
            "subject": "Bewerbung eingegangen",
            "received_at": "Mon, 7 Dec 2026 10:05:00 +0100",
            "body_excerpt": "Vielen Dank für Ihre Bewerbung.",
        },
        {
            "message_id": "<msg-ack-fuzzy@other.de>",
            "sender": "Recruiter <hello@other.de>",
            "reply_to": "",
            "subject": "FuzzyWorks GmbH receipt",
            "received_at": "Mon, 7 Dec 2026 10:10:00 +0100",
            "body_excerpt": "Thank you for applying to FuzzyWorks GmbH.",
        },
    ]

    def fake_ai(_sys, user_prompt, **_kwargs):
        if "Einladung" in user_prompt:
            return {"category": "INTERVIEWED", "company": "Acme GmbH", "role": "Backend Engineer", "confidence": 0.91, "reason": "Interview invite"}
        if "eingegangen" in user_prompt:
            return {"category": "ACKNOWLEDGED", "company": "Acme GmbH", "role": "Backend Engineer", "confidence": 0.95, "reason": "Receipt confirmed"}
        return {"category": "ACKNOWLEDGED", "company": "FuzzyWorks GmbH", "role": "Fuzzy Corp Role", "confidence": 0.88, "reason": "Fuzzy receipt"}

    with get_db_connection(db_path) as conn:
        with patch("src.integrations.gmail_imap.route_ai_evaluation", side_effect=fake_ai), \
             patch("src.integrations.gmail_imap.send_telegram_alert") as mock_tg:
            dry = run_gmail_sync(conn, user_id=1, emails=emails, enqueue=False)
            assert dry["classified"] == 3
            assert dry["queued"] == 0
            assert mock_tg.call_count == 0

            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM email_review_queue")
            assert cur.fetchone()[0] == 0

            # Enqueue pass
            enq = run_gmail_sync(conn, user_id=1, emails=emails, enqueue=True)
            assert enq["queued"] == 1  # Only INTERVIEWED queued; ACKNOWLEDGED never queues
            assert enq["ack_notes_appended"] == 1  # Exact sender/domain ACK appended; fuzzy ACK skipped!
            assert mock_tg.call_count == 1
            assert "Needs Review" in mock_tg.call_args[0][0]

            # Applications.status must NOT be mutated
            cur.execute("SELECT status, notes FROM applications WHERE id = 100")
            status_100, notes_100 = cur.fetchone()
            assert status_100 == "Applied"
            assert "Gmail Ack" in notes_100

            # Fuzzy ACK must NOT pollute app 104 notes
            cur.execute("SELECT notes FROM applications WHERE id = 104")
            assert cur.fetchone()[0] == ""

            # Queue entry has title-case Interviewed
            cur.execute("SELECT raw_category, suggested_status, review_state FROM email_review_queue")
            assert cur.fetchone() == ("INTERVIEWED", "Interviewed", "PENDING")

            # Re-run must be idempotent (already_processed=3, no duplicate queue items)
            rerun = run_gmail_sync(conn, user_id=1, emails=emails, enqueue=True)
            assert rerun["already_processed"] == 3
            assert rerun["queued"] == 0
            cur.execute("SELECT COUNT(*) FROM email_review_queue")
            assert cur.fetchone()[0] == 1


def test_resolve_sync_user_id_via_admin_email(tmp_path, monkeypatch):
    db_path = _seed_db(tmp_path)
    monkeypatch.delenv("GMAIL_SYNC_USER_ID", raising=False)
    monkeypatch.setenv("ADMIN_EMAIL", "pandeytoya22@gmail.com")
    with get_db_connection(db_path) as conn:
        assert resolve_sync_user_id(conn) == 1
