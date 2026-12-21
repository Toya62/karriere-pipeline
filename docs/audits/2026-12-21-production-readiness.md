# Production Readiness Audit — 2026-12-21

Scope: karriere-pipeline (kapi) backend, frontend, database, document templates,
extension, integrations, tests, CI and deployment, audited from `dev` on branch
`audit/production-readiness-2026-12-21`.

Method: static review of all layers, existing test suites, local builds, mocked
API tests, targeted regression tests and a headless Playwright visual audit
against the local app with seeded fake test users. No production data, real
Gemini / Telegram / Gmail credentials or real user accounts were used. No
emails, applications or messages were sent. PDF compilation with Tectonic/XeLaTeX
could not be run because the compiler is not installed in the audit environment.

Cloud browser blocked 127.0.0.1 with ERR_BLOCKED_BY_ADMINISTRATOR. Verified instead by build, frontend tests, curl 200, and headless browser screenshots.

## Executive summary

**Verdict: not ready for production before this branch; ready with fixes once
this PR is merged and the remaining P1 items are scheduled.**

The core SaaS flows (auth, tiers, BYOK, profile, jobs, generation, CRM, Gmail
review queue, admin tooling) are implemented and mostly coherent. However the
audit found several exploitable cross-tenant and guest-access bugs, an SSRF
vector in seed discovery and contact extraction, a free-tier scraper bypass, an
unauthenticated export/download surface, silent LaTeX template failures and a
silent "Applied" status write in the frontend. The clear P0/P1 items below were
fixed directly with regression tests. Remaining P1/P2 items are listed with
recommendations and effort.

## Feature matrix

| Feature | State | Notes |
| --- | --- | --- |
| Email signup/login, JWT sessions | Works | `src/dashboard/routers/auth.py`; no rate limit or password reset (P1/P2) |
| Google OAuth | Partly works / untested live | Code and tests mocked only; live OAuth not exercised |
| Profile + CV upload auto-tune | Works (after fix) | Now requires login; guest path removed |
| Job import / seed discovery | Works (after fix) | Auth + URL/slug validation added; SSRF redirect fixed |
| Job scoring, matcher | Partly works | Matcher prompt/crash risk when profile is missing (`src/ai/matcher.py`) still open |
| CV generation, ATS gate | Partly works | Gate wired into CLI compile path now; Tectonic compile not run here; cover-letter empty links remain cosmetic P2 |
| Cover letter generation | Works / partly tested | Template injection escaped; page overflow now fails loudly |
| Application tracker / CRM | Works (after fix) | Lookup/delete tenant bugs fixed; "Applied" no longer auto-set from clicking a link |
| Dashboard "Applied" wording | Fixed | Copy now says "Marked as applied"; not proof of submission |
| Application downloads/export | Works (after fix) | Guest fallback removed; date validation and tenant scoping added |
| Quotas / tiers | Works (after fix) | `portal="all"` no longer bypasses tier restrictions |
| BYOK keys + encryption | Works | Encryption at rest verified; key never returned; BYOK threaded through email/contact path |
| Gmail sync + review queue | Works | Review queue has no automatic status writes; OAuth live flow untested |
| Telegram alerts | Works / untested live | Uses env-driven config; send not tested |
| Sarathi extension | Partly works, risky | Broad token harvesting from tabs, auto-consent checkboxes, permissive PDF path (P1, see remaining) |
| Admin tools (`/api/pull`, `/api/sync`, health) | Fixed | Admin-only now; guest health minimal |
| Settings / preferences | Works | Escaped error rendering fixed in profile/keys views |
| Billing | Missing | No payment provider; tiers are manual/admin (recommendation) |
| Password reset | Missing | No self-service reset flow (P2) |

## P0 findings fixed in this branch

1. **Unauthenticated application lookup leaked another user's records and
   accepted guest access** (`src/dashboard/routers/tracker.py`). `/api/applications/lookup`
   now returns 401 for guests and always filters by `user_id`.
2. **Guest resume upload returned profile data with unbound user_id**
   (`src/dashboard/routers/jobs.py`). `/profile/parse-resume` now requires an
   authenticated user and passes `user_id` to AI rule extraction.
3. **Guest download/export fallback to user 1** (`src/dashboard/routers/application_download.py`).
   All download and export endpoints now return 401 when unauthenticated; date
   input is validated; non-admin exports are scoped to `applications/user_{id}`;
   bundle paths are containment-checked.
4. **Cross-tenant file deletion via caller-supplied `cv_pdf_path`**
   (`src/dashboard/routers/tracker.py`). Delete now only uses owned DB rows and
   no longer removes files by raw path from the request.
5. **Unauthenticated seed discovery + SSRF** (`src/dashboard/routers/seeds.py`,
   `scripts/harvest_ats_slugs.py`). All seed endpoints require auth; ATS type,
   slug and source are validated; URLs must be public http(s); redirects are
   followed only for an allowlist of hosts.
6. **Unauthenticated global sync/pull + health data leak**
   (`src/dashboard/routers/sync.py`). `/api/pull` and `/api/sync` are admin-only;
   guest `/api/health` returns only status and database availability.
7. **Free-tier scraper bypass via `portal="all"`**
   (`src/dashboard/routers/scraper.py`). Portals are intersected with the tier
   allowance and return 403 `tier_restricted` when none remain.
8. **Unescaped LaTeX header metadata / private template crash**
   (`src/generators/application.py`, `src/generators/cv_template.py`). Header
   values and PDF metadata are escaped; missing private template sections fall
   back to `templates_example` with a warning.
9. **Silent cover-letter/CV overflow** (`src/generators/compiler.py`). Page
   overflow after tightening now logs an error and returns `None` (or raises
   when `raise_on_error=True`).
10. **Silent guest/modal and error-handling issues in the frontend**:
    `frontend/src/api/client.ts` now maps 401/403/404/429/503/quota/BYOK/500 to
    plain-language messages, adds a 120 s timeout, and emits a session-expired
    event handled in `frontend/src/main.ts`; overview funnel failure shows an
    error with Retry instead of fake zeros.

## P1 findings fixed in this branch

- **Dismissal tenant isolation** (`src/dashboard/routers/dismissals.py`,
  `src/dashboard/dismissals.py`): endpoints require auth; non-admin dismissals
  are stored per user in `user_jobs` (`USER_DISMISSED`).
- **Gmail/contact SSRF**: `src/generators/contacts.py` validates public http(s)
  URLs and resolves host IPs; `src/generators/email.py` threads `user_id` so a
  user's BYOK key is used and platform fallback is skipped when BYOK is active.
- **CORS widened to any `chrome-extension://` origin** (`src/dashboard/app.py`):
  restricted to `SARATHI_EXTENSION_ID` allowlist; added `X-Content-Type-Options`,
  `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`; unhandled 500
  responses no longer echo exception text.
- **Hardcoded personal domain/admin email in notifier**
  (`src/core/notifier.py`): `APP_BASE_URL` default is now the product domain and
  admin alerts use configured `ADMIN_EMAIL`.
- **Frontend "Applied" auto-write** (`frontend/src/views/crm/crmView.ts`,
  `kanban.ts`, `emailModal.ts`): opening a job link no longer marks it applied;
  wording clarifies the user marks it themselves.
- **False PRO upsell / XSS in modals** (`frontend/src/views/common/`):
  display names and emails are escaped; PRO users no longer see upgrade CTA.
- **Silent AI/API failures hidden in profile and BYOK UI**
  (`frontend/src/views/profile/aiKeysManager.ts`, `profileView.ts`): load
  failures now show an error with Retry and inline messages.
- **Upgrade modal hardcoded personal email** (`upgradeModal.ts`): uses
  `VITE_SUPPORT_EMAIL` or neutral copy.
- **Private `templates/` compatibility**: generation falls back to
  `templates_example` when required sections are missing, with a warning log.
- **CI path filters**: added `templates_example/**`, `extension/**`,
  `migrations/**`, `Dockerfile`, `docker-compose*.yml`, `.env.example` to CI
  and `templates_example/**` to the Docker workflow; `deploy-dev.yml` uses
  `npm ci`.
- **Compose runtime**: production compose sets `ENV=production`,
  `KARRIERE_GIT_SYNC=false` and adds a healthcheck; dev compose uses `ENV`.
- **Docs accuracy**: README and ARCHITECTURE no longer claim Postgres RLS;
  isolation is application-level SQL filtering. `.env.example` now documents
  `ENV`, `APP_BASE_URL`, `RESEND_*`, `ADMIN_ALERT_EMAIL`, `SARATHI_EXTENSION_ID`,
  Supabase JWKS, template override, git sync and auto-tuning variables.
- **ATS gate parity**: CLI `compile_all_applications` now passes language
  expectations to the ATS validator for `_cv` files.

## Remaining findings (not fixed — recommendation with effort/risk)

### P1 — schedule before or immediately after launch

1. **Extension consent and token handling** — `extension/content.js:19-32`
   scans active tabs for the dashboard and harvests tokens from localStorage;
   `syncSessionFromActiveTabs` matches broad `duckdns` URLs; auto-fills
   work-authorization/consent radios and ticks GDPR checkboxes; popup banner
   uses `innerHTML`. Effort M, risk M. Fix: explicit user-initiated session
   connect, strict origin allowlist, never auto-answer consent/authorization
   questions, render banners with `textContent`.
2. **Matcher crash when profile is missing** — `src/ai/matcher.py` around
   lines 417-425. Effort S, risk L. Add a guard and a clear user-facing error.
3. **Auth hardening** — no login rate limit, no password reset, JWT accepted
   via `?token=` and cookie (`get_current_user`), token in verification redirect
   URL. Effort M, risk M. Add rate limiting, password reset, prefer Authorization
   header, scope tokens.
4. **Hardcoded personal data in generation prompts and tests** —
   `src/generators/form_copilot.py:5,85`, `src/generators/application.py:281-296`,
   `tests/conftest.py`, `tests/test_cv_ats_template.py`, CI/scripts DB password.
   Effort S-M, risk L. Move to fixtures/env; careful not to change decided CV
   wording rules.
5. **Startup DB init inside daemon thread swallows errors in debug**
   (`src/dashboard/app.py` around lines 213-230). Effort S, risk M. Run schema
   init with fail-fast logging before serving.
6. **Backup script assumptions** — `src/core/backup.py:71` hardcodes
   `karriere-postgres`; Docker image has no `postgresql-client`;
   `scripts/backup_pg_to_r2.py` is not wired. See restore runbook. Effort S,
   risk M.
7. **Private server `templates/` sync** — server-side private templates are not
   in this repo; format changed (new section order). Must be synced and
   validated on the server; fallback now prevents crashes. Effort S, risk M.

### P2 — polish / follow-up

- Tectonic compilation, PDF layout/page-count, metadata and ATS-extracted text
  were **not verified** here (compiler not installed). Run the PDF gate in CI or
  on the server with fake data.
- Cover-letter templates still render empty `{{USER_LINKEDIN}}` /
  `{{USER_GITHUB}}` placeholders when links are absent.
- Required-heading gate checks five core sections; `Ausgewählte Projekte` and
  `Zertifizierungen` are not hard-required because existing English fixtures
  legitimately omit them. Consider requiring them in the prompt only.
- `/api/approved-index` and `/api/jobs` global/public scope should be reviewed
  for production (may be intentional).
- Frontend unescaped error strings in `systemView.ts` and other views; emoji /
  icon leftovers; command palette trigger; modal a11y labels.
- Mobile Jobs and Applications tables stay 780px wide inside a horizontal
  scroll container at `<=768px`. This works (no page overflow) but only the
  first columns are visible without scrolling. A card layout would be easier
  to use on phones. Effort S, risk L.
- No billing/subscription provider; no self-service account deletion/export.
- `10_...sql`/`11_...sql` migrations are snapshots and can drift from
  `setup_db()`; CI uses a fixed Postgres password in the service container only
  (not production) — move to a CI secret.
- `scripts/harvest_ats_slugs.py` and dashboard seed discovery must be kept in
  sync on their allowlists.

## Visual UI audit (headless Playwright)

Cloud browser blocked 127.0.0.1 with ERR_BLOCKED_BY_ADMINISTRATOR. Verified instead by build, frontend tests, curl 200, and headless browser screenshots.

- Tooling: Playwright was already in `requirements.txt`, so no new project
dependency was added. A Chromium headless-shell binary and its missing system
libraries were installed outside the repository for this audit.
- Target: local FastAPI app on `127.0.0.1` with the local SQLite database and
the seeded fake accounts (`agent.user1@karriere-test.local` and
`agent.admin@karriere-test.local`). Login used the real sign-in modal. No real
credentials, accounts, emails or AI calls were used; application generation was
not triggered.
- Real routes from the router (`frontend/src/ui/shell.ts`, `main.ts`):
  `/app/` and `?view=overview` (default), `?view=opportunities`,
  `?view=applications`, `?view=profile`, `?view=scraper`, and `?view=system`
  (admin only).
- Viewports: 1440x900 desktop and 390x844 mobile. Captured in light theme
  (headless default); dark theme was not captured.
- Screenshots and raw metrics: `docs/audits/screenshots/2026-12-21/`
  (9 screens x 2 viewports + mobile menu open + `visual-audit-report.json`,
  about 1.1 MB total).
- Screens covered: unauthenticated landing, login modal, dashboard/overview,
jobs, job detail with the CV generation entry point, applications,
profile/settings, Job Scraper, and admin System. Mobile navigation was opened
and checked separately.
- Blank check: every captured view had real rendered text in `#app` (507-3512
characters) and no page-level horizontal overflow (document scroll width equals
viewport width). After the fixes below, the non-scrollable off-screen element
scan was 0 on all mobile views and admin views.
- Console and network: no same-origin API errors, page errors, or failed
requests were seen in the captured flows. The only errors logged were two
third-party Supabase GoTrue `400` responses per viewport during the user and
admin login attempts, because the local test accounts do not exist in Supabase;
the UI then fell back to `/api/auth/login` and login succeeded.
- Issues found and fixed during this visual pass:
  - Mobile top bar overflowed after login at 390px: the user pill, Extension
    button, theme toggle and menu button needed 381px in a 350px bar. The menu
    button was fully off-screen (right edge 433px) and the theme toggle was
    clipped. `frontend/src/ui/shell.css` now hides the brand and user names
    below 640px and prevents flex overflow; the menu button is visible (338-370px)
    and opens the 5 visible navigation tabs.
  - Job Scraper was 455px wide inside the 390px viewport, clipping the portal
    grid, target text and lookback pills. Fixed in
    `frontend/src/views/scraper/scraper.css` with `min-width: 0`, `width: 100%`,
    wrapping time pills, and a wrapping console header/tab row.
  - Admin System shell was 487px wide for the same flex `min-width: auto`
    reason. Fixed in `frontend/src/app.css`; the admin view now fits one-column
    portals at 390px with no off-screen elements.
  - Profile shell was 20px wider than the viewport (410px right edge). Fixed in
    `frontend/src/app.css` with border-box sizing and tighter mobile padding.
- Visual review notes: mobile Jobs and Applications tables require horizontal
  scrolling inside their `.kjc-grid` container (functional, first columns shown);
  desktop views are aligned and readable; guest dashboard shows expected zero
  metrics and onboarding checklist. Captures cover the top viewport only, not
  every scrolled section; interactive AI generation and live OAuth were not
  exercised.

## Production checklist

- [ ] Merge this PR into `dev`, run CI (pytest SQLite, Postgres layer, frontend
      tests + build) and deploy to staging.
- [ ] Set `ENV=production`, strong `JWT_SECRET_KEY`, `ADMIN_EMAIL`,
      `AI_KEYS_ENCRYPTION_KEY`, `APP_BASE_URL`, `RESEND_*`, `ADMIN_ALERT_EMAIL`,
      `SARATHI_EXTENSION_ID`; never leave defaults.
- [ ] Confirm no private templates override is set unless intentionally synced
      (`KARRIERE_TEMPLATES_DIR` unset in multi-user production).
- [ ] Verify `/api/health`, login as admin, and a test generation end-to-end.
- [ ] Run one Tectonic-compiled sample CV and cover letter and inspect pages /
      ATS text.
- [ ] Take and test-restore a Postgres backup (see
      `docs/audits/2026-12-21-restore-runbook.md`).
- [ ] Enable HTTPS only, verify CORS allowlist, confirm no test seed accounts
      exist in production (the seed script refuses production env vars).
- [ ] Rotate any credentials that may have been exposed in logs or old commits.

## Deployment risks

- Oracle Cloud host runs Postgres in Docker without documented restore drill;
  backup/restore is untested.
- Postgres isolation depends entirely on SQL predicates; one missed `user_id`
  filter is a cross-tenant leak (as found in lookup/delete/dismissals). Add
  PostgreSQL RLS as defense-in-depth (recommendation, effort L, risk H).
- Extension auto-fill can submit/alter consent fields; disable broad host
  patterns and consent auto-fill before wider release.
- Private templates may drift from `templates_example`; validate on deploy.
- No live OAuth/Gmail/Telegram/Gemini verification was performed in this audit.

## Recommended next steps (priority order)

1. Merge this PR after CI is green; deploy to dev/staging and re-test auth,
   tenant isolation, downloads, and CRM manually.
2. Fix remaining P1 items 1–4 (extension, matcher guard, auth hardening,
   personal data) before opening to more users.
3. Add a CI job that compiles a fixture CV/cover letter with Tectonic and runs
   the ATS gate, so PDF regressions fail the build.
4. Fix backup/restore tooling and test a restore on staging.
5. Add PostgreSQL RLS as defense-in-depth, plus login rate limiting and
   password reset.
6. Clean up P2 UI/accessibility items and add a browser smoke test.

## Test and build results

- Python suite (SQLite): `632 passed, 186 warnings in 21.19s` (baseline before
  audit: 613 passed). The Postgres layer test was not run locally (no local
  Postgres service); CI runs it against a Postgres 16 service container.
- Targeted new security regression tests:
  `tests/test_audit_2026_12_21_security.py` (lookup auth/tenant, seeds auth +
  validation, sync admin, health guest, export auth/date, delete cross-tenant,
  dismissals auth/scope, template escaping).
- Seed script tests: `tests/test_seed_test_users.py` (guard, idempotency,
  reset/disable/delete).
- Frontend: `npm test` 203 passed; `npm run build` succeeded.
- Headless UI: 9 screens at 1440x900 and 390x844, plus mobile menu open;
screenshots inspected and saved under `docs/audits/screenshots/2026-12-21/`.
- Not run: Tectonic PDF compilation, dark-theme screenshots, live OAuth/Gmail/
  Telegram/Gemini calls, live PDF generation, and actions that send applications
  or messages.
