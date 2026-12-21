/** Gmail OAuth Connect & Email Review Queue panel for CRM view. */

import { getAuthToken } from "../../api/client";
import { escapeHtml } from "../../utils";

interface GmailStatusResponse {
  connected: boolean;
  email: string | null;
  last_synced_at: string | null;
  oauth_configured: boolean;
}

interface EmailReviewItem {
  id: number;
  application_id: number | null;
  raw_category: string;
  suggested_status: string | null;
  confidence: number;
  extracted_company: string | null;
  extracted_role: string | null;
  reason: string | null;
  sender: string | null;
  subject: string | null;
  matched_company: string | null;
  matched_role: string | null;
}

async function apiJson<T>(url: string, init: RequestInit = {}): Promise<T> {
  const token = getAuthToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...((init.headers as Record<string, string>) || {}),
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  const resp = await fetch(url, { ...init, headers });
  if (!resp.ok) {
    const errText = await resp.text().catch(() => resp.statusText);
    throw new Error(errText || `HTTP ${resp.status}`);
  }
  return (await resp.json()) as T;
}

export function mountGmailReviewPanel(
  container: HTMLElement,
  onRecordsChanged: () => void
): void {
  container.innerHTML = `
    <div id="kjc-gmail-bar" style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;padding:8px 14px;border-bottom:1px solid var(--border, #2a2f3a);font-size:0.82rem;">
      <div id="kjc-gmail-status-text" style="opacity:0.85;">Gmail Sync: checking...</div>
      <div id="kjc-gmail-actions" style="display:flex;gap:8px;align-items:center;"></div>
    </div>
    <div id="kjc-email-review-list" style="display:none;padding:8px 14px;border-bottom:1px solid var(--border, #2a2f3a);gap:8px;flex-direction:column;"></div>
  `;

  const statusTextEl = container.querySelector<HTMLElement>("#kjc-gmail-status-text");
  const actionsEl = container.querySelector<HTMLElement>("#kjc-gmail-actions");
  const reviewListEl = container.querySelector<HTMLElement>("#kjc-email-review-list");

  async function refreshPanel(): Promise<void> {
    if (!container.isConnected || !statusTextEl || !actionsEl || !reviewListEl) return;

    try {
      const [status, reviews] = await Promise.all([
        apiJson<GmailStatusResponse>("/api/integrations/gmail/status"),
        apiJson<{ items: EmailReviewItem[] }>("/api/email-reviews?state=PENDING"),
      ]);

      actionsEl.innerHTML = "";
      if (status.connected) {
        statusTextEl.textContent = `Gmail connected (${status.email || "active"})${status.last_synced_at ? ` · Last sync: ${status.last_synced_at.slice(0, 16).replace("T", " ")}` : ""}`;

        const syncBtn = document.createElement("button");
        syncBtn.type = "button";
        syncBtn.className = "kjc-btn";
        syncBtn.textContent = "Sync Gmail";
        syncBtn.onclick = async () => {
          syncBtn.disabled = true;
          syncBtn.textContent = "Syncing...";
          try {
            await apiJson("/api/integrations/gmail/sync?days=7", { method: "POST" });
            await refreshPanel();
          } catch (e) {
            statusTextEl.textContent = `Gmail sync failed: ${e instanceof Error ? e.message : String(e)}`;
          } finally {
            syncBtn.disabled = false;
            syncBtn.textContent = "Sync Gmail";
          }
        };

        const discBtn = document.createElement("button");
        discBtn.type = "button";
        discBtn.className = "kjc-btn";
        discBtn.textContent = "Disconnect";
        discBtn.onclick = async () => {
          discBtn.disabled = true;
          try {
            await apiJson("/api/integrations/gmail", { method: "DELETE" });
            await refreshPanel();
          } catch (e) {
            statusTextEl.textContent = `Could not disconnect Gmail: ${e instanceof Error ? e.message : String(e)}`;
            discBtn.disabled = false;
          }
        };

        actionsEl.append(syncBtn, discBtn);
      } else if (status.oauth_configured) {
        statusTextEl.textContent = "Gmail not connected. Sync replies for review; status changes need your approval.";
        const connectBtn = document.createElement("button");
        connectBtn.type = "button";
        connectBtn.className = "kjc-btn";
        connectBtn.textContent = "Connect Gmail";
        connectBtn.onclick = async () => {
          connectBtn.disabled = true;
          try {
            const data = await apiJson<{ auth_url: string }>("/api/integrations/gmail/connect");
            window.location.href = data.auth_url;
          } catch (e) {
            statusTextEl.textContent = `Could not start Gmail connection: ${e instanceof Error ? e.message : String(e)}`;
            connectBtn.disabled = false;
          }
        };
        actionsEl.append(connectBtn);
      } else {
        statusTextEl.textContent = "Gmail sync is not configured on this server.";
      }

      const items = reviews.items || [];
      if (items.length === 0) {
        reviewListEl.style.display = "none";
        reviewListEl.innerHTML = "";
        return;
      }

      reviewListEl.style.display = "flex";
      reviewListEl.innerHTML = `
        <div style="font-weight:600;font-size:0.82rem;">Pending Gmail Review (${items.length})</div>
        ${items
          .map(
            (item) => `
          <div data-review-id="${item.id}" style="display:flex;align-items:center;justify-content:space-between;gap:12px;padding:6px 10px;border:1px solid var(--border, #2a2f3a);border-radius:6px;font-size:0.8rem;">
            <div>
              <strong>[${escapeHtml(item.raw_category)}]</strong>
              ${item.suggested_status ? `-> <code>${escapeHtml(item.suggested_status)}</code>` : "(note/follow-up)"}
              · <span>${escapeHtml(item.matched_company || item.extracted_company || "Unmatched")}</span>
              · <span style="opacity:0.8;">${escapeHtml(item.subject || "")}</span>
              ${item.reason ? `<div style="opacity:0.75;">${escapeHtml(item.reason)} (conf ${Math.round(item.confidence * 100)}%)</div>` : ""}
            </div>
            <div style="display:flex;gap:6px;flex-shrink:0;">
              <button type="button" class="kjc-btn" data-action="approve" data-id="${item.id}" ${!item.application_id && item.suggested_status ? "disabled title='No matched application_id'" : ""}>Approve</button>
              <button type="button" class="kjc-btn" data-action="dismiss" data-id="${item.id}">Dismiss</button>
            </div>
          </div>`
          )
          .join("")}
      `;

      reviewListEl.querySelectorAll<HTMLButtonElement>("button[data-action]").forEach((btn) => {
        btn.onclick = async () => {
          const id = Number(btn.dataset.id);
          const action = btn.dataset.action;
          btn.disabled = true;
          try {
            await apiJson(`/api/email-reviews/${id}/${action}`, { method: "POST", body: "{}" });
            if (action === "approve") onRecordsChanged();
            await refreshPanel();
          } catch (e) {
            statusTextEl.textContent = `Review ${action} failed: ${e instanceof Error ? e.message : String(e)}`;
            btn.disabled = false;
          }
        };
      });
    } catch {
      // Silent fallback if unauthenticated or endpoint unavailable in unit tests
      statusTextEl.textContent = "Gmail Sync unavailable";
    }
  }

  void refreshPanel();
}
