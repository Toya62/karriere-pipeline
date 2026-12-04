import { describe, expect, it } from "vitest";
import {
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
});
