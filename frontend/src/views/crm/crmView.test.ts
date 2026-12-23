// @vitest-environment jsdom
import { describe, it, expect, beforeEach, vi } from "vitest";
import { mountCrmView, DEFAULT_CRM_STATE, tallyStages, statusToneClass } from "./crmView";

// Mock API
vi.mock("../../api/client", () => ({
  getAuthToken: vi.fn().mockReturnValue("test-token"),
  api: {
    tracker: vi.fn().mockImplementation(() => Promise.resolve([
      {
        company: "Siemens",
        position: "Embedded C++ Developer",
        job_url: "https://siemens.com/jobs/1",
        status: "Applied",
        date_applied: "2026-11-10",
        source: "AI Generated",
        cv_pdf_path: "",
        cover_pdf_path: "",
        notes: "",
        updated_at: "2026-11-10",
      },
    ])),
    updateApplication: vi.fn().mockResolvedValue({ success: true }),
    deleteApplication: vi.fn().mockResolvedValue({ success: true }),
  },
}));

describe("crmView workspace mounting & date controls", () => {
  let root: HTMLElement;

  beforeEach(() => {
    root = document.createElement("div");
    document.body.appendChild(root);
    // Bug #3 test isolation: the Kanban test switches the persisted view
    // mode to "board"; later mounts must start in Table view again.
    window.localStorage.removeItem("kjc_crm_view_mode");
  });

  it("mounts Table and Kanban view toggles and unified date control", async () => {
    await mountCrmView(root, { ...DEFAULT_CRM_STATE, date: "7d" });

    const toggleTable = root.querySelector("#kjc-toggle-table");
    const toggleBoard = root.querySelector("#kjc-toggle-board");
    expect(toggleTable).not.toBeNull();
    expect(toggleBoard).not.toBeNull();

    const dateContainer = root.querySelector("#kjc-crm-date-container");
    expect(dateContainer).not.toBeNull();
    const dateBtn = dateContainer?.querySelector(".kjc-date-btn");
    expect(dateBtn).not.toBeNull();
  });

  it("toggles between table view and board view", async () => {
    await mountCrmView(root, { ...DEFAULT_CRM_STATE });

    const toggleBoard = root.querySelector<HTMLButtonElement>("#kjc-toggle-board");
    const toggleTable = root.querySelector<HTMLButtonElement>("#kjc-toggle-table");
    const gridEl = root.querySelector<HTMLDivElement>("#kjc-grid");
    const boardEl = root.querySelector<HTMLDivElement>("#kjc-board");

    expect(gridEl?.classList.contains("hidden")).toBe(false);
    expect(boardEl?.classList.contains("hidden")).toBe(true);

    toggleBoard?.click();
    expect(gridEl?.classList.contains("hidden")).toBe(true);
    expect(boardEl?.classList.contains("hidden")).toBe(false);

    toggleTable?.click();
    expect(gridEl?.classList.contains("hidden")).toBe(false);
    expect(boardEl?.classList.contains("hidden")).toBe(true);
  });

  it("resets filters and re-renders date control on clear all", async () => {
    await mountCrmView(root, { ...DEFAULT_CRM_STATE, date: "30d" });

    const dateContainer = root.querySelector("#kjc-crm-date-container");
    const clearBtn = root.querySelector<HTMLButtonElement>("#kjc-clear");
    expect(clearBtn).not.toBeNull();

    clearBtn?.click();
    const refreshedBtn = dateContainer?.querySelector(".kjc-date-btn");
    expect(refreshedBtn).not.toBeNull();
  });

  it("handles smooth application deletion with modal confirmation", async () => {
    const { api } = await import("../../api/client");
    await mountCrmView(root, { ...DEFAULT_CRM_STATE, date: "all" });

    const deleteBtn = root.querySelector<HTMLButtonElement>(".kjc-file-delete");
    expect(deleteBtn).not.toBeNull();

    deleteBtn?.click();

    // Verify modal overlay appeared
    const modal = document.querySelector(".kjc-modal-overlay");
    expect(modal).not.toBeNull();
    expect(modal?.textContent).toContain("Delete Application");

    // Click confirm in modal
    const confirmBtn = modal?.querySelector<HTMLButtonElement>(".kjc-danger-btn");
    expect(confirmBtn).not.toBeNull();
    confirmBtn?.click();

    await vi.waitFor(() => {
      expect(api.deleteApplication).toHaveBeenCalled();
    });
  });

  it("preserves table scroll position after deleting an application", async () => {
    const { api } = await import("../../api/client");
    const many = Array.from({ length: 40 }, (_, i) => ({
      id: i + 1,
      company: `Co${i}`,
      position: `Engineer ${i}`,
      status: "Applied",
      date_applied: "2026-11-30",
      job_url: `https://example.com/${i}`,
    }));
    vi.mocked(api.tracker).mockResolvedValueOnce(many as any);

    await mountCrmView(root, { ...DEFAULT_CRM_STATE, date: "all" });
    const viewport = root.querySelector<HTMLDivElement>(".kjc-viewport")!;
    viewport.scrollTop = 600;
    viewport.dispatchEvent(new Event("scroll"));

    const deleteBtn = root.querySelector<HTMLButtonElement>(".kjc-file-delete");
    deleteBtn?.click();
    const confirmBtn = document.querySelector<HTMLButtonElement>(".kjc-modal-overlay .kjc-danger-btn");
    confirmBtn?.click();

    await vi.waitFor(() => {
      expect(api.deleteApplication).toHaveBeenCalled();
    });
    expect(viewport.scrollTop).toBe(600);
  });

  it("moves the stage from the table select and persists it via PATCH (bug #6)", async () => {
    const { api } = await import("../../api/client");
    await mountCrmView(root, { ...DEFAULT_CRM_STATE, date: "all" });

    const statusSelect = root.querySelector<HTMLSelectElement>(".kjc-status-select");
    expect(statusSelect).not.toBeNull();
    expect(statusSelect?.value).toBe("Applied");

    statusSelect!.value = "Interview";
    statusSelect!.dispatchEvent(new Event("change"));

    await vi.waitFor(() => {
      expect(api.updateApplication).toHaveBeenCalledWith(
        expect.objectContaining({ company: "Siemens", position: "Embedded C++ Developer", status: "Interview" }),
      );
    });
    // After the optimistic repaint the rebuilt select shows the new stage.
    await vi.waitFor(() => {
      expect(root.querySelector<HTMLSelectElement>(".kjc-status-select")?.value).toBe("Interview");
    });
  });

  it("rolls the table stage select back and shows an error when the PATCH fails (bug #6)", async () => {
    const { api } = await import("../../api/client");
    const { _resetToastsForTest } = await import("../../ui/toast");
    _resetToastsForTest();
    (api.updateApplication as any).mockRejectedValueOnce(new Error("Network error"));
    await mountCrmView(root, { ...DEFAULT_CRM_STATE, date: "all" });

    const statusSelect = root.querySelector<HTMLSelectElement>(".kjc-status-select");
    expect(statusSelect?.value).toBe("Applied");
    statusSelect!.value = "Interview";
    statusSelect!.dispatchEvent(new Event("change"));

    await vi.waitFor(() => {
      expect(root.querySelector<HTMLSelectElement>(".kjc-status-select")?.value).toBe("Applied");
    });
    expect(document.getElementById("kjc-toast-zone")?.textContent).toContain("Couldn't move");
  });

  it("reveals the remaining Kanban cards with Show more (bug #3)", async () => {
    const { api } = await import("../../api/client");
    const records = Array.from({ length: 45 }, (_, i) => ({
      company: `Co ${i}`,
      position: `Role ${i}`,
      job_url: `https://example.com/jobs/${i}`,
      status: "Applied",
      date_applied: "2026-11-10",
      source: "AI Generated",
      cv_pdf_path: "",
      cover_pdf_path: "",
      notes: "",
      updated_at: "2026-11-10",
    }));
    (api.tracker as any).mockResolvedValueOnce(records);
    await mountCrmView(root, { ...DEFAULT_CRM_STATE, date: "all" });

    root.querySelector<HTMLButtonElement>("#kjc-toggle-board")?.click();

    const board = root.querySelector("#kjc-board");
    expect(board?.querySelectorAll(".kjc-kanban-card").length).toBe(40);
    const moreBtn = board?.querySelector<HTMLButtonElement>(".kjc-kanban-more");
    expect(moreBtn).not.toBeNull();
    expect(moreBtn?.textContent).toContain("5 remaining of 45");

    moreBtn?.click();
    expect(board?.querySelectorAll(".kjc-kanban-card").length).toBe(45);
    expect(board?.querySelector(".kjc-kanban-more")).toBeNull();
  });

  it("names the Applications count as matching vs total when filters are active (bug #3)", async () => {
    await mountCrmView(root, { ...DEFAULT_CRM_STATE, date: "all", loc: "NonexistentCity" });
    expect(root.querySelector("#kjc-counts")?.textContent).toBe("Showing 0 matching of 1 applications");
  });

  it("renders active filter chips and names active filter in empty state", async () => {
    await mountCrmView(root, { ...DEFAULT_CRM_STATE, loc: "NonexistentCity" });

    // Empty state names the filter
    const emptyState = root.querySelector(".kjc-empty-state");
    expect(emptyState).not.toBeNull();
    expect(emptyState?.textContent).toContain("NonexistentCity");

    // Filter chip is rendered
    const chipsContainer = root.querySelector("#kjc-crm-active-chips");
    expect(chipsContainer).not.toBeNull();
    expect(chipsContainer?.textContent).toContain("Location: NonexistentCity");

    // Clicking chip remove button clears the filter
    const removeBtn = chipsContainer?.querySelector<HTMLButtonElement>("button[data-chip-idx]");
    expect(removeBtn).not.toBeNull();
    removeBtn?.click();

    expect(root.querySelector<HTMLInputElement>("#kjc-loc")?.value).toBe("");
  });
});

describe("CRM stage summary and status tones", () => {
  it("tallies every stage and keeps unknown/blank statuses visible", () => {
    const tallies = tallyStages([
      { company: "A", position: "Dev", status: "Prepared" },
      { company: "B", position: "Dev", status: "Applied" },
      { company: "C", position: "Dev", status: "applied " },
      { company: "D", position: "Dev", status: null },
      { company: "E", position: "Dev", status: "Ghosted" },
    ] as any);
    const byKey = Object.fromEntries(tallies.map((t) => [t.key, t.count]));
    expect(byKey.prepared).toBe(1);
    expect(byKey.applied).toBe(2);
    expect(byKey.interview).toBe(0);
    expect(byKey.none).toBe(1);
    expect(byKey.ghosted).toBe(1);
  });

  it("maps statuses to token-based tone classes", () => {
    expect(statusToneClass("Prepared")).toBe("kjc-status-tone-prepared");
    expect(statusToneClass("Applied")).toBe("kjc-status-tone-info");
    expect(statusToneClass("Interview")).toBe("kjc-status-tone-good");
    expect(statusToneClass("Offer")).toBe("kjc-status-tone-good");
    expect(statusToneClass("Accepted")).toBe("kjc-status-tone-success");
    expect(statusToneClass("Rejected")).toBe("kjc-status-tone-danger");
    expect(statusToneClass("Dismissed")).toBe("kjc-status-tone-muted");
    expect(statusToneClass("Something else")).toBe("kjc-status-tone-warn");
  });

  it("filters by a stage chip and keeps the select, chips, and counts in sync", async () => {
    const { api } = await import("../../api/client");
    const base = { date_applied: "2026-11-10", source: "AI Generated", cv_pdf_path: "", cover_pdf_path: "", notes: "", updated_at: "2026-11-10" };
    (api.tracker as any).mockResolvedValueOnce([
      { ...base, company: "Prepared Co", position: "Dev", job_url: "https://example.com/p1", status: "Prepared" },
      { ...base, company: "Applied Co", position: "Dev", job_url: "https://example.com/a1", status: "Applied" },
      { ...base, company: "Applied Two", position: "Dev", job_url: "https://example.com/a2", status: "Applied" },
    ]);

    const root = document.createElement("div");
    document.body.appendChild(root);
    await mountCrmView(root, { ...DEFAULT_CRM_STATE, date: "all" });

    const summary = root.querySelector("#kjc-crm-stage-summary");
    expect(summary).not.toBeNull();
    expect(summary?.querySelector('button[data-stage="all"] .kjc-stage-chip-count')?.textContent).toBe("3");
    expect(summary?.querySelector('button[data-stage="applied"] .kjc-stage-chip-count')?.textContent).toBe("2");
    expect(summary?.querySelector('button[data-stage="all"]')?.getAttribute("aria-pressed")).toBe("true");

    const appliedChip = summary?.querySelector<HTMLButtonElement>('button[data-stage="applied"]');
    appliedChip?.click();

    expect(root.querySelector<HTMLSelectElement>("#kjc-status-filter")?.value).toBe("applied");
    expect(root.querySelector("#kjc-counts")?.textContent).toBe("Showing 2 matching of 3 applications");
    expect(root.querySelector("#kjc-crm-stage-summary")?.querySelector('button[data-stage="applied"]')?.getAttribute("aria-pressed")).toBe("true");
    expect(root.querySelector("#kjc-crm-active-chips")?.textContent).toContain("Status: applied");
    expect(root.querySelector<HTMLSelectElement>(".kjc-status-select")?.classList.contains("kjc-status-tone-info")).toBe(true);
    root.remove();
  });
});
