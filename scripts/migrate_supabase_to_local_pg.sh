#!/usr/bin/env bash
set -euo pipefail

# Migrate public schema data from remote Supabase PostgreSQL into local karriere-postgres container.
# Usage:
#   SUPABASE_DATABASE_URL="postgresql://..." LOCAL_PG_CONTAINER="karriere-postgres" \
#   LOCAL_PG_USER="postgres" LOCAL_PG_DB="karriere" bash scripts/migrate_supabase_to_local_pg.sh

SUPABASE_URL="${SUPABASE_DATABASE_URL:-${DATABASE_URL:-}}"
LOCAL_CONTAINER="${LOCAL_PG_CONTAINER:-karriere-postgres}"
LOCAL_USER="${LOCAL_PG_USER:-karriere_user}"
LOCAL_DB="${LOCAL_PG_DB:-karriere_db}"

if [ -z "$SUPABASE_URL" ]; then
  echo "ERROR: Set SUPABASE_DATABASE_URL (or DATABASE_URL) to the source Supabase Postgres URL." >&2
  exit 1
fi

TMP_DUMP="$(mktemp /tmp/supabase_public_XXXXXX.sql)"
trap 'rm -f "$TMP_DUMP"' EXIT

echo "1) Dumping public schema from Supabase (via $LOCAL_CONTAINER pg_dump)..."
docker exec "$LOCAL_CONTAINER" pg_dump "$SUPABASE_URL" \
  --schema=public \
  --no-owner \
  --no-privileges \
  --clean \
  --if-exists \
  > "$TMP_DUMP"

echo "2) Ensuring target database '$LOCAL_DB' exists in $LOCAL_CONTAINER..."
docker exec "$LOCAL_CONTAINER" psql -U "$LOCAL_USER" -d postgres -tc \
  "SELECT 1 FROM pg_database WHERE datname = '$LOCAL_DB'" | grep -q 1 || \
  docker exec "$LOCAL_CONTAINER" createdb -U "$LOCAL_USER" "$LOCAL_DB"

echo "3) Restoring public schema into $LOCAL_CONTAINER/$LOCAL_DB..."
docker exec -i "$LOCAL_CONTAINER" psql -U "$LOCAL_USER" -d "$LOCAL_DB" -v ON_ERROR_STOP=1 < "$TMP_DUMP"

echo "4) Verifying row counts in $LOCAL_CONTAINER/$LOCAL_DB:"
docker exec "$LOCAL_CONTAINER" psql -U "$LOCAL_USER" -d "$LOCAL_DB" -c "
  SELECT 'jobs' AS tbl, COUNT(*) FROM jobs
  UNION ALL SELECT 'evaluations', COUNT(*) FROM evaluations
  UNION ALL SELECT 'applications', COUNT(*) FROM applications
  UNION ALL SELECT 'user_jobs', COUNT(*) FROM user_jobs
  UNION ALL SELECT 'users', COUNT(*) FROM users;
"
