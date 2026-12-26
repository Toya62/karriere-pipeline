// @vitest-environment jsdom
import { describe, it, expect, beforeEach, vi } from "vitest";
import { renderOverview, formatCandidateGreeting, mountOverviewView } from "./overviewView";
import { resolveDateRange } from "../../ui/dateRange";
import type { FunnelStatsResponse } from "../../api/types";

vi.mock("../../api/client", () => ({
  api: {
    funnelStats: vi.fn().mockResolvedValue({
      stages: {},
      conversions: {},
      weekly_activity: [],
      top_recommendations: [],
      counts: { total_jobs: 10, total_approved: 5, total_applied: 2 },
      ready_to_submit: [],
      ready_to_generate: [],
      portal_harvest: {},
    }),
    candidateProfile: vi.fn().mockResolvedValue({
      has_profile: true,
      personal_info: { name: "Toyanath Pandey" },
    }),
  },
}));

describe("overviewView", () => {
  beforeEach(() => {
    document.body.innerHTML = "";
  });

  it("formats candidate greeting by hour", () => {
    expect(formatCandidateGreeting("Toyanath Pandey", 9)).toBe("Good morning, Toyanath");
    expect(formatCandidateGreeting("Toyanath Pandey", 14)).toBe("Good afternoon, Toyanath");
    expect(formatCandidateGreeting("Toyanath Pandey", 20)).toBe("Good evening, Toyanath");
    expect(formatCandidateGreeting(undefined, 9)).toBe("Good morning");
    expect(formatCandidateGreeting("Your Name", 20)).toBe("Good evening");
  });

  it("renders 4 KPI scorecard blocks and priority actions", () => {
    const container = document.createElement("div");
    const stats: FunnelStatsResponse = {
      stages: { draft: 0, applied: 42, screening: 0, interview: 2, offer: 1, rejected: 5, total: 50 },
      conversions: { applied_to_interview: 0.1, interview_to_offer: 0.5 },
      weekly_activity: [],
      top_recommendations: [],
      counts: {
        total_jobs: 1200,
        pending_evaluations: 10,
        total_evaluated: 1190,
        total_approved: 85,
        total_applied: 42,
        ready_to_submit_count: 3,
        uncompiled_approved_count: 5,
      },
      ready_to_submit: [
        { company: "Siemens", position: "C++ Dev", job_url: "https://siemens.com", status: "Prepared", date_applied: "2026-11-01", cv_pdf_path: "", cover_pdf_path: "" },
      ],
      ready_to_generate: [
        { id: 1, company: "Bosch", title: "Python Dev", location: "Stuttgart", score: 91, archetype: "python_systems", matched_skills: "Python", gaps: "", url: "https://bosch.com", scraped_at: "2026-11-10" },
      ],
      portal_harvest: {},
    };

    const range = resolveDateRange("7d");
    renderOverview(container, stats, range);

    // KPI cards
    const kpiCards = container.querySelectorAll(".kjc-kpi-card");
    expect(kpiCards.length).toBe(4);
    expect(container.textContent).toContain("1,200");
    expect(container.textContent).toContain("85");
    expect(container.textContent).toContain("42");

    // Priority actions
    expect(container.textContent).toContain("Siemens");
    expect(container.textContent).toContain("C++ Dev");

    // Funnel strip
    expect(container.querySelector(".kjc-funnel-strip")).not.toBeNull();
  });

  it("renders Submit and Review buttons with deep-link data attributes", () => {
    const container = document.createElement("div");
    const stats: FunnelStatsResponse = {
      stages: { draft: 0, applied: 42, screening: 0, interview: 2, offer: 1, rejected: 5, total: 50 },
      conversions: { applied_to_interview: 0.1, interview_to_offer: 0.5 },
      weekly_activity: [],
      top_recommendations: [],
      counts: {
        total_jobs: 10,
        pending_evaluations: 0,
        total_evaluated: 10,
        total_approved: 1,
        total_applied: 1,
        ready_to_submit_count: 1,
        uncompiled_approved_count: 1,
      },
      ready_to_submit: [
        { id: 42, company: "BMW", position: "Robotics Dev", job_url: "https://bmw.com", status: "Prepared", date_applied: "2026-11-01", cv_pdf_path: "", cover_pdf_path: "" },
      ],
      ready_to_generate: [
        { id: 99, company: "Audi", title: "C++ Dev", location: "Ingolstadt", score: 95, archetype: "cpp_integration", matched_skills: "C++", gaps: "", url: "https://audi.com", scraped_at: "2026-11-10" },
      ],
      portal_harvest: {},
    };

    const range = resolveDateRange("7d");
    renderOverview(container, stats, range);

    const submitBtn = container.querySelector<HTMLButtonElement>(".kjc-overview-submit-btn");
    expect(submitBtn).not.toBeNull();
    expect(submitBtn?.textContent?.trim()).toBe("Review ↗");
    expect(submitBtn?.dataset.id).toBe("42");
    expect(submitBtn?.dataset.company).toBe("BMW");

    const reviewBtn = container.querySelector<HTMLButtonElement>(".kjc-overview-review-btn");
    expect(reviewBtn).not.toBeNull();
    expect(reviewBtn?.dataset.query).toBe("C++ Dev");
  });

  it("renders active pipeline badge with semantic status pulse and bento grid", async () => {
    const root = document.createElement("div");
    await mountOverviewView(root);
    const pulse = root.querySelector(".kjc-health-pill .kjc-pulse-ring");
    expect(pulse).not.toBeNull();
    const bento = root.querySelector(".kjc-kpi-bento");
    expect(bento).not.toBeNull();
  });

  it("bug #2: windowed range shows the all-time total and the updated time", () => {
    const container = document.createElement("div");
    const stats: FunnelStatsResponse = {
      computed_at: "2026-11-23T19:00:00+00:00",
      stages: { draft: 0, applied: 42, screening: 0, interview: 2, offer: 1, rejected: 5, total: 50 },
      conversions: { applied_to_interview: 0.1, interview_to_offer: 0.5 },
      weekly_activity: [],
      top_recommendations: [],
      counts: {
        total_jobs: 3486,
        total_jobs_all_time: 8163,
        pending_evaluations: 10,
        total_evaluated: 1190,
        total_approved: 85,
        total_applied: 42,
        ready_to_submit_count: 3,
        uncompiled_approved_count: 5,
      },
      ready_to_submit: [],
      ready_to_generate: [],
      portal_harvest: {},
    };

    const range = resolveDateRange("30d");
    renderOverview(container, stats, range);

    // The windowed figure is shown next to its all-time twin from the same
    // snapshot, so 30-day can never read as larger than all-time.
    expect(container.textContent).toContain("3,486");
    expect(container.textContent).toContain("8,163 all time");
    expect(container.textContent).toContain("Updated");
  });

  it("bug #2: all-time range keeps the plain sub-label and no stale timestamp", () => {
    const container = document.createElement("div");
    const stats: FunnelStatsResponse = {
      stages: { draft: 0, applied: 42, screening: 0, interview: 2, offer: 1, rejected: 5, total: 50 },
      conversions: { applied_to_interview: 0.1, interview_to_offer: 0.5 },
      weekly_activity: [],
      top_recommendations: [],
      counts: {
        total_jobs: 8163,
        total_jobs_all_time: 8163,
        pending_evaluations: 10,
        total_evaluated: 1190,
        total_approved: 85,
        total_applied: 42,
        ready_to_submit_count: 3,
        uncompiled_approved_count: 5,
      },
      ready_to_submit: [],
      ready_to_generate: [],
      portal_harvest: {},
    };

    const range = resolveDateRange("all");
    renderOverview(container, stats, range);

    expect(container.textContent).toContain("Total roles in database");
    expect(container.textContent).not.toContain("all time");
    expect(container.textContent).not.toContain("Updated");
  });

  it("renders a pipeline stage breakdown from real tracker stages", () => {
    const container = document.createElement("div");
    const stats: FunnelStatsResponse = {
      stages: { draft: 1, applied: 12, screening: 4, interview: 3, offer: 1, rejected: 2, total: 23 },
      conversions: { applied_to_interview: 0.1, interview_to_offer: 0.5 },
      weekly_activity: [],
      top_recommendations: [],
      counts: {
        total_jobs: 10,
        pending_evaluations: 0,
        total_evaluated: 10,
        total_approved: 5,
        total_applied: 12,
        ready_to_submit_count: 1,
        uncompiled_approved_count: 1,
      },
      ready_to_submit: [],
      ready_to_generate: [],
      portal_harvest: {},
    };

    renderOverview(container, stats, resolveDateRange("7d"));

    const card = container.querySelector(".kjc-dash-stages");
    expect(card).not.toBeNull();
    expect(card?.textContent).toContain("Pipeline stages");
    const rows = container.querySelectorAll(".kjc-stage-row");
    expect(rows.length).toBe(5);
    expect(container.querySelector('[data-stage="applied"] .kjc-stage-count')?.textContent).toBe("12");
    expect(container.querySelector('[data-stage="interview"] .kjc-stage-count')?.textContent).toBe("3");
    expect(container.querySelector('[data-stage="offer"] .kjc-stage-count')?.textContent).toBe("1");
    expect(container.querySelector('[data-stage="rejected"] .kjc-stage-count')?.textContent).toBe("2");
    expect(container.querySelector<HTMLElement>('[data-stage="applied"] .kjc-stage-bar')?.style.width).toBe("100%");
    expect(container.textContent).toContain("22 records across tracked stages");
  });

  it("keeps the stage breakdown zero-safe when no applications are tracked", () => {
    const container = document.createElement("div");
    const stats: FunnelStatsResponse = {
      stages: { draft: 0, applied: 0, screening: 0, interview: 0, offer: 0, rejected: 0, total: 0 },
      conversions: { applied_to_interview: 0, interview_to_offer: 0 },
      weekly_activity: [],
      top_recommendations: [],
      counts: {
        total_jobs: 0,
        pending_evaluations: 0,
        total_evaluated: 0,
        total_approved: 0,
        total_applied: 0,
        ready_to_submit_count: 0,
        uncompiled_approved_count: 0,
      },
      ready_to_submit: [],
      ready_to_generate: [],
      portal_harvest: {},
    };

    renderOverview(container, stats, resolveDateRange("all"));

    expect(container.querySelectorAll(".kjc-stage-row").length).toBe(5);
    expect(container.querySelector<HTMLElement>('[data-stage="applied"] .kjc-stage-bar')?.style.width).toBe("0%");
    expect(container.textContent).toContain("No tracked application records yet.");
  });

  it("scales funnel bars on a common base so later stages never look wider", () => {
    const container = document.createElement("div");
    const stats: FunnelStatsResponse = {
      stages: { draft: 0, applied: 18, screening: 6, interview: 3, offer: 1, rejected: 9, total: 37 },
      conversions: { applied_to_interview: 0.1, interview_to_offer: 0.5 },
      weekly_activity: [],
      top_recommendations: [],
      counts: {
        total_jobs: 342,
        pending_evaluations: 0,
        total_evaluated: 342,
        total_approved: 74,
        total_applied: 18,
        ready_to_submit_count: 3,
        uncompiled_approved_count: 1,
      },
      ready_to_submit: [],
      ready_to_generate: [],
      portal_harvest: {},
    };

    renderOverview(container, stats, resolveDateRange("30d"));

    const widths = Array.from(
      container.querySelectorAll<HTMLElement>(".kjc-funnel-step .kjc-funnel-bar span")
    ).map((bar) => bar.style.width);
    // 74/342 = 22% and 18/342 = 5%. The applied bar must not use 18/74 = 24%.
    expect(widths).toEqual(["100%", "22%", "5%"]);
  });

  it("uses one Review button per high-match row without nesting controls", () => {
    const container = document.createElement("div");
    const stats: FunnelStatsResponse = {
      stages: { draft: 0, applied: 0, screening: 0, interview: 0, offer: 0, rejected: 0, total: 0 },
      conversions: { applied_to_interview: 0, interview_to_offer: 0 },
      weekly_activity: [],
      top_recommendations: [],
      counts: {
        total_jobs: 10,
        pending_evaluations: 0,
        total_evaluated: 10,
        total_approved: 2,
        total_applied: 0,
        ready_to_submit_count: 0,
        uncompiled_approved_count: 2,
      },
      ready_to_submit: [],
      ready_to_generate: [
        { id: 7, company: "Bosch", title: "C++ Dev", location: "Stuttgart", score: 91, archetype: "cpp", matched_skills: "C++", gaps: "", url: "https://bosch.com", scraped_at: "2026-11-10" },
      ],
      portal_harvest: {},
    };

    renderOverview(container, stats, resolveDateRange("7d"));

    const row = container.querySelector<HTMLElement>(".kjc-dash-match-row");
    expect(row).not.toBeNull();
    expect(row?.getAttribute("role")).toBeNull();
    expect(row?.getAttribute("tabindex")).toBeNull();
    const controls = Array.from(row!.querySelectorAll<HTMLElement>("button, a, [role='button'], [tabindex]"));
    expect(controls.length).toBe(1);
    expect(controls[0].classList.contains("kjc-overview-review-btn")).toBe(true);
    expect(controls[0].getAttribute("aria-label")).toBe("Review C++ Dev");
  });

  it("makes KPI cards buttons that navigate to the right workspace and filters", () => {
    window.history.replaceState(null, "", "/app/");
    const container = document.createElement("div");
    const stats: FunnelStatsResponse = {
      stages: { draft: 0, applied: 4, screening: 0, interview: 0, offer: 0, rejected: 0, total: 4 },
      conversions: { applied_to_interview: 0, interview_to_offer: 0 },
      weekly_activity: [],
      top_recommendations: [],
      counts: {
        total_jobs: 20,
        pending_evaluations: 0,
        total_evaluated: 20,
        total_approved: 8,
        total_applied: 4,
        ready_to_submit_count: 2,
        uncompiled_approved_count: 1,
      },
      ready_to_submit: [],
      ready_to_generate: [],
      portal_harvest: {},
    };

    renderOverview(container, stats, resolveDateRange("7d"));

    const kpis = container.querySelectorAll<HTMLButtonElement>("button.kjc-kpi-card");
    expect(kpis.length).toBe(4);

    const events: Array<{ view?: string }> = [];
    const onPop = (e: Event) => events.push((e as PopStateEvent).state as { view?: string });
    window.addEventListener("popstate", onPop);
    try {
      kpis[2].click();
      expect(events[0]?.view).toBe("applications");
      let url = new URL(window.location.href);
      expect(url.searchParams.get("view")).toBe("applications");
      expect(url.searchParams.get("status")).toBe("prepared");
      expect(url.searchParams.get("date")).toBe("all");

      kpis[0].click();
      expect(events[1]?.view).toBe("opportunities");
      url = new URL(window.location.href);
      expect(url.searchParams.get("view")).toBe("opportunities");
      expect(url.searchParams.get("status")).toBeNull();
    } finally {
      window.removeEventListener("popstate", onPop);
    }
  });

  it("hides the quick-start banner for active users and shows it for new users", async () => {
    const root = document.createElement("div");
    document.body.appendChild(root);
    localStorage.removeItem("kjc_hero_dismissed");

    const cleanup = await mountOverviewView(root);
    expect(root.querySelector("#kjc-hero-slot")?.innerHTML.trim()).toBe("");
    expect(root.querySelector("#kjc-health-label")?.textContent).toBe("Pipeline active");
    cleanup();

    const { api } = await import("../../api/client");
    (api.funnelStats as any).mockResolvedValueOnce({
      stages: { draft: 0, applied: 0, screening: 0, interview: 0, offer: 0, rejected: 0, total: 0 },
      conversions: { applied_to_interview: 0, interview_to_offer: 0 },
      weekly_activity: [],
      top_recommendations: [],
      counts: { total_jobs: 0, total_approved: 0, total_applied: 0, pending_evaluations: 0, total_evaluated: 0, ready_to_submit_count: 0, uncompiled_approved_count: 0 },
      ready_to_submit: [],
      ready_to_generate: [],
      portal_harvest: {},
    });
    (api.candidateProfile as any).mockResolvedValueOnce({ has_profile: false, personal_info: { name: "New User" } });

    const cleanup2 = await mountOverviewView(root);
    expect(root.querySelector("#kjc-hero-slot")?.textContent).toContain("Start with your CV");
    expect(root.querySelector("#kjc-health-label")?.textContent).toBe("No roles yet");
    expect(root.querySelector("#kjc-health-pill")?.classList.contains("kjc-health-pill--idle")).toBe(true);
    cleanup2();
    root.remove();
  });
});
