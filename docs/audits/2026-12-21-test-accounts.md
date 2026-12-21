# Test Accounts for Audit and Staging (2026-12-21)

These accounts are for **local development only**, or for the dev/staging host
if Ramu explicitly approves it for a specific run. **Never create them on the
production host `karriere-pipeline.duckdns.org`.**

Passwords are never committed to this repository. The seed script reads them
from environment variables and has local-only defaults for development.

## Accounts created

| Role | Email | App role | Tier |
| --- | --- | --- | --- |
| Normal user A | `agent.user1@karriere-test.local` | candidate | free |
| Normal user B (tenant isolation) | `agent.user2@karriere-test.local` | candidate | free |
| Admin | `agent.admin@karriere-test.local` | admin | pro |

The email validator in `src/dashboard/routers/auth.py` accepts `.local`
addresses, so the requested addresses work unchanged.

The seed script is `scripts/seed_test_users.py`. It is idempotent: re-running
updates the same accounts instead of creating duplicates.

## What it seeds

For User A and User B:

- fake profile (Teststrasse address, `example.test` URLs, fictional history)
- filter rules
- 4 fake job evaluations with mixed statuses and scores
- applications via the CRM tracker (A: Prepared, Applied, Interview; B:
  Prepared, Rejected)
- quota/usage counters

The admin account has no personal fake data. All job URLs use the
`https://jobs.example.test/` prefix so they can be removed safely.

## Safety guards

The script refuses to run unless both conditions are true:

- `ENV`, `APP_ENV` and `NODE_ENV` are none of `production` / `prod`
- `ALLOW_TEST_SEED=true`

## Create or reset

Set real local passwords in your shell (strong values, never committed):

```bash
export TEST_USER1_PASSWORD='<local-only password>'
export TEST_USER2_PASSWORD='<local-only password>'
export TEST_ADMIN_PASSWORD='<local-only password>'

ALLOW_TEST_SEED=true .venv/bin/python scripts/seed_test_users.py
```

`--reset` is equivalent to a re-run: it resets passwords, verification state,
usage counters and fake data for the same accounts:

```bash
ALLOW_TEST_SEED=true .venv/bin/python scripts/seed_test_users.py --reset
```

If you do not set the `TEST_*_PASSWORD` variables, the script falls back to the
local defaults documented in the audit hand-off. Use those only on a local
machine. On any shared or public dev host, override them before seeding, change
them immediately after testing, or disable the accounts.

## Disable

Clears `is_verified` on all three accounts and downgrades the admin test user to
`candidate` / `free` so it is no longer an admin:

```bash
ALLOW_TEST_SEED=true .venv/bin/python scripts/seed_test_users.py --disable
```

## Delete

Removes the three accounts and all `jobs` rows whose URL starts with
`https://jobs.example.test/`:

```bash
ALLOW_TEST_SEED=true .venv/bin/python scripts/seed_test_users.py --delete
```

## If run on a public dev/staging server

Tell Ramu immediately after testing. Either disable the accounts with
`--disable`, delete them with `--delete`, or rotate the passwords and ensure the
accounts cannot be used against production. Do not point this script at the
production database.
