"""
src/db/repositories.py — Deep dual-dialect storage helpers and domain repositories.

Hides SQLite vs PostgreSQL dialect probing (information_schema vs PRAGMA),
DB availability checks, and raw SQL queries behind domain-level interfaces.
"""

import os
from typing import Any

from src.db.database import DB_PATH, get_db_connection, is_postgres


def db_available(db_path: str | os.PathLike[str] = DB_PATH) -> bool:
    """Return True when PostgreSQL is configured or the SQLite file exists on disk."""
    return is_postgres() or os.path.exists(db_path)


def get_table_columns(conn: Any, table_name: str) -> set[str]:
    """Return column names for `table_name` across PostgreSQL and SQLite."""
    cur = conn.cursor()
    if is_postgres(conn):
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = ?",
            (table_name,),
        )
        return {r[0] for r in cur.fetchall()}
    cur.execute(f"PRAGMA table_info({table_name})")
    return {r[1] for r in cur.fetchall()}


class TrackerRepository:
    """Domain queries for CRM applications and document ownership."""

    @staticmethod
    def user_owns_application_pdf(
        user_id: int,
        clean_req: str,
        db_path: str | os.PathLike[str] = DB_PATH,
    ) -> bool:
        if not db_available(db_path):
            return False
        conn = get_db_connection(db_path)
        try:
            cur = conn.cursor()
            prefixed_req = f"applications/{clean_req}"
            cur.execute(
                "SELECT id FROM applications WHERE user_id = ? "
                "AND (cv_pdf_path = ? OR cover_pdf_path = ? OR cv_pdf_path = ? OR cover_pdf_path = ?)",
                (user_id, clean_req, clean_req, prefixed_req, prefixed_req),
            )
            return cur.fetchone() is not None
        finally:
            conn.close()


class JobsRepository:
    """Domain queries for job catalog descriptions and lookups."""

    @staticmethod
    def fetch_descriptions(
        urls: list[str],
        fallback_pairs: list[tuple[str, str]] | None = None,
        db_path: str | os.PathLike[str] = DB_PATH,
    ) -> dict[str, str]:
        if not db_available(db_path):
            return {}
        conn = get_db_connection(db_path)
        try:
            cur = conn.cursor()
            descriptions: dict[str, str] = {}
            if urls:
                placeholders = ",".join("?" for _ in urls)
                cur.execute(f"SELECT url, description FROM jobs WHERE url IN ({placeholders})", tuple(urls))
                for u, desc in cur.fetchall():
                    if u and desc:
                        descriptions[u] = desc

            for company, title in (fallback_pairs or []):
                key = f"{company}|{title}"
                cur.execute(
                    "SELECT description FROM jobs WHERE company = ? AND title = ? "
                    "AND description IS NOT NULL AND description != ''",
                    (company, title),
                )
                row = cur.fetchone()
                if row and row[0]:
                    descriptions[key] = row[0]
            return descriptions
        finally:
            conn.close()
