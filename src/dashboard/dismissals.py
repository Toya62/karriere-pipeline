"""Dismissals data-access layer for the dashboard.

Dismissed jobs live in the database (``evaluations.status = 'USER_DISMISSED'``).
There is no JSON sync file: nothing is read from or written to git.
Pure persistence logic - no HTTP concerns.
"""

import os

import pandas as pd

from src.core.logger import get_logger
from src.db.database import get_db_connection, is_postgres, setup_db

logger = get_logger(__name__)

DISMISS_COLUMNS = ["job_url", "company", "title", "gemini_status", "gemini_summary", "evaluated_at"]


def sync_dismissals_from_json(db_path: str = "data/karriere.db") -> int:
    """Deprecated no-op kept for import compatibility.

    Dismissals are DB-only now, so there is nothing to synchronize and a stale
    ``data/crm_dismissals.json`` can no longer re-hide jobs.
    """
    return 0


def load_dismissed_df(user_id: int | None = None) -> pd.DataFrame:
    """Load manually dismissed jobs from database.

    Non-admin users read their own ``user_jobs`` rows so one tenant's
    dismissal never hides another tenant's jobs.
    """
    db_path = os.path.join('data', 'karriere.db')
    if is_postgres() or os.path.exists(db_path):
        try:
            conn = get_db_connection(db_path)
            if user_id and user_id > 1:
                q = '''
                SELECT j.url as job_url, j.company, j.title, uj.status as gemini_status, uj.summary as gemini_summary, uj.evaluated_at
                FROM user_jobs uj
                JOIN jobs j ON uj.job_id = j.id
                WHERE uj.status = 'USER_DISMISSED' AND uj.user_id = ?
                '''
                df = pd.read_sql_query(q, conn, params=(user_id,))
            else:
                q = '''
                SELECT j.url as job_url, j.company, j.title, e.status as gemini_status, e.summary as gemini_summary, e.evaluated_at
                FROM evaluations e
                JOIN jobs j ON e.job_id = j.id
                WHERE e.status = 'USER_DISMISSED'
                '''
                df = pd.read_sql_query(q, conn)
            conn.close()
            return df
        except Exception as e:
            logger.warning(f"Could not load dismissed jobs from DB: {e}")

    return pd.DataFrame(columns=DISMISS_COLUMNS)


def add_to_dismissed(job_url: str = None, company: str = None, position: str = None, user_id: int | None = None) -> None:
    """Record a job as USER_DISMISSED for the given user."""
    from datetime import datetime
    try:
        db_path = os.path.join('data', 'karriere.db')
        conn = setup_db(db_path)
        cursor = conn.cursor()

        job_id = None
        if job_url:
            cursor.execute("SELECT id FROM jobs WHERE url = ?", (job_url,))
            row = cursor.fetchone()
            if row:
                job_id = row[0]
        if not job_id and company and position:
            cursor.execute("SELECT id FROM jobs WHERE company = ? AND title = ?", (company, position))
            row = cursor.fetchone()
            if row:
                job_id = row[0]

        if not job_id and (company or position or job_url):
            c_name = str(company or "Unknown").strip()
            if not position:
                t_name = f"Dismissed ({job_url})" if job_url else f"Dismissed-{datetime.now().strftime('%Y%m%d%H%M%S%f')}"
            else:
                t_name = str(position).strip()

            cursor.execute(
                "INSERT OR IGNORE INTO jobs (company, title, url) VALUES (?, ?, ?)",
                (c_name, t_name, job_url or "")
            )
            if cursor.lastrowid:
                job_id = cursor.lastrowid
            else:
                cursor.execute("SELECT id FROM jobs WHERE company = ? AND title = ?", (c_name, t_name))
                row = cursor.fetchone()
                if row:
                    job_id = row[0]

        if job_id and user_id and user_id > 1:
            cursor.execute('''
            INSERT INTO user_jobs (user_id, job_id, status, score, chance, archetype, matched_skills, gaps, summary, evaluated_at)
            VALUES (?, ?, 'USER_DISMISSED', 0, 'NONE', '', '', '', 'Manually dismissed by user from dashboard.', CURRENT_TIMESTAMP)
            ON CONFLICT(user_id, job_id) DO UPDATE SET
                status = 'USER_DISMISSED',
                summary = 'Manually dismissed by user from dashboard.',
                evaluated_at = CURRENT_TIMESTAMP
            ''', (user_id, job_id))
            conn.commit()
            logger.info(f"Marked job #{job_id} as USER_DISMISSED for user {user_id}")
        elif job_id:
            cursor.execute('''
            INSERT INTO evaluations (job_id, status, score, chance, archetype, matched_skills, gaps, summary, evaluated_at)
            VALUES (?, 'USER_DISMISSED', 0, 'NONE', '', '', '', 'Manually dismissed by user from dashboard.', CURRENT_TIMESTAMP)
            ON CONFLICT(job_id) DO UPDATE SET
                status = 'USER_DISMISSED',
                summary = 'Manually dismissed by user from dashboard.',
                evaluated_at = CURRENT_TIMESTAMP
            ''', (job_id,))
            conn.commit()
            logger.info(f"Marked job #{job_id} as USER_DISMISSED in database")
        conn.close()
    except Exception as e:
        logger.error(f"Failed to record dismissed job in database: {e}")
        raise
