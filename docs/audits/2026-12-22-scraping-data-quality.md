# Scraping algorithms and data quality audit — 2026-12-22

Branch: `audit/production-readiness-2026-12-21` (follow-up to the 2026-12-21 production-readiness audit).

Scope: all job sources in this repository, how each parser maps portal data into the `jobs`
table, and how portal data is filtered, deduplicated and routed per tenant. No application,
email or message was sent. All probes were read-only public GET requests and local test
fixtures. No production data or real credentials were used.

## Verdict

The scrapers were not error-free. Live probes confirmed two silent no-data defects
(Bund.de feed dead after the 7 Dec 2026 portal relaunch; dashboard "Run all" sending an
invalid CLI argument) and several hidden data-quality defects (wrong geo key for global
users, admin-only filters applied to every tenant on 7 of 9 portals, world-wide remote jobs
accepted by Arbeitnow, German city gate dropping ordinary German cities, duplicate quota
counting for free users). The P0 fixes below are implemented and covered by regression
tests. Remaining P1/P2 items need a schema change or a product decision; they are listed
with a concrete plan.

> **Completion update:** all P1/P2 items below are fixed on branch
> `audit/scraping-quality-complete-2026-12-22` (new PR into `dev`). See
> "Completion update" at the end of this report for code and test evidence.

## Portal-by-portal check

| Portal | Live probe (2026-12-22) | Result before fixes | Result after fixes |
|---|---|---|---|
| Bundesagentur (BA) | v6 `/pc/v6/jobs` HTTP 200, v4 returns HTTP 403 | Works; but a repeating API page could loop forever | Works, page-repeat guard added, real details/descriptions verified |
| Bund.de / Interamt | New search `/stellenangebote`; new JSON feed `/export/job.json?q=Python` HTTP 200 (183 items); old RSS URL HTTP 404 | **Broken**: old URL 404 → 0 jobs silently | Rewritten to JSON feed; live 5 valid postings with full descriptions and real dates; transient 503 retry added |
| LinkedIn (via jobspy) | Live 2 rows for "Python Developer" in Germany | Works; global location always Germany (bug in `main.py`) | Geo uses candidate preferences; senior title still filtered downstream |
| Indeed (via jobspy) | Live 2 rows for "Python Developer" in Germany | Works; global location/country always Germany | Geo uses candidate preferences; `country_indeed` verified for Canada |
| XING | Search page HTTP 200 (18 links); 5/6 detail pages have JobPosting JSON-LD; 4 were older than 30-day test window | Works; parser is correct | Works; list-shaped `hiringOrganization` handled |
| Personio | `1komma5grad` XML feed returned 191 jobs; generated detail URL HTTP 200 | **Data loss**: Potsdam/Mainz/Kiel/Heidelberg rejected; stale jobs dated today | City/PLZ gate fixed; tenant filters wired; date issue open (P1-1) |
| Ashby | `langdock` API returned 4 jobs with real `publishedAt` | Works; `secondaryLocations` ignored → eligible multi-location jobs lost | Secondary locations considered; tenant filters wired |
| Greenhouse | `n26` API returned 14 jobs with descriptions and real URLs | Works | Tenant filters wired; `updated_at` date caveat open (P1-4) |
| Arbeitnow | Page 1 HTTP 200, 105 raw rows | **Data loss/quality**: `"Remote"` wildcard accepted any remote job (e.g. Winterthur, Austin) and labelled empty-location remote jobs "Remote (Germany)" | Wildcard removed; live run no longer contains Winterthur; tenant filters wired |
| Freehire | Search API HTTP 200 with German ATS/BA sources | Works, but not reachable from `main.py` CLI, dashboard, routing or tier gates | Parser fixed for tenant filters; wiring is open (P1-6) |

## P0 defects fixed in this change

1. **Bund.de returned zero jobs after the portal relaunch.** The old RSS search URL returns
   HTTP 404. `src/scrapers/bund.py` now reads the public JSON feed
   `https://service.bund.de/export/job.json?q=<query>`, parses real `publicationDate`,
   provider, city/state, HTML-cleaned full description and detail URL, keeps only postings
   inside `SCRAPE_WINDOW`, skips unparseable dates instead of defaulting to today, and retries
   transient 429/5xx. The feed also carries Interamt listings (`Lieferant: interamt`).
2. **Dashboard "Run all" could never start.** `/api/run-scraper` clamped the portal list to
   a comma-separated string and passed it to `main.py scrape --portal a,b,...`, but argparse
   only accepts known choices. It now passes `--portal all`; `main.py` applies the same tier
   and region gates. Test: `test_dashboard_all_portal_passes_valid_cli_portal_and_quota_flag`.
3. **Global candidates were scraped as Germany.** `main.py` read the non-existent
   `target_preferences` key instead of `job_search_preferences` in both the single-portal and
   all-portals paths. Canada/Nepal/UK profiles therefore searched Germany on LinkedIn/Indeed.
   Fixed in both paths, including the `--portal all --no-match` branch, which also ignored
   the user profile before. Tests: `test_main_single_portal_uses_job_search_preferences_for_geo`,
   `test_main_all_no_match_passes_tenant_profile_and_geo`.
4. **Free-user dashboard runs consumed quota twice or failed.** The dashboard checked and
   recorded one scraper run, then the subprocess checked again and saw the limit exhausted
   (or recorded a second run). Dashboard commands now pass `--quota-prechecked`; the
   subprocess skips its own check/record. Same flag added for dashboard matcher runs.
5. **Admin-only CS filters were applied to every tenant on 7 of 9 portals.** BA, Bund.de,
   XING, Personio, Ashby, Greenhouse, Arbeitnow (and Freehire) ignored `user_profile`, so a
   civil engineer or React/.NET candidate was filtered by the admin's CS keyword/tech
   blacklist. All portal runners now accept `user_profile`; `pipeline.run_filter_and_save`
   uses the tenant filter engine when a profile is present, and global filters only as
   fallback. Tests: `test_pipeline_uses_tenant_filters_for_non_cs_profile`,
   `test_ba_runner_uses_tenant_filters_when_profile_given`.
6. **Arbeitnow remote wildcard admitted world-wide jobs and fabricated a location.** The
   `""` entry in `any(g in loc.lower() for g in (..., ""))` was always true. Remote jobs with
   foreign cities passed and empty remote locations were saved as "Remote (Germany)".
   Removed; unknown remote locations are saved as "Remote". Test:
   `test_arbeitnow_remote_gate_rejects_foreign_remote_and_does_not_fake_germany`.
7. **German city gate dropped ordinary German cities.** Personio/Ashby/Greenhouse region
   gate only allowed a short city list; `Potsdam`, `Mainz`, `Kiel`, `Heidelberg` were
   rejected. Allowed list expanded and 5-digit German PLZ accepted. Test:
   `test_region_gate_keeps_regular_german_cities`. Non-German city block list also extended
   (Winterthur, Luzern, US cities, `US`/`UK` codes) for downstream filtering.
8. **Auto-generation ran for the wrong tenant.** `handle_scrape`/`handle_match` called
   `auto_generate_approved_applications()` without `user_id` (default 1 = admin), so a scrape
   for user 2 could generate for admin jobs. Now passes `user_id=user_id or 1`. Test:
   `test_handle_scrape_autogenerate_uses_scraping_user`.
9. **Smaller correctness fixes.** BA pagination detects a repeated page and stops; Ashby reads
   `secondaryLocations`; XING handles list `hiringOrganization`; NBSP is normalised on ingest;
   `save_jobs_to_db` never stores an empty `scraped_at` (pending matching requires it).

## P1/P2 issues — closed in the completion update

### P1-1. Personio dates are fabricated as today
`fetch_company_xml` sets `date_posted = today` because the XML feed only exposes `createdAt`.
Live sample: one company returned 191 positions, all dated 2026-12-22, including roles that
may be months old. Plan: parse `createdAt` into a separate `source_created_at`; define a
policy (e.g. keep open roles but do not credit them as fresh in scoring/date filters); never
write "today" as a posting date. Add a fixture test for an old `createdAt`.

### P1-2. Real posting date is not persisted
The `jobs` table has no `date_posted` column (`company, title, url, location, description,
scraped_at, portal, run_id, scraped_by_user_id`), so the UI can only sort/show `scraped_at`.
Plan: migration to add `date_posted TEXT`, write it in `save_jobs_to_db`, backfill from the
last run logs if possible, show both "posted" and "first seen" in the UI, and add API tests.
Until then freshness can only be enforced at scrape time, not audited later.

### P1-3. LinkedIn/Indeed always request `job_type="fulltime"`
`scrape_linkedin` and `scrape_indeed` hardcode full-time. A profile targeting Werkstudent,
internship or part-time gets zero matching jobs from the two largest portals, even though the
tenant filter would allow them (`reject_non_fulltime=False`). Plan: derive the portal
`job_type` filter from the profile's target titles (or omit the server-side filter and let
`filter_job_for_user` decide), with tests for a Werkstudent profile and a full-time profile.

### P1-4. Greenhouse uses `updated_at` as the posting date
Greenhouse `updated_at` changes when a posting is edited, not when it was first published.
Old roles edited today look new; good roles not edited inside the window are dropped. Plan:
store Greenhouse `updated_at` as `last_updated` and use the API's first-published field if
available; otherwise document and exclude from "new today" counts.

### P1-5. Dedup entity key ignores location and requisition
`JobDedupIndex` and `dedup_database` collapse `(normalized_company, normalized_title)`
regardless of city or team. Two distinct "Software Engineer" openings at the same company in
Berlin and Munich are silently merged into one. Plan: include a normalized location token or
requisition ID in the entity key (keep the fuzzy tier for cross-portal variants), and add a
regression test that same company + same title + different cities stays two rows.

### P1-6. Freehire is dead code in the product
The module, tests and `orchestrator --freehire` flag exist, but `main.py scrape --portal` has
no `freehire` choice, `ALL_PORTALS`/`ALLOWED_PORTALS`/`TIER_ENTITLEMENTS`/`PORTAL_URL_PATTERNS`
and `/api/scraper/sources` omit it. Plan: decide whether Freehire is a real PRO portal. If
yes, add it as a DACH-only portal across CLI choices, routing, tier entitlements, URL
patterns, source stats and tests; if no, remove the dead entry point or keep it explicitly
internal. Do not add it to `GLOBAL_PORTALS` because its API is `countries=de` only.

### P1-7. Remote-job region gate relies on a blocklist
Ashby/Greenhouse (`_is_allowed_region`) accept a remote job when the city is not in the
blocked list (`"Remote - Austin"`, `"Remote - SomeNewCity"`). The downstream location filter
catches some cities but not all. Plan: for remote roles require a positive region signal
(`worldwide`, `global`, `EMEA`, `Europe`, `DACH`, `Germany`, `Deutschland`) or reject
unknown; add tests for remote US/UK/India city names.

### P2 items
- `routing.COUNTRY_INDEED_MAP` lacks `nepal` (falls back to `germany`); map unsupported
  countries to `None`/disable Indeed or to the nearest supported country intentionally.
- Run stats count new jobs with global `MAX(id)`, so concurrent tenants inflate counts; count
  by `run_id` / `scraped_by_user_id` / portal instead.
- Portal stats group exact `portal` strings, but dedup merges portals into `"ba, linkedin"`;
  split the value or map URL domains before counting.
- XING/Personio missing-date fallback to today should become "unknown" once P1-2 is done.
- Add an optional nightly live-contract test (public GET only) with saved minimal fixtures to
  catch portal relaunches like Bund.de before a zero-yield run.

## Completion update — all P1/P2 fixed

Branch: `audit/scraping-quality-complete-2026-12-22`, PR into `dev`. New tests:
`tests/test_scraping_data_quality_completion.py` (33 tests) and
`tests/test_live_portal_contract.py` (9 optional live checks, nightly workflow
`.github/workflows/live-portal-smoke.yml`).

- **P1-1 Personio dates:** `createdAt` is stored in `source_created_at`; the XML
  and JSON-LD branches leave `date_posted` empty when no real posting date exists.
  XING, Ashby, Greenhouse fallback-to-today and Arbeitnow fallback-to-today were
  also removed. No scraper invents today as a posting date.
- **P1-2 Persist real dates:** migration `014_job_dates` adds `date_posted` and
  `source_created_at` to `jobs` (SQLite + PostgreSQL, file `migrations/014_job_dates.sql`).
  `save_jobs_to_db` writes them, fills unknown dates from later sources, and never
  overwrites a known date. The jobs API and tracker read `j.date_posted`; the UI
  still falls back to first-seen only when the posting date is unknown.
- **P1-3 LinkedIn/Indeed job type:** removed the hardcoded `job_type="fulltime"`
  from both wrappers. `filter_job_for_user` now rejects non-full-time `job_type`
  values for full-time seekers and keeps them for Werkstudent/intern/part-time
  profiles. Unsupported Indeed countries get an empty result, not a German query.
- **P1-4 Greenhouse dates:** uses `first_published` as `date_posted`, falls back
  to `updated_at` only when no first-published value exists, never invents today,
  and uses the API `company_name` instead of the board slug.
- **P1-5 Dedup location scope:** added `build_entity_key(company, title, location)`;
  `JobDedupIndex`, DataFrame dedup, `dedup_database`, `scripts/dedup_database.py`
  and `filter_against_existing_catalog` now keep the same role in different cities
  as separate jobs. Records with missing location still match by company + title.
- **P1-6 Freehire wired:** added to `ALL_PORTALS` (DACH only), PRO entitlements,
  `main.py` scrape choices/handlers, `all` pipeline, `PORTAL_URL_PATTERNS`,
  dashboard source list, query builder and jobs portal views. Free tier still cannot
  use it; UI/API text now says 10 portals.
- **P1-7 Positive remote gate:** `_is_remote_location_allowed` accepts an allowed
  city/country, a global marker (Worldwide/EMEA/Europe/DACH) or a location with no
  place name. Ashby and Greenhouse use it; "Remote - Austin" and unknown foreign
  cities are rejected.
- **P2 Indeed country map:** `COUNTRY_INDEED_MAP`/`COUNTRY_CODE_MAP` extended for
  France, Belgium, Luxembourg, Spain, Italy, Poland, Portugal, Ireland, Singapore.
  Nepal has no mapping, is removed from eligible Indeed portals, and a single-portal
  Indeed run for an unsupported country exits with a clear error instead of querying
  Germany.
- **P2 Run counts:** `_count_jobs_for_portal_since` replaces the global `MAX(id)`
  window in both single-portal and pipelined runs; counts are scoped by portal,
  run id, user id and scrape start time.
- **P2 Source stats:** `_aggregate_portal_stats` splits merged portal tags such as
  `"ba, linkedin"` so each portal gets its real count and latest scrape time.
- **P2 Live contract tests:** optional live tests plus nightly GitHub Actions
  workflow check public responses for Bund, Arbeitnow, BA v6, XING, Personio,
  Greenhouse, Ashby and Freehire. All 9 passed on 2026-12-22.

### Completion verification

- `tests/test_scraping_data_quality_completion.py`: 33 passed.
- Full Python suite: `686 passed, 9 skipped` (the 9 skipped are the live tests
  unless `RUN_LIVE_PORTAL_SMOKE=1` is set).
- Live portal contract suite (`RUN_LIVE_PORTAL_SMOKE=1`): 9 passed.
- Frontend source changed only portal-count text (9 → 10); frontend build was not
  run in this environment (no `node_modules`).

## Verification done

- Live read-only probes: BA v6/v4, Bund new search + JSON feed + detail JSON-LD, XING search
  + detail JSON-LD, Personio XML + detail URL, Ashby and Greenhouse APIs, Arbeitnow API,
  Freehire API, LinkedIn and Indeed through jobspy (2 rows each).
- Focused regression file: `tests/test_scraping_data_quality_audit.py` (20 tests, all pass).
- Full Python suite: `652 passed, 189 warnings in 26.18s` (was 632 before this audit; 20 new
  tests added).
- Live post-fix run: Bund returned 5 real postings dated 2026-12-21/22 with 5.5k–8.9k char
  descriptions; Arbeitnow returned 103 rows, no Winterthur, remote locations only "Remote".
- Not tested here: a full real scrape into a fresh database for every portal (rate limits
  and time), Postgres backend, and production environment. Tests use local SQLite and mocked
  network except the read-only live probes above.
