/**
 * @vitest-environment jsdom
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { AUTH_TOKEN_KEY } from "../../api/client";
import { openUpgradeModal, closeUpgradeModal } from "./upgradeModal";

describe("Upgrade Modal", () => {
  afterEach(() => {
    closeUpgradeModal();
    localStorage.clear();
    vi.unstubAllGlobals();
  });

  it("renders feature comparison between Free and Pro tiers", () => {
    openUpgradeModal();
    const modal = document.querySelector("#kjc-upgrade-modal");
    expect(modal).not.toBeNull();
    const text = modal?.textContent || "";
    expect(text).toContain("All 10 Job Portals");
    expect(text).toContain("Unlimited Tailored Applications");
    expect(text).toContain("Deep AI Match Analysis");
    expect(text).toContain("Instant Telegram Alerts");

    closeUpgradeModal();
    expect(document.querySelector("#kjc-upgrade-modal")).toBeNull();
  });

  it("switches to Manage Subscription when user is PRO with billing customer", async () => {
    localStorage.setItem(AUTH_TOKEN_KEY, "valid.jwt");
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({
          configured: true,
          provider: "stripe",
          tier: "pro",
          is_pro: true,
          billing_status: "active",
          current_period_end: null,
          has_customer: true,
        }),
      })
    );

    openUpgradeModal();
    await new Promise((r) => setTimeout(r, 10));

    const cta = document.querySelector<HTMLAnchorElement>("#kjc-upgrade-confirm")!;
    expect(cta.textContent).toBe("Manage Subscription");
    expect(document.querySelector("#kjc-upgrade-note")?.textContent).toContain("PRO plan");
  });

  it("shows Stripe checkout note when billing is configured for FREE user", async () => {
    localStorage.setItem(AUTH_TOKEN_KEY, "valid.jwt");
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({
          configured: true,
          provider: "stripe",
          tier: "free",
          is_pro: false,
          billing_status: "none",
          current_period_end: null,
          has_customer: false,
        }),
      })
    );

    openUpgradeModal();
    await new Promise((r) => setTimeout(r, 10));

    expect(document.querySelector("#kjc-upgrade-note")?.textContent).toContain("Stripe");
    expect(document.querySelector("#kjc-upgrade-confirm")?.textContent).toBe("Upgrade to PRO");
  });
});
