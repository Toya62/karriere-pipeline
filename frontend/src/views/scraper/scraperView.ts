/**
 * Job Scraper view: one manual discovery flow plus a read-only view of
 * server-side automation. Portal access and counts come from /api/scraper/sources,
 * never from guesses about the user's plan or region.
 */

import "./scraper.css";

import { api, ApiError, getAuthToken } from "../../api/client";
import { escapeHtml } from "../../utils";
import { openUpgradeModal } from "../common/upgradeModal";
import { renderIcon, type IconName } from "../../ui/icons";
import {
  classifyLogLine,
  isGuestPayload,
  messageFrom,
  parseLogStats,
  parseLogs,
  parseLogUpdatedAt,
  parseRuns,
  parseServerCron,
  parseSources,
  parseStatus,
  runStatusLabel,
  shortRunError,
  shouldFetchLogs,
  tailLines,
  type PortalSource,
  type RunRecord,
  type ServerCron,
} from "./scraperState";

const POLL_MS = 2500;
const GRACE_TICKS = 3;
const STICK_THRESHOLD_PX = 40;
const FREE_PORTALS = ["linkedin", "indeed"];

interface PortalConfig {
  id: string;
  label: string;
  icon: IconName;
}

const PORTALS: PortalConfig[] = [
  { id: "all", label: "All eligible", icon: "Globe" },
  { id: "linkedin", label: "LinkedIn", icon: "Briefcase" },
  { id: "ba", label: "BA (Arbeitsagentur)", icon: "Landmark" },
  { id: "bund", label: "Bund.de / Interamt", icon: "Landmark" },
  { id: "xing", label: "XING", icon: "Briefcase" },
  { id: "personio", label: "Personio", icon: "Building2" },
  { id: "ashby", label: "AshbyHQ", icon: "Zap" },
  { id: "greenhouse", label: "Greenhouse", icon: "Package" },
  { id: "indeed", label: "Indeed", icon: "Search" },
  { id: "arbeitnow", label: "Arbeitnow", icon: "Zap" },
  { id: "freehire", label: "Freehire", icon: "Search" },
];

type ActivityTab = "scraper" | "matcher" | "history";

function formatDisciplineLabel(value?: string | null): string {
  return String(value || "")
    .replace(/[_-]+/g, " ")
    .trim()
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

export async function mountScraperView(root: HTMLElement): Promise<void> {
  let isGuest = !getAuthToken();
  let isAdmin = false;
  let userTier = "free";
  let candidateTitle = "";
  let candidateDiscipline = "";

  let sourceById: Record<string, PortalSource> = {};
  let sourcesLoaded = false;
  let sourcesError = "";
  let runs: RunRecord[] = [];
  let lastRun: RunRecord | null = null;
  let runsError = "";
  let serverCron: ServerCron | null = null;
  let scheduleError = "";

  let selectedPortal = "all";
  let selectedDays = 1;
  let scraperRunning: boolean | null = null;
  let matcherRunning: boolean | null = null;
  let stopPending = false;
  let matcherStopPending = false;
  let activeTab: ActivityTab = "history";
  let graceTicks = 0;
  let renderedLogKey = "";

  const urlParams = new URLSearchParams(window.location.search);
  const qParam = urlParams.get("q");

  const [authRes, profileRes] = await Promise.allSettled([api.auth.me(), api.candidateProfile()]);

  if (authRes.status === "fulfilled" && authRes.value && authRes.value.user) {
    const user = authRes.value.user;
    userTier = (user.tier || "free").toLowerCase();
    // Match the backend log gate: only the admin role (or explicit flag) gets raw logs.
    isAdmin = user.is_admin === true || user.role === "admin";
  }

  if (profileRes.status === "fulfilled" && profileRes.value && profileRes.value.has_profile) {
    isGuest = false;
    const titles = profileRes.value.target_titles || [];
    if (titles.length > 0) {
      candidateTitle = titles.join(", ");
    }
    candidateDiscipline =
      formatDisciplineLabel(profileRes.value.archetype) ||
      profileRes.value.experience?.[0]?.role ||
      "Your search profile";
  }

  if (qParam) {
    candidateTitle = qParam;
  }

  // Real portal access, history, and server schedule load before the first paint.
  if (!isGuest) {
    const [sourcesRes, runsRes, scheduleRes] = await Promise.allSettled([
      api.scraperSources(),
      api.scraperRuns(),
      api.scraperSchedule(),
    ]);

    if (sourcesRes.status === "fulfilled") {
      const parsed = parseSources(sourcesRes.value);
      sourceById = Object.fromEntries(parsed.map((source) => [source.id, source]));
      sourcesLoaded = parsed.length > 0;
    } else {
      sourcesError = describeError(sourcesRes.reason);
    }

    if (runsRes.status === "fulfilled") {
      runs = parseRuns(runsRes.value);
      lastRun = runs[0] ?? null;
    } else {
      runsError = describeError(runsRes.reason);
    }

    if (scheduleRes.status === "fulfilled") {
      serverCron = parseServerCron(scheduleRes.value);
    } else {
      scheduleError = describeError(scheduleRes.reason);
    }
  }

  function describeError(error: unknown): string {
    if (error instanceof ApiError) return error.message;
    return error instanceof Error ? error.message : String(error);
  }

  const portalLabel = (id: string): string => {
    const known = PORTALS.find((portal) => portal.id === id);
    return known ? known.label : id.toString().toUpperCase();
  };

  const tierAllows = (portalId: string): boolean => {
    if (portalId === "all") return true;
    if (userTier !== "free") return true;
    return FREE_PORTALS.includes(portalId);
  };

  const isLockedPortal = (portalId: string): boolean => portalId !== "all" && !tierAllows(portalId);

  const isRegionBlocked = (portalId: string): boolean => {
    if (portalId === "all") return false;
    const source = sourceById[portalId];
    return Boolean(source && !source.eligible);
  };

  const getEligiblePortalIds = (): string[] =>
    PORTALS.filter((portal) => {
      if (portal.id === "all" || !tierAllows(portal.id)) return false;
      if (sourcesLoaded) return Boolean(sourceById[portal.id]?.eligible);
      return true;
    }).map((portal) => portal.id);

  const portalCardsHtml = (): string =>
    PORTALS.map((portal) => {
      const locked = isLockedPortal(portal.id);
      const regionBlocked = !locked && isRegionBlocked(portal.id);
      const source = sourceById[portal.id];
      const isActive = portal.id === selectedPortal;

      let meta = "";
      if (locked) {
        meta = `<span class="kjs-portal-tag pro">PRO</span>`;
      } else if (regionBlocked) {
        meta = `<span class="kjs-portal-tag muted">Region</span>`;
      } else if (portal.id === "all") {
        const count = getEligiblePortalIds().length;
        meta = `<span class="kjs-portal-meta">${count} portal${count === 1 ? "" : "s"}</span>`;
      } else if (sourcesLoaded) {
        const count = source ? source.jobs_count : 0;
        meta = `<span class="kjs-portal-meta">${count > 0 ? `${count.toLocaleString()} jobs` : "No jobs yet"}</span>`;
      }

      const titleParts = [portal.label];
      if (source) {
        titleParts.push(`${source.jobs_count.toLocaleString()} jobs`);
        if (source.last_scraped_at) titleParts.push(`Last scrape: ${source.last_scraped_at}`);
        if (!source.eligible) titleParts.push("Not available for your target region");
      }

      const classes = [
        "kjs-portal-card",
        isActive ? "active" : "",
        locked ? "kjs-portal-locked" : "",
        regionBlocked ? "kjs-portal-region" : "",
      ]
        .filter(Boolean)
        .join(" ");

      return `
        <button type="button" class="${classes}" data-portal="${portal.id}" ${locked ? 'data-locked="true"' : ""} ${
        regionBlocked ? 'data-region="blocked"' : ""
      } aria-pressed="${isActive}" title="${escapeHtml(titleParts.join(" · "))}">
          <span class="kjs-portal-label">
            <span class="kjs-portal-icon">${renderIcon(portal.icon, { size: 14 })}</span>
            <span class="kjs-portal-name">${escapeHtml(portal.label)}</span>
          </span>
          ${meta}
        </button>`;
    }).join("");

  const portalOptionsHtml = (): string =>
    PORTALS.map((portal) => {
      const locked = isLockedPortal(portal.id);
      const regionBlocked = !locked && isRegionBlocked(portal.id);
      const suffix = locked ? " (PRO)" : regionBlocked ? " (not available in your region)" : "";
      return `<option value="${portal.id}" ${portal.id === selectedPortal ? "selected" : ""} ${
        locked || regionBlocked ? "disabled" : ""
      }>${escapeHtml(portal.label + suffix)}</option>`;
    }).join("");

  const proTag = userTier === "free" ? ' <span class="kjs-pill-pro">PRO</span>' : "";

  const targetTitlesText = isGuest
    ? "Sign in to scan all eligible job portals with your target titles."
    : candidateTitle
      ? `Target titles: ${candidateTitle}`
      : "No target titles set. Add them in Candidate Profile.";

  const automationBadgeHtml = (): string => {
    if (scheduleError) return `<span class="kjs-badge neutral">Status unknown</span>`;
    if (!serverCron) return `<span class="kjs-badge neutral">Not reported</span>`;
    if (serverCron.active) {
      return `<span class="kjs-badge success"><span class="kjs-dot running" aria-hidden="true"></span>Schedule active</span>`;
    }
    return `<span class="kjs-badge neutral"><span class="kjs-dot idle" aria-hidden="true"></span>Schedule inactive</span>`;
  };

  const automationBodyHtml = (): string => {
    if (scheduleError) {
      return `<p class="kjs-inline-error">${renderIcon("AlertTriangle", { size: 15 })}<span>Could not load automation status: ${escapeHtml(scheduleError)}</span></p>`;
    }
    if (!serverCron || (!serverCron.description && !serverCron.system_time_utc)) {
      return `<p class="kjs-automation-desc">The server did not report an automated schedule.</p>`;
    }
    const parts: string[] = [];
    if (serverCron.description) {
      parts.push(`<p class="kjs-automation-desc">${escapeHtml(serverCron.description)}</p>`);
    }
    if (serverCron.system_time_utc) {
      parts.push(`
        <div class="kjs-automation-meta">
          <span class="kjs-state">${renderIcon("Clock", { size: 13 })}<span>Server schedule: ${escapeHtml(serverCron.system_time_utc)}</span></span>
        </div>`);
    }
    parts.push(
      `<p class="kjs-automation-note">Only the server schedule runs automatically. Use Run discovery above for a manual scan.</p>`
    );
    return parts.join("");
  };

  root.innerHTML = `
    <div class="kjs-shell">
      <header class="kjs-header kjc-page-header">
        <div class="kjc-title-block">
          <span class="kjc-eyebrow">Job discovery</span>
          <h1 class="kjc-page-title">Job Scraper</h1>
          <p class="kjc-page-subtitle">Scan job portals with your target titles, then evaluate new roles with AI.</p>
        </div>
        <div class="kjc-header-actions">
          <button type="button" class="kjs-btn" id="kjs-btn-profile-shortcut">
            ${renderIcon("User", { size: 14 })} Candidate Profile
          </button>
        </div>
      </header>

      <div class="kjs-target-banner" id="kjs-target-banner">
        <span class="kjs-target-icon" aria-hidden="true">${renderIcon("Target", { size: 16 })}</span>
        <div class="kjs-target-info">
          <div class="kjs-target-discipline" id="kjs-display-discipline">${
            isGuest ? "Job discovery" : escapeHtml(candidateDiscipline || "Your search profile")
          }</div>
          <div class="kjs-target-titles" id="kjs-display-titles">${escapeHtml(targetTitlesText)}</div>
        </div>
      </div>

      <div id="kjs-guest-box" class="kjs-guest-callout" ${isGuest ? "" : "hidden"}>
        <div class="kjs-guest-icon" aria-hidden="true">${renderIcon("Lock", { size: 24 })}</div>
        <div class="kjs-guest-content">
          <h2 class="kjs-guest-title">Sign in to run job discovery</h2>
          <p class="kjs-guest-text">Sign in so we can scan portals with your target titles and save new roles to your account.</p>
          <div class="kjs-guest-actions">
            <button type="button" class="kjs-btn primary" id="kjs-guest-login-btn">Sign In / Register</button>
            <button type="button" class="kjs-btn" id="kjs-guest-resume-btn">
              ${renderIcon("Upload", { size: 14 })} Upload Resume
            </button>
          </div>
        </div>
      </div>

      <section class="kjs-card kjs-run-card" id="kjs-run-card" aria-labelledby="kjs-run-title" ${isGuest ? "hidden" : ""}>
        <div class="kjs-card-head">
          <h2 class="kjs-card-title" id="kjs-run-title">Run discovery</h2>
          <span class="kjs-card-hint">New roles are saved to Opportunities.</span>
        </div>

        <div class="kjs-field-block">
          <span class="kjs-section-label kjs-portal-heading">Portal</span>
          <div class="kjs-portal-grid" id="kjs-portal-grid">${portalCardsHtml()}</div>
          <div class="kjs-portal-select-wrap">
            <label class="kjs-section-label" for="kjs-portal-select">Portal</label>
            <select id="kjs-portal-select" class="kjs-select">${portalOptionsHtml()}</select>
          </div>
          <div id="kjs-run-notice" class="kjs-inline-note" ${sourcesError ? "" : "hidden"}>${
            sourcesError
              ? `Portal details could not be loaded. Showing plan access only. (${escapeHtml(sourcesError)})`
              : ""
          }</div>
        </div>

        <div class="kjs-action-options">
          <div class="kjs-lookback-group">
            <span class="kjs-section-label kjs-lookback-label">Lookback</span>
            <div class="kjs-time-pills" id="kjs-time-pills">
              <button type="button" class="kjs-time-pill active" data-days="1">24h</button>
              <button type="button" class="kjs-time-pill" data-days="2">48h${proTag}</button>
              <button type="button" class="kjs-time-pill" data-days="7">7d${proTag}</button>
              <button type="button" class="kjs-time-pill" data-days="30">30d${proTag}</button>
            </div>
          </div>
          <label class="kjs-toggle-label">
            <input type="checkbox" id="kjs-auto-match" checked />
            <span>Evaluate new jobs with AI</span>
          </label>
        </div>

        <div class="kjs-action-bar">
          <div class="kjs-action-buttons">
            <button id="kjs-start" type="button" class="kjs-btn primary">
              ${renderIcon("Play", { size: 14 })} Run Discovery
            </button>
            <button id="kjs-match" type="button" class="kjs-btn secondary">
              ${renderIcon("Sparkles", { size: 14 })} Match with AI
            </button>
          </div>

          <div class="kjs-status-row">
            <div class="kjs-state-group">
              <span class="kjs-state"><span id="kjs-scraper-dot" class="kjs-dot unknown"></span><span id="kjs-scraper-state">Scraper: …</span></span>
              <span class="kjs-state"><span id="kjs-matcher-dot" class="kjs-dot unknown"></span><span id="kjs-matcher-state">AI: …</span></span>
            </div>
            <div class="kjs-status-actions">
              <span id="kjs-last-run" class="kjs-last-run"></span>
              <button id="kjs-sync" type="button" class="kjs-link-btn" title="Reload job data from the database">
                ${renderIcon("RefreshCw", { size: 12 })} Sync database
              </button>
            </div>
          </div>
          <div id="kjs-message" class="kjs-message" role="status" aria-live="polite"></div>
        </div>
      </section>

      <section class="kjs-card kjs-activity-card">
        <div class="kjs-activity-header">
          <div class="kjs-activity-tabs${isAdmin ? "" : " kjs-activity-tabs--single"}" role="tablist" aria-label="Run activity">
            <button id="kjs-tab-history" class="kjs-tab-btn active" type="button" role="tab" aria-selected="true" aria-controls="kjs-console-container">
              ${renderIcon("History", { size: 13 })} Run history
            </button>
            ${
              isAdmin
                ? `
            <button id="kjs-tab-scraper" class="kjs-tab-btn" type="button" role="tab" aria-selected="false" aria-controls="kjs-console-container" title="Admin debug log">
              ${renderIcon("Terminal", { size: 13 })} Scraper log
            </button>
            <button id="kjs-tab-matcher" class="kjs-tab-btn" type="button" role="tab" aria-selected="false" aria-controls="kjs-console-container" title="Admin debug log">
              ${renderIcon("Sparkles", { size: 13 })} AI matcher log
            </button>`
                : ""
            }
          </div>
          <div class="kjs-log-count" id="kjs-log-line-count">Loading…</div>
        </div>
        <div id="kjs-console-container" class="kjs-console-container">
          <div id="kjs-log" class="kjs-log" role="log" aria-label="Process log" tabindex="0">Connecting to pipeline log stream…</div>
        </div>
      </section>

      <section class="kjs-card kjs-automation-card" id="kjs-automation-card" aria-labelledby="kjs-automation-title" ${isGuest ? "hidden" : ""}>
        <div class="kjs-automation-head">
          <h2 class="kjs-card-title" id="kjs-automation-title">${renderIcon("Calendar", { size: 15 })} Automated runs</h2>
          ${automationBadgeHtml()}
        </div>
        <div class="kjs-automation-body" id="kjs-automation-body">${automationBodyHtml()}</div>
      </section>
    </div>
  `;

  // Element handles
  const byId = <T extends HTMLElement>(id: string): T => {
    const node = root.querySelector<T>(`#${id}`);
    if (!node) throw new Error(`Missing element #${id}`);
    return node;
  };

  const runCard = byId<HTMLElement>("kjs-run-card");
  const guestBox = byId<HTMLDivElement>("kjs-guest-box");
  const automationCard = byId<HTMLElement>("kjs-automation-card");
  const portalCards = Array.from(root.querySelectorAll<HTMLButtonElement>(".kjs-portal-card"));
  const portalSelect = byId<HTMLSelectElement>("kjs-portal-select");
  const timePills = Array.from(root.querySelectorAll<HTMLButtonElement>(".kjs-time-pill"));
  const startButton = byId<HTMLButtonElement>("kjs-start");
  const matchButton = byId<HTMLButtonElement>("kjs-match");
  const syncButton = byId<HTMLButtonElement>("kjs-sync");
  const scraperDot = byId<HTMLSpanElement>("kjs-scraper-dot");
  const scraperLabel = byId<HTMLSpanElement>("kjs-scraper-state");
  const matcherDot = byId<HTMLSpanElement>("kjs-matcher-dot");
  const matcherLabel = byId<HTMLSpanElement>("kjs-matcher-state");
  const tabScraper = root.querySelector<HTMLButtonElement>("#kjs-tab-scraper");
  const tabMatcher = root.querySelector<HTMLButtonElement>("#kjs-tab-matcher");
  const tabHistory = byId<HTMLButtonElement>("kjs-tab-history");
  const messageEl = byId<HTMLDivElement>("kjs-message");
  const consoleContainer = byId<HTMLDivElement>("kjs-console-container");
  const logLineCountEl = byId<HTMLDivElement>("kjs-log-line-count");
  const lastRunEl = byId<HTMLSpanElement>("kjs-last-run");
  const autoMatchInput = byId<HTMLInputElement>("kjs-auto-match");
  const btnProfileShortcut = byId<HTMLButtonElement>("kjs-btn-profile-shortcut");
  const guestLoginBtn = byId<HTMLButtonElement>("kjs-guest-login-btn");
  const guestResumeBtn = byId<HTMLButtonElement>("kjs-guest-resume-btn");

  function setMessage(text: string, isError = false): void {
    messageEl.textContent = text;
    messageEl.classList.toggle("error", isError);
  }

  function openSignIn(text: string): void {
    setMessage(text, true);
    document.querySelector<HTMLButtonElement>("#kjc-user-pill")?.click();
  }

  function handleActionError(error: unknown): void {
    if (error instanceof ApiError) {
      if (error.status === 401) {
        setMessage(error.message, true);
        return;
      }
      let code = "";
      let message = "";
      try {
        const parsed = JSON.parse(error.body) as Record<string, unknown>;
        if (typeof parsed.error === "string") code = parsed.error;
        if (typeof parsed.message === "string") message = parsed.message;
      } catch {
        /* not JSON */
      }
      if (error.status === 403 || code === "tier_restricted" || code === "tier_limit_reached") {
        openUpgradeModal();
      }
      setMessage(message || error.message, true);
      return;
    }
    setMessage(error instanceof Error ? error.message : String(error), true);
  }

  function applyGuestMode(): void {
    guestBox.hidden = !isGuest;
    runCard.hidden = isGuest;
    automationCard.hidden = isGuest;
  }

  // Switch to Candidate Profile tab
  const goToProfile = (): void => {
    const profileTabBtn = document.querySelector<HTMLButtonElement>("#tab-profile");
    if (profileTabBtn) {
      profileTabBtn.click();
    } else {
      window.location.search = "?view=profile";
    }
  };

  btnProfileShortcut.addEventListener("click", goToProfile);
  guestResumeBtn.addEventListener("click", goToProfile);
  guestLoginBtn.addEventListener("click", () => {
    document.querySelector<HTMLButtonElement>("#kjc-user-pill")?.click();
  });

  // Portal selection
  function selectPortal(portalId: string): void {
    if (isLockedPortal(portalId)) {
      openUpgradeModal();
      setMessage(`${portalLabel(portalId)} is a PRO portal. Upgrade to access all portals.`);
      return;
    }
    if (isRegionBlocked(portalId)) {
      setMessage(`${portalLabel(portalId)} is not available for your target region.`, true);
      return;
    }
    selectedPortal = portalId;
    portalCards.forEach((card) => {
      const isActive = card.dataset.portal === portalId;
      card.classList.toggle("active", isActive);
      card.setAttribute("aria-pressed", String(isActive));
    });
    if (portalSelect.value !== portalId) portalSelect.value = portalId;
  }

  portalCards.forEach((card) => {
    card.addEventListener("click", () => selectPortal(card.dataset.portal || "all"));
  });
  portalSelect.addEventListener("change", () => selectPortal(portalSelect.value));

  // Lookback pills
  timePills.forEach((pill) => {
    pill.addEventListener("click", () => {
      const days = Number(pill.dataset.days) || 1;
      if (userTier === "free" && days > 1) {
        openUpgradeModal();
        setMessage("Extended lookback windows (48h, 7d, 30d) are available on the PRO plan.");
        return;
      }
      timePills.forEach((other) => other.classList.remove("active"));
      pill.classList.add("active");
      selectedDays = days;
    });
  });

  function paintState(): void {
    scraperLabel.textContent =
      scraperRunning === true ? "Scraper: Running" : scraperRunning === false ? "Scraper: Idle" : "Scraper: Checking…";
    scraperDot.className = `kjs-dot ${scraperRunning === true ? "running" : scraperRunning === false ? "idle" : "unknown"}`;

    if (scraperRunning === true) {
      startButton.innerHTML = `${renderIcon("Square", { size: 14 })} ${stopPending ? "Stopping…" : "Stop Discovery"}`;
      startButton.classList.remove("primary");
      startButton.classList.add("danger");
      startButton.disabled = stopPending;
      startButton.title = "Stop the running discovery scan";
    } else {
      startButton.innerHTML = `${renderIcon("Play", { size: 14 })} Run Discovery`;
      startButton.classList.add("primary");
      startButton.classList.remove("danger");
      startButton.disabled = false;
      startButton.title = "Start a discovery scan";
    }

    matcherLabel.textContent = matcherRunning === true ? "AI: Running" : matcherRunning === false ? "AI: Idle" : "AI: Checking…";
    matcherDot.className = `kjs-dot ${matcherRunning === true ? "running" : matcherRunning === false ? "idle" : "unknown"}`;

    if (matcherRunning === true) {
      matchButton.innerHTML = `${renderIcon("Square", { size: 14 })} ${matcherStopPending ? "Stopping…" : "Stop AI Match"}`;
      matchButton.classList.remove("secondary");
      matchButton.classList.add("danger");
      matchButton.disabled = matcherStopPending;
      matchButton.title = "Stop the running AI matcher";
    } else {
      matchButton.innerHTML = `${renderIcon("Sparkles", { size: 14 })} Match with AI`;
      matchButton.classList.add("secondary");
      matchButton.classList.remove("danger");
      matchButton.disabled = false;
      matchButton.title = "Evaluate recent jobs with AI";
    }

    const tabs: Array<[HTMLButtonElement | null, ActivityTab]> = [
      [tabScraper, "scraper"],
      [tabMatcher, "matcher"],
      [tabHistory, "history"],
    ];
    tabs.forEach(([button, tab]) => {
      if (!button) return;
      const isActive = activeTab === tab;
      button.classList.toggle("active", isActive);
      button.setAttribute("aria-selected", String(isActive));
    });
  }

  function setActiveTab(tab: ActivityTab): void {
    activeTab = !isAdmin && tab !== "history" ? "history" : tab;
    paintState();
  }

  function formatWhen(value: string): string {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  }

  function formatLogWhen(value: string): string {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  }

  function renderLastRun(): void {
    if (isGuest) {
      lastRunEl.textContent = "";
      lastRunEl.title = "";
      return;
    }
    if (runsError && !lastRun) {
      lastRunEl.textContent = "Last run unavailable";
      lastRunEl.title = runsError;
      return;
    }
    if (!lastRun) {
      lastRunEl.textContent = "No runs yet";
      lastRunEl.title = "";
      return;
    }
    const when = lastRun.started_at ? formatWhen(lastRun.started_at) : "";
    lastRunEl.textContent = `Last run: ${portalLabel(lastRun.portal || "all")} · ${lastRun.jobs_scraped} scraped, ${lastRun.jobs_matched} approved${when ? ` · ${when}` : ""}`;
    lastRunEl.title = lastRun.error_message ? `Last error: ${lastRun.error_message}` : "";
  }

  async function loadRuns(): Promise<void> {
    try {
      const resp = await api.scraperRuns();
      runs = parseRuns(resp);
      lastRun = runs[0] ?? null;
      runsError = "";
    } catch (error) {
      runsError = describeError(error);
    }
    renderLastRun();
  }

  function renderLogLines(text: string, tab: "scraper" | "matcher"): void {
    let logEl = consoleContainer.querySelector<HTMLDivElement>("#kjs-log");
    if (!logEl) {
      consoleContainer.innerHTML = `<div id="kjs-log" class="kjs-log" role="log" aria-label="Process log" tabindex="0"></div>`;
      logEl = byId<HTMLDivElement>("kjs-log");
    }

    if (!text) {
      logEl.innerHTML = `<div class="kjs-empty">${tab === "scraper" ? "No discovery runs recorded yet. Click 'Run Discovery' to start." : "No AI matcher runs recorded yet. Click 'Match with AI' to start."}</div>`;
      return;
    }

    const stick = logEl.scrollHeight - logEl.scrollTop - logEl.clientHeight < STICK_THRESHOLD_PX;
    logEl.innerHTML = text
      .split("\n")
      .map((line) => {
        const kind = classifyLogLine(line);
        return `<div class="kjs-log-line${kind ? ` ${kind}` : ""}">${escapeHtml(line) || "&nbsp;"}</div>`;
      })
      .join("");
    if (stick) logEl.scrollTop = logEl.scrollHeight;
  }

  function renderConsoleError(text: string): void {
    renderedLogKey = "";
    consoleContainer.innerHTML = `<div class="kjs-console-error" role="alert">${renderIcon("AlertTriangle", { size: 15 })}<span>${escapeHtml(text)}</span></div>`;
  }

  async function refreshLogs(): Promise<void> {
    if (!isAdmin) {
      await refreshHistory();
      return;
    }
    if (activeTab === "history") return;
    const tab = activeTab;

    let raw: unknown;
    try {
      raw = tab === "scraper" ? await api.scraperLogs() : await api.matcherLogs();
    } catch (error) {
      renderConsoleError(`Could not load ${tab === "scraper" ? "scraper" : "AI matcher"} logs: ${describeError(error)}`);
      logLineCountEl.textContent = "Log unavailable";
      return;
    }

    if (isGuestPayload(raw)) {
      isGuest = true;
      isAdmin = false;
      applyGuestMode();
      renderHistory();
      return;
    }

    const logText = parseLogs(raw);
    const updatedAt = parseLogUpdatedAt(raw);
    const totalLines =
      raw && typeof raw === "object" && typeof (raw as Record<string, unknown>).total_lines === "number"
        ? ((raw as Record<string, unknown>).total_lines as number)
        : null;
    // The backend sends a stale placeholder line ("Click 'Run Pipeline Discovery'")
    // when no log file exists. Show the real empty state for this tab instead.
    const text = totalLines === 0 ? "" : tailLines(logText, 400);
    const key = `${tab}\u0000${text}`;
    if (key !== renderedLogKey || !consoleContainer.querySelector("#kjs-log")) {
      renderedLogKey = key;
      renderLogLines(text, tab);
    }

    const lines = text ? text.split("\n").length : 0;
    const stats = parseLogStats(logText);
    const stamp = updatedAt ? `Updated ${formatLogWhen(updatedAt)}` : "";
    if (!text) {
      logLineCountEl.textContent = stamp ? `No log lines yet · ${stamp}` : "No log lines yet";
    } else if (stats.scraped > 0) {
      logLineCountEl.textContent = `${lines} lines · Last harvest: ${stats.scraped} scraped, ${stats.approved} approved${stamp ? ` · ${stamp}` : ""}`;
    } else {
      logLineCountEl.textContent = `${lines} ${lines === 1 ? "line" : "lines"} in tail${stamp ? ` · ${stamp}` : ""}`;
    }
  }

  function renderHistory(): void {
    if (isGuest) {
      consoleContainer.innerHTML = `
        <div class="kjs-empty-state">
          <div class="kjs-empty-icon" aria-hidden="true">${renderIcon("Lock", { size: 22 })}</div>
          <div class="kjs-empty-title">Run history is private</div>
          <div class="kjs-empty-sub">Sign in to see your past discovery runs.</div>
        </div>`;
      logLineCountEl.textContent = "Guest access";
      return;
    }

    if (runsError) {
      renderConsoleError(`Could not load run history: ${runsError}`);
      logLineCountEl.textContent = "History unavailable";
      return;
    }

    if (runs.length === 0) {
      consoleContainer.innerHTML = `
        <div class="kjs-empty-state">
          <div class="kjs-empty-icon" aria-hidden="true">${renderIcon("History", { size: 22 })}</div>
          <div class="kjs-empty-title">No runs yet</div>
          <div class="kjs-empty-sub">Start a discovery scan above. Each run will appear here with its result.</div>
        </div>`;
      logLineCountEl.textContent = "0 runs";
      return;
    }

    consoleContainer.innerHTML = `
      <div class="kjs-activity-stream">
        ${runs
          .map((run) => {
            const status = run.status.toLowerCase();
            const statusClass = ["completed", "running", "failed", "stopped"].includes(status) ? status : "unknown";
            const portal = portalLabel(run.portal || "all");
            const started = run.started_at ? formatWhen(run.started_at) : "Unknown date";
            const ended = run.completed_at
              ? `Ended ${formatWhen(run.completed_at)}`
              : status === "running"
                ? "Still running"
                : "";
            const whenText = `Started ${started}${ended ? ` · ${ended}` : ""}`;
            const errorText = shortRunError(run.error_message) || (status === "failed" ? "The run failed." : "");
            return `
              <article class="kjs-activity-item">
                <div class="kjs-run-main">
                  <div class="kjs-activity-title">${escapeHtml(portal)} <span class="kjs-run-lookback">· ${escapeHtml(String(run.days))}d lookback</span></div>
                  <div class="kjs-activity-meta">${escapeHtml(whenText)}</div>
                  ${run.queries ? `<div class="kjs-run-queries">Queries: ${escapeHtml(run.queries)}</div>` : ""}
                  ${errorText ? `<div class="kjs-run-error">${escapeHtml(errorText)}</div>` : ""}
                </div>
                <div class="kjs-run-side">
                  <span class="kjs-run-status status-${statusClass}">${escapeHtml(runStatusLabel(run.status))}</span>
                  <div class="kjs-run-counts">${run.jobs_scraped.toLocaleString()} scraped · ${run.jobs_matched.toLocaleString()} approved</div>
                </div>
              </article>`;
          })
          .join("")}
      </div>`;
    logLineCountEl.textContent = `${runs.length} run${runs.length === 1 ? "" : "s"}`;
  }

  async function refreshHistory(): Promise<void> {
    if (isGuest) {
      renderHistory();
      return;
    }
    await loadRuns();
    renderHistory();
  }

  async function refreshActiveActivity(): Promise<void> {
    if (activeTab === "history" || !isAdmin) {
      await refreshHistory();
    } else {
      await refreshLogs();
    }
  }

  async function tick(): Promise<void> {
    if (!root.isConnected) return;
    const prevScraper = scraperRunning;
    const prevMatcher = matcherRunning;

    try {
      scraperRunning = parseStatus(await api.scraperStatus()).running;
    } catch {
      scraperRunning = null;
    }
    try {
      matcherRunning = parseStatus(await api.matcherStatus()).running;
    } catch {
      matcherRunning = null;
    }

    paintState();

    const scraperFinished = prevScraper === true && scraperRunning === false;
    const matcherFinished = prevMatcher === true && matcherRunning === false;

    if (scraperFinished || matcherFinished) {
      await loadRuns();
      if (activeTab === "history") renderHistory();
    }

    if (isAdmin && activeTab !== "history") {
      const activeRunning = activeTab === "scraper" ? scraperRunning : matcherRunning;
      const activePrev = activeTab === "scraper" ? prevScraper : prevMatcher;
      if (shouldFetchLogs({ running: activeRunning, wasRunning: activePrev, graceTicks })) {
        await refreshLogs();
      }
    }
    if (graceTicks > 0) graceTicks -= 1;
    if (!root.isConnected) return;
    window.setTimeout(() => void tick(), POLL_MS);
  }

  tabScraper?.addEventListener("click", async () => {
    setActiveTab("scraper");
    await refreshLogs();
  });

  tabMatcher?.addEventListener("click", async () => {
    setActiveTab("matcher");
    await refreshLogs();
  });

  tabHistory.addEventListener("click", async () => {
    setActiveTab("history");
    await refreshHistory();
  });

  startButton.addEventListener("click", async () => {
    if (isGuest) {
      openSignIn("Please sign in or register to launch a discovery scan for your account.");
      return;
    }

    if (scraperRunning === true) {
      stopPending = true;
      paintState();
      try {
        setMessage(messageFrom(await api.stopScraper(), "Scraper stop requested."));
        scraperRunning = false;
        graceTicks = GRACE_TICKS;
      } catch (error) {
        handleActionError(error);
      } finally {
        stopPending = false;
        paintState();
      }
      return;
    }

    startButton.disabled = true;
    try {
      const autoMatch = autoMatchInput.checked;
      const result = await api.runScraper({
        portal: selectedPortal,
        days: selectedDays,
        auto_match: autoMatch,
      });
      setMessage(
        messageFrom(
          result,
          autoMatch ? "Discovery started. AI evaluation will follow." : "Discovery started without AI evaluation."
        )
      );
      scraperRunning = true;
      graceTicks = GRACE_TICKS;
      renderedLogKey = "";
      await refreshActiveActivity();
    } catch (error) {
      handleActionError(error);
    } finally {
      paintState();
    }
  });

  matchButton.addEventListener("click", async () => {
    if (isGuest) {
      openSignIn("Please sign in or register to run AI matching for your account.");
      return;
    }

    if (matcherRunning === true) {
      matcherStopPending = true;
      paintState();
      try {
        setMessage(messageFrom(await api.stopMatcher(), "AI matcher stop requested."));
        matcherRunning = false;
        graceTicks = GRACE_TICKS;
      } catch (error) {
        handleActionError(error);
      } finally {
        matcherStopPending = false;
        paintState();
      }
      return;
    }

    matchButton.disabled = true;
    try {
      const result = await api.runMatcher({
        portal: selectedPortal === "all" ? undefined : selectedPortal,
        max_age_days: selectedDays,
      });
      setMessage(messageFrom(result, "AI Matcher started."));
      matcherRunning = true;
      graceTicks = GRACE_TICKS;
      renderedLogKey = "";
      await refreshActiveActivity();
    } catch (error) {
      handleActionError(error);
    } finally {
      paintState();
    }
  });

  syncButton.addEventListener("click", async () => {
    syncButton.disabled = true;
    setMessage("Syncing the job database…");
    try {
      const result = await api.sync();
      await api.refreshTracker().catch(() => undefined);
      setMessage(messageFrom(result, "Database sync complete."));
    } catch (error) {
      setMessage(`Sync failed: ${describeError(error)}`, true);
    } finally {
      syncButton.disabled = false;
    }
  });

  applyGuestMode();
  paintState();
  renderLastRun();
  await refreshHistory();
  void tick();
}
