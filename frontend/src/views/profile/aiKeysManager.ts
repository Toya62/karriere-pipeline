/**
 * AI Keys (BYOK - Bring Your Own Key) Settings Manager
 *
 * Lets users securely configure their own Google Gemini API key for unlimited
 * job evaluations. Keys are stored encrypted and masked in the UI.
 */

import { api } from "../../api/client";
import type { UserAiKey, UserUsageStats } from "../../api/types";
import { escapeHtml } from "../../utils";
import { showToast } from "../../ui/toast";
import { renderIcon } from "../../ui/icons";

export async function renderAiKeysManager(container: HTMLElement): Promise<void> {
  container.innerHTML = `
    <section class="kjc-dash-section kjc-ai-keys-card" aria-label="AI API keys">
      <div class="kjc-keys-head">
        <div>
          <div class="kjc-section-title">${renderIcon("Sparkles", { size: 16 })} <span>AI API Keys (Bring Your Own Key)</span></div>
          <p class="kjc-section-desc">
            Add your own Gemini API key for unlimited evaluations. Your key is stored encrypted and sent only to Google for your requests.
          </p>
        </div>
        <a href="https://aistudio.google.com/apikey" target="_blank" rel="noopener noreferrer" class="kjc-text-link">
          Get free Gemini Key ${renderIcon("ExternalLink", { size: 12 })}
        </a>
      </div>

      <div id="kjc-byok-usage-slot" class="kjc-keys-usage-slot"></div>
      <div id="kjc-byok-cards-slot" class="kjc-keys-cards-slot">
        <div class="kjc-muted-note">Loading AI key status…</div>
      </div>
    </section>
  `;

  await refreshAiKeysView(container);
}

async function refreshAiKeysView(container: HTMLElement): Promise<void> {
  const cardsSlot = container.querySelector<HTMLElement>("#kjc-byok-cards-slot");
  const usageSlot = container.querySelector<HTMLElement>("#kjc-byok-usage-slot");
  if (!cardsSlot) return;

  try {
    const [keysRes, usageRes, prefRes] = await Promise.allSettled([
      api.aiKeys.list(),
      api.aiKeys.usage(),
      api.aiKeys.getPreference(),
    ]);
    if (keysRes.status === "rejected") throw keysRes.reason;
    if (usageRes.status === "rejected") throw usageRes.reason;
    const keys: UserAiKey[] = keysRes.value;
    const usageStats: UserUsageStats | null = usageRes.value;
    const prefData: { preference: string; tier: string; is_pro: boolean } | null =
      prefRes.status === "fulfilled" ? prefRes.value : null;

    const isPro = prefData?.is_pro ?? usageStats?.is_pro ?? false;
    const currentPref = prefData?.preference || (isPro ? "platform" : "auto");
    const geminiKey = keys.find((k) => k.provider.toLowerCase() === "gemini");

    // 1. Routing preference toggle (for Pro users or users with a BYOK key)
    let preferenceHtml = "";
    if (isPro || geminiKey) {
      preferenceHtml = `
        <div class="kjc-routing-pref-box">
          <div class="kjc-routing-head">
            <div>
              <strong class="kjc-routing-title">AI Routing Mode</strong>
              <div class="kjc-routing-desc">
                Choose whether evaluations and autofill use the Pro server pool or your personal key.
              </div>
            </div>
            <div class="kjc-pref-toggle" role="group" aria-label="AI routing mode">
              <button type="button" id="kjc-pref-platform-btn" class="kjc-pref-btn${currentPref === "platform" ? " active" : ""}" aria-pressed="${currentPref === "platform"}">
                Platform AI (Pro)
              </button>
              <button type="button" id="kjc-pref-byok-btn" class="kjc-pref-btn${currentPref === "byok" ? " active" : ""}" aria-pressed="${currentPref === "byok"}">
                Personal Key (BYOK)
              </button>
            </div>
          </div>
          <div class="kjc-routing-active">
            Active mode: <strong>${
              currentPref === "platform"
                ? "Platform server pool (fast, included in Pro)"
                : "Personal Gemini key (your quota and rate limits)"
            }</strong>
          </div>
        </div>
      `;
    }

    // 2. Usage statistics
    if (usageSlot && usageStats?.usage) {
      const serverUsage = usageStats.usage["ai_evaluations"];
      const byokUsage = usageStats.usage["ai_evaluations_byok"];

      usageSlot.innerHTML = `
        ${preferenceHtml}
        <div class="kjc-usage-grid">
          <div class="kjc-usage-item">
            <span class="kjc-usage-label">Server-Key Quota</span>
            <span class="kjc-usage-value">
              ${serverUsage ? `${serverUsage.used} / ${isPro ? "∞ (Pro)" : serverUsage.limit}` : "0"}
            </span>
          </div>
          <div class="kjc-usage-item">
            <span class="kjc-usage-label">Your Key (BYOK Usage)</span>
            <span class="kjc-usage-value is-positive">
              ${byokUsage ? `${byokUsage.used} evaluations` : "0"} (Unlimited)
            </span>
          </div>
        </div>
      `;
    } else if (usageSlot && preferenceHtml) {
      usageSlot.innerHTML = preferenceHtml;
    }

    // 3. Provider cards
    cardsSlot.innerHTML = `
      <div class="kjc-byok-card">
        <div class="kjc-byok-card-head">
          <div class="kjc-byok-provider">
            ${renderIcon("Sparkles", { size: 15 })}
            <strong>Google Gemini</strong>
            <span class="kjc-provider-chip">Default Provider</span>
          </div>
          ${
            geminiKey
              ? `<span class="kjc-key-status ${geminiKey.status === "active" ? "is-active" : "is-error"}">${escapeHtml(geminiKey.status.toUpperCase())}</span>`
              : `<span class="kjc-field-hint">No key configured</span>`
          }
        </div>

        ${
          geminiKey
            ? `
          <div class="kjc-key-row">
            <div class="kjc-key-mask">••••••••••••••••••••••••••••••${escapeHtml(geminiKey.key_last4)}</div>
            <div class="kjc-key-actions">
              <button type="button" id="kjc-test-gemini-btn" class="kjc-btn kjc-btn-sm">
                Test Key
              </button>
              <button type="button" id="kjc-remove-gemini-btn" class="kjc-btn kjc-btn-sm kjc-btn-danger">
                Remove
              </button>
            </div>
          </div>
          ${geminiKey.last_error ? `<div class="kjc-inline-error kjc-key-error" role="alert">${escapeHtml(geminiKey.last_error)}</div>` : ""}
          <div class="kjc-field-hint">
            ${geminiKey.last_validated_at ? `Last verified: ${escapeHtml(geminiKey.last_validated_at)}` : ""}
          </div>
        `
            : `
          <div class="kjc-key-form">
            <input type="password" id="kjc-gemini-key-input" class="kjc-input kjc-key-input" placeholder="AIzaSy... (39 characters)"
                   autocomplete="off" spellcheck="false" aria-label="Gemini API key" />
            <button type="button" id="kjc-save-gemini-btn" class="kjc-btn kjc-btn-primary">
              Save &amp; Test Key
            </button>
          </div>
          <div class="kjc-field-hint">
            Key format: starts with <code>AIza</code> (39 characters). Tested live before storing.
          </div>
        `
        }
      </div>

      <div class="kjc-byok-soon">
        <span>Groq Cloud, OpenAI &amp; OpenRouter</span>
        <span class="kjc-soon-chip">Coming Soon</span>
      </div>
    `;

    // Wire up actions
    const prefPlatformBtn = container.querySelector<HTMLButtonElement>("#kjc-pref-platform-btn");
    const prefByokBtn = container.querySelector<HTMLButtonElement>("#kjc-pref-byok-btn");

    if (prefPlatformBtn) {
      prefPlatformBtn.addEventListener("click", async () => {
        if (currentPref === "platform") return;
        prefPlatformBtn.disabled = true;
        try {
          await api.aiKeys.setPreference("platform");
          showToast({ message: "Switched to Platform AI Pool (Pro).", variant: "success" });
          await refreshAiKeysView(container);
        } catch (err: any) {
          showToast({ message: `Failed to update preference: ${err.message || String(err)}`, variant: "error" });
          prefPlatformBtn.disabled = false;
        }
      });
    }

    if (prefByokBtn) {
      prefByokBtn.addEventListener("click", async () => {
        if (currentPref === "byok") return;
        prefByokBtn.disabled = true;
        try {
          await api.aiKeys.setPreference("byok");
          showToast({ message: "Switched to Personal Key (BYOK).", variant: "success" });
          await refreshAiKeysView(container);
        } catch (err: any) {
          showToast({ message: `Failed to update preference: ${err.message || String(err)}`, variant: "error" });
          prefByokBtn.disabled = false;
        }
      });
    }

    const saveBtn = container.querySelector<HTMLButtonElement>("#kjc-save-gemini-btn");
    const keyInput = container.querySelector<HTMLInputElement>("#kjc-gemini-key-input");
    if (saveBtn && keyInput) {
      saveBtn.addEventListener("click", async () => {
        const key = keyInput.value.trim();
        if (!key) {
          showToast({ message: "Please enter an API key", variant: "error" });
          return;
        }
        if (!key.startsWith("AIza") || key.length !== 39) {
          showToast({ message: "Invalid key format: Gemini keys must start with 'AIza' and be 39 characters.", variant: "error" });
          return;
        }

        saveBtn.disabled = true;
        saveBtn.textContent = "Verifying with Google...";

        try {
          const res = await api.aiKeys.add("gemini", key);
          keyInput.value = "";
          showToast({ message: `Gemini key added successfully (ending in ${res.key_last4})`, variant: "success" });
          await refreshAiKeysView(container);
        } catch (err: any) {
          const msg = err?.message || err?.error || err?.detail || String(err);
          showToast({ message: `Failed to add key: ${msg}`, variant: "error" });
          saveBtn.disabled = false;
          saveBtn.textContent = "Save & Test Key";
        }
      });
    }

    const testBtn = container.querySelector<HTMLButtonElement>("#kjc-test-gemini-btn");
    if (testBtn) {
      testBtn.addEventListener("click", async () => {
        testBtn.disabled = true;
        testBtn.textContent = "Testing...";
        try {
          const res = await api.aiKeys.validate("gemini");
          if (res.valid) {
            showToast({ message: "Gemini key verified and active!", variant: "success" });
          } else {
            showToast({ message: `Key invalid: ${res.error || "rejected by provider"}`, variant: "error" });
          }
          await refreshAiKeysView(container);
        } catch (err: any) {
          showToast({ message: `Test failed: ${err.message || String(err)}`, variant: "error" });
          testBtn.disabled = false;
          testBtn.textContent = "Test Key";
        }
      });
    }

    const removeBtn = container.querySelector<HTMLButtonElement>("#kjc-remove-gemini-btn");
    if (removeBtn) {
      removeBtn.addEventListener("click", async () => {
        if (!confirm("Are you sure you want to remove your Gemini API key? Future evaluations will use server quotas.")) {
          return;
        }
        removeBtn.disabled = true;
        try {
          await api.aiKeys.delete("gemini");
          showToast({ message: "Gemini key removed.", variant: "success" });
          await refreshAiKeysView(container);
        } catch (err: any) {
          showToast({ message: `Failed to remove key: ${err.message || String(err)}`, variant: "error" });
          removeBtn.disabled = false;
        }
      });
    }
  } catch (error) {
    cardsSlot.innerHTML = `
      <div class="kjc-inline-error" role="alert">
        Could not load AI key settings: ${escapeHtml(error instanceof Error ? error.message : String(error))}
        <button type="button" class="kjc-btn kjc-btn-sm" id="kjc-byok-retry">Retry</button>
      </div>
    `;
    cardsSlot.querySelector("#kjc-byok-retry")?.addEventListener("click", () => void refreshAiKeysView(container));
  }
}
