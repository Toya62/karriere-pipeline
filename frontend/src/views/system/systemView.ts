/**
 * System Workspace: admin operations view for pipeline health, ingestion runs
 * and portal discovery sources.
 */

import "./system.css";

import { mountScraperView } from "../scraper/scraperView";
import { mountProfileView } from "../profile/profileView";
import { api } from "../../api/client";
import { escapeHtml } from "../../utils";
import { renderIcon } from "../../ui/icons";

export type SystemSubTab = "runs" | "sources" | "profile";

export interface SystemSource {
  id: string;
  name: string;
  type: string;
  status: string;
  eligible: boolean;
  jobs_count: number;
  last_scraped_at: string | null;
}

export type SystemSourceFilter = "all" | "active" | "restricted";

export interface SourceSummary {
  portals: number;
  totalJobs: number;
  active: number;
  restricted: number;
}

interface SystemHealthDatabase {
  type?: string;
  connected?: boolean;
  jobs_count?: number;
  applications_count?: number;
  prepared_count?: number;
  applied_count?: number;
  interview_count?: number;
  pending_evaluations?: number;
}

interface SystemHealth {
  status?: string;
  database?: SystemHealthDatabase;
}

export function getSystemSubTab(): SystemSubTab {
  const hash = window.location.hash.replace(/^#/, "").toLowerCase();
  if (hash === "profile") return "profile";
  if (hash === "sources") return "sources";
  if (hash === "runs") return "runs";
  const params = new URLSearchParams(window.location.search);
  const sub = params.get("sub");
  if (sub === "sources" || sub === "profile") return sub;
  const view = params.get("view");
  if (view === "profile") return "profile";
  return "runs";
}

export function setSystemSubTab(sub: SystemSubTab): void {
  const url = new URL(window.location.href);
  url.searchParams.set("view", "system");
  url.searchParams.set("sub", sub);
  window.history.replaceState({ view: "system", sub }, "", url.toString());
}

/* -------------------------------------------------------------------------- */
/* Pure helpers (exported for tests)                                          */
/* -------------------------------------------------------------------------- */

const MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const NAME_STOP_WORDS = new Set(["fur", "für", "and", "und", "the", "der", "die", "das", "de", "of", "la", "le", "des"]);

/** Two-letter monogram for a portal name, e.g. "LinkedIn Jobs" -> "LJ". */
export function sourceInitials(name: string): string {
  const words = String(name ?? "").match(/[A-Za-z0-9À-ÿ]+/g) ?? [];
  if (words.length === 0) return "?";
  const meaningful = words.filter((word) => !NAME_STOP_WORDS.has(word.toLowerCase()));
  const chosen = meaningful.length > 0 ? meaningful : words;
  if (chosen.length === 1) {
    return chosen[0].slice(0, 2).toUpperCase();
  }
  return chosen
    .slice(0, 2)
    .map((word) => word.charAt(0).toUpperCase())
    .join("");
}

/** "Never", "12m ago", "3h ago", "2d ago" or a short date for older stamps. */
export function formatLastScraped(value: string | null | undefined, now: Date = new Date()): string {
  if (value === null || value === undefined) return "Never";
  const raw = String(value).trim();
  if (!raw) return "Never";
  const dateOnly = raw.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  const parsed = dateOnly
    ? new Date(Number(dateOnly[1]), Number(dateOnly[2]) - 1, Number(dateOnly[3]))
    : new Date(raw);
  if (Number.isNaN(parsed.getTime())) return raw;

  const diffMs = Math.max(0, now.getTime() - parsed.getTime());
  const minutes = Math.floor(diffMs / 60000);
  if (minutes < 1) return "Just now";
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days}d ago`;
  const month = MONTH_NAMES[parsed.getMonth()] ?? "";
  return `${parsed.getDate()} ${month} ${parsed.getFullYear()}`.trim();
}

export function summarizeSources(sources: SystemSource[] = []): SourceSummary {
  const list = Array.isArray(sources) ? sources : [];
  let totalJobs = 0;
  let active = 0;
  for (const source of list) {
    const count = Number(source?.jobs_count);
    if (Number.isFinite(count) && count > 0) totalJobs += count;
    if (source?.eligible) active += 1;
  }
  return {
    portals: list.length,
    totalJobs,
    active,
    restricted: list.length - active,
  };
}

export function filterSources(
  sources: SystemSource[],
  query: string,
  filter: SystemSourceFilter = "all"
): SystemSource[] {
  const needle = String(query ?? "").trim().toLowerCase();
  const list = Array.isArray(sources) ? sources : [];
  return list.filter((source) => {
    if (filter === "active" && !source.eligible) return false;
    if (filter === "restricted" && source.eligible) return false;
    if (!needle) return true;
    return [source.name, source.type, source.status].some((field) =>
      String(field ?? "").toLowerCase().includes(needle)
    );
  });
}

function toSource(raw: unknown, index: number): SystemSource {
  const item = (raw ?? {}) as Record<string, unknown>;
  const id = item.id !== undefined && item.id !== null ? String(item.id) : `source-${index}`;
  const jobsNumber = Number(item.jobs_count);
  return {
    id,
    name: String(item.name ?? item.id ?? "Unnamed portal"),
    type: String(item.type ?? "Source"),
    status: String(item.status ?? ""),
    eligible: Boolean(item.eligible),
    jobs_count: Number.isFinite(jobsNumber) && jobsNumber > 0 ? jobsNumber : 0,
    last_scraped_at: item.last_scraped_at ? String(item.last_scraped_at) : null,
  };
}

/* -------------------------------------------------------------------------- */
/* Markup helpers                                                             */
/* -------------------------------------------------------------------------- */

function formatMetric(value: unknown): string {
  const num =
    typeof value === "number"
      ? value
      : typeof value === "string" && value.trim() !== ""
        ? Number(value)
        : NaN;
  return Number.isFinite(num) ? num.toLocaleString("en-US") : "—";
}

function healthLoadingHtml(): string {
  const skeleton = Array.from({ length: 4 })
    .map(
      () => `
      <div class="kjc-sys-health-card kjc-sys-health-card--skeleton" aria-hidden="true">
        <span class="kjc-sys-skel kjc-sys-skel--icon"></span>
        <div class="kjc-sys-health-info">
          <span class="kjc-sys-skel kjc-sys-skel--line"></span>
          <span class="kjc-sys-skel kjc-sys-skel--value"></span>
          <span class="kjc-sys-skel kjc-sys-skel--sub"></span>
        </div>
      </div>`
    )
    .join("");
  return `<span class="sr-only">Loading system health…</span>${skeleton}`;
}

function healthCardsHtml(health: SystemHealth | null | undefined): string {
  const db = health?.database ?? {};
  const dbState: "success" | "danger" | "neutral" =
    db.connected === true ? "success" : db.connected === false ? "danger" : "neutral";
  const dbLabel = dbState === "success" ? "Connected" : dbState === "danger" ? "Offline" : "Unknown";
  const dbType = typeof db.type === "string" && db.type.trim() ? db.type.trim().toUpperCase() : "No database details";
  return `
    <div class="kjc-sys-health-card">
      <span class="kjc-sys-health-icon ${dbState}" aria-hidden="true">${renderIcon("Landmark", { size: 16 })}</span>
      <div class="kjc-sys-health-info">
        <span class="kjc-sys-health-label">Database</span>
        <span class="kjc-sys-health-value"><span class="kjc-sys-dot ${dbState}" aria-hidden="true"></span>${dbLabel}</span>
        <span class="kjc-sys-health-sub" title="${escapeHtml(dbType)}">${escapeHtml(dbType)}</span>
      </div>
    </div>

    <div class="kjc-sys-health-card">
      <span class="kjc-sys-health-icon accent" aria-hidden="true">${renderIcon("Briefcase", { size: 16 })}</span>
      <div class="kjc-sys-health-info">
        <span class="kjc-sys-health-label">Jobs indexed</span>
        <span class="kjc-sys-health-value">${escapeHtml(formatMetric(db.jobs_count))}</span>
        <span class="kjc-sys-health-sub">Across every ingestion source</span>
      </div>
    </div>

    <div class="kjc-sys-health-card">
      <span class="kjc-sys-health-icon" aria-hidden="true">${renderIcon("FileText", { size: 16 })}</span>
      <div class="kjc-sys-health-info">
        <span class="kjc-sys-health-label">Applications tracked</span>
        <span class="kjc-sys-health-value">${escapeHtml(formatMetric(db.applications_count))}</span>
        <span class="kjc-sys-health-sub">${
          Number.isFinite(Number(db.applied_count))
            ? `${formatMetric(db.applied_count)} marked applied`
            : "In the application pipeline"
        }</span>
      </div>
    </div>

    <div class="kjc-sys-health-card">
      <span class="kjc-sys-health-icon" aria-hidden="true">${renderIcon("Sparkles", { size: 16 })}</span>
      <div class="kjc-sys-health-info">
        <span class="kjc-sys-health-label">Pending evaluations</span>
        <span class="kjc-sys-health-value">${escapeHtml(formatMetric(db.pending_evaluations))}</span>
        <span class="kjc-sys-health-sub">Waiting for AI match scoring</span>
      </div>
    </div>
  `;
}

function alertHtml(title: string, detail: string, retryId: string, retryLabel: string): string {
  return `
    <div class="kjc-sys-alert" role="alert">
      <span class="kjc-sys-alert-icon" aria-hidden="true">${renderIcon("AlertTriangle", { size: 15 })}</span>
      <div class="kjc-sys-alert-body">
        <strong>${escapeHtml(title)}</strong>
        <span>${escapeHtml(detail)}</span>
      </div>
      <button type="button" class="kjc-btn kjc-btn-sm" id="${retryId}">${renderIcon("RefreshCw", { size: 13 })} ${escapeHtml(retryLabel)}</button>
    </div>
  `;
}

function healthErrorHtml(error: unknown): string {
  const detail = error instanceof Error ? error.message : String(error);
  return alertHtml("Could not load system health", detail, "kjc-health-retry", "Retry");
}

function sourcesStatsHtml(summary: SourceSummary | null): string {
  const items = [
    { label: "Portals", value: summary ? String(summary.portals) : "—" },
    { label: "Jobs indexed", value: summary ? summary.totalJobs.toLocaleString("en-US") : "—" },
    { label: "Active", value: summary ? String(summary.active) : "—" },
    { label: "Restricted", value: summary ? String(summary.restricted) : "—" },
  ];
  return items
    .map(
      (item) => `
      <div class="kjc-sys-stat">
        <span class="kjc-sys-stat-value">${escapeHtml(item.value)}</span>
        <span class="kjc-sys-stat-label">${escapeHtml(item.label)}</span>
      </div>`
    )
    .join("");
}

function sourceCardHtml(source: SystemSource, now: Date): string {
  const rawStatus = source.status.trim();
  const statusText = source.eligible
    ? rawStatus || "Active"
    : rawStatus && rawStatus.toLowerCase() !== "active"
      ? rawStatus
      : "Restricted";
  const pillClass = source.eligible ? "success" : "warning";
  const pillIcon = source.eligible ? "" : renderIcon("Lock", { size: 10 });
  const jobs = source.jobs_count.toLocaleString("en-US");
  const scraped = formatLastScraped(source.last_scraped_at, now);
  const statusTitle = source.eligible
    ? "Available for your plan and region"
    : "Not available for your plan or region";

  return `
    <article class="kjc-source-card" role="listitem" data-source-id="${escapeHtml(source.id)}">
      <div class="kjc-source-card-head">
        <span class="kjc-source-avatar" aria-hidden="true">${escapeHtml(sourceInitials(source.name))}</span>
        <div class="kjc-source-card-title">
          <span class="kjc-source-name">${escapeHtml(source.name)}</span>
          <span class="kjc-source-type-chip">${escapeHtml(source.type || "Source")}</span>
        </div>
        <span class="kjc-sys-pill ${pillClass}" title="${escapeHtml(statusTitle)}">${pillIcon}${escapeHtml(statusText)}</span>
      </div>
      <div class="kjc-source-card-metrics">
        <div class="kjc-source-metric">
          <span class="kjc-source-metric-value">${escapeHtml(jobs)}</span>
          <span class="kjc-source-metric-label">Jobs indexed</span>
        </div>
        <div class="kjc-source-metric kjc-source-metric--small">
          <span class="kjc-source-metric-value" title="${escapeHtml(scraped)}">${escapeHtml(scraped)}</span>
          <span class="kjc-source-metric-label">Last scraped</span>
        </div>
      </div>
    </article>
  `;
}

function sourcesPanelShellHtml(): string {
  return `
    <div class="kjc-sources-panel">
      <section class="kjc-sys-card" aria-labelledby="kjc-sources-title">
        <div class="kjc-sys-card-head">
          <div>
            <h2 class="kjc-sys-card-title" id="kjc-sources-title">Configured ingestion sources</h2>
            <p class="kjc-sys-card-desc">Portals connected to multi-source scraping and their current job totals.</p>
          </div>
          <button type="button" class="kjc-btn kjc-btn-sm" id="kjc-sources-refresh">
            ${renderIcon("RefreshCw", { size: 13 })} Refresh
          </button>
        </div>

        <div class="kjc-sys-stats" id="kjc-source-stats" aria-label="Portal summary">
          ${sourcesStatsHtml(null)}
        </div>

        <div class="kjc-sys-controls">
          <div class="kjc-sys-search">
            <span class="kjc-sys-search-icon" aria-hidden="true">${renderIcon("Search", { size: 14 })}</span>
            <input id="kjc-source-search" type="search" placeholder="Search portals or source type..." aria-label="Search portal sources" autocomplete="off" />
          </div>
          <div class="kjc-sys-filter-chips" role="group" aria-label="Filter sources by access">
            <button type="button" class="kjc-sys-chip-btn active" data-source-filter="all" aria-pressed="true">All</button>
            <button type="button" class="kjc-sys-chip-btn" data-source-filter="active" aria-pressed="false">Active</button>
            <button type="button" class="kjc-sys-chip-btn" data-source-filter="restricted" aria-pressed="false">Restricted</button>
          </div>
          <span class="kjc-sys-result-count" id="kjc-sources-count" aria-live="polite"></span>
        </div>

        <div class="kjc-sources-grid" id="kjc-sources-grid" role="list" aria-busy="true">
          <span class="sr-only">Loading sources…</span>
        </div>
        <div class="kjc-sys-empty" id="kjc-sources-empty" hidden></div>
      </section>
    </div>
  `;
}

/* -------------------------------------------------------------------------- */
/* View                                                                       */
/* -------------------------------------------------------------------------- */

export async function mountSystemView(root: HTMLElement): Promise<void> {
  const activeSub = getSystemSubTab();

  // If sub is profile, cleanly forward to dedicated Profile view
  if (activeSub === "profile") {
    const url = new URL(window.location.href);
    url.searchParams.set("view", "profile");
    url.searchParams.delete("sub");
    window.history.replaceState({ view: "profile" }, "", url.toString());
    await mountProfileView(root);
    return;
  }

  // Admin gate: restrict raw scraper controls and internal sources from regular/free users
  let isAdmin = false;
  try {
    const authResp = await api.auth.me();
    isAdmin = Boolean(authResp?.user?.is_admin || authResp?.user?.role === "admin" || authResp?.user?.id === 1);
  } catch {
    // Treat an auth failure as not admin; the denied screen stays visible below.
  }

  if (!isAdmin) {
    root.innerHTML = `
      <div class="kjc-system-shell kjc-system-denied-shell">
        <div class="kjc-system-denied-card">
          <div class="kjc-system-denied-icon" aria-hidden="true">${renderIcon("Lock", { size: 22 })}</div>
          <span class="kjc-eyebrow">Restricted area</span>
          <h1 class="kjc-system-denied-title">Admin Operations Only</h1>
          <p class="kjc-system-denied-desc">
            Scraper runs and ingestion source configurations are restricted to system administrators. Automated job discovery runs continuously in the background for all users.
          </p>
          <button type="button" class="kjc-btn kjc-btn-primary" id="kjc-system-back-btn">Go to Opportunities →</button>
        </div>
      </div>
    `;
    root.querySelector("#kjc-system-back-btn")?.addEventListener("click", () => {
      document.querySelector<HTMLButtonElement>('.kjc-nav-tab[data-view="opportunities"]')?.click();
    });
    return;
  }

  root.innerHTML = `
    <div class="kjc-system-shell">
      <header class="kjc-page-header kjc-system-header">
        <div class="kjc-title-block">
          <span class="kjc-eyebrow">Administration</span>
          <h1 class="kjc-page-title">System &amp; Operations</h1>
          <p class="kjc-page-subtitle">Pipeline health, ingestion runs, and portal discovery sources.</p>
        </div>
        <div class="kjc-segmented-control" role="tablist" aria-label="System sections">
          <button type="button" class="kjc-segment-btn ${activeSub === "runs" ? "active" : ""}" data-sub="runs" role="tab" aria-selected="${activeSub === "runs"}" aria-controls="kjc-panel-runs">Runs &amp; Ingestion</button>
          <button type="button" class="kjc-segment-btn ${activeSub === "sources" ? "active" : ""}" data-sub="sources" role="tab" aria-selected="${activeSub === "sources"}" aria-controls="kjc-panel-sources">Sources &amp; Config</button>
        </div>
      </header>

      <section class="kjc-system-health" id="kjc-system-health" aria-label="System health" aria-live="polite">
        ${healthLoadingHtml()}
      </section>

      <div class="kjc-system-tab-content" id="kjc-system-content">
        <div class="kjc-system-panel ${activeSub === "runs" ? "active" : ""}" data-panel="runs" id="kjc-panel-runs" role="tabpanel"></div>
        <div class="kjc-system-panel ${activeSub === "sources" ? "active" : ""}" data-panel="sources" id="kjc-panel-sources" role="tabpanel"></div>
      </div>
    </div>
  `;

  const healthEl = root.querySelector<HTMLElement>("#kjc-system-health")!;
  const runsPanel = root.querySelector<HTMLDivElement>("#kjc-panel-runs")!;
  const sourcesPanel = root.querySelector<HTMLDivElement>("#kjc-panel-sources")!;
  const tabBtns = root.querySelectorAll<HTMLButtonElement>(".kjc-segment-btn");

  const mounted = new Set<SystemSubTab>();

  /* ---- System health ---------------------------------------------------- */
  let healthToken = 0;

  const loadHealth = async (): Promise<void> => {
    const token = ++healthToken;
    healthEl.innerHTML = healthLoadingHtml();
    try {
      if (typeof api.health !== "function") {
        throw new Error("The health endpoint is not available in this build.");
      }
      const response = await api.health();
      if (token !== healthToken || !healthEl.isConnected) return;
      healthEl.innerHTML = healthCardsHtml(response as SystemHealth);
    } catch (error) {
      if (token !== healthToken || !healthEl.isConnected) return;
      healthEl.innerHTML = healthErrorHtml(error);
      healthEl.querySelector<HTMLButtonElement>("#kjc-health-retry")?.addEventListener("click", () => {
        void loadHealth();
      });
    }
  };

  /* ---- Sources tab ------------------------------------------------------ */
  let sourceList: SystemSource[] = [];
  let sourceQuery = "";
  let sourceFilter: SystemSourceFilter = "all";
  let sourcesRequest = 0;

  const paintSources = (errorMessage: string | null = null): void => {
    const statsEl = sourcesPanel.querySelector<HTMLElement>("#kjc-source-stats");
    const gridEl = sourcesPanel.querySelector<HTMLElement>("#kjc-sources-grid");
    const emptyEl = sourcesPanel.querySelector<HTMLElement>("#kjc-sources-empty");
    const countEl = sourcesPanel.querySelector<HTMLElement>("#kjc-sources-count");
    if (!statsEl || !gridEl || !emptyEl || !countEl) return;

    sourcesPanel.querySelectorAll<HTMLButtonElement>("[data-source-filter]").forEach((chip) => {
      const isActive = chip.dataset.sourceFilter === sourceFilter;
      chip.classList.toggle("active", isActive);
      chip.setAttribute("aria-pressed", String(isActive));
    });

    gridEl.setAttribute("aria-busy", "false");

    if (errorMessage) {
      statsEl.innerHTML = sourcesStatsHtml(null);
      emptyEl.hidden = true;
      emptyEl.innerHTML = "";
      countEl.textContent = "";
      gridEl.hidden = false;
      gridEl.innerHTML = alertHtml(
        "Could not load portal sources",
        errorMessage,
        "kjc-sources-retry",
        "Retry"
      );
      gridEl.querySelector<HTMLButtonElement>("#kjc-sources-retry")?.addEventListener("click", () => {
        void loadSources();
      });
      return;
    }

    const summary = summarizeSources(sourceList);
    statsEl.innerHTML = sourcesStatsHtml(summary);

    const filtered = filterSources(sourceList, sourceQuery, sourceFilter);
    const total = sourceList.length;
    countEl.textContent =
      total === 0
        ? ""
        : filtered.length === total
          ? `${total} portal${total === 1 ? "" : "s"}`
          : `Showing ${filtered.length} of ${total} portals`;

    if (filtered.length === 0) {
      gridEl.hidden = true;
      gridEl.innerHTML = "";
      emptyEl.hidden = false;
      const hasFilters = Boolean(sourceQuery.trim()) || sourceFilter !== "all";
      emptyEl.innerHTML = hasFilters
        ? `
          <strong>No portals match these filters</strong>
          <span>Clear the search or choose All to see every portal.</span>
          <button type="button" class="kjc-btn kjc-btn-sm" id="kjc-sources-clear-filter">Clear filters</button>
        `
        : `
          <strong>No portal sources reported</strong>
          <span>The server returned an empty list of ingestion sources.</span>
        `;
      emptyEl.querySelector<HTMLButtonElement>("#kjc-sources-clear-filter")?.addEventListener("click", () => {
        sourceQuery = "";
        sourceFilter = "all";
        const input = sourcesPanel.querySelector<HTMLInputElement>("#kjc-source-search");
        if (input) input.value = "";
        paintSources();
      });
      return;
    }

    emptyEl.hidden = true;
    emptyEl.innerHTML = "";
    gridEl.hidden = false;
    const now = new Date();
    gridEl.innerHTML = filtered.map((source) => sourceCardHtml(source, now)).join("");
  };

  const loadSources = async (): Promise<void> => {
    const requestId = ++sourcesRequest;
    const refreshBtn = sourcesPanel.querySelector<HTMLButtonElement>("#kjc-sources-refresh");
    const gridEl = sourcesPanel.querySelector<HTMLElement>("#kjc-sources-grid");
    if (refreshBtn) refreshBtn.disabled = true;
    if (gridEl) gridEl.setAttribute("aria-busy", "true");

    try {
      if (typeof api.scraperSources !== "function") {
        throw new Error("The sources endpoint is not available in this build.");
      }
      const response = await api.scraperSources();
      if (requestId !== sourcesRequest || !sourcesPanel.isConnected) return;
      const rawSources = Array.isArray(response?.sources) ? response.sources : [];
      sourceList = rawSources.map((item, index) => toSource(item, index));
      paintSources();
    } catch (error) {
      if (requestId !== sourcesRequest || !sourcesPanel.isConnected) return;
      paintSources(error instanceof Error ? error.message : String(error));
    } finally {
      if (requestId === sourcesRequest) {
        const btn = sourcesPanel.querySelector<HTMLButtonElement>("#kjc-sources-refresh");
        if (btn) btn.disabled = false;
      }
    }
  };

  const renderSources = async (): Promise<void> => {
    if (mounted.has("sources")) return;
    sourcesPanel.innerHTML = sourcesPanelShellHtml();

    const searchInput = sourcesPanel.querySelector<HTMLInputElement>("#kjc-source-search");
    searchInput?.addEventListener("input", () => {
      sourceQuery = searchInput.value;
      paintSources();
    });

    sourcesPanel.querySelectorAll<HTMLButtonElement>("[data-source-filter]").forEach((chip) => {
      chip.addEventListener("click", () => {
        const next = chip.dataset.sourceFilter;
        if (next === "all" || next === "active" || next === "restricted") {
          sourceFilter = next;
          paintSources();
        }
      });
    });

    sourcesPanel.querySelector<HTMLButtonElement>("#kjc-sources-refresh")?.addEventListener("click", () => {
      void loadSources();
    });

    await loadSources();
    mounted.add("sources");
  };

  /* ---- Tabs ------------------------------------------------------------- */
  const renderTab = async (sub: SystemSubTab) => {
    setSystemSubTab(sub);
    tabBtns.forEach((btn) => {
      const isCurrent = btn.dataset.sub === sub;
      btn.classList.toggle("active", isCurrent);
      btn.setAttribute("aria-selected", String(isCurrent));
    });

    [
      { panel: runsPanel, key: "runs" as SystemSubTab },
      { panel: sourcesPanel, key: "sources" as SystemSubTab },
    ].forEach(({ panel, key }) => {
      if (key === sub) {
        panel.classList.add("active");
      } else {
        panel.classList.remove("active");
      }
    });

    if (sub === "runs") {
      if (!mounted.has("runs")) {
        mounted.add("runs");
        await mountScraperView(runsPanel);
      }
    } else if (sub === "sources") {
      await renderSources();
    }
  };

  tabBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetSub = btn.dataset.sub as SystemSubTab;
      if (targetSub) {
        void renderTab(targetSub);
      }
    });
  });

  // Start health and the active tab in parallel so health never blocks controls.
  void loadHealth();
  await renderTab(activeSub);
}
