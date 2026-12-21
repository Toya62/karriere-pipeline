#!/usr/bin/env python3
"""Idempotent local seed for audit test accounts.

Creates two normal users (tenant isolation) and one admin user, plus fake
profile, job, evaluation, application and quota data. Never run this against
production.

Safety guards (all required):
  * ENV, APP_ENV and NODE_ENV must not be production/prod
  * ALLOW_TEST_SEED must be exactly "true"

Passwords are read from env vars and fall back to the documented local-only
test defaults. Do not reuse these values anywhere else.

Usage:
  ALLOW_TEST_SEED=true .venv/bin/python scripts/seed_test_users.py
  ALLOW_TEST_SEED=true .venv/bin/python scripts/seed_test_users.py --reset
  ALLOW_TEST_SEED=true .venv/bin/python scripts/seed_test_users.py --disable
  ALLOW_TEST_SEED=true .venv/bin/python scripts/seed_test_users.py --delete
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.core.security import hash_password  # noqa: E402
from src.db import database as db  # noqa: E402

# Local-only defaults. Override with TEST_USER1_PASSWORD, TEST_USER2_PASSWORD,
# TEST_ADMIN_PASSWORD. Never put these in docs or in a public environment.
LOCAL_DEFAULT_PASSWORDS = {
    "user1": "KapiTest!2026-User1-ChangeMe",
    "user2": "KapiTest!2026-User2-ChangeMe",
    "admin": "KapiTest!2026-Admin-ChangeMe",
}

TEST_USERS = (
    ("user1", "agent.user1@karriere-test.local", "Test User A", "candidate", "free"),
    ("user2", "agent.user2@karriere-test.local", "Test User B", "candidate", "free"),
    ("admin", "agent.admin@karriere-test.local", "Test Admin", "admin", "pro"),
)
SEED_URL_PREFIX = "https://jobs.example.test/"


def _is_production() -> bool:
    return any(
        os.environ.get(key, "").strip().lower() in ("production", "prod")
        for key in ("ENV", "APP_ENV", "NODE_ENV")
    )


def _guard() -> None:
    if _is_production():
        raise SystemExit("Refusing to seed test accounts: production environment detected.")
    if os.environ.get("ALLOW_TEST_SEED", "").strip().lower() != "true":
        raise SystemExit("Refusing to seed test accounts: set ALLOW_TEST_SEED=true to continue.")


def _password(key: str) -> str:
    return os.environ.get(f"TEST_{key.upper()}_PASSWORD") or LOCAL_DEFAULT_PASSWORDS[key]


def _fake_profile(name: str, email: str, archetype: str) -> dict:
    return {
        "has_profile": True,
        "archetype": archetype,
        "experience_summary": f"{name} is a fictional test profile used for audit checks.",
        "target_titles": ["Backend Engineer", "Software Engineer"],
        "personal_info": {
            "name": name,
            "email": email,
            "phone": "+49 000 000 0000",
            "location": "Teststrasse 1, 12345 Teststadt",
            "headline": "Software Engineer (test data)",
            "linkedin_url": "",
            "github_url": "",
            "dob": "",
        },
        "skills": {"Backend": ["Python", "FastAPI", "SQL"], "Tools": ["Git", "Docker", "Linux"]},
        "experience": [
            {
                "company": "Example Test GmbH",
                "title": "Software Engineer",
                "start": "01.2023",
                "end": "heute",
                "description": "Fictional test role for audit data only.",
            }
        ],
        "education": [
            {"institution": "Example Test University", "degree": "M.Sc. Example", "start": "10.2020", "end": "09.2022"}
        ],
        "languages": ["English: C1", "German: B2 (Active Development)"],
    }


def _filter_rules() -> dict:
    return {
        "discipline": "Backend Engineering",
        "target_titles": ["Backend Engineer", "Software Engineer"],
        "inclusion_keywords": ["Python", "FastAPI", "SQL"],
        "exclusion_keywords": ["Call Center"],
        "seniority_level": "Junior/Mid",
        "min_years_experience": 0,
        "max_years_experience": 3,
        "summary": "Fictional audit filter rules.",
    }


def _ensure_job(cur, company: str, title: str, url: str, description: str) -> int:
    cur.execute("SELECT id FROM jobs WHERE url = ? AND company = ? AND title = ?", (url, company, title))
    row = cur.fetchone()
    if row:
        return int(row[0])
    scraped = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    cur.execute(
        "INSERT INTO jobs (company, title, url, description, scraped_at, portal) VALUES (?, ?, ?, ?, ?, ?)",
        (company, title, url, description, scraped, "example"),
    )
    cur.execute("SELECT id FROM jobs WHERE url = ? AND company = ? AND title = ?", (url, company, title))
    return int(cur.fetchone()[0])


def _seed_user_data(user: dict, label: str, archetype: str) -> None:
    user_id = int(user["id"])
    email = user["email"]
    name = user["full_name"] or label

    db.save_user_profile(user_id, _fake_profile(name, email, archetype))
    db.save_user_filter_rules(user_id, _filter_rules())

    conn = db.get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM user_usage WHERE user_id = ?", (user_id,))
        cur.execute("DELETE FROM applications WHERE user_id = ?", (user_id,))
        cur.execute("DELETE FROM user_jobs WHERE user_id = ?", (user_id,))

        evaluated = [
            ("APPROVED_MATCH", 92, "backend_platform"),
            ("APPROVED_MATCH", 84, "backend_platform"),
            ("REJECTED_TECH_MISMATCH", 41, "data_engineering"),
            ("REJECTED_LANGUAGE", 30, "backend_platform"),
        ]
        for idx, (status, score, arch) in enumerate(evaluated):
            slug = f"{label}-eval-{idx}"
            job_id = _ensure_job(
                cur,
                f"Example {label} Corp {idx}",
                f"Backend Engineer {idx}",
                f"{SEED_URL_PREFIX}{slug}",
                "Fictional job description for test account data.",
            )
            cur.execute(
                """
                INSERT INTO user_jobs
                    (user_id, job_id, status, score, chance, archetype, matched_skills, gaps, summary, evaluated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, job_id) DO UPDATE SET
                    status = excluded.status,
                    score = excluded.score,
                    summary = excluded.summary,
                    evaluated_at = excluded.evaluated_at
                """,
                (
                    user_id,
                    job_id,
                    status,
                    score,
                    "HIGH" if score >= 80 else "LOW",
                    arch,
                    "Python, FastAPI",
                    "Kafka",
                    "Fictional evaluation for audit data only.",
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

        conn.commit()
    finally:
        conn.close()

    from src.dashboard.crm import upsert_tracker_row

    statuses = ["Prepared", "Applied", "Interview"] if label == "user1" else ["Prepared", "Rejected"]
    for idx, app_status in enumerate(statuses):
        upsert_tracker_row(
            company=f"Example {label} Corp {idx}",
            position=f"Backend Engineer {idx}",
            job_url=f"{SEED_URL_PREFIX}{label}-app-{idx}",
            status=app_status,
            date_applied="2026-12-01",
            notes="Fictional application for audit data only.",
            create=True,
            user_id=user_id,
        )

    db.increment_user_usage(user_id, "ai_evaluations", 3)
    db.increment_user_usage(user_id, "applications", 1)
    db.increment_user_usage(user_id, "crm_jobs", 1)


def _seed_all(reset: bool) -> list[dict]:
    os.makedirs("data", exist_ok=True)
    db.setup_db(db.DB_PATH)
    created: list[dict] = []
    for key, email, full_name, role, tier in TEST_USERS:
        existing = db.get_user_by_email(email)
        password_hash = hash_password(_password(key))
        if existing:
            db.update_user(
                existing["id"],
                {
                    "hashed_password": password_hash,
                    "full_name": full_name,
                    "role": role,
                    "tier": tier,
                    "is_verified": True,
                    "auth_provider": "email",
                },
            )
            user = db.get_user_by_id(existing["id"])
        else:
            user = db.create_user(
                email=email,
                hashed_password=password_hash,
                full_name=full_name,
                auth_provider="email",
                role=role,
                tier=tier,
                is_verified=True,
            )
        if key in ("user1", "user2"):
            _seed_user_data(user, key, "backend_platform" if key == "user1" else "data_engineering")
        created.append(user)
    return created


def _disable_all() -> None:
    for _key, email, _name, _role, _tier in TEST_USERS:
        user = db.get_user_by_email(email)
        if not user:
            continue
        updates = {"is_verified": False}
        if user.get("role") == "admin":
            updates.update({"role": "candidate", "tier": "free"})
        db.update_user(user["id"], updates)


def _delete_all() -> None:
    for _key, email, _name, _role, _tier in TEST_USERS:
        user = db.get_user_by_email(email)
        if user:
            conn = db.get_db_connection()
            try:
                cur = conn.cursor()
                cur.execute("DELETE FROM users WHERE id = ?", (user["id"],))
                conn.commit()
            finally:
                conn.close()
    conn = db.get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM jobs WHERE url LIKE ?", (SEED_URL_PREFIX + "%",))
        conn.commit()
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed local audit test accounts (never production).")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--reset", action="store_true", help="Reset passwords, verification, and fake data.")
    group.add_argument("--disable", action="store_true", help="Disable the test accounts.")
    group.add_argument("--delete", action="store_true", help="Delete the test accounts and seeded jobs.")
    args = parser.parse_args(argv)

    _guard()
    os.makedirs("data", exist_ok=True)
    db.setup_db(db.DB_PATH)

    if args.disable:
        _disable_all()
        print("Disabled test accounts.")
        return 0
    if args.delete:
        _delete_all()
        print("Deleted test accounts and seeded jobs.")
        return 0

    users = _seed_all(reset=args.reset)
    action = "Reset" if args.reset else "Seeded"
    print(f"{action} {len(users)} test users with fake profile, job, evaluation, application, and quota data.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
