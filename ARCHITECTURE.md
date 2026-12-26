# Saarathi Architecture

## Purpose

The pipeline collects German job listings, scores them against the verified candidate profile, supports human review in a multi-user cloud dashboard, and tracks tailored application documents. Since November 2026 it is a multi-user SaaS (JWT/JWKS/Google OAuth, tiers + quotas, tenant isolation enforced by application-level SQL filters; PostgreSQL RLS is not enabled), not a single-user local tool.

## Runtime Flow

```text
User Browser (https://saarathi.dev, www.saarathi.dev)
  |
  |  1. Static Vite SPA (HTML/JS/CSS/Fonts/Icons)
  v
Cloudflare Edge (DNS + SSL + Workers/Pages Static Assets, global CDN, free tier)
  Built via `npm run build:cf` (base: `/`, outDir: `dist`, VITE_API_BASE=https://api.saarathi.dev)
  |
  |  2. Authenticated JSON API requests (Bearer JWT / Google OAuth)
  v
Oracle Cloud ARM Ampere VPS (141.144.243.57, /opt/karriere-pipeline)
  nakshatra-caddy (reverse proxy + automatic Let's Encrypt TLS)
    ├── https://api.saarathi.dev     ──> karriere-dashboard:8000 (FastAPI/uvicorn)
    ├── https://dev.saarathi.dev     ──> karriere-dashboard-dev:8000 (dev stack)
    └── https://meronakshatra.tech   ──> nakshatra-frontend:3000 (co-hosted app)
  |
  +──> DashboardCORSMiddleware (CORS_ALLOWED_ORIGINS + Access-Control-Max-Age: 86400)
  +──> karriere-postgres (postgres:16-alpine, external container, primary DB via DATABASE_URL)
  +──> karriere-redis    (redis:7-alpine, shared cache; in-memory fallback if unreachable)
  +──> ai-router         (9router:latest on external `nakshatra_default` network)
  +──> Cloudflare R2     (boto3 backups & user credential documents)
  +──> Telegram alerts   (scrape summaries, zero-yield warnings, quota notices)
  |
  v
main.py scrape  ──>  src/scrapers/ (LinkedIn, Indeed, BA, Bund, XING,
            Personio, Ashby, Greenhouse, Arbeitnow, Freehire)
       |                       |        |       |
       v                       v        v       v
   filters.py and scoring   AI matcher / review (OmniRoute: Gemini/Groq/9Router/OpenRouter)
                    |
                    v
     PostgreSQL (primary, DATABASE_URL)  /  SQLite fallback (data/karriere.db)
                    |
                    v
 applications/YYYY-MM-DD/ (TeX, PDF, metadata) + Sarathi browser extension /
 Playwright autofill on ATS boards (Greenhouse, Workday, Lever, ...)
```

Note: `src/scraper.py` is only a legacy compatibility shim that re-exports
`src/scrapers/`; it is not the orchestrator. Orchestration lives in `main.py`
and `src/scrapers/`. Lever and SmartRecruiters are ATS autofill targets for
the Sarathi extension, not scrapers.

## Storage and Synchronization

- **PostgreSQL (`karriere-postgres` / `DATABASE_URL`)**: Primary relational database containing `jobs`, `evaluations`, and `applications` tables in production. It is an **external container** on the shared `web-proxy` network, reached via `DATABASE_URL`; `docker-compose.yml` defines only the `karriere` service and no Postgres service. The `karriere` container also joins the external `nakshatra_default` network, which the ai-router needs, in addition to `web-proxy`.
- `data/karriere.db`: Embedded SQLite database (WAL mode) fallback for offline and local test environments.
- `applications/`: Generated source documents, compiled PDFs, sidecar metadata, and per-date job links.
- `data/*.yaml`: Host-local, gitignored configuration files (`exclusion_rules.yaml`, `target_profiles.yaml`, `job_taxonomy.yaml`). They are not committed to the repo — `data/` ships only a `.gitkeep` (`.gitignore` has `data/*`).
- Git is the durable synchronization mechanism between the developer workspace and automation runners.
- **Cloudflare R2 (boto3, `src/core/r2_storage.py` + `src/core/backup.py`)**: cloud object store used for scheduled backups of generated documents and database dumps. R2 credentials come from the `R2_*` variables documented in `.env.example` and are part of the production runtime.

## Main Components

| Component | Responsibility |
|---|---|
| `main.py` | CLI entry points for scraping, matching, dashboard, Git pull, and compilation |
| `src/scraper.py` | Legacy compatibility shim (re-exports `src/scrapers/`); no longer the orchestrator |
| `src/scrapers/` | Job collection across 10 portals: LinkedIn, Indeed, Bundesagentur (BA), service.bund.de/Interamt, XING, Personio, Ashby, Greenhouse, Arbeitnow, and Freehire |
| `src/core/filters.py` | Repost/noise filtering, profile matching, date filtering, and score rules |
| `src/core/dedup.py` | Unified 5-tier deduplication core engine (canonical URL, ATS requisition ID, normalized company + title, tokenized title + location, and fuzzy title similarity within company) |
| `src/ai/matcher.py` and `src/ai/router.py` | AI-assisted job evaluation stored directly in relational `evaluations`. The router is **OmniRoute**: Gemini → Groq → OpenAI/9Router → OpenRouter fallback with circuit-breaker/disable logic |
| `src/dashboard/server.py` | FastAPI dashboard app (uvicorn entrypoint, routers, and CRM API) |
| `src/dashboard/routers/` | API routers: `auth` (JWT/Google OAuth), `jobs` (with 5-tier cross-portal deduplication and portal tag aggregation), `tracker`, `scraper`, `generation`, `sync`, `dismissals`, `seeds`, `documents`, `application_download`. Tiers + quotas live in `src/core/entitlements.py`, not in `routers/` |
| `src/core/security.py` | JWT issue/verify (JWKS via PyJWKClient), Google OAuth token verification, multi-user mode detection |
| `src/core/notifier.py` | Telegram alert dispatch, scrape summaries, and zero-yield warnings |
| `src/core/r2_storage.py` and `src/core/backup.py` | Cloudflare R2 object storage and scheduled backups |
| `extension/` | "Sarathi" Chrome extension (MV3) + Playwright autofill for ATS boards (Greenhouse, Workday, Lever, Personio, Ashby, SmartRecruiters) |
| `src/generators/application.py` | Tailored CV/cover-letter source and PDF generation with automatic compiler self-healing |
| `src/generators/compiler.py` | Local TeX compilation, self-healing AI auto-repair loop (OmniRoute / Gemini 3.5 Flash Lite), automated Telegram alerts, metadata updates, CRM synchronization, and optional Git push |
| `src/db/database.py` | Unified relational database layer (PostgreSQL primary via `DATABASE_URL`, SQLite fallback), plus `dedup_database` canonical merge routine |
| `scripts/migrate_sqlite_to_pg.py` | Bulk sync utility between SQLite (`karriere.db`) and PostgreSQL instance |

### Additional components

| Component | Responsibility |
|---|---|
| `src/automation/form_filler.py` | Autonomous ATS form-filling assistant (Personio, Ashby, Greenhouse, standard ATS); deterministic, 0 AI API calls, human-in-the-loop review |
| `src/ai/prefilter.py` | Cheap title-only keyword pre-filter that rejects obvious mismatches without an AI call |
| `src/ai/form_resolver.py` | AI-powered application-form field resolver; classifies field intent and resolves grounded values from verified profile facts |
| `src/ai/resume_parser.py` | AI resume parsing and filter rule auto-tuning engine; extracts CV PDF text, structures profile facts, target titles, domain archetype, and generates tailored filter rules with strict keyword exclusion guardrails |
| `src/generators/auto_generate.py` | Automated generation pipeline for high-scoring (85%+) approved jobs; compiles tailored CVs + cover letters, registers them in the CRM, syncs git, sends a Telegram completion notice |
| `src/generators/form_copilot.py` | Application-form question copilot; answers Workday/Greenhouse/Personio form questions grounded in the verified candidate profile, ready to paste |
| `src/generators/language.py` | Language-detection utilities for CV, cover-letter, and email generation |
| `src/generators/contacts.py` | Autonomous contact extraction; resolves how to apply (e.g. finds the application email) from the job description or by fetching the posting URL |
| `src/core/dynamic_filters.py` | Dynamic multi-tenant job filtering engine; compiles candidate-specific regex filters from the user archetype/profile so hardcoded CS rules never contaminate other disciplines |
| `src/core/profile_matcher.py` | Archetype classifier and profile context router; classifies postings into data_engineering / devsecops / cpp_integration / backend_platform and supplies profile context and template mappings |
| `src/core/telegram_bot.py` | Interactive two-way Telegram bot (`/status`, `/top`, `/scrape`, `/help`) for controlling and monitoring the pipeline from a phone |
| `src/core/archetypes.py` | Domain archetype catalog; default target titles, search queries, and domain keywords per engineering discipline |
| `src/core/known_jobs.py` | Permanent scrape-time dedup against jobs already acted on (CRM row or manual dismissal); such jobs are never re-saved or re-scored, with no date cutoff |
| `src/core/taxonomy_defaults.py` | Default role families, titles, and skills per archetype (data_engineering, devsecops, cpp_integration, backend_platform) |
| `src/core/logger.py` | Shared logger factory (`get_logger`); stderr logging with a standard format |
| `src/core/utils.py` | Low-level text utilities: HTML-to-plain-text cleaning and URL normalisation |
| `src/email_generator.py` | Backward-compatibility shim for `src.generators.email` |
| `src/dashboard/routers/tracker.py` | CRM tracker endpoints: applications CRUD, tracker views, funnel stats (`GET /api/funnel-stats` with `start_date` / `end_date` / `days`), weekly activity |
| `src/dashboard/routers/jobs.py` | Database-backed job views, candidate profile CRUD, resume upload AI parsing, and filter rules auto-tune regeneration |
| `src/dashboard/routers/seeds.py` | Real-time ATS seed harvester and prober router; registers dynamically discovered company slugs/portal URLs from the Sarathi extension into active crawler seed files |
| `src/dashboard/routers/documents.py` | Candidate credential and supplementary document management (certificates, references, transcripts); multi-tenant, Cloudflare R2 with local-disk fallback |
| `src/dashboard/routers/application_download.py` | Download endpoints for application documents (single PDF and ZIP bundles) |


## Frontend (Vite SPA)

Vanilla-TypeScript Vite SPA in `frontend/` (`@supabase/supabase-js` for
auth/data; Chart.js is lazy-loaded). The SPA talks to the backend through
`frontend/src/api/` (`client.ts`, `types.ts`); auth uses the Supabase JWT
sent as a `Bearer` header.

Since the 2026-11-14 redesign the app has 4 workspaces behind a top nav:
**Overview** (funnel KPIs, next actions, onboarding checklist),
**Opportunities** (jobs queue / apply list), **Applications** (CRM
pipeline, Kanban + table), and **System** (ingestion runs, portal
sources, candidate profile). Routing is by `?view=`, with legacy view
names (`dashboard`, `insights`, `jobs`, `crm`, `scraper`, `profile`)
mapped to the new workspaces. Live views are
`frontend/src/views/{common, crm, jobs, overview, profile, scraper, system}`;
`views/dashboard/` holds only a leftover `dashboard.css` and
`views/insights/` is gone; neither is a live view.

**Hybrid date model.** A global date range (topbar control, persisted in
localStorage, synced between controls) filters the Overview: the client
passes `start_date` / `end_date` / `days` to `GET /api/funnel-stats` and
the heading shows the applied period. CRM and Jobs filter client-side
instead: a custom range is stored as `YYYY-MM-DD..YYYY-MM-DD` in
`state.exact` and matched by the view filters, so a range never silently
collapses to a single day.

**UI layer.** `frontend/src/ui/` holds the shared primitives: `shell`
(app shell, top nav, brand), `dateRange` (global range control and
per-view pickers), `commandPalette` (Cmd/Ctrl+K), `theme`, `toast`
(plus `focusTrap`, `skeleton`, and `sparkline` helpers).

**Brand system.** Logo mark and favicons live in
`frontend/src/assets/brand/`; usage rules are in
`docs/brand/logo-usage.md`.

**Dual Vite build modes (`frontend/vite.config.ts`).**
- **Cloudflare Pages / Workers (`npm run build:cf`, or `CF_PAGES=1` / `WORKERS_CI=1` / `VITE_BASE=/`):** builds with `base: "/"` into `frontend/dist/`, using `VITE_API_BASE` (e.g. `https://api.saarathi.dev`) for cross-origin API calls.
- **FastAPI same-origin mode (`npm run build`):** builds with `base: "/app/"` into `dashboard/app/` for local development and direct container serving.

## Deployment & Hosting

The system runs in a **split Edge-Frontend + Cloud-Backend** architecture (plus local dev mode):

- **Domain & DNS (Cloudflare, registrar: Name.com):**
  - `saarathi.dev` & `www.saarathi.dev` → **Cloudflare Pages / Workers Static Assets** (global edge CDN, unlimited bandwidth, automatic SSL).
  - `api.saarathi.dev` → `A` record pointing to Oracle Cloud VPS (`141.144.243.57`), terminated by Caddy automatic Let's Encrypt TLS. (Can run DNS-only or Proxied with SSL/TLS mode `Full (strict)`.)
  - **Google OAuth:** Authorized JavaScript origins include `https://saarathi.dev` and `https://www.saarathi.dev`; only the public `VITE_GOOGLE_CLIENT_ID` is exposed to Cloudflare builds (`GOOGLE_CLIENT_SECRET` stays strictly on Oracle).
- **Cloud Backend Production (Oracle Cloud ARM Ampere VPS, `/opt/karriere-pipeline`):**
  - `karriere-dashboard` (`ghcr.io/toya62/saarathi:latest`) deployed via Docker Compose (`docker-compose.yml` + `docker-compose.override.yml`).
  - `karriere-postgres` (`postgres:16-alpine`): external primary DB container on shared `web-proxy` network (`DATABASE_URL`). Production refuses to start without `DATABASE_URL`.
  - `karriere-redis` (`redis:7-alpine`): shared cache container (falls back to in-memory cache if unreachable).
  - `ai-router` (`9router:latest`): local AI routing container on external `nakshatra_default` network.
  - `nakshatra-caddy` (`caddy:2-alpine`): reverse proxy at `/opt/nakshatra/Caddyfile` routing `api.saarathi.dev → karriere-dashboard:8000` and `dev.saarathi.dev → karriere-dashboard-dev:8000` with gzip encoding and automatic TLS.
  - **CORS (`src/dashboard/app.py`):** `DashboardCORSMiddleware` allows loopback origins, `SARATHI_EXTENSION_ID` Chrome extension origins, and comma-separated `CORS_ALLOWED_ORIGINS` (set to `https://saarathi.dev,https://www.saarathi.dev` in production). Emits `Access-Control-Max-Age: 86400` so browsers cache preflights for 24 hours instead of sending `OPTIONS` before every request.
  - **Backups & Alerts:** Cloudflare R2 backups via `src/core/backup.py`; Telegram alerts via `src/core/notifier.py`.
- **Cloud Development (`dev.saarathi.dev`):**
  - Separate `karriere-dashboard-dev` + `karriere-redis-dev` stack in `/opt/karriere-pipeline-dev`.
- **Local Development:**
  - CLI workflows and local Vite/FastAPI development server via `main.py` (with SQLite fallback or local Postgres).

1. Select a job in the dashboard or provide job details to the application generator.
2. Generate the tailored TeX sources and `.meta.json` under `applications/YYYY-MM-DD/`.
3. Compile to PDFs with Tectonic or XeLaTeX. If a syntax or escaping error occurs, the self-healing loop automatically dispatches the error log and broken TeX to OmniRoute (Gemini 3.5 Flash Lite) to repair the LaTeX code, rewrites the file, retries compilation, and dispatches a Telegram notification (`🔧 [LaTeX Auto-Heal Succeeded]` or `🚨 [LaTeX Compilation Error]`). Successful PDFs remain beside their metadata in the repository.
4. Update the active database (PostgreSQL in production; `data/karriere.db` SQLite fallback in local dev) and the date folder's `job_links.md`.
5. Local developer or GitHub Actions synchronizes resulting files.

The dashboard serves application files directly from the `applications/` directory and queries the active database (PostgreSQL in production, filtered per tenant by application-level SQL predicates) for CRM and job lists.

## GitHub Actions

- `.github/workflows/ci.yml` runs automated regression tests across Python backend (SQLite + PostgreSQL container services via pytest) and frontend (TypeScript typecheck, Vitest unit test suite, and production build) on pushes and pull requests to `main` and `dev`.
- `.github/workflows/deploy-dev.yml` continuously deploys the `dev` branch over SSH to the Oracle Cloud development environment (`/opt/karriere-pipeline-dev`), building frontend assets and restarting `docker-compose.dev.yml` (with graceful no-op fallback when deploy secrets are absent on forks/mirrors).
- `.github/workflows/docker.yml` automatically builds multi-platform Docker images (`linux/amd64`, `linux/arm64`) with GitHub Actions cache, publishes to GitHub Container Registry (`ghcr.io/toya62/saarathi`), and triggers zero-downtime production deployment on the Oracle Cloud server on pushes to `main`.

Workflow changes should keep generated data and PDFs in the repository workspace and should not add cloud storage credentials.

## Local Development

```bash
.venv/bin/python main.py dashboard
.venv/bin/python main.py scrape --portal all --days 1
.venv/bin/python main.py compile --no-push
.venv/bin/python -m pytest -q
```
