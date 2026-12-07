"""Phase 1 CLI: Dry-run Gmail IMAP application sync & review queue prototype."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import src.core.config  # noqa: E402, F401  (loads .env into os.environ)
from src.db.database import get_db_connection, setup_db  # noqa: E402
from src.integrations.gmail_imap import (  # noqa: E402
    fetch_imap_emails,
    resolve_sync_user_id,
    run_gmail_sync,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Gmail IMAP application sync (Phase 1 dry-run CLI)")
    parser.add_argument("--days", type=int, default=7, help="Fetch emails from last N days (default: 7)")
    parser.add_argument("--mailbox", default="INBOX", help="IMAP mailbox folder (default: INBOX)")
    parser.add_argument("--user-id", type=int, default=None, help="Explicit user_id (overrides env/ADMIN_EMAIL)")
    parser.add_argument("--enqueue", action="store_true", help="Write processed_emails and email_review_queue (default: dry-run)")
    parser.add_argument("--no-telegram", action="store_true", help="Suppress Telegram [Needs Review] alerts")
    args = parser.parse_args()

    imap_user = os.environ.get("GMAIL_IMAP_USER", "").strip()
    imap_pass = os.environ.get("GMAIL_IMAP_APP_PASSWORD", "").strip()
    if not imap_user or not imap_pass:
        print("ERROR: Set GMAIL_IMAP_USER and GMAIL_IMAP_APP_PASSWORD in .env", file=sys.stderr)
        return 1

    db_path = os.environ.get("KARRIERE_DB_PATH", "data/karriere.db")
    setup_db(db_path)

    print(f"Fetching {args.mailbox} (last {args.days}d) for {imap_user}...")
    emails = fetch_imap_emails(imap_user, imap_pass, days=args.days, mailbox=args.mailbox)
    print(f"Fetched {len(emails)} email(s).")

    with get_db_connection(db_path) as conn:
        uid = resolve_sync_user_id(conn, explicit_user_id=args.user_id)
        summary = run_gmail_sync(
            conn,
            user_id=uid,
            emails=emails,
            enqueue=args.enqueue,
            notify_telegram=not args.no_telegram,
        )

    mode = "ENQUEUE" if args.enqueue else "DRY-RUN"
    print(
        f"\n[{mode}] user_id={uid} | total={summary['total']} "
        f"| already_processed={summary['already_processed']} "
        f"| skipped={summary['skipped']} | classified={summary['classified']} "
        f"| queued={summary['queued']} | ack_notes={summary['ack_notes_appended']}"
    )
    for item in summary["items"]:
        print(
            f"  - [{item['category']}] (conf={item['confidence']:.2f}, pf={item['pre_filter_result']}, "
            f"match={item['match_basis']}:{item['application_id']}) "
            f"status->{item['suggested_status']} | {item['subject'][:60]}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
