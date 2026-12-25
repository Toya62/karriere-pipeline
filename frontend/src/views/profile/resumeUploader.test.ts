/**
 * @vitest-environment jsdom
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { AUTH_TOKEN_KEY } from "../../api/client";
import { mountResumeUploader } from "./resumeUploader";

const openAuthModalMock = vi.fn();
vi.mock("../common/authModal", () => ({
  openAuthModal: (...args: unknown[]) => openAuthModalMock(...args),
}));

describe("resumeUploader auth UX", () => {
  afterEach(() => {
    localStorage.clear();
    openAuthModalMock.mockReset();
    vi.unstubAllGlobals();
  });

  it("prompts sign-in modal instead of calling API when logged out", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const root = document.createElement("div");
    mountResumeUploader(root, { onSuccess: vi.fn() });

    const input = root.querySelector<HTMLInputElement>("#kjc-resume-file-input")!;
    const file = new File(["%PDF-1.4"], "cv.pdf", { type: "application/pdf" });
    Object.defineProperty(input, "files", { value: [file], configurable: true });
    input.dispatchEvent(new Event("change"));
    await new Promise((r) => setTimeout(r, 0));

    expect(fetchMock).not.toHaveBeenCalled();
    expect(openAuthModalMock).toHaveBeenCalledTimes(1);
    expect(root.textContent).toContain("Please sign in to upload your CV.");
    expect(root.textContent).not.toContain("Bearer");
  });

  it("shows plain-language message and opens sign-in modal on 401 without leaking Bearer text", async () => {
    localStorage.setItem(AUTH_TOKEN_KEY, "expired.jwt.token");
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 401,
        text: async () => JSON.stringify({ detail: "Authentication required. Please provide a Bearer token." }),
      })
    );

    const root = document.createElement("div");
    mountResumeUploader(root, { onSuccess: vi.fn() });

    const input = root.querySelector<HTMLInputElement>("#kjc-resume-file-input")!;
    const file = new File(["%PDF-1.4"], "cv.pdf", { type: "application/pdf" });
    Object.defineProperty(input, "files", { value: [file], configurable: true });
    input.dispatchEvent(new Event("change"));
    await new Promise((r) => setTimeout(r, 10));

    expect(root.textContent).not.toContain("Bearer");
    expect(root.textContent).toContain("Please sign in");
    expect(openAuthModalMock).toHaveBeenCalledTimes(1);
  });
});
