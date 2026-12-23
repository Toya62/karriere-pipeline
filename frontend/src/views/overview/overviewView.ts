import "../dashboard/dashboard.css";

import { api } from "../../api/client";
import { renderIcon } from "../../ui/icons";
import type { FunnelStatsResponse } from "../../api/types";
import { escapeHtml } from "../../utils";
import { renderKpiSkeletonStrip, renderWidgetSkeleton } from "../../ui/skeleton";
import { renderOnboardingChecklist } from "../common/onboardingChecklist";
import { openExtensionInstallModal } from "../common/extensionInstallModal";
import {
  getGlobalDateRange,
  setGlobalDateRange,
  onGlobalDateRangeChanged,
  renderDateRangeControl,
  type DateRange,
} from "../../ui/dateRange";
import { createDrawer, type Drawer } from "../jobs/drawer";

export interface OverviewState {
  dateOverride: DateRange | null;
}

export type OverviewNavView = "overview" | "opportunities" | "applications" | "profile" | "scraper" | "system";

/**
 * Move between workspaces with the same URL + history contract the shell uses.
 * Pushes the new URL first, then dispatches popstate so the app router mounts
 * the target view with its query parameters intact (no stale section params).
 */
export function navigateToView(view: OverviewNavView, params: Record<string, string> = {}): void {
  const url = new URL(window.location.href);
  const keep = new Set(["token", "verified"]);
  for (const key of Array.from(url.searchParams.keys())) {
    if (!keep.has(key)) url.searchParams.delete(key);
  }
  if (view !== "overview") {
    url.searchParams.set("view", view);
  }
  for (const [key, value] of Object.entries(params)) {
    if (value) url.searchParams.set(key, value);
    else url.searchParams.delete(key);
  }
  if (view !== "profile") url.hash = "";
  window.history.pushState({ view }, "", `${url.pathname}${url.search ? url.search : ""}${url.hash}`);
  window.dispatchEvent(new PopStateEvent("popstate", { state: { view } }));
}

export function formatCandidateGreeting(
  name?: string,
  hour: number = new Date().getHours()
): string {
  let salutation = "Good day";
  if (hour < 12) salutation = "Good morning";
  else if (hour < 18) salutation = "Good afternoon";
  else salutation = "Good evening";

  const cleaned = (name || "").trim();
  // Seeded/blank profiles use "Your Name" as a placeholder; never greet the user as "Your".
  const isPlaceholder = /^your(\s+full)?\s+name$/i.test(cleaned) || cleaned.includes("@");
  const firstName = cleaned && !isPlaceholder ? cleaned.split(/\s+/)[0] : "";
  return firstName ? `${salutation}, ${firstName}` : `${salutation}`;
}

export interface OverviewStageRow {
  key: "applied" | "screening" | "interview" | "offer" | "rejected";
  label: string;
  count: number;
}

/** Real application stages from the tracker snapshot, zero-safe. */
export function buildStageRows(stats: FunnelStatsResponse): OverviewStageRow[] {
  const stages = stats.stages;
  return [
    { key: "applied", label: "Applied", count: Number(stages?.applied ?? 0) },
    { key: "screening", label: "Screening", count: Number(stages?.screening ?? 0) },
    { key: "interview", label: "Interview", count: Number(stages?.interview ?? 0) },
    { key: "offer", label: "Offer", count: Number(stages?.offer ?? 0) },
    { key: "rejected", label: "Rejected", count: Number(stages?.rejected ?? 0) },
  ];
}

export async function mountOverviewView(root: HTMLElement): Promise<() => void> {
  const drawer = createDrawer();

  root.innerHTML = `
    <div class="kjc-dash-shell">
      <header class="kjc-dash-header kjc-page-header">
        <div class="kjc-dash-title-group kjc-title-block">
          <span class="kjc-eyebrow">Workspace overview</span>
          <div class="kjc-dash-title-row">
            <h1 id="kjc-overview-title">Pipeline Overview</h1>
            <span class="kjc-health-pill kjc-health-pill--idle" id="kjc-health-pill" title="Live status from your pipeline data">
              <span class="kjc-health-dot"><span class="kjc-pulse-ring"></span></span>
              <span id="kjc-health-label">Checking pipeline…</span>
            </span>
          </div>
          <p class="kjc-dash-subtitle" id="kjc-overview-subtitle">Priority actions, pipeline health, and key metrics in current period</p>
        </div>
        <div class="kjc-dash-header-actions">
          <div id="kjc-overview-date-slot" class="kjc-dash-date-slot"></div>
          <button type="button" class="kjc-dash-refresh-btn" id="kjc-overview-refresh">
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/><path d="M16 16h5v5"/></svg>
            <span>Refresh</span>
          </button>
        </div>
      </header>

      <div id="kjc-hero-slot" class="kjc-dash-slot"></div>
      <div id="kjc-onboarding-slot" class="kjc-dash-slot kjc-dash-slot--onboarding"></div>

      <div id="kjc-overview-content" class="kjc-dash-content">
        ${renderKpiSkeletonStrip(4)}
        <div class="kjc-dash-skeleton-row">${renderWidgetSkeleton(4, 38)}</div>
      </div>
    </div>
  `;

  root.appendChild(drawer.element);

  const dateSlot = root.querySelector<HTMLDivElement>("#kjc-overview-date-slot")!;
  const contentEl = root.querySelector<HTMLDivElement>("#kjc-overview-content")!;
  const refreshBtn = root.querySelector<HTMLButtonElement>("#kjc-overview-refresh");
  const titleEl = root.querySelector<HTMLHeadingElement>("#kjc-overview-title");
  const healthPill = root.querySelector<HTMLSpanElement>("#kjc-health-pill");
  const healthLabel = root.querySelector<HTMLSpanElement>("#kjc-health-label");

  const setHealth = (state: "active" | "idle" | "error"): void => {
    if (!healthPill || !healthLabel) return;
    healthPill.classList.toggle("kjc-health-pill--idle", state !== "active");
    healthLabel.textContent =
      state === "active" ? "Pipeline active" : state === "idle" ? "No roles yet" : "Status unavailable";
  };

  const renderDateSlot = () => {
    dateSlot.replaceChildren(
      renderDateRangeControl({
        currentRange: getGlobalDateRange(),
        onSelect: (newRange) => {
          setGlobalDateRange(newRange);
        },
      })
    );
  };

  renderDateSlot();
  const unsubscribeGlobal = onGlobalDateRangeChanged(() => {
    renderDateSlot();
    void loadData();
  });

  async function loadData(): Promise<void> {
    if (!contentEl) return;
    try {
      contentEl.innerHTML = `
        ${renderKpiSkeletonStrip(4)}
        <div class="kjc-dash-skeleton-row">${renderWidgetSkeleton(4, 38)}</div>
      `;

      const activeRange = getGlobalDateRange();
      const params: { start_date?: string | null; end_date?: string | null; days?: number | null } = {};
      if (activeRange.preset === "7d") {
        params.days = 7;
      } else if (activeRange.preset === "30d") {
        params.days = 30;
      } else if (activeRange.preset === "today") {
        params.days = 1;
      } else if (activeRange.preset === "custom") {
        if (activeRange.start) params.start_date = activeRange.start;
        if (activeRange.end) params.end_date = activeRange.end;
      }

      let stats: FunnelStatsResponse;
      try {
        stats = await api.funnelStats(params);
      } catch (err) {
        setHealth("error");
        contentEl.innerHTML = `
          <div class="kjc-empty-state kjc-dash-error-state">
            <div class="kjc-empty-title">Could not load the overview</div>
            <div class="kjc-empty-sub">${escapeHtml(err instanceof Error ? err.message : String(err))}</div>
            <button type="button" class="kjc-btn kjc-btn-primary" id="kjc-overview-retry">Retry</button>
          </div>`;
        contentEl.querySelector("#kjc-overview-retry")?.addEventListener("click", () => void loadData());
        return;
      }
      const profile = await api.candidateProfile().catch(() => null);

      const candidateName = profile?.personal_info?.name;
      if (titleEl) {
        titleEl.textContent = formatCandidateGreeting(candidateName);
      }
      const totalJobs = stats.counts?.total_jobs ?? 0;
      const totalApplied = stats.counts?.total_applied ?? 0;
      setHealth(totalJobs > 0 || totalApplied > 0 ? "active" : "idle");

      renderOverview(contentEl, stats, activeRange, drawer);

      const renderHeroBanner = () => {
        const slot = root.querySelector<HTMLElement>("#kjc-hero-slot");
        if (!slot) return;
        if (localStorage.getItem("kjc_hero_dismissed") === "true") {
          slot.innerHTML = "";
          return;
        }
        const hasCv = Boolean(profile?.has_profile);
        const hasJobs = (stats.counts?.total_jobs ?? 0) > 0;
        // Active users do not need a marketing banner. Keep a compact
        // quick-start only while the workspace has no CV or no roles yet.
        if (hasCv && hasJobs) {
          slot.innerHTML = "";
          return;
        }

        const title = hasCv ? "Your workspace is ready for the first discovery run" : "Start with your CV";
        const desc = hasCv
          ? "No roles are stored yet. Open the Job Scraper to run discovery, or adjust your profile to widen matches."
          : "Upload and verify your CV so matching and application generation work from your verified facts.";

        slot.innerHTML = `
          <div class="kjc-card kjc-hero-card kjc-quick-start">
            <button type="button" id="kjc-hero-dismiss" class="kjc-hero-dismiss" aria-label="Dismiss quick start" title="Dismiss quick start">${renderIcon("X", { size: 14 })}</button>
            <div class="kjc-hero-body">
              <div class="kjc-hero-icon" aria-hidden="true">${renderIcon("Sparkles", { size: 18 })}</div>
              <div class="kjc-hero-copy">
                <h2 class="kjc-hero-title">${escapeHtml(title)}</h2>
                <p class="kjc-hero-desc">${escapeHtml(desc)}</p>
              </div>
              <div class="kjc-hero-actions">
                ${
                  hasCv
                    ? `
                  <button type="button" id="kjc-hero-btn-scraper" class="kjc-btn kjc-btn-primary kjc-btn-sm">Open Job Scraper</button>
                  <button type="button" id="kjc-hero-btn-profile" class="kjc-btn kjc-btn-sm">Edit Profile</button>
                `
                    : `
                  <button type="button" id="kjc-hero-btn-profile" class="kjc-btn kjc-btn-primary kjc-btn-sm">Upload &amp; Verify CV</button>
                  <button type="button" id="kjc-hero-btn-opps" class="kjc-btn kjc-btn-sm">Browse Roles</button>
                `
                }
                <button type="button" id="kjc-hero-btn-ext" class="kjc-btn kjc-btn-ghost kjc-btn-sm">Get Browser Extension ${renderIcon("Package", { size: 13 })}</button>
              </div>
            </div>
          </div>
        `;

        slot.querySelector("#kjc-hero-dismiss")?.addEventListener("click", () => {
          localStorage.setItem("kjc_hero_dismissed", "true");
          slot.innerHTML = "";
        });
        slot.querySelector("#kjc-hero-btn-profile")?.addEventListener("click", () => navigateToView("profile"));
        slot.querySelector("#kjc-hero-btn-opps")?.addEventListener("click", () => navigateToView("opportunities"));
        slot.querySelector("#kjc-hero-btn-scraper")?.addEventListener("click", () => navigateToView("scraper"));
        slot.querySelector("#kjc-hero-btn-ext")?.addEventListener("click", () => openExtensionInstallModal());
      };

      renderHeroBanner();

      const onboardingSlot = root.querySelector<HTMLElement>("#kjc-onboarding-slot");
      if (onboardingSlot) {
        onboardingSlot.innerHTML = "";
        const counts = stats.counts || { total_jobs: 0, total_approved: 0, total_applied: 0 };
        const checklist = renderOnboardingChecklist(
          {
            hasCv: profile?.has_profile ?? false,
            hasJobs: (counts.total_jobs || 0) > 0,
            hasMatchScore: (counts.total_approved || 0) > 0,
            hasApplication: (counts.total_applied || 0) > 0,
          },
          {
            onUploadCv: () => navigateToView("profile"),
            onImportJobs: () => navigateToView("opportunities"),
            onOpenQueue: () => navigateToView("opportunities"),
            onDismiss: () => {
              onboardingSlot.replaceChildren();
            },
          }
        );
        if (checklist) onboardingSlot.appendChild(checklist);
      }
    } catch (error) {
      setHealth("error");
      contentEl.innerHTML = `
        <div class="kjc-dash-error kjc-dash-error-state">
          <div>Couldn't load overview metrics (${escapeHtml(String(error))}).</div>
          <button type="button" class="kjc-dash-refresh-btn" id="kjc-overview-retry">Retry</button>
        </div>
      `;
      contentEl.querySelector("#kjc-overview-retry")?.addEventListener("click", () => {
        void loadData();
      });
    }
  }

  refreshBtn?.addEventListener("click", () => {
    void loadData();
  });

  await loadData();
  return () => {
    unsubscribeGlobal();
  };
}

export function renderOverview(
  container: HTMLElement,
  stats: FunnelStatsResponse,
  range: DateRange,
  drawer?: Drawer
): void {
  const counts = {
    total_jobs: stats.counts?.total_jobs ?? 0,
    total_approved: stats.counts?.total_approved ?? 0,
    ready_to_submit: stats.counts?.ready_to_submit_count ?? (stats.ready_to_submit?.length ?? 0),
    total_applied: stats.counts?.total_applied ?? (stats.stages?.applied ?? 0),
  };

  const readySubmit = stats.ready_to_submit ?? [];
  const readyGen = stats.ready_to_generate ?? [];
  const clampPct = (value: number) => Math.max(0, Math.min(100, Math.round(value)));
  const matchRate = counts.total_jobs > 0 ? clampPct((counts.total_approved / counts.total_jobs) * 100) : 0;
  const progressBase = counts.total_approved > 0 ? counts.total_approved : counts.total_jobs;
  const submitRate = progressBase > 0 ? clampPct((counts.ready_to_submit / progressBase) * 100) : 0;
  const appliedRate = progressBase > 0 ? clampPct((counts.total_applied / progressBase) * 100) : 0;

  const stageRows = buildStageRows(stats);
  const stageMax = Math.max(1, ...stageRows.map((row) => row.count));
  const stageTotal = stageRows.reduce((sum, row) => sum + row.count, 0);

  container.innerHTML = `
    <div class="kjc-kpi-grid kjc-kpi-bento">
      <button type="button" class="kjc-kpi-card kjc-kpi-card--discovered" data-nav-view="opportunities" aria-label="Open Opportunities. ${counts.total_jobs.toLocaleString()} discovered roles.">
        <span class="kjc-kpi-header">
          <span class="kjc-kpi-label">Discovered Roles</span>
          <span class="kjc-kpi-icon-chip" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
          </span>
        </span>
        <span class="kjc-kpi-num">${counts.total_jobs.toLocaleString()}</span>
        <span class="kjc-kpi-sub">${range.preset === "all" ? "Total roles in database" : `${(stats.counts?.total_jobs_all_time ?? counts.total_jobs).toLocaleString()} all time`}</span>
        <span class="kjc-kpi-meter" aria-hidden="true"><span style="width: 100%"></span></span>
        <span class="kjc-kpi-go">View roles <span aria-hidden="true">→</span></span>
      </button>

      <button type="button" class="kjc-kpi-card kjc-kpi-card--matches" data-nav-view="opportunities" aria-label="Open Opportunities. ${counts.total_approved.toLocaleString()} AI matches.">
        <span class="kjc-kpi-header">
          <span class="kjc-kpi-label">AI Matches</span>
          <span class="kjc-kpi-icon-chip accent" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>
          </span>
        </span>
        <span class="kjc-kpi-num">${counts.total_approved.toLocaleString()}</span>
        <span class="kjc-kpi-sub">Fit score ≥ 80% · ${matchRate}% match rate</span>
        <span class="kjc-kpi-meter" aria-hidden="true"><span style="width: ${matchRate}%"></span></span>
        <span class="kjc-kpi-go">View matches <span aria-hidden="true">→</span></span>
      </button>

      <button type="button" class="kjc-kpi-card kjc-kpi-card--ready" data-nav-view="applications" data-nav-status="prepared" data-nav-date="all" aria-label="Open Applications. ${counts.ready_to_submit.toLocaleString()} ready to submit.">
        <span class="kjc-kpi-header">
          <span class="kjc-kpi-label">Ready to Submit</span>
          <span class="kjc-kpi-icon-chip warning" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
          </span>
        </span>
        <span class="kjc-kpi-num">${counts.ready_to_submit.toLocaleString()}</span>
        <span class="kjc-kpi-sub">Application materials ready</span>
        <span class="kjc-kpi-meter" aria-hidden="true"><span style="width: ${submitRate}%"></span></span>
        <span class="kjc-kpi-go">Review queue <span aria-hidden="true">→</span></span>
      </button>

      <button type="button" class="kjc-kpi-card kjc-kpi-card--applied" data-nav-view="applications" data-nav-status="applied" data-nav-date="all" aria-label="Open Applications. ${counts.total_applied.toLocaleString()} marked as applied.">
        <span class="kjc-kpi-header">
          <span class="kjc-kpi-label">Marked as applied</span>
          <span class="kjc-kpi-icon-chip success" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>
          </span>
        </span>
        <span class="kjc-kpi-num">${counts.total_applied.toLocaleString()}</span>
        <span class="kjc-kpi-sub">Marked as sent in your CRM (your own record, not proof of delivery)</span>
        <span class="kjc-kpi-meter" aria-hidden="true"><span style="width: ${appliedRate}%"></span></span>
        <span class="kjc-kpi-go">Open tracker <span aria-hidden="true">→</span></span>
      </button>
    </div>

    ${stats.computed_at ? `<div class="kjc-overview-updated" title="Metrics computed at ${escapeHtml(stats.computed_at)}">Updated ${escapeHtml(new Date(stats.computed_at).toLocaleTimeString())}</div>` : ""}

    <div class="kjc-dash-grid">
      <div class="kjc-dash-col">
        <section class="kjc-dash-card kjc-dash-actions" aria-labelledby="kjc-actions-title">
          <div class="kjc-dash-card-header">
            <div>
              <h2 class="kjc-dash-card-title" id="kjc-actions-title">Priority Actions</h2>
              <div class="kjc-dash-card-desc">Applications ready for submission or tailored generation</div>
            </div>
            <button type="button" class="kjc-card-link-btn" id="kjc-view-all-apps">
              View Applications ↗
            </button>
          </div>

          <div class="kjc-dash-items-list">
            ${
              readySubmit.length === 0
                ? `
                <div class="kjc-empty-state">
                  <div class="kjc-empty-icon" aria-hidden="true">✓</div>
                  <div class="kjc-empty-title">All caught up</div>
                  <div class="kjc-empty-sub">No pending applications waiting to be submitted.</div>
                </div>`
                : readySubmit
                    .slice(0, 5)
                    .map(
                      (app) => `
                <div class="kjc-dash-row-item kjc-dash-submit-row">
                  <span class="kjc-row-avatar" aria-hidden="true">${escapeHtml((app.company || "?").charAt(0).toUpperCase())}</span>
                  <div class="kjc-dash-item-info">
                    <div class="kjc-dash-item-title">${escapeHtml(app.position || "Application")}</div>
                    <div class="kjc-dash-item-sub">${escapeHtml(app.company || "Company")}</div>
                  </div>
                  <span class="kjc-stage-pill accent kjc-row-stage">${escapeHtml(app.status || "Prepared")}</span>
                  <button type="button" class="kjc-dash-action-btn kjc-overview-submit-btn" data-id="${app.id ?? ""}" data-company="${escapeHtml(app.company || "")}">Review ↗</button>
                </div>
              `
                    )
                    .join("")
            }
          </div>
        </section>

        <section class="kjc-dash-card kjc-dash-stages" aria-labelledby="kjc-stages-title">
          <div class="kjc-dash-card-header">
            <div>
              <h2 class="kjc-dash-card-title" id="kjc-stages-title">Pipeline stages</h2>
              <div class="kjc-dash-card-desc">Tracked records by stage in Applications</div>
            </div>
            <button type="button" class="kjc-card-link-btn" id="kjc-view-stages-apps">
              Open Applications ↗
            </button>
          </div>

          <div class="kjc-dash-items-list">
            <div class="kjc-stage-rows" role="list" aria-label="Applications by stage">
              ${stageRows
                .map((row) => {
                  const width = row.count > 0 ? Math.max(4, clampPct((row.count / stageMax) * 100)) : 0;
                  return `
                <div class="kjc-stage-row" role="listitem" data-stage="${row.key}">
                  <span class="kjc-stage-name">${row.label}</span>
                  <span class="kjc-stage-track" aria-hidden="true"><span class="kjc-stage-bar kjc-stage-bar--${row.key}" style="width: ${width}%"></span></span>
                  <span class="kjc-stage-count">${row.count.toLocaleString()}</span>
                </div>`;
                })
                .join("")}
            </div>
            <div class="kjc-stage-foot">${stageTotal > 0 ? `${stageTotal.toLocaleString()} records across tracked stages` : "No tracked application records yet."}</div>
          </div>
        </section>
      </div>

      <div class="kjc-dash-col">
        <section class="kjc-dash-card kjc-dash-conversion" aria-labelledby="kjc-conversion-title">
          <div class="kjc-dash-card-header">
            <div>
              <h2 class="kjc-dash-card-title" id="kjc-conversion-title">Pipeline Conversion</h2>
              <div class="kjc-dash-card-desc">Funnel performance (${escapeHtml(range.label)})</div>
            </div>
            <button type="button" class="kjc-card-link-btn" id="kjc-view-all-opps">
              View Opportunities ↗
            </button>
          </div>

          <div class="kjc-dash-items-list">
            <div class="kjc-funnel-strip">
              <div class="kjc-funnel-step">
                <span class="kjc-funnel-label">Discovered Roles</span>
                <span class="kjc-funnel-num">${counts.total_jobs.toLocaleString()}</span>
                <span class="kjc-funnel-bar"><span style="width: ${counts.total_jobs > 0 ? 100 : 0}%"></span></span>
              </div>
              <span class="kjc-funnel-arrow" aria-hidden="true">→</span>
              <div class="kjc-funnel-step">
                <span class="kjc-funnel-label">AI Approved</span>
                <span class="kjc-funnel-num">${counts.total_approved.toLocaleString()}</span>
                <span class="kjc-funnel-bar"><span style="width: ${matchRate}%"></span></span>
              </div>
              <span class="kjc-funnel-arrow" aria-hidden="true">→</span>
              <div class="kjc-funnel-step">
                <span class="kjc-funnel-label">Marked applied</span>
                <span class="kjc-funnel-num">${counts.total_applied.toLocaleString()}</span>
                <span class="kjc-funnel-bar"><span style="width: ${appliedRate}%"></span></span>
              </div>
            </div>
            <div class="kjc-funnel-meta">
              <span><strong>${matchRate}%</strong> match rate</span>
              <span><strong>${submitRate}%</strong> materials ready</span>
              <span><strong>${appliedRate}%</strong> marked applied</span>
            </div>
            ${
              counts.total_jobs === 0 && counts.total_approved === 0 && counts.total_applied === 0
                ? `<div class="kjc-dash-note">No pipeline activity recorded in this period (${escapeHtml(range.label)}). Select "All time" in the top bar to view full history.</div>`
                : ""
            }

            ${
              readyGen.length > 0
                ? `
                <div class="kjc-dash-subsection">
                  <div class="kjc-dash-subsection-title">Top High-Match Opportunities</div>
                  ${readyGen
                    .slice(0, 4)
                    .map(
                      (j) => `
                    <div class="kjc-dash-row-item kjc-dash-match-row" data-id="${escapeHtml(String(j.id || ""))}" title="${escapeHtml(j.title || "")}" tabindex="0" role="button" aria-label="Review ${escapeHtml(j.title || "")}">
                      <span class="kjc-row-avatar" aria-hidden="true">${escapeHtml((j.company || "?").charAt(0).toUpperCase())}</span>
                      <div class="kjc-dash-item-info">
                        <div class="kjc-dash-item-title" title="${escapeHtml(j.title || "")}">${escapeHtml(j.title || "Job")}</div>
                        <div class="kjc-dash-item-sub">${escapeHtml(j.company || "")}${j.location ? ` · ${escapeHtml(String(j.location))}` : ""}</div>
                      </div>
                      <span class="kjc-score-pill ${Number(j.score ?? 0) >= 80 ? "hi" : Number(j.score ?? 0) >= 60 ? "md" : "lo"}" title="AI fit score">${j.score != null ? `${j.score}%` : "—"}</span>
                      <button type="button" class="kjc-dash-action-btn kjc-overview-review-btn" data-query="${escapeHtml(j.title || j.company || "")}" data-id="${escapeHtml(String(j.id || ""))}">Review ↗</button>
                    </div>
                  `
                    )
                    .join("")}
                </div>
              `
                : ""
            }
          </div>
        </section>
      </div>
    </div>
  `;

  // KPI cards double as navigation entry points into the matching workspace.
  container.querySelectorAll<HTMLButtonElement>(".kjc-kpi-card[data-nav-view]").forEach((card) => {
    card.addEventListener("click", () => {
      const view = card.dataset.navView as OverviewNavView | undefined;
      if (!view) return;
      const params: Record<string, string> = {};
      if (card.dataset.navStatus) params.status = card.dataset.navStatus;
      if (card.dataset.navDate) params.date = card.dataset.navDate;
      navigateToView(view, params);
    });
  });

  container.querySelector("#kjc-view-all-apps")?.addEventListener("click", () => {
    navigateToView("applications", { date: "all" });
  });
  container.querySelector("#kjc-view-stages-apps")?.addEventListener("click", () => {
    navigateToView("applications", { date: "all" });
  });
  container.querySelector("#kjc-view-all-opps")?.addEventListener("click", () => {
    navigateToView("opportunities");
  });

  container.querySelectorAll<HTMLButtonElement>(".kjc-overview-submit-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const company = btn.dataset.company || "";
      navigateToView("applications", company ? { q: company, date: "all" } : { date: "all" });
    });
  });

  const handleOpenJob = (idStr?: string, queryStr?: string) => {
    if (drawer && idStr) {
      const match = readyGen.find((item) => String(item.id) === idStr);
      if (match) {
        drawer.open(match as any);
        return;
      }
    }
    const q = queryStr || "";
    navigateToView("opportunities", q ? { q } : {});
  };

  container.querySelectorAll<HTMLElement>(".kjc-dash-match-row").forEach((row) => {
    row.addEventListener("click", (e) => {
      if ((e.target as HTMLElement).closest(".kjc-overview-review-btn")) return;
      handleOpenJob(row.dataset.id);
    });
    row.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        handleOpenJob(row.dataset.id);
      }
    });
  });

  container.querySelectorAll<HTMLButtonElement>(".kjc-overview-review-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      handleOpenJob(btn.dataset.id, btn.dataset.query);
    });
  });
}
