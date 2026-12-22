/**
 * Pro-level multi-portal scraper & AI matching console.
 * Features user-isolated logs, 3-stage pipeline stepper, portal card deck, and guest protection.
 */

import "./scraper.css";

import { api, ApiError, getAuthToken } from "../../api/client";
import { escapeHtml } from "../../utils";
import { openUpgradeModal } from "../common/upgradeModal";
import { renderIcon, type IconName } from "../../ui/icons";
import {
  extractError,
  isGuestPayload,
  messageFrom,
  parseLogs,
  parseLogStats,
  parseStatus,
  shouldFetchLogs,
  tailLines,
} from "./scraperState";

const POLL_MS = 2500;
const GRACE_TICKS = 3;
const STICK_THRESHOLD_PX = 40;

interface PortalConfig {
  id: string;
  label: string;
  icon: IconName;
}

const PORTALS: PortalConfig[] = [
  { id: "all", label: "All Portals", icon: "Globe" },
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

export async function mountScraperView(root: HTMLElement): Promise<void> {
  let isGuest = !getAuthToken();
  let userTier = "free";
  let candidateTitle = "";
  let candidateDiscipline = "All Engineering & Tech";

  // Check query param for title targeting
  const urlParams = new URLSearchParams(window.location.search);
  const qParam = urlParams.get("q");

  try {
    const authResp = await api.auth.me();
    if (authResp && authResp.user) {
      userTier = (authResp.user.tier || "free").toLowerCase();
    }
  } catch {}

  try {
    const profileResp = await api.candidateProfile();
    if (profileResp && profileResp.has_profile) {
      isGuest = false;
      const titles = profileResp.target_titles || [];
      if (titles.length > 0) {
        candidateTitle = titles.join(", ");
        candidateDiscipline = profileResp.archetype || profileResp.experience?.[0]?.role || "Target Candidate";
      }
    }
  } catch {
    // Guest or unauthenticated
  }

  if (qParam) {
    candidateTitle = qParam;
  }

  // Render Skeleton
  root.innerHTML = `
    <div class="kjs-shell">
      <!-- Target Discipline Banner -->
      <div class="kjs-target-banner" id="kjs-target-banner">
        <div class="kjs-target-info">
          <div class="kjs-target-discipline">
            <span class="kjs-target-icon">${renderIcon("Target", { size: 16 })}</span>
            <span id="kjs-display-discipline">${isGuest ? "Multi-Portal Job Discovery Deck" : escapeHtml(candidateDiscipline)}</span>
          </div>
          <div class="kjs-target-titles" id="kjs-display-titles">
            ${
              isGuest
                ? "Enterprise scraping across 10 German & international job networks"
                : candidateTitle
                ? `Active target queries: ${escapeHtml(candidateTitle)}`
                : "No target titles set yet - upload resume in Candidate Profile"
            }
          </div>
        </div>
        <div>
          <button type="button" class="kjs-btn" id="kjs-btn-profile-shortcut" style="font-size:0.8rem;padding:0.4rem 0.85rem;">
            ${renderIcon("User", { size: 14 })} Candidate Profile
          </button>
        </div>
      </div>

      <!-- Guest Callout (if guest) -->
      <div id="kjs-guest-box" class="kjs-guest-callout" style="${isGuest ? "display:flex;" : "display:none;"}">
        <div class="kjs-guest-icon">${renderIcon("Lock", { size: 28 })}</div>
        <div style="max-width:540px;">
          <h3 style="font-size:1.15rem;font-weight:600;color:var(--text-primary);margin-bottom:0.5rem;">
            Sign In to Run Automated Pipeline Discovery
          </h3>
          <p style="font-size:0.85rem;color:var(--text-secondary);line-height:1.5;margin-bottom:1.25rem;">
            Guests can explore the job database and apply queue. To run scrapers tailored to your engineering branch,
            and trigger Gemini AI fit analysis, sign in or upload your CV.
          </p>
          <div style="display:flex;gap:0.75rem;justify-content:center;flex-wrap:wrap;">
            <button type="button" class="kjs-btn primary" id="kjs-guest-login-btn">
              Sign In / Register
            </button>
            <button type="button" class="kjs-btn" id="kjs-guest-resume-btn">
              ${renderIcon("Upload", { size: 14 })} Upload Resume
            </button>
          </div>
        </div>
      </div>

      <!-- Mode Switcher: Manual Scan vs Automated Cron Jobs -->
      <div class="kjs-mode-switcher" id="kjs-mode-switcher">
        <button type="button" class="kjs-mode-pill active" id="kjs-mode-manual">
          ${renderIcon("Play", { size: 14 })} Manual Discovery Scan
        </button>
        <button type="button" class="kjs-mode-pill" id="kjs-mode-cron">
          ${renderIcon("Calendar", { size: 14 })} Automated Schedule (Cron Jobs)
        </button>
      </div>

      <!-- Control Deck (Portals + Lookback + Action Buttons) -->
      <div class="kjs-control-deck" id="kjs-control-deck">
        <div class="kjs-section-label">Select Job Network / Portal</div>
        <div class="kjs-portal-grid" id="kjs-portal-grid">
          ${PORTALS.map((p, idx) => {
            const isLocked = userTier === "free" && !["all", "linkedin", "indeed"].includes(p.id);
            const labelText = p.id === "all" && userTier === "free" ? "Active Portals (2)" : p.label;
            return `
            <div class="kjs-portal-card ${idx === 0 ? "active" : ""} ${isLocked ? "kjs-portal-locked" : ""}" data-portal="${p.id}" ${isLocked ? 'data-locked="true"' : ""} title="${escapeHtml(labelText)}">
              <div class="kjs-portal-label">
                <span class="kjs-portal-icon">${renderIcon(p.icon, { size: 14 })}</span>
                <span title="${escapeHtml(labelText)}">${labelText}</span>
              </div>
              ${isLocked ? '<span class="kjs-pro-tag">PRO</span>' : ""}
            </div>
          `;
          }).join("")}
        </div>

        <div class="kjs-action-bar">
          <div style="display:flex;align-items:center;gap:1.5rem;flex-wrap:wrap;">
            <div style="display:flex;align-items:center;gap:0.75rem;">
              <span class="kjs-section-label" style="margin:0;">Lookback:</span>
              <div class="kjs-time-pills" id="kjs-time-pills">
                <button type="button" class="kjs-time-pill active" data-days="1">24h</button>
                <button type="button" class="kjs-time-pill" data-days="2">48h${userTier === "free" ? ' <span class="kjs-pill-pro">PRO</span>' : ''}</button>
                <button type="button" class="kjs-time-pill" data-days="7">7d${userTier === "free" ? ' <span class="kjs-pill-pro">PRO</span>' : ''}</button>
                <button type="button" class="kjs-time-pill" data-days="30">30d${userTier === "free" ? ' <span class="kjs-pill-pro">PRO</span>' : ''}</button>
              </div>
            </div>

            <label style="display:inline-flex;align-items:center;gap:0.5rem;font-size:0.85rem;color:var(--text-secondary);cursor:pointer;user-select:none;">
              <input type="checkbox" id="kjs-auto-match" checked style="accent-color:var(--accent-primary);cursor:pointer;width:15px;height:15px;" />
              <span>Auto-evaluate with AI after scraping</span>
            </label>
          </div>

          <div class="kjs-action-buttons">
            <button id="kjs-start" type="button" class="kjs-btn primary" title="${isGuest ? "Sign in to run discovery" : "Start scraper discovery"}">
              ${renderIcon("Play", { size: 14 })} ${isGuest ? "Sign in to Run" : "Run Discovery"}
            </button>
            <button id="kjs-stop-scraper" type="button" class="kjs-btn danger" disabled>
              ${renderIcon("Square", { size: 14 })} Stop Discovery
            </button>
            <button id="kjs-match" type="button" class="kjs-btn secondary">
              ${renderIcon("Sparkles", { size: 14 })} Match with AI
            </button>
            <button id="kjs-stop-matcher" type="button" class="kjs-btn" disabled>
              ${renderIcon("Square", { size: 14 })} Stop AI
            </button>
            <button id="kjs-sync" type="button" class="kjs-btn">
              ${renderIcon("RefreshCw", { size: 14 })} Pull &amp; Sync
            </button>
          </div>
        </div>

        <div style="display:flex;justify-content:space-between;align-items:center;gap:1rem;flex-wrap:wrap;font-size:0.8rem;color:var(--text-muted);border-top:1px solid var(--border-color);padding-top:0.75rem;">
          <div style="display:flex;gap:1.25rem;">
            <span class="kjs-state"><span id="kjs-scraper-dot" class="kjs-dot unknown"></span><span id="kjs-scraper-state">Scraper: ...</span></span>
            <span class="kjs-state"><span id="kjs-matcher-dot" class="kjs-dot unknown"></span><span id="kjs-matcher-state">AI Matcher: ...</span></span>
          </div>
          <div id="kjs-message" class="kjs-message" role="status" aria-live="polite"></div>
        </div>
      </div>

      <!-- Automated Schedule (Cron Jobs) Deck -->
      <div class="kjs-cron-deck" id="kjs-cron-deck" style="display: none;">
        <div class="kjs-cron-banner">
          <div>
            <div style="font-size: 1.05rem; font-weight: 600; color: var(--text-primary); display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap;">
              <span>⏰ Automated Job Discovery &amp; Regular Scraping (Cron)</span>
              <span id="kjs-cron-badge" style="font-size: 0.72rem; padding: 2px 8px; border-radius: 12px; font-weight: 600; background: rgba(156, 163, 175, 0.15); color: #9ca3af; border: 1px solid rgba(156, 163, 175, 0.3);">⏳ Cron status...</span>
            </div>
            <div style="font-size: 0.82rem; color: var(--text-muted); margin-top: 4px;">
              Recurring background scraper runs daily on Oracle Cloud server. Zero browser uptime needed.
            </div>
          </div>
          <div style="font-size: 0.82rem; color: var(--accent-primary); font-weight: 600;" id="kjs-cron-next-run">
            Cadence: Daily at 07:00 UTC (Next run: Tomorrow 07:00 UTC)
          </div>
        </div>

        <div class="kjs-cron-grid">
          <div class="kjs-cron-card">
            <div style="display: flex; justify-content: space-between; align-items: center;">
              <span class="kjs-section-label" style="margin: 0;">Automated Scraping</span>
              <label style="display: inline-flex; align-items: center; gap: 6px; cursor: pointer; user-select: none;">
                <input type="checkbox" id="kjs-cron-enabled" style="accent-color: var(--accent-primary); width: 16px; height: 16px; cursor: pointer;" />
                <span style="font-size: 0.85rem; font-weight: 600; color: var(--text-primary);">Enabled</span>
              </label>
            </div>
            <p style="font-size: 0.8rem; color: var(--text-secondary); margin: 0; line-height: 1.4;">
              Automatically trigger multi-portal scraping on schedule using your candidate target titles.
            </p>

            <div style="margin-top: 0.5rem;">
              <span class="kjs-section-label">Frequency:</span>
              <div style="display: flex; gap: 0.5rem; margin-top: 0.35rem; flex-wrap: wrap;" id="kjs-cron-freq-pills">
                <button type="button" class="kjs-time-pill active" data-cron-freq="daily">Daily (07:00 UTC)</button>
                <button type="button" class="kjs-time-pill" data-cron-freq="twice">2x Daily (07:00 &amp; 15:00 UTC)${userTier === "free" ? ' <span class="kjs-pill-pro">PRO</span>' : ''}</button>
                <button type="button" class="kjs-time-pill" data-cron-freq="weekly">Weekly (Mondays)</button>
              </div>
            </div>
          </div>

          <div class="kjs-cron-card">
            <span class="kjs-section-label" style="margin: 0;">AI Matching &amp; Alerts</span>
            <div style="display: flex; flex-direction: column; gap: 0.75rem; margin-top: 0.25rem;">
              <label style="display: inline-flex; align-items: center; gap: 0.5rem; font-size: 0.85rem; color: var(--text-secondary); cursor: pointer; user-select: none;">
                <input type="checkbox" id="kjs-cron-automatch" checked style="accent-color: var(--accent-primary); width: 16px; height: 16px; cursor: pointer;" />
                <span>Auto-evaluate newly scraped jobs with Gemini AI</span>
              </label>
              <label style="display: inline-flex; align-items: center; gap: 0.5rem; font-size: 0.85rem; color: var(--text-secondary); cursor: pointer; user-select: none;">
                <input type="checkbox" id="kjs-cron-notify" checked style="accent-color: var(--accent-primary); width: 16px; height: 16px; cursor: pointer;" />
                <span>Email alert when high fit (≥ 85%) opportunities are found</span>
              </label>
            </div>
            <div style="font-size: 0.78rem; color: var(--text-muted); margin-top: auto; line-height: 1.35;">
              Matches are saved directly to your <strong>Opportunities</strong> table.
            </div>
          </div>
        </div>

        <div>
          <div class="kjs-section-label" style="margin-bottom: 0.5rem;">Included Portals in Scheduled Run</div>
          <div class="kjs-cron-portals" id="kjs-cron-portals">
            ${PORTALS.filter((p) => p.id !== "all").map((p) => {
              const isLocked = userTier === "free" && !["linkedin", "indeed"].includes(p.id);
              return `
                <div class="kjs-cron-portal-chip active ${isLocked ? 'locked' : ''}" data-cron-portal="${p.id}" ${isLocked ? 'data-locked="true"' : ""}>
                  <span>${p.label}</span>
                  ${isLocked ? '<span style="font-size:0.65rem;font-weight:700;color:#fbbf24;margin-left:4px;">PRO</span>' : ''}
                </div>
              `;
            }).join("")}
          </div>
        </div>

        <div style="display: flex; justify-content: space-between; align-items: center; border-top: 1px solid var(--border-color); padding-top: 1rem; flex-wrap: wrap; gap: 1rem;">
          <div id="kjs-cron-status-msg" style="font-size: 0.84rem; color: var(--accent-success); font-weight: 500;">
            ✓ Scheduled morning runs active via Oracle Cloud cron daemon.
          </div>
          <button type="button" class="kjs-btn primary" id="kjs-btn-save-schedule">
            ${renderIcon("Check", { size: 14 })} Save Schedule Settings
          </button>
        </div>
      </div>

      <!-- Console Deck & Activity Tabs -->
      <div class="kjs-console-deck">
        <div class="kjs-console-header">
          <div class="kjs-console-tabs">
            <button id="kjs-tab-scraper" class="kjs-tab-btn active" type="button">
              ${renderIcon("Terminal", { size: 13 })} Scraper Console
            </button>
            <button id="kjs-tab-matcher" class="kjs-tab-btn" type="button">
              ${renderIcon("Sparkles", { size: 13 })} AI Matcher Log
            </button>
            <button id="kjs-tab-cron" class="kjs-tab-btn" type="button">
              ${renderIcon("Calendar", { size: 13 })} Automated Cron Schedule
            </button>
            <button id="kjs-tab-history" class="kjs-tab-btn" type="button">
              ${renderIcon("History", { size: 13 })} Run History
            </button>
          </div>
          <div style="font-size:0.75rem;color:var(--text-muted);font-family:monospace;" id="kjs-log-line-count">
            User-Isolated Log Stream
          </div>
        </div>
        <div id="kjs-console-container">
          <pre id="kjs-log" class="kjs-console-body" role="log" aria-label="Process log" tabindex="0">Connecting to pipeline log stream...</pre>
        </div>
      </div>
    </div>
  `;

  // Element handles
  const byId = <T extends HTMLElement>(id: string): T => {
    const node = root.querySelector<T>(`#${id}`);
    if (!node) throw new Error(`Missing element #${id}`);
    return node;
  };

  const portalCards = root.querySelectorAll<HTMLDivElement>(".kjs-portal-card");
  const timePills = root.querySelectorAll<HTMLButtonElement>(".kjs-time-pill");
  const startButton = byId<HTMLButtonElement>("kjs-start");
  const stopScraperButton = byId<HTMLButtonElement>("kjs-stop-scraper");
  const matchButton = byId<HTMLButtonElement>("kjs-match");
  const stopMatcherButton = byId<HTMLButtonElement>("kjs-stop-matcher");
  const syncButton = byId<HTMLButtonElement>("kjs-sync");
  const scraperDot = byId<HTMLSpanElement>("kjs-scraper-dot");
  const scraperLabel = byId<HTMLSpanElement>("kjs-scraper-state");
  const matcherDot = byId<HTMLSpanElement>("kjs-matcher-dot");
  const matcherLabel = byId<HTMLSpanElement>("kjs-matcher-state");
  const tabScraper = byId<HTMLButtonElement>("kjs-tab-scraper");
  const tabMatcher = byId<HTMLButtonElement>("kjs-tab-matcher");
  const tabCron = byId<HTMLButtonElement>("kjs-tab-cron");
  const tabHistory = byId<HTMLButtonElement>("kjs-tab-history");
  const messageEl = byId<HTMLDivElement>("kjs-message");
  const consoleContainer = byId<HTMLDivElement>("kjs-console-container");
  const logLineCountEl = byId<HTMLDivElement>("kjs-log-line-count");

  // Mode elements
  const modeManualBtn = byId<HTMLButtonElement>("kjs-mode-manual");
  const modeCronBtn = byId<HTMLButtonElement>("kjs-mode-cron");
  const controlDeck = byId<HTMLDivElement>("kjs-control-deck");
  const cronDeck = byId<HTMLDivElement>("kjs-cron-deck");

  // Cron schedule handles
  const cronEnabledInput = byId<HTMLInputElement>("kjs-cron-enabled");
  const cronAutoMatchInput = byId<HTMLInputElement>("kjs-cron-automatch");
  const cronNotifyInput = byId<HTMLInputElement>("kjs-cron-notify");
  const cronStatusMsg = byId<HTMLDivElement>("kjs-cron-status-msg");
  const btnSaveSchedule = byId<HTMLButtonElement>("kjs-btn-save-schedule");
  const cronFreqPills = root.querySelectorAll<HTMLButtonElement>("[data-cron-freq]");
  const cronPortalChips = root.querySelectorAll<HTMLDivElement>(".kjs-cron-portal-chip");

  const updateCronBadge = (enabled: boolean): void => {
    const badge = root.querySelector<HTMLSpanElement>("#kjs-cron-badge");
    if (!badge) return;
    if (enabled) {
      badge.innerHTML = `<span class="kjc-status-dot success" style="margin-right: 4px; display: inline-block;"></span> Cron Active`;
      badge.style.background = "rgba(16, 185, 129, 0.15)";
      badge.style.color = "#34d399";
      badge.style.borderColor = "rgba(16, 185, 129, 0.3)";
    } else {
      badge.innerHTML = `<span class="kjc-status-dot neutral" style="margin-right: 4px; display: inline-block;"></span> Cron Paused`;
      badge.style.background = "rgba(156, 163, 175, 0.15)";
      badge.style.color = "#9ca3af";
      badge.style.borderColor = "rgba(156, 163, 175, 0.3)";
    }
  };
  cronEnabledInput.addEventListener("change", () => updateCronBadge(cronEnabledInput.checked));

  const btnProfileShortcut = byId<HTMLButtonElement>("kjs-btn-profile-shortcut");
  const guestLoginBtn = root.querySelector<HTMLButtonElement>("#kjs-guest-login-btn");
  const guestResumeBtn = root.querySelector<HTMLButtonElement>("#kjs-guest-resume-btn");

  let selectedPortal = "all";
  let selectedDays = 1;
  let cronFrequency = "daily";
  let scraperRunning: boolean | null = null;
  let matcherRunning: boolean | null = null;
  let activeTab: "scraper" | "matcher" | "cron" | "history" = "scraper";
  let graceTicks = 0;

  const setMessage = (text: string, isError = false): void => {
    messageEl.textContent = text;
    messageEl.classList.toggle("error", isError);
  };

  const describeError = (error: unknown): string => {
    if (error instanceof ApiError) return extractError(error.body, error.message);
    return error instanceof Error ? error.message : String(error);
  };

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
  guestResumeBtn?.addEventListener("click", goToProfile);

  // Trigger Sign In Modal
  guestLoginBtn?.addEventListener("click", () => {
    const userPill = document.querySelector<HTMLButtonElement>("#kjc-user-pill");
    if (userPill) {
      userPill.click();
    }
  });

  // Portal selection handling
  portalCards.forEach((card) => {
    card.addEventListener("click", () => {
      const pId = card.getAttribute("data-portal") || "all";
      if (card.getAttribute("data-locked") === "true") {
        openUpgradeModal();
        setMessage(`Portal '${pId.toUpperCase()}' is available on the PRO plan. Upgrade to access all 10 portals.`, false);
        return;
      }
      portalCards.forEach((c) => c.classList.remove("active"));
      card.classList.add("active");
      selectedPortal = pId;
      setMessage(`Selected portal: ${selectedPortal.toUpperCase()}`);
    });
  });

  // Lookback pill handling
  timePills.forEach((pill) => {
    pill.addEventListener("click", () => {
      const days = Number(pill.getAttribute("data-days")) || 1;
      if (userTier === "free" && days > 1) {
        openUpgradeModal();
        setMessage("Extended lookback windows (48h, 7d, 30d) are available on the PRO plan.", false);
        return;
      }
      timePills.forEach((p) => p.classList.remove("active"));
      pill.classList.add("active");
      selectedDays = days;
      setMessage(`Lookback set to: ${selectedDays} day(s)`);
    });
  });

  const paintState = (): void => {
    const sLabel = scraperRunning === true ? "Scraper: Running" : scraperRunning === false ? "Scraper: Idle" : "Scraper: ...";
    scraperLabel.textContent = sLabel;
    scraperDot.className = `kjs-dot ${scraperRunning === true ? "running" : scraperRunning === false ? "idle" : "unknown"}`;
    startButton.disabled = scraperRunning === true;
    stopScraperButton.disabled = scraperRunning === false;

    const mLabel = matcherRunning === true ? "AI: Running" : matcherRunning === false ? "AI: Idle" : "AI: ...";
    matcherLabel.textContent = mLabel;
    matcherDot.className = `kjs-dot ${matcherRunning === true ? "running" : matcherRunning === false ? "idle" : "unknown"}`;
    matchButton.disabled = matcherRunning === true;
    stopMatcherButton.disabled = matcherRunning === false;

    tabScraper.classList.toggle("active", activeTab === "scraper");
    tabMatcher.classList.toggle("active", activeTab === "matcher");
    tabCron.classList.toggle("active", activeTab === "cron");
    tabHistory.classList.toggle("active", activeTab === "history");
  };

  async function refreshHistory(): Promise<void> {
    try {
      const resp = await api.scraperRuns();
      const runs = resp.runs || [];
      if (runs.length === 0) {
        consoleContainer.innerHTML = `
          <div style="padding:2rem;text-align:center;color:var(--text-muted);font-size:0.9rem;">
            No historical scraper runs recorded for this account.
          </div>
        `;
        logLineCountEl.textContent = "0 historical runs";
        return;
      }

      consoleContainer.innerHTML = `
        <div class="kjs-activity-stream">
          ${runs
            .map((r) => {
              const statusClass = r.status === "completed" ? "#10b981" : r.status === "running" ? "#3b82f6" : "#ef4444";
              const dateStr = r.started_at ? new Date(r.started_at as string).toLocaleString() : "Unknown date";
              return `
                <div class="kjs-activity-item">
                  <div>
                    <div class="kjs-activity-title">
                      Portal: <span style="color:var(--accent-primary);text-transform:uppercase;">${escapeHtml(String(r.portal || "all"))}</span>
                      (${r.days || 1}d lookback)
                    </div>
                    <div class="kjs-activity-meta">
                      Started: ${escapeHtml(dateStr)} | Queries: "${escapeHtml(String(r.queries || "Default"))}"
                    </div>
                  </div>
                  <div style="text-align:right;">
                    <span style="display:inline-block;padding:2px 8px;border-radius:12px;font-size:0.75rem;font-weight:600;background:rgba(255,255,255,0.08);color:${statusClass};">
                      ${escapeHtml(String(r.status).toUpperCase())}
                    </span>
                    <div style="font-size:0.75rem;color:var(--text-muted);margin-top:4px;">
                      Scraped: ${(r as any).jobs_scraped ?? r.scraped_count ?? 0} | Approved: ${(r as any).jobs_matched ?? r.approved_count ?? 0}
                    </div>
                  </div>
                </div>
              `;
            })
            .join("")}
        </div>
      `;
      logLineCountEl.textContent = `${runs.length} historical run(s)`;
    } catch (error) {
      consoleContainer.innerHTML = `<div style="padding:1rem;color:#ef4444;">Failed to load history: ${escapeHtml(describeError(error))}</div>`;
    }
  }

  async function refreshLogs(): Promise<void> {
    if (activeTab === "history") {
      await refreshHistory();
      return;
    }

    if (activeTab === "cron") {
      consoleContainer.innerHTML = `
        <div style="padding: 2.5rem 1.5rem; text-align: center; color: var(--text-muted);">
          <div style="margin-bottom: 0.75rem; color: var(--accent-success); display: flex; justify-content: center;">
            ${renderIcon("Calendar", { size: 32 })}
          </div>
          <div style="font-size: 1.05rem; font-weight: 600; color: var(--text-primary); margin-bottom: 0.35rem;">
            Automated Cron Daemon Active
          </div>
          <p style="font-size: 0.85rem; max-width: 520px; margin: 0 auto; color: var(--text-secondary); line-height: 1.5;">
            The production cron job runs daily at 07:00 UTC on the Oracle Cloud server. It queries eligible job portals using your verified profile target titles, ingests new listings, and automatically evaluates fit scores using Gemini AI.
          </p>
        </div>
      `;
      logLineCountEl.textContent = "Cron Cadence: 07:00 UTC Daily";
      return;
    }

    try {
      const raw = activeTab === "scraper" ? await api.scraperLogs() : await api.matcherLogs();

      if (isGuestPayload(raw)) {
        isGuest = true;
        const guestBox = root.querySelector<HTMLDivElement>("#kjs-guest-box");
        if (guestBox) guestBox.style.display = "flex";
        consoleContainer.innerHTML = `
          <div style="padding:2.5rem 1.5rem;text-align:center;color:var(--text-muted);">
            <div style="margin-bottom:0.75rem;display:flex;justify-content:center;color:var(--text-muted);">${renderIcon("Lock", { size: 24 })}</div>
            <div style="font-size:0.92rem;font-weight:600;color:var(--text-primary);">Log stream is private</div>
            <div style="font-size:0.82rem;margin-top:0.25rem;">Sign in or register to stream real-time discovery events.</div>
          </div>
        `;
        logLineCountEl.textContent = "Guest Access";
        return;
      }

      // Restore console element if history tab replaced it
      if (!consoleContainer.querySelector("#kjs-log")) {
        consoleContainer.innerHTML = `<pre id="kjs-log" class="kjs-console-body" role="log" aria-label="Process log" tabindex="0"></pre>`;
      }
      const activeLogEl = byId<HTMLPreElement>("kjs-log");

      const logText = parseLogs(raw);
      const text = tailLines(logText, 400);
      const newText = text || (activeTab === "scraper" ? "No scraper log output yet." : "No AI matcher log output yet.");
      if (activeLogEl.textContent !== newText) {
        const stick = activeLogEl.scrollHeight - activeLogEl.scrollTop - activeLogEl.clientHeight < STICK_THRESHOLD_PX;
        activeLogEl.textContent = newText;
        if (stick) activeLogEl.scrollTop = activeLogEl.scrollHeight;
      }

      const lines = text ? text.split("\n").length : 0;
      const stats = parseLogStats(logText);
      if (stats.scraped > 0) {
        logLineCountEl.textContent = `${lines} lines · Last harvest: ${stats.scraped} scraped, ${stats.approved} approved`;
      } else {
        logLineCountEl.textContent = `${lines} lines in tail`;
      }
    } catch (error) {
      setMessage(`Could not load ${activeTab} logs: ${describeError(error)}`, true);
    }
  }

  async function tick(): Promise<void> {
    if (!root.isConnected) return;
    const prevScraper = scraperRunning;
    const prevMatcher = matcherRunning;

    try {
      const sStatus = parseStatus(await api.scraperStatus());
      scraperRunning = sStatus.running;
    } catch {
      scraperRunning = null;
    }

    try {
      const mStatus = parseStatus(await api.matcherStatus());
      matcherRunning = mStatus.running;
    } catch {
      matcherRunning = null;
    }

    paintState();

    const activeRunning = activeTab === "scraper" ? scraperRunning : matcherRunning;
    const activePrev = activeTab === "scraper" ? prevScraper : prevMatcher;

    if (shouldFetchLogs({ running: activeRunning, wasRunning: activePrev, graceTicks })) {
      await refreshLogs();
    }
    if (graceTicks > 0) graceTicks -= 1;
    window.setTimeout(() => void tick(), POLL_MS);
  }

  const setMode = (mode: "manual" | "cron") => {
    if (mode === "manual") {
      modeManualBtn.classList.add("active");
      modeCronBtn.classList.remove("active");
      controlDeck.style.display = "flex";
      cronDeck.style.display = "none";
      if (activeTab === "cron") {
        activeTab = "scraper";
      }
    } else {
      modeManualBtn.classList.remove("active");
      modeCronBtn.classList.add("active");
      controlDeck.style.display = "none";
      cronDeck.style.display = "flex";
      activeTab = "cron";
    }
    paintState();
  };

  modeManualBtn.addEventListener("click", () => {
    setMode("manual");
    void refreshLogs();
  });

  modeCronBtn.addEventListener("click", () => {
    setMode("cron");
    void refreshLogs();
  });

  tabScraper.addEventListener("click", async () => {
    activeTab = "scraper";
    setMode("manual");
    paintState();
    await refreshLogs();
  });

  tabMatcher.addEventListener("click", async () => {
    activeTab = "matcher";
    setMode("manual");
    paintState();
    await refreshLogs();
  });

  tabCron.addEventListener("click", async () => {
    activeTab = "cron";
    setMode("cron");
    paintState();
    await refreshLogs();
  });

  tabHistory.addEventListener("click", async () => {
    activeTab = "history";
    paintState();
    await refreshHistory();
  });

  // Cron frequency pills
  cronFreqPills.forEach((pill) => {
    pill.addEventListener("click", () => {
      const freq = pill.getAttribute("data-cron-freq") || "daily";
      if (userTier === "free" && freq === "twice") {
        openUpgradeModal();
        cronStatusMsg.textContent = "Twice-daily scraping is a PRO feature. Upgrade to enable.";
        cronStatusMsg.style.color = "#fbbf24";
        return;
      }
      cronFreqPills.forEach((p) => p.classList.remove("active"));
      pill.classList.add("active");
      cronFrequency = freq;
    });
  });

  // Cron portal chips
  cronPortalChips.forEach((chip) => {
    chip.addEventListener("click", () => {
      if (chip.getAttribute("data-locked") === "true") {
        openUpgradeModal();
        return;
      }
      chip.classList.toggle("active");
    });
  });

  // Save schedule
  btnSaveSchedule.addEventListener("click", async () => {
    if (isGuest) {
      cronStatusMsg.textContent = "Please sign in or register to configure automated scraping schedule.";
      cronStatusMsg.style.color = "var(--accent-danger, #ef4444)";
      const userPill = document.querySelector<HTMLButtonElement>("#kjc-user-pill");
      if (userPill) userPill.click();
      return;
    }
    btnSaveSchedule.disabled = true;
    cronStatusMsg.textContent = "Saving schedule settings...";
    try {
      const selectedPortals: string[] = [];
      cronPortalChips.forEach((c) => {
        if (c.classList.contains("active")) {
          const pid = c.getAttribute("data-cron-portal");
          if (pid) selectedPortals.push(pid);
        }
      });
      await api.saveScraperSchedule({
        enabled: cronEnabledInput.checked,
        frequency: cronFrequency,
        time_utc: "07:00",
        portals: selectedPortals.length > 0 ? selectedPortals : ["all"],
        auto_match: cronAutoMatchInput.checked,
        notify_email: cronNotifyInput.checked,
      });
      updateCronBadge(cronEnabledInput.checked);
      cronStatusMsg.textContent = "✓ Automated discovery schedule saved successfully.";
      cronStatusMsg.style.color = "var(--accent-success)";
    } catch (err) {
      cronStatusMsg.textContent = `Failed to save schedule: ${describeError(err)}`;
      cronStatusMsg.style.color = "var(--accent-danger, #ef4444)";
    } finally {
      btnSaveSchedule.disabled = false;
    }
  });

  // Load schedule on init
  api.scraperSchedule()
    .then((res) => {
      if (res && res.schedule) {
        cronEnabledInput.checked = Boolean(res.schedule.enabled);
        updateCronBadge(cronEnabledInput.checked);
        cronAutoMatchInput.checked = Boolean(res.schedule.auto_match);
        cronNotifyInput.checked = Boolean(res.schedule.notify_email);
        if (res.schedule.frequency) {
          cronFrequency = res.schedule.frequency;
          cronFreqPills.forEach((p) => {
            p.classList.toggle("active", p.getAttribute("data-cron-freq") === cronFrequency);
          });
        }
        if (Array.isArray(res.schedule.portals) && res.schedule.portals.length > 0) {
          const pSet = new Set(res.schedule.portals);
          if (!pSet.has("all")) {
            cronPortalChips.forEach((chip) => {
              const pid = chip.getAttribute("data-cron-portal");
              chip.classList.toggle("active", pid ? pSet.has(pid) : false);
            });
          }
        }
      }
    })
    .catch(() => {});

  startButton.addEventListener("click", async () => {
    if (isGuest) {
      setMessage("Please sign in or register to launch scraper runs for your account.", true);
      const userPill = document.querySelector<HTMLButtonElement>("#kjc-user-pill");
      if (userPill) userPill.click();
      return;
    }

    startButton.disabled = true;
    try {
      const autoMatchEl = root.querySelector<HTMLInputElement>("#kjs-auto-match");
      const autoMatch = autoMatchEl ? autoMatchEl.checked : true;
      const result = await api.runScraper({
        portal: selectedPortal,
        days: selectedDays,
        auto_match: autoMatch,
      });
      setMessage(messageFrom(result, autoMatch ? "Pipeline discovery & AI evaluation started." : "Pipeline discovery started (AI evaluation skipped)."));
      scraperRunning = true;
      activeTab = "scraper";
      graceTicks = GRACE_TICKS;
      await refreshLogs();
    } catch (error: any) {
      if (error && (error.status === 403 || error.error === "tier_restricted" || error.error === "tier_limit_reached")) {
        openUpgradeModal();
        setMessage(error.message || "Tier quota reached. Upgrade to PRO.", true);
      } else {
        setMessage(describeError(error), true);
      }
    } finally {
      paintState();
    }
  });

  matchButton.addEventListener("click", async () => {
    if (isGuest) {
      setMessage("Please sign in or register to run AI matching for your account.", true);
      const userPill = document.querySelector<HTMLButtonElement>("#kjc-user-pill");
      if (userPill) userPill.click();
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
      activeTab = "matcher";
      graceTicks = GRACE_TICKS;
      await refreshLogs();
    } catch (error: any) {
      if (error && (error.status === 403 || error.error === "tier_restricted" || error.error === "tier_limit_reached")) {
        openUpgradeModal();
        setMessage(error.message || "Tier quota reached. Upgrade to PRO.", true);
      } else {
        setMessage(describeError(error), true);
      }
    } finally {
      paintState();
    }
  });

  stopScraperButton.addEventListener("click", async () => {
    stopScraperButton.disabled = true;
    try {
      setMessage(messageFrom(await api.stopScraper(), "Scraper stop requested."));
      graceTicks = GRACE_TICKS;
    } catch (error: any) {
      if (error && (error.status === 403 || error.error === "tier_restricted" || error.error === "tier_limit_reached")) {
        openUpgradeModal();
        setMessage(error.message || "Tier quota reached. Upgrade to PRO.", true);
      } else {
        setMessage(describeError(error), true);
      }
    } finally {
      paintState();
    }
  });

  stopMatcherButton.addEventListener("click", async () => {
    stopMatcherButton.disabled = true;
    try {
      setMessage(messageFrom(await api.stopMatcher(), "AI Matcher stop requested."));
      graceTicks = GRACE_TICKS;
    } catch (error: any) {
      if (error && (error.status === 403 || error.error === "tier_restricted" || error.error === "tier_limit_reached")) {
        openUpgradeModal();
        setMessage(error.message || "Tier quota reached. Upgrade to PRO.", true);
      } else {
        setMessage(describeError(error), true);
      }
    } finally {
      paintState();
    }
  });

  syncButton.addEventListener("click", async () => {
    syncButton.disabled = true;
    setMessage("Pulling and syncing upstream database...");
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

  paintState();
  await refreshLogs();
  void tick();
}
