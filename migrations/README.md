# Migrations

The application schema is created and evolved by `setup_db()` in
`src/db/database.py` and runs automatically on dashboard startup. That code path
is the source of truth for SQLite and PostgreSQL.

The SQL files in this directory (`010_job_origin_and_pipeline_tracking.sql`,
`011_user_ai_keys.sql`) are reference snapshots. They are not applied
automatically and may drift from `setup_db()`. Do not run them blindly on a
production database; compare them with `setup_db()` first.

Backup and restore steps live in
[docs/audits/2026-12-21-restore-runbook.md](../docs/audits/2026-12-21-restore-runbook.md).
