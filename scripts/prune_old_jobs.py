"""Prune rejected jobs older than retention_days that have no CRM application."""

import argparse
from datetime import datetime, timedelta
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.db.database import get_db_connection


def prune_rejected_jobs(
    retention_days: int = 30,
    dry_run: bool = False,
    db_path: str = "data/karriere.db",
) -> dict[str, int]:
    """Delete REJECTED_* jobs older than retention_days with no application row."""
    cutoff = (datetime.now() - timedelta(days=retention_days)).strftime("%Y-%m-%d %H:%M:%S")
    conn = get_db_connection(db_path)
    cur = conn.cursor()

    cur.execute(
        """
        SELECT j.id
        FROM jobs j
        JOIN evaluations e ON e.job_id = j.id
        WHERE e.status LIKE 'REJECTED%'
          AND j.scraped_at IS NOT NULL
          AND j.scraped_at < ?
          AND NOT EXISTS (SELECT 1 FROM applications a WHERE a.job_id = j.id)
        """,
        (cutoff,),
    )
    job_ids = [r[0] for r in cur.fetchall()]
    if dry_run or not job_ids:
        conn.close()
        return {"candidate_jobs": len(job_ids), "deleted_jobs": 0}

    placeholders = ",".join("?" for _ in job_ids)
    cur.execute(f"DELETE FROM user_jobs WHERE job_id IN ({placeholders})", tuple(job_ids))
    cur.execute(f"DELETE FROM evaluations WHERE job_id IN ({placeholders})", tuple(job_ids))
    cur.execute(f"DELETE FROM jobs WHERE id IN ({placeholders})", tuple(job_ids))
    conn.commit()
    conn.close()
    return {"candidate_jobs": len(job_ids), "deleted_jobs": len(job_ids)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Prune old rejected jobs")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    print(prune_rejected_jobs(retention_days=args.days, dry_run=args.dry_run))
