// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from "vitest";
import {
  mountSystemView,
  getSystemSubTab,
  formatLastScraped,
  sourceInitials,
  summarizeSources,
  filterSources,
  type SystemSource,
} from "./systemView";

vi.mock("../scraper/scraperView", () => ({
  mountScraperView: vi.fn().mockImplementation((el: HTMLElement) => {
    el.innerHTML = `<div class="mock-scraper">Scraper View Mounted</div>`;
    return Promise.resolve();
  }),
}));

vi.mock("../profile/profileView", () => ({
  mountProfileView: vi.fn().mockImplementation((el: HTMLElement) => {
    el.innerHTML = `<div class="mock-profile">Profile View Mounted</div>`;
    return Promise.resolve();
  }),
}));

vi.mock("../../api/client", () => ({
  api: {
    auth: {
      me: vi.fn().mockResolvedValue({
        user: { id: 1, email: "admin@example.com", is_admin: true, role: "admin" },
      }),
    },
    health: vi.fn().mockResolvedValue({
      status: "ok",
      database: {
        type: "sqlite",
        connected: true,
        jobs_count: 8163,
        applications_count: 38,
        prepared_count: 5,
        applied_count: 24,
        interview_count: 4,
        pending_evaluations: 12,
      },
    }),
    scraperSources: vi.fn().mockResolvedValue({
      sources: [
        { id: "ba", name: "Bundesagentur für Arbeit (BA)", type: "API / Scraper", status: "Active", eligible: true, jobs_count: 100, last_scraped_at: "2026-11-13" },
        { id: "linkedin", name: "LinkedIn Jobs", type: "Headless Session", status: "Active", eligible: true, jobs_count: 500, last_scraped_at: "2026-11-13" },
      ],
    }),
  },
}));

const sampleSources: SystemSource[] = [
  { id: "linkedin", name: "LinkedIn Jobs", type: "Headless Session", status: "Active", eligible: true, jobs_count: 500, last_scraped_at: "2026-12-22T10:00:00Z" },
  { id: "ba", name: "Bundesagentur für Arbeit (BA)", type: "API / Scraper", status: "Active", eligible: true, jobs_count: 100, last_scraped_at: null },
  { id: "personio", name: "Personio", type: "ATS", status: "PRO", eligible: false, jobs_count: 220, last_scraped_at: "2026-12-20T08:00:00Z" },
];

describe("system helpers", () => {
  it("builds compact portal initials", () => {
    expect(sourceInitials("Bundesagentur für Arbeit (BA)")).toBe("BA");
    expect(sourceInitials("LinkedIn Jobs")).toBe("LJ");
    expect(sourceInitials("StepStone")).toBe("ST");
    expect(sourceInitials("")).toBe("?");
  });

  it("formats last scraped times in plain language", () => {
    const now = new Date("2026-12-22T12:00:00Z");
    expect(formatLastScraped(null, now)).toBe("Never");
    expect(formatLastScraped("", now)).toBe("Never");
    expect(formatLastScraped("2026-12-22T11:59:40Z", now)).toBe("Just now");
    expect(formatLastScraped("2026-12-22T11:30:00Z", now)).toBe("30m ago");
    expect(formatLastScraped("2026-12-22T08:00:00Z", now)).toBe("4h ago");
    expect(formatLastScraped("2026-12-20T12:00:00Z", now)).toBe("2d ago");
    expect(formatLastScraped("2026-12-01T12:00:00Z", now)).toBe("1 Dec 2026");
    expect(formatLastScraped("not a date", now)).toBe("not a date");
  });

  it("summarizes portals, jobs, active and restricted counts", () => {
    expect(summarizeSources(sampleSources)).toEqual({ portals: 3, totalJobs: 820, active: 2, restricted: 1 });
    expect(summarizeSources([])).toEqual({ portals: 0, totalJobs: 0, active: 0, restricted: 0 });
  });

  it("filters sources by query and access state", () => {
    expect(filterSources(sampleSources, "linked", "all").map((s) => s.id)).toEqual(["linkedin"]);
    expect(filterSources(sampleSources, "ats", "all").map((s) => s.id)).toEqual(["personio"]);
    expect(filterSources(sampleSources, "", "restricted").map((s) => s.id)).toEqual(["personio"]);
    expect(filterSources(sampleSources, "", "active").map((s) => s.id)).toEqual(["linkedin", "ba"]);
  });
});

describe("systemView", () => {
  beforeEach(() => {
    document.body.innerHTML = "";
    window.history.replaceState(null, "", "/?view=system");
  });

  it("resolves default sub-tab to 'runs'", () => {
    expect(getSystemSubTab()).toBe("runs");
  });

  it("mounts segmented sub-tabs and renders scraper view by default for admin", async () => {
    const root = document.createElement("div");
    document.body.appendChild(root);

    await mountSystemView(root);

    const tabs = root.querySelectorAll(".kjc-segment-btn");
    expect(tabs.length).toBe(2);

    // Initial runs tab should mount mock scraper view
    expect(root.querySelector(".mock-scraper")).not.toBeNull();
  });

  it("shows system health cards from /api/health", async () => {
    const root = document.createElement("div");
    document.body.appendChild(root);

    await mountSystemView(root);

    await vi.waitFor(() => {
      const healthText = root.querySelector(".kjc-system-health")?.textContent || "";
      expect(healthText).toContain("Connected");
    });
    const healthText = root.querySelector(".kjc-system-health")?.textContent || "";
    expect(healthText).toContain("SQLITE");
    expect(healthText).toContain("8,163");
    expect(healthText).toContain("38");
    expect(healthText).toContain("24 marked applied");
    expect(healthText).toContain("12");
    expect(root.querySelectorAll(".kjc-sys-health-card").length).toBe(4);
  });

  it("keeps runs usable and shows a visible error when health fails, then retries", async () => {
    const { api } = await import("../../api/client");
    vi.mocked(api.health).mockRejectedValueOnce(new Error("Database unreachable"));
    const root = document.createElement("div");
    document.body.appendChild(root);

    await mountSystemView(root);

    await vi.waitFor(() => {
      expect(root.querySelector(".kjc-system-health")?.textContent).toContain("Could not load system health");
    });
    expect(root.querySelector(".kjc-system-health")?.textContent).toContain("Database unreachable");
    expect(root.querySelector(".mock-scraper")).not.toBeNull();

    root.querySelector<HTMLButtonElement>("#kjc-health-retry")?.click();
    await vi.waitFor(() => {
      expect(root.querySelector(".kjc-system-health")?.textContent).toContain("Connected");
    });
  });

  it("handles a health response with missing fields without claiming the database is offline", async () => {
    const { api } = await import("../../api/client");
    vi.mocked(api.health).mockResolvedValueOnce({ status: "ok" } as any);
    const root = document.createElement("div");
    document.body.appendChild(root);

    await mountSystemView(root);

    await vi.waitFor(() => {
      expect(root.querySelector(".kjc-system-health")?.textContent).toContain("Unknown");
    });
    const healthText = root.querySelector(".kjc-system-health")?.textContent || "";
    expect(healthText).not.toContain("Offline");
    expect(healthText).toContain("—");
  });

  it("restricts access for non-admin users with Admin Operations Only message", async () => {
    const { api } = await import("../../api/client");
    vi.mocked(api.auth.me).mockResolvedValueOnce({
      user: { id: 2, email: "user@example.com", is_admin: false, role: "user" },
    } as any);

    const root = document.createElement("div");
    document.body.appendChild(root);

    await mountSystemView(root);

    expect(root.textContent).toContain("Admin Operations Only");
    expect(root.querySelector("#kjc-system-back-btn")).not.toBeNull();
  });

  it("cleanly forwards profile sub-tab to dedicated profile view", async () => {
    window.history.replaceState(null, "", "/?view=system&sub=profile");
    const root = document.createElement("div");
    document.body.appendChild(root);

    await mountSystemView(root);

    expect(root.querySelector(".mock-profile")).not.toBeNull();
    const url = new URL(window.location.href);
    expect(url.searchParams.get("view")).toBe("profile");
    expect(url.searchParams.get("sub")).toBeNull();
  });

  it("switches to sources tab and shows configured ingestion portals", async () => {
    const root = document.createElement("div");
    document.body.appendChild(root);

    await mountSystemView(root);

    const sourcesTabBtn = root.querySelector<HTMLButtonElement>("[data-sub='sources']")!;
    sourcesTabBtn.click();

    await vi.waitFor(() => {
      expect(root.querySelector(".kjc-sources-panel")).not.toBeNull();
      expect(root.textContent).toContain("Bundesagentur für Arbeit");
      expect(root.textContent).toContain("LinkedIn");
    });
  });

  it("shows source stats, search, and access filters on the sources tab", async () => {
    const { api } = await import("../../api/client");
    vi.mocked(api.scraperSources).mockResolvedValueOnce({ sources: sampleSources } as any);
    const root = document.createElement("div");
    document.body.appendChild(root);

    await mountSystemView(root);
    root.querySelector<HTMLButtonElement>("[data-sub='sources']")?.click();

    await vi.waitFor(() => {
      expect(root.querySelector("#kjc-source-stats")?.textContent).toContain("820");
    });
    const statsText = root.querySelector("#kjc-source-stats")?.textContent || "";
    expect(statsText).toContain("3");
    expect(statsText).toContain("Restricted");
    expect(root.querySelector("#kjc-sources-count")?.textContent).toContain("3 portals");

    const search = root.querySelector<HTMLInputElement>("#kjc-source-search")!;
    search.value = "linkedin";
    search.dispatchEvent(new Event("input"));
    let gridText = root.querySelector("#kjc-sources-grid")?.textContent || "";
    expect(gridText).toContain("LinkedIn Jobs");
    expect(gridText).not.toContain("Personio");
    expect(root.querySelector("#kjc-sources-count")?.textContent).toContain("Showing 1 of 3 portals");

    search.value = "";
    search.dispatchEvent(new Event("input"));
    root.querySelector<HTMLButtonElement>("[data-source-filter='restricted']")?.click();
    gridText = root.querySelector("#kjc-sources-grid")?.textContent || "";
    expect(gridText).toContain("Personio");
    expect(gridText).not.toContain("LinkedIn Jobs");

    root.querySelector<HTMLButtonElement>("[data-source-filter='active']")?.click();
    gridText = root.querySelector("#kjc-sources-grid")?.textContent || "";
    expect(gridText).toContain("LinkedIn Jobs");
    expect(gridText).not.toContain("Personio");
  });

  it("shows a visible error when portal sources fail to load", async () => {
    const { api } = await import("../../api/client");
    vi.mocked(api.scraperSources).mockRejectedValueOnce(new Error("Sources service down"));
    const root = document.createElement("div");
    document.body.appendChild(root);

    await mountSystemView(root);
    root.querySelector<HTMLButtonElement>("[data-sub='sources']")?.click();

    await vi.waitFor(() => {
      expect(root.querySelector("#kjc-sources-grid")?.textContent).toContain("Could not load portal sources");
    });
    expect(root.querySelector("#kjc-sources-grid")?.textContent).toContain("Sources service down");
    expect(root.querySelector("#kjc-sources-retry")).not.toBeNull();
  });
});
