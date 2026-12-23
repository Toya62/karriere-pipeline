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

type GmailBarState = "loading" | "connected" | "available" | "unconfigured" | "error";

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

const MAIL_ICON = `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect width="20" height="16" x="2" y="4" rx="2"/><path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/></svg>`;

const GMAIL_ERROR_MESSAGES: Record<string, string> = {
  invalid_client:
    "Gmail OAuth credentials are invalid. Check GOOGLE_GMAIL_CLIENT_SECRET / GOOGLE_CLIENT_SECRET on the server.",
  redirect_uri_mismatch:
    "Google OAuth redirect URI mismatch. Add this server's /api/integrations/gmail/callback URL in Google Cloud Console.",
  invalid_grant:
    "Gmail authorization expired or was revoked. Click Connect Gmail to authorize again.",
  missing_refresh_token:
    "Google did not return a refresh token. Revoke app access in your Google Account and reconnect.",
  access_denied: "Gmail connection was cancelled.",
  invalid_state: "Gmail connection session expired. Please try Connect Gmail again.",
  missing_code: "Google did not return an authorization code. Please try again.",
  not_configured: "Gmail sync is not configured on this server.",
  token_exchange_failed: "Could not complete Gmail sign-in with Google. Please try again.",
};

function consumeGmailCallbackParam(): { error?: string; connected?: boolean } {
  if (typeof window === "undefined") return {};
  const url = new URL(window.location.href);
  const err = url.searchParams.get("gmail_error");
  const gmail = url.searchParams.get("gmail");
  if (!err && !gmail) return {};
  url.searchParams.delete("gmail_error");
  url.searchParams.delete("gmail");
  window.history.replaceState({}, "", url.pathname + url.search + url.hash);
  return {
    error: err || undefined,
    connected: gmail === "connected",
  };
}

export function mountGmailReviewPanel(
  container: HTMLElement,
  onRecordsChanged: () => void
): void {
  container.innerHTML = `
    <div id="kjc-gmail-bar" class="kjc-gmail-bar" data-state="loading">
      <div class="kjc-gmail-info">
        <span class="kjc-gmail-icon" aria-hidden="true">${MAIL_ICON}</span>
        <div class="kjc-gmail-text">
          <span class="kjc-gmail-title">Gmail inbox sync</span>
          <div id="kjc-gmail-status-text" class="kjc-gmail-status" role="status" aria-live="polite">Checking Gmail connection…</div>
        </div>
      </div>
      <div id="kjc-gmail-actions" class="kjc-gmail-actions"></div>
    </div>
    <div id="kjc-email-review-list" class="kjc-gmail-reviews" hidden></div>
  `;

  const barEl = container.querySelector<HTMLElement>("#kjc-gmail-bar");
  const statusTextEl = container.querySelector<HTMLElement>("#kjc-gmail-status-text");
  const actionsEl = container.querySelector<HTMLElement>("#kjc-gmail-actions");
  const reviewListEl = container.querySelector<HTMLElement>("#kjc-email-review-list");

  const callbackNotice = consumeGmailCallbackParam();

  function setBarState(state: GmailBarState, message?: string): void {
    if (barEl) barEl.dataset.state = state;
    if (statusTextEl && message !== undefined) statusTextEl.textContent = message;
  }

  async function refreshPanel(): Promise<void> {
    if (!container.isConnected || !statusTextEl || !actionsEl || !reviewListEl) return;

    try {
      const [status, reviews] = await Promise.all([
        apiJson<GmailStatusResponse>("/api/integrations/gmail/status"),
        apiJson<{ items: EmailReviewItem[] }>("/api/email-reviews?state=PENDING"),
      ]);

      actionsEl.innerHTML = "";
      if (status.connected) {
        setBarState(
          "connected",
          `Connected as ${status.email || "active"}${status.last_synced_at ? ` · Last sync: ${status.last_synced_at.slice(0, 16).replace("T", " ")}` : ""}`
        );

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
            setBarState("error", `Gmail sync failed: ${e instanceof Error ? e.message : String(e)}`);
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
            setBarState("error", `Could not disconnect Gmail: ${e instanceof Error ? e.message : String(e)}`);
            discBtn.disabled = false;
          }
        };

        actionsEl.append(syncBtn, discBtn);
      } else if (status.oauth_configured) {
        setBarState(
          "available",
          "Not connected. Sync replies for review; status changes need your approval."
        );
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
            setBarState("error", `Could not start Gmail connection: ${e instanceof Error ? e.message : String(e)}`);
            connectBtn.disabled = false;
          }
        };
        actionsEl.append(connectBtn);
      } else {
        setBarState("unconfigured", "Gmail sync is not configured on this server.");
      }

      if (callbackNotice.error) {
        const msg =
          GMAIL_ERROR_MESSAGES[callbackNotice.error] ||
          `Gmail connection failed (${callbackNotice.error}). Please try again.`;
        setBarState("error", msg);
      } else if (callbackNotice.connected && status.connected) {
        setBarState(
          "connected",
          `Gmail connected as ${status.email || "active"}. Click Sync Gmail to fetch replies.`
        );
      }

      const items = reviews.items || [];
      if (items.length === 0) {
        reviewListEl.hidden = true;
        reviewListEl.innerHTML = "";
        return;
      }

      reviewListEl.hidden = false;
      reviewListEl.innerHTML = `
        <div class="kjc-gmail-reviews-head">
          <span>Pending Gmail review</span>
          <span class="kjc-gmail-reviews-count">${items.length}</span>
        </div>
        ${items
          .map(
            (item) => `
          <div class="kjc-gmail-review" data-review-id="${item.id}">
            <div class="kjc-gmail-review-main">
              <div class="kjc-gmail-review-line">
                <span class="kjc-gmail-cat">${escapeHtml(item.raw_category)}</span>
                ${item.suggested_status ? `<span class="kjc-badge">→ ${escapeHtml(item.suggested_status)}</span>` : `<span class="kjc-gmail-review-reason">note / follow-up</span>`}
                <span>${escapeHtml(item.matched_company || item.extracted_company || "Unmatched")}</span>
              </div>
              ${item.subject ? `<div class="kjc-gmail-review-reason">${escapeHtml(item.subject)}</div>` : ""}
              ${item.reason ? `<div class="kjc-gmail-review-reason">${escapeHtml(item.reason)} · ${Math.round(item.confidence * 100)}% confidence</div>` : ""}
            </div>
            <div class="kjc-gmail-review-actions">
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
            setBarState("error", `Review ${action} failed: ${e instanceof Error ? e.message : String(e)}`);
            btn.disabled = false;
          }
        };
      });
    } catch {
      // Keep the failure visible instead of hiding the panel.
      reviewListEl.hidden = true;
      actionsEl.innerHTML = "";
      setBarState("error", "Gmail sync is unavailable right now.");
    }
  }

  void refreshPanel();
}
