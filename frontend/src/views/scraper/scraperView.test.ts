/**
 * @vitest-environment jsdom
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { closeUpgradeModal } from "../common/upgradeModal";
import { mountScraperView } from "./scraperView";

interface MockOptions {
  tier?: string;
  hasProfile?: boolean;
  userId?: number;
  role?: string;
  isAdmin?: boolean;
  updatedAt?: string | null;
  sourcesStatus?: number;
  runsStatus?: number;
  scheduleStatus?: number;
  scraperLogsStatus?: number;
  scraperRunning?: boolean;
  matcherRunning?: boolean;
  serverCron?: { active: boolean; system_time_utc: string; description: string } | null;
}

interface FetchCall {
  url: string;
  method: string;
  body: any;
}

function jsonResponse(payload: unknown, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    json: async () => payload,
    text: async () => JSON.stringify(payload),
  });
}

function setupFetch(options: MockOptions = {}) {
  const calls: FetchCall[] = [];
  const tier = options.tier ?? "pro";
  const isAdminOption = options.isAdmin ?? (options.role ? options.role === "admin" : true);
  const role = options.role ?? (isAdminOption ? "admin" : "candidate");
  const updatedAt = options.updatedAt === undefined ? "2026-12-26T10:00:00Z" : options.updatedAt;
  const sources = [
    { id: "linkedin", name: "LinkedIn Jobs", type: "Headless Session", status: "Active", eligible: true, jobs_count: 14, last_scraped_at: "2026-12-22 05:00:00" },
    { id: "indeed", name: "Indeed Germany", type: "Scraper", status: "Active", eligible: true, jobs_count: 9, last_scraped_at: "2026-12-22 05:00:00" },
    { id: "ba", name: "Bundesagentur für Arbeit (BA)", type: "API / Scraper", status: "Active", eligible: true, jobs_count: 22, last_scraped_at: "2026-12-22 05:00:00" },
    { id: "bund", name: "Bund.de / Interamt", type: "Public Portal", status: "Active", eligible: true, jobs_count: 0, last_scraped_at: null },
    { id: "xing", name: "XING Jobs", type: "API Feed", status: "Inactive (Region Filter)", eligible: false, jobs_count: 0, last_scraped_at: null },
    { id: "personio", name: "Personio ATS", type: "ATS Scraper", status: "Active", eligible: true, jobs_count: 3, last_scraped_at: null },
    { id: "ashby", name: "AshbyHQ ATS", type: "ATS Scraper", status: "Active", eligible: true, jobs_count: 0, last_scraped_at: null },
    { id: "greenhouse", name: "Greenhouse ATS", type: "ATS Scraper", status: "Active", eligible: true, jobs_count: 0, last_scraped_at: null },
    { id: "arbeitnow", name: "Arbeitnow", type: "REST API", status: "Active", eligible: true, jobs_count: 4, last_scraped_at: null },
    { id: "freehire", name: "Freehire (DE ATS / BA / EURES)", type: "REST API", status: "Active", eligible: true, jobs_count: 5, last_scraped_at: null },
  ];
  const runs = [
    {
      id: 1,
      portal: "linkedin",
      days: 1,
      queries: "Bauingenieur",
      status: "completed",
      started_at: "2026-11-08T01:00:00Z",
      completed_at: "2026-11-08T01:04:00Z",
      jobs_scraped: 15,
      jobs_matched: 12,
      scraped_count: 15,
      approved_count: 12,
      error_message: "",
    },
    {
      id: 2,
      portal: "indeed",
      days: 1,
      queries: "Bauingenieur",
      status: "failed",
      started_at: "2026-11-07T01:00:00Z",
      completed_at: "2026-11-07T01:00:45Z",
      jobs_scraped: 0,
      jobs_matched: 0,
      scraped_count: 0,
      approved_count: 0,
      error_message: "Process exited with code 1",
    },
  ];

  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation((url: string, opts?: any) => {
      const method = (opts?.method || "GET").toUpperCase();
      let body: any = null;
      if (opts?.body) {
        try {
          body = JSON.parse(opts.body);
        } catch {
          body = opts.body;
        }
      }
      calls.push({ url, method, body });

      if (url.includes("/api/auth/me")) {
        if (!localStorage.getItem("karriere_auth_token")) {
          return jsonResponse({ user: null, has_profile: false });
        }
        return jsonResponse({
          user: {
            id: options.userId ?? 2,
            email: "toya@test.com",
            tier,
            role,
            is_admin: isAdminOption,
          },
        });
      }
      if (url.includes("/api/profile")) {
        if (options.hasProfile === false) return jsonResponse({ has_profile: false, profile: null });
        return jsonResponse({
          has_profile: true,
          archetype: "Civil Engineer",
          target_titles: ["Bauingenieur", "Tragwerksplaner"],
        });
      }
      if (url.includes("/api/scraper/sources")) {
        if (options.sourcesStatus && options.sourcesStatus !== 200) {
          return jsonResponse({ detail: "Sources backend down" }, options.sourcesStatus);
        }
        return jsonResponse({ sources });
      }
      if (url.includes("/api/scraper/runs")) {
        if (options.runsStatus && options.runsStatus !== 200) {
          return jsonResponse({ detail: "Runs backend down" }, options.runsStatus);
        }
        return jsonResponse({ runs });
      }
      if (url.includes("/api/scraper/schedule")) {
        if (options.scheduleStatus && options.scheduleStatus !== 200) {
          return jsonResponse({ detail: "Schedule backend down" }, options.scheduleStatus);
        }
        return jsonResponse({
          success: true,
          schedule: {
            enabled: true,
            frequency: "daily",
            time_utc: "07:00",
            portals: ["linkedin", "indeed"],
            auto_match: true,
            notify_email: true,
            notify_min_score: 85,
          },
          server_cron:
            options.serverCron === null
              ? null
              : options.serverCron ?? {
                  active: true,
                  system_time_utc: "06:30 UTC Daily",
                  description: "Server cron runs daily at 06:30 UTC.",
                },
        });
      }
      if (url.includes("/api/scraper-logs")) {
        if (options.scraperLogsStatus && options.scraperLogsStatus !== 200) {
          return jsonResponse({ detail: "Log backend down" }, options.scraperLogsStatus);
        }
        return jsonResponse({
          success: true,
          logs: "✓ linkedin: Scraped 15\nPipeline: 12 approved, 15 scraped",
          total_lines: 2,
          updated_at: updatedAt,
          guest: options.hasProfile === false,
        });
      }
      if (url.includes("/api/matcher-logs")) {
        return jsonResponse({
          success: true,
          logs: "AI matcher ready",
          total_lines: 1,
          updated_at: updatedAt,
          guest: options.hasProfile === false,
        });
      }
      if (url.includes("/api/scraper-status")) {
        return jsonResponse({ running: options.scraperRunning ?? false, guest: false });
      }
      if (url.includes("/api/matcher-status")) {
        return jsonResponse({ running: options.matcherRunning ?? false, guest: false });
      }
      if (url.includes("/api/run-scraper")) {
        return jsonResponse({ success: true, message: "Discovery pipeline started." });
      }
      if (url.includes("/api/stop-scraper")) {
        return jsonResponse({ success: true, message: "Scraper process terminated." });
      }
      if (url.includes("/api/run-matcher")) {
        return jsonResponse({ success: true, message: "AI Matcher started." });
      }
      if (url.includes("/api/stop-matcher")) {
        return jsonResponse({ success: true, message: "AI matcher stopped." });
      }
      if (url.includes("/api/sync")) {
        return jsonResponse({ success: true, message: "Database sync complete." });
      }
      return jsonResponse({ success: true });
    })
  );

  return calls;
}

describe("scraperView", () => {
  let root: HTMLDivElement;

  beforeEach(() => {
    root = document.createElement("div");
    document.body.appendChild(root);
    localStorage.clear();
  });

  afterEach(() => {
    root.remove();
    closeUpgradeModal();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("shows the guest callout, hides controls, and shields raw server logs", async () => {
    const calls = setupFetch({ hasProfile: false, tier: "pro" });

    await mountScraperView(root);

    expect(root.querySelector("#kjs-display-discipline")?.textContent).toContain("Job discovery");
    expect(root.querySelector("#kjs-display-titles")?.textContent).toContain("Sign in");

    const guestBox = root.querySelector<HTMLDivElement>("#kjs-guest-box");
    expect(guestBox).not.toBeNull();
    expect(guestBox?.hidden).toBe(false);
    expect(guestBox?.textContent).toContain("Sign in to run job discovery");

    // Run controls and automation are hidden for guests.
    expect(root.querySelector<HTMLElement>("#kjs-run-card")?.hidden).toBe(true);
    expect(root.querySelector<HTMLElement>("#kjs-automation-card")?.hidden).toBe(true);

    // History is the default activity view; raw log tabs and log requests are hidden from guests.
    expect(root.querySelector("#kjs-tab-history")?.getAttribute("aria-selected")).toBe("true");
    expect(root.querySelector("#kjs-tab-scraper")).toBeNull();
    expect(root.querySelector("#kjs-tab-matcher")).toBeNull();
    expect(root.querySelector("#kjs-console-container")?.textContent).toContain("Run history is private");
    expect(root.querySelector("#kjs-log-line-count")?.textContent).toContain("Guest access");
    expect(calls.some((call) => call.url.includes("/api/scraper-logs") || call.url.includes("/api/matcher-logs"))).toBe(false);
    expect(root.textContent).not.toContain("main.py scrape");
    expect(root.textContent).not.toContain("Traceback");

    // No fake cron claims or schedule editor.
    expect(root.textContent).not.toContain("Cron Daemon Active");
    expect(root.textContent).not.toContain("Scheduled morning runs active");
    expect(root.querySelector("#kjs-cron-enabled")).toBeNull();
    expect(root.querySelector("#kjs-btn-save-schedule")).toBeNull();
  });

  it("hides raw log tabs and never fetches logs for non-admin users", async () => {
    localStorage.setItem("karriere_auth_token", "fake_candidate_token");
    // User id 1 must not be treated as admin when the role is candidate.
    const calls = setupFetch({ tier: "pro", role: "candidate", userId: 1 });

    await mountScraperView(root);

    const historyTab = root.querySelector<HTMLButtonElement>("#kjs-tab-history");
    expect(historyTab?.getAttribute("aria-selected")).toBe("true");
    expect(historyTab?.classList.contains("active")).toBe(true);
    expect(root.querySelector("#kjs-tab-scraper")).toBeNull();
    expect(root.querySelector("#kjs-tab-matcher")).toBeNull();
    expect(calls.some((call) => call.url.includes("/api/scraper-logs") || call.url.includes("/api/matcher-logs"))).toBe(false);

    const historyText = root.querySelector("#kjs-console-container")?.textContent || "";
    expect(historyText).toContain("Bauingenieur");
    expect(historyText).toContain("Completed");
    expect(historyText).toContain("Failed");
    expect(historyText).toContain("15 scraped · 12 approved");
    expect(historyText).toContain("The run stopped with an error (exit code 1).");
    expect(historyText).toContain("Started Nov 8");
    expect(historyText).toContain("Ended Nov 8");
  });

  it("lands admins on Run History and shows the log header timestamp after switching tabs", async () => {
    localStorage.setItem("karriere_auth_token", "fake_admin_token");
    const calls = setupFetch({ tier: "pro", role: "admin", userId: 2, updatedAt: "2026-12-26T10:00:00Z" });

    await mountScraperView(root);

    expect(root.querySelector("#kjs-tab-history")?.getAttribute("aria-selected")).toBe("true");
    expect(root.querySelector("#kjs-tab-scraper")).not.toBeNull();
    expect(root.querySelector("#kjs-tab-matcher")).not.toBeNull();
    expect(calls.some((call) => call.url.includes("/api/scraper-logs") || call.url.includes("/api/matcher-logs"))).toBe(false);

    root.querySelector<HTMLButtonElement>("#kjs-tab-scraper")!.click();
    await new Promise((resolve) => setTimeout(resolve, 15));

    expect(calls.some((call) => call.url.includes("/api/scraper-logs"))).toBe(true);
    const headerText = root.querySelector("#kjs-log-line-count")?.textContent || "";
    expect(headerText).toContain("Updated");
    expect(headerText).toMatch(/2026/);
  });

  it("renders real portal access, colored logs, history, and toggles run/stop actions", async () => {
    localStorage.setItem("karriere_auth_token", "fake_auth_token_123");
    const calls = setupFetch({ tier: "pro", role: "admin", userId: 2 });

    await mountScraperView(root);

    // Target context from the candidate profile.
    expect(root.querySelector("#kjs-display-discipline")?.textContent).toContain("Civil Engineer");
    expect(root.querySelector("#kjs-display-titles")?.textContent).toContain("Bauingenieur, Tragwerksplaner");

    // Portal cards use real source data: all + 10 portals.
    const cards = root.querySelectorAll<HTMLButtonElement>(".kjs-portal-card");
    expect(cards).toHaveLength(11);
    const freehireCard = Array.from(cards).find((card) => card.dataset.portal === "freehire");
    expect(freehireCard).toBeDefined();
    expect(freehireCard?.textContent).toContain("Freehire");
    expect(freehireCard?.textContent).toContain("5 jobs");
    const allCard = Array.from(cards).find((card) => card.dataset.portal === "all");
    expect(allCard?.textContent).toContain("9 portals");

    // Region-blocked portal stays visible but cannot be selected.
    const xingCard = Array.from(cards).find((card) => card.dataset.portal === "xing");
    expect(xingCard?.dataset.region).toBe("blocked");
    xingCard?.click();
    expect(xingCard?.classList.contains("active")).toBe(false);
    expect(root.querySelector("#kjs-message")?.textContent).toContain("not available for your target region");

    // Eligible portal selection stays quiet and syncs the mobile select.
    const baCard = Array.from(cards).find((card) => card.dataset.portal === "ba");
    baCard?.click();
    expect(baCard?.classList.contains("active")).toBe(true);
    expect(root.querySelector<HTMLSelectElement>("#kjs-portal-select")?.value).toBe("ba");

    // Three activity tabs for admins; Run History is active by default and no log fetch happens yet.
    expect(root.querySelector("#kjs-tab-cron")).toBeNull();
    expect(root.querySelector("#kjs-mode-manual")).toBeNull();
    expect(root.querySelector("#kjs-mode-cron")).toBeNull();
    expect(root.querySelectorAll(".kjs-tab-btn")).toHaveLength(3);
    expect(root.querySelector("#kjs-tab-history")?.getAttribute("aria-selected")).toBe("true");
    expect(root.querySelector("#kjs-tab-scraper")?.getAttribute("aria-selected")).toBe("false");
    expect(root.querySelector("#kjs-tab-matcher")?.getAttribute("aria-selected")).toBe("false");
    // No native title tooltips on log tabs; they overlap the history cards on hover.
    expect(root.querySelector("#kjs-tab-scraper")?.hasAttribute("title")).toBe(false);
    expect(root.querySelector("#kjs-tab-matcher")?.hasAttribute("title")).toBe(false);
    expect(calls.some((call) => call.url.includes("/api/scraper-logs") || call.url.includes("/api/matcher-logs"))).toBe(false);
    expect(root.querySelector("#kjs-console-container")?.textContent).toContain("Bauingenieur");
    expect(root.querySelector("#kjs-console-container")?.textContent).toContain("Completed");
    expect(root.querySelector("#kjs-console-container")?.textContent).toContain("15 scraped · 12 approved");
    expect(root.querySelector("#kjs-console-container")?.textContent).toContain("Ended");

    // Admin debug logs load only after choosing a log tab and show the file timestamp.
    root.querySelector<HTMLButtonElement>("#kjs-tab-scraper")!.click();
    await new Promise((resolve) => setTimeout(resolve, 15));
    expect(calls.some((call) => call.url.includes("/api/scraper-logs"))).toBe(true);
    expect(root.querySelectorAll("#kjs-log .kjs-log-line.success").length).toBeGreaterThan(0);
    expect(root.querySelector("#kjs-log-line-count")?.textContent).toContain("15 scraped, 12 approved");
    expect(root.querySelector("#kjs-log-line-count")?.textContent).toMatch(/Updated .*2026/);

    root.querySelector<HTMLButtonElement>("#kjs-tab-matcher")!.click();
    await new Promise((resolve) => setTimeout(resolve, 15));
    expect(calls.some((call) => call.url.includes("/api/matcher-logs"))).toBe(true);
    expect(root.querySelector("#kjs-console-container")?.textContent).toContain("AI matcher ready");

    // Last run summary comes from /api/scraper/runs.
    expect(root.querySelector("#kjs-last-run")?.textContent).toContain("Last run: LinkedIn");
    expect(root.querySelector("#kjs-last-run")?.textContent).toContain("15 scraped, 12 approved");

    // Automation card shows the server-reported schedule, not a fake editor.
    const automation = root.querySelector("#kjs-automation-card");
    expect(automation?.textContent).toContain("Server cron runs daily at 06:30 UTC.");
    expect(automation?.textContent).toContain("Server schedule: 06:30 UTC Daily");
    expect(automation?.textContent).toContain("Schedule active");
    expect(root.querySelector("#kjs-cron-enabled")).toBeNull();
    expect(root.querySelector("#kjs-btn-save-schedule")).toBeNull();

    // Start discovery sends the selected portal, lookback, and AI toggle.
    const autoMatch = root.querySelector<HTMLInputElement>("#kjs-auto-match");
    expect(autoMatch?.checked).toBe(true);
    autoMatch!.checked = false;

    root.querySelector<HTMLButtonElement>("#kjs-start")!.click();
    await new Promise((resolve) => setTimeout(resolve, 15));

    const runCall = calls.find((call) => call.url.includes("/api/run-scraper") && call.method === "POST");
    expect(runCall).toBeDefined();
    expect(runCall?.body).toEqual({ portal: "ba", days: 1, auto_match: false });
    expect(root.querySelector("#kjs-start")?.textContent).toContain("Stop Discovery");
    expect(root.querySelector("#kjs-start")?.classList.contains("danger")).toBe(true);

    // The same primary button stops the running scan.
    root.querySelector<HTMLButtonElement>("#kjs-start")!.click();
    await new Promise((resolve) => setTimeout(resolve, 15));
    expect(calls.some((call) => call.url.includes("/api/stop-scraper") && call.method === "POST")).toBe(true);
    expect(root.querySelector("#kjs-start")?.textContent).toContain("Run Discovery");
    expect(root.querySelector("#kjs-start")?.classList.contains("primary")).toBe(true);

    // AI match is a secondary toggle that also stops when running.
    root.querySelector<HTMLButtonElement>("#kjs-match")!.click();
    await new Promise((resolve) => setTimeout(resolve, 15));
    const matchCall = calls.find((call) => call.url.includes("/api/run-matcher") && call.method === "POST");
    expect(matchCall?.body).toEqual({ portal: "ba", max_age_days: 1 });
    expect(root.querySelector("#kjs-match")?.textContent).toContain("Stop AI Match");

    root.querySelector<HTMLButtonElement>("#kjs-match")!.click();
    await new Promise((resolve) => setTimeout(resolve, 15));
    expect(calls.some((call) => call.url.includes("/api/stop-matcher") && call.method === "POST")).toBe(true);
    expect(root.querySelector("#kjs-match")?.textContent).toContain("Match with AI");

    // History tab renders the run list.
    root.querySelector<HTMLButtonElement>("#kjs-tab-history")!.click();
    await new Promise((resolve) => setTimeout(resolve, 15));
    const historyText = root.querySelector("#kjs-console-container")?.textContent || "";
    expect(historyText).toContain("Bauingenieur");
    expect(historyText).toContain("Completed");
    expect(historyText).toContain("15 scraped · 12 approved");
  });

  it("locks PRO portals and long lookbacks for free users and shows inactive server status honestly", async () => {
    localStorage.setItem("karriere_auth_token", "fake_free_token");
    setupFetch({
      tier: "free",
      role: "candidate",
      userId: 2,
      serverCron: { active: false, system_time_utc: "", description: "" },
    });

    await mountScraperView(root);

    const cards = root.querySelectorAll<HTMLButtonElement>(".kjs-portal-card");
    const baCard = Array.from(cards).find((card) => card.dataset.portal === "ba");
    const linkedinCard = Array.from(cards).find((card) => card.dataset.portal === "linkedin");
    expect(baCard?.dataset.locked).toBe("true");
    expect(baCard?.textContent).toContain("PRO");
    expect(linkedinCard?.dataset.locked).toBeUndefined();

    baCard?.click();
    expect(document.querySelector("#kjc-upgrade-modal-overlay")).not.toBeNull();
    expect(root.querySelector("#kjs-message")?.textContent).toContain("PRO portal");
    expect(baCard?.classList.contains("active")).toBe(false);

    // 48h+ lookback stays locked for free users.
    const pill7d = root.querySelector<HTMLButtonElement>('.kjs-time-pill[data-days="7"]')!;
    pill7d.click();
    expect(pill7d.classList.contains("active")).toBe(false);
    expect(root.querySelector(".kjs-time-pill.active")?.getAttribute("data-days")).toBe("1");

    // Automation card reports the real inactive state from the API.
    const automation = root.querySelector("#kjs-automation-card");
    expect(automation?.textContent).toContain("Schedule inactive");
    expect(automation?.textContent).toContain("The server did not report an automated schedule.");
  });

  it("polls running state and offers stop without separate disabled buttons", async () => {
    localStorage.setItem("karriere_auth_token", "fake_auth_token_123");
    const calls = setupFetch({ tier: "pro", role: "admin", userId: 2, scraperRunning: true });

    await mountScraperView(root);
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(root.querySelector("#kjs-scraper-state")?.textContent).toContain("Running");
    expect(root.querySelector("#kjs-stop-scraper")).toBeNull();
    expect(root.querySelector("#kjs-stop-matcher")).toBeNull();
    expect(root.querySelector("#kjs-start")?.textContent).toContain("Stop Discovery");

    root.querySelector<HTMLButtonElement>("#kjs-start")!.click();
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(calls.some((call) => call.url.includes("/api/stop-scraper") && call.method === "POST")).toBe(true);
    expect(root.querySelector("#kjs-scraper-state")?.textContent).toContain("Idle");
    expect(root.querySelector("#kjs-start")?.textContent).toContain("Run Discovery");
  });

  it("keeps source, log, history, and automation failures visible", async () => {
    localStorage.setItem("karriere_auth_token", "fake_auth_token_123");
    setupFetch({
      tier: "pro",
      role: "admin",
      userId: 2,
      sourcesStatus: 500,
      runsStatus: 500,
      scheduleStatus: 500,
      scraperLogsStatus: 500,
    });

    await mountScraperView(root);

    const notice = root.querySelector<HTMLElement>("#kjs-run-notice");
    expect(notice?.hidden).toBe(false);
    expect(notice?.textContent).toContain("Portal details could not be loaded");

    // Run History is the default; its failure is shown first.
    expect(root.querySelector("#kjs-console-container")?.textContent).toContain("Could not load run history");
    expect(root.querySelector("#kjs-log-line-count")?.textContent).toContain("History unavailable");
    expect(root.querySelector("#kjs-last-run")?.textContent).toContain("Last run unavailable");
    expect(root.querySelector("#kjs-automation-card")?.textContent).toContain("Could not load automation status");
    expect(root.querySelector("#kjs-automation-card")?.textContent).toContain("Status unknown");

    // The admin-only scraper log tab still reports its own failure.
    root.querySelector<HTMLButtonElement>("#kjs-tab-scraper")!.click();
    await new Promise((resolve) => setTimeout(resolve, 15));
    expect(root.querySelector("#kjs-console-container")?.textContent).toContain("Could not load scraper logs");
    expect(root.querySelector("#kjs-log-line-count")?.textContent).toContain("Log unavailable");
  });
});
