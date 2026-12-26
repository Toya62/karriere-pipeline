import { describe, expect, it } from "vitest";

import {
  classifyLogLine,
  extractError,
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
} from "./scraperState";

describe("parseStatus", () => {
  it("reads boolean flags", () => {
    expect(parseStatus({ running: true }).running).toBe(true);
    expect(parseStatus({ is_running: false }).running).toBe(false);
  });

  it("reads status words", () => {
    expect(parseStatus({ status: "Running" }).running).toBe(true);
    expect(parseStatus({ status: "idle" }).running).toBe(false);
  });

  it("returns null for unknown shapes", () => {
    expect(parseStatus(null).running).toBeNull();
    expect(parseStatus("x").running).toBeNull();
    expect(parseStatus({ foo: 1 }).running).toBeNull();
    expect(parseStatus({ status: "weird" }).running).toBeNull();
  });
});

describe("parseLogs", () => {
  it("returns the logs string", () => {
    expect(parseLogs({ success: true, logs: "a\nb" })).toBe("a\nb");
  });

  it("joins array logs and tolerates bad payloads", () => {
    expect(parseLogs({ logs: ["a", "b"] })).toBe("a\nb");
    expect(parseLogs(undefined)).toBe("");
    expect(parseLogs({ logs: 5 })).toBe("");
  });
});

describe("parseLogUpdatedAt", () => {
  it("returns a non-empty ISO timestamp when present", () => {
    expect(parseLogUpdatedAt({ updated_at: "2026-12-26T10:00:00+00:00" })).toBe("2026-12-26T10:00:00+00:00");
  });

  it("returns null for missing or invalid values", () => {
    expect(parseLogUpdatedAt({ updated_at: null })).toBeNull();
    expect(parseLogUpdatedAt({ updated_at: "   " })).toBeNull();
    expect(parseLogUpdatedAt({})).toBeNull();
    expect(parseLogUpdatedAt(null)).toBeNull();
  });
});

describe("tailLines", () => {
  it("keeps only the last N lines", () => {
    expect(tailLines("1\n2\n3\n4", 2)).toBe("3\n4");
    expect(tailLines("1\n2", 5)).toBe("1\n2");
  });
});

describe("shouldFetchLogs", () => {
  it("polls while running or unknown", () => {
    expect(shouldFetchLogs({ running: true, wasRunning: true, graceTicks: 0 })).toBe(true);
    expect(shouldFetchLogs({ running: null, wasRunning: null, graceTicks: 0 })).toBe(true);
  });

  it("does one final fetch when a run ends", () => {
    expect(shouldFetchLogs({ running: false, wasRunning: true, graceTicks: 0 })).toBe(true);
  });

  it("stays quiet when idle", () => {
    expect(shouldFetchLogs({ running: false, wasRunning: false, graceTicks: 0 })).toBe(false);
  });

  it("polls during the grace window after start", () => {
    expect(shouldFetchLogs({ running: false, wasRunning: false, graceTicks: 2 })).toBe(true);
  });
});

describe("message helpers", () => {
  it("extracts error text from JSON bodies", () => {
    expect(extractError('{"success":false,"error":"Scraper already running"}', "x")).toBe("Scraper already running");
    expect(extractError("not json", "fallback")).toBe("fallback");
  });

  it("extracts success messages", () => {
    expect(messageFrom({ message: "Local scraper started" }, "ok")).toBe("Local scraper started");
    expect(messageFrom({}, "ok")).toBe("ok");
  });
});

describe("parseLogStats & isGuestPayload", () => {
  it("detects guest payload flag", () => {
    expect(isGuestPayload({ guest: true, logs: "" })).toBe(true);
    expect(isGuestPayload({ guest: false, logs: "test" })).toBe(false);
    expect(isGuestPayload(null)).toBe(false);
  });

  it("parses scraper harvest metrics", () => {
    const text = `
      ✓ linkedin: Scraped 14
      ✓ ba: Scraped 22
      Pipeline: 36 approved, 40 scraped
    `;
    const stats = parseLogStats(text);
    expect(stats.scraped).toBe(40);
    expect(stats.approved).toBe(36);
    expect(stats.portalCounts.linkedin).toBe(14);
    expect(stats.portalCounts.ba).toBe(22);
  });
});

describe("parseSources", () => {
  it("normalises portal sources and skips malformed rows", () => {
    const sources = parseSources({
      sources: [
        { id: "LinkedIn", name: "LinkedIn Jobs", eligible: true, jobs_count: "14", last_scraped_at: "2026-12-22" },
        { id: "", name: "Broken" },
        null,
        { id: "xing", eligible: false },
      ],
    });
    expect(sources).toHaveLength(2);
    expect(sources[0]).toMatchObject({ id: "linkedin", jobs_count: 14, eligible: true });
    expect(sources[1]).toMatchObject({ id: "xing", jobs_count: 0, eligible: false, last_scraped_at: null });
  });

  it("returns an empty list for unknown payloads", () => {
    expect(parseSources(null)).toEqual([]);
    expect(parseSources({ success: true })).toEqual([]);
  });
});

describe("parseRuns", () => {
  it("reads new and legacy count fields", () => {
    const runs = parseRuns({
      runs: [
        { id: 1, portal: "ba", days: 2, queries: "Bauingenieur", status: "completed", jobs_scraped: 8, jobs_matched: 5 },
        { id: 2, portal: "linkedin", status: "failed", scraped_count: "3", approved_count: 1, error_message: "boom" },
        { id: 3 },
      ],
    });
    expect(runs).toHaveLength(3);
    expect(runs[0]).toMatchObject({ portal: "ba", days: 2, jobs_scraped: 8, jobs_matched: 5 });
    expect(runs[1]).toMatchObject({ portal: "linkedin", days: 1, jobs_scraped: 3, jobs_matched: 1, error_message: "boom" });
    expect(runs[2]).toMatchObject({ portal: "all", status: "unknown", jobs_scraped: 0, jobs_matched: 0 });
  });
});

describe("parseServerCron", () => {
  it("reads the server-reported schedule", () => {
    expect(
      parseServerCron({
        success: true,
        server_cron: { active: true, system_time_utc: "06:30 UTC Daily", description: "Daily run" },
      })
    ).toEqual({ active: true, system_time_utc: "06:30 UTC Daily", description: "Daily run" });
  });

  it("returns null when the payload has no server_cron block", () => {
    expect(parseServerCron({ success: true })).toBeNull();
    expect(parseServerCron(null)).toBeNull();
  });
});

describe("classifyLogLine & runStatusLabel", () => {
  it("classifies log lines into colour kinds", () => {
    expect(classifyLogLine("✓ linkedin: Scraped 15")).toBe("success");
    expect(classifyLogLine("Pipeline: 12 approved, 15 scraped")).toBe("success");
    expect(classifyLogLine("WARNING: retry in 5s")).toBe("warn");
    expect(classifyLogLine("Traceback (most recent call last):")).toBe("error");
    expect(classifyLogLine("Starting scraper for user 2")).toBe("info");
    expect(classifyLogLine("plain line")).toBe("");
    expect(classifyLogLine("")).toBe("");
  });

  it("formats status words for display", () => {
    expect(runStatusLabel("completed")).toBe("Completed");
    expect(runStatusLabel("FAILED")).toBe("Failed");
    expect(runStatusLabel("")).toBe("Unknown");
  });
});

describe("shortRunError", () => {
  it("turns process errors into short readable messages", () => {
    expect(shortRunError("Process exited with code 1")).toBe("The run stopped with an error (exit code 1).");
    expect(shortRunError("Process timed out or interrupted")).toBe("The run timed out or was interrupted.");
    expect(shortRunError("Terminated by user")).toBe("Stopped by you.");
  });

  it("keeps plain errors, drops tracebacks, and handles empty input", () => {
    expect(shortRunError("boom")).toBe("boom");
    expect(shortRunError("Could not reach portal Traceback (most recent call last):")).toBe("Could not reach portal");
    expect(shortRunError("")).toBe("");
    expect(shortRunError("x".repeat(200)).length).toBeLessThanOrEqual(160);
  });
});
