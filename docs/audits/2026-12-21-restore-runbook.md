# Database Backup and Restore Runbook (Audit 2026-12-21)

The existing `src/core/backup.py` assumes a container named `karriere-postgres`
and calls `docker exec`, but the application image does not include
`postgresql-client`. Until that is fixed, run backups from the host or from a
one-off Postgres client container. No credentials belong in this file.

## Backup (PostgreSQL)

```bash
# On the Oracle Cloud host, with the compose project running:
docker exec -e PGPASSWORD="$POSTGRES_PASSWORD" karriere-postgres \
  pg_dump -U karriere_user -d karriere_db -Fc \
  > backup-$(date +%F-%H%M).dump
```

Verify the dump is non-empty and copy it off the host (for example to your
private object storage bucket). `scripts/backup_pg_to_r2.py` is a helper but is
not wired into the dashboard or cron; treat it as experimental.

SQLite deployments (local development only): copy `data/karriere.db` while no
writes are in flight, or use `sqlite3 data/karriere.db ".backup backup.db"`.

Also back up bind-mounted files: `applications/`, `templates/`, `.env`, and
`user_profile.yml` if present. They are not in the database dump.

## Restore (PostgreSQL)

1. Stop the dashboard service so no writes occur:
   `docker compose stop karriere-dashboard` (use the actual service name).
2. Restore into a fresh or emptied database:
   ```bash
   docker exec -i -e PGPASSWORD="$POSTGRES_PASSWORD" karriere-postgres \
     pg_restore -U karriere_user -d karriere_db --clean --if-exists < backup-YYYY-MM-DD-HHMM.dump
   ```
3. Restore the bind-mounted `applications/` and `templates/` directories.
4. Start the dashboard and check `/api/health` as an admin.
5. Verify one known user can sign in and see their applications.

Test a restore at least once on a staging host before relying on this runbook
in production. The restore procedure has not been exercised during the
2026-12-21 audit.
