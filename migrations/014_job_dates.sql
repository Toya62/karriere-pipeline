-- Migration 014: Job posting dates
-- Persists the real posting date and the ATS source-created date.
-- Empty strings / NULL mean "unknown date"; do not fabricate today.

ALTER TABLE jobs ADD COLUMN IF NOT EXISTS date_posted TEXT;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS source_created_at TEXT;

CREATE INDEX IF NOT EXISTS idx_jobs_date_posted ON jobs(date_posted);
