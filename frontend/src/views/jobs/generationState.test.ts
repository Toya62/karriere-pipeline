import { describe, expect, it } from "vitest";
import {
  collectGenWarnings,
  flattenGenResult,
  isGenInProgressStatus,
  isGenSuccessStatus,
  isGenTerminalStatus,
  normalizePdfHref,
} from "./generationState";

describe("generationState", () => {
  it("normalizes relative application PDF paths to root-relative URLs", () => {
    expect(normalizePdfHref("applications/2026-12-04/acme_dev_cv.pdf")).toBe(
      "/applications/2026-12-04/acme_dev_cv.pdf"
    );
    expect(normalizePdfHref("/applications/2026-12-04/acme_dev_cv.pdf")).toBe(
      "/applications/2026-12-04/acme_dev_cv.pdf"
    );
    expect(normalizePdfHref("javascript:alert(1)")).toBe("#");
  });

  it("handles complete, completed, already_exists, queued, and not_found consistently", () => {
    expect(isGenSuccessStatus("complete")).toBe(true);
    expect(isGenSuccessStatus("completed")).toBe(true);
    expect(isGenSuccessStatus("already_exists")).toBe(true);
    expect(isGenInProgressStatus("queued")).toBe(true);
    expect(isGenTerminalStatus("not_found")).toBe(true);
    expect(isGenTerminalStatus("queued")).toBe(false);
  });

  it("flattens nested result payloads preserving top-level status", () => {
    const flat = flattenGenResult({
      status: "complete",
      result: { cv_path: "applications/a_cv.pdf" },
    });
    expect(flat.status).toBe("complete");
    expect(flat.cv_path).toBe("applications/a_cv.pdf");
  });

  it("collects visible ATS warnings from top-level and nested coverage payloads", () => {
    expect(collectGenWarnings(null)).toEqual([]);
    expect(collectGenWarnings({ status: "complete" })).toEqual([]);
    // Top-level warnings (already_exists, legacy packages) are shown.
    expect(
      collectGenWarnings({
        warnings: ["Keyword coverage was not checked for this existing application."],
      })
    ).toEqual(["Keyword coverage was not checked for this existing application."]);
    // Nested result warnings are shown, duplicates removed.
    expect(
      collectGenWarnings({
        status: "complete",
        result: {
          warnings: ["Keyword coverage is low: 3 matched terms (target 25-35)."],
          keyword_coverage: {
            status: "low",
            matched_count: 3,
            warnings: ["Keyword coverage is low: 3 matched terms (target 25-35)."],
          },
        },
      })
    ).toEqual(["Keyword coverage is low: 3 matched terms (target 25-35)."]);
  });

  it("falls back to a readable warning when coverage status is low, high, or error without text", () => {
    const low = collectGenWarnings({
      keyword_coverage: { status: "low", matched_count: 4 },
    });
    expect(low).toHaveLength(1);
    expect(low[0]).toContain("low");
    expect(low[0]).toContain("4 matched terms");
    expect(low[0]).toContain("25-35");

    const high = collectGenWarnings({ keyword_coverage: { status: "high", matched_count: 50 } });
    expect(high[0]).toContain("high");
    expect(high[0]).toContain("50 matched terms");

    const error = collectGenWarnings({ keyword_coverage: { status: "error" } });
    expect(error).toEqual(["Keyword coverage check failed for this CV."]);

    // ok coverage without warnings stays quiet.
    expect(collectGenWarnings({ keyword_coverage: { status: "ok", matched_count: 28 } })).toEqual([]);
  });
});
