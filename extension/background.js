/**
 * Sarathi Background Service Worker
 * Handles privileged API communication with the local/remote Karriere Dashboard.
 * Supports automatic session sync from active tabs, multi-tenant SaaS authentication,
 * AI question generation, and document retrieval.
 */

const DEFAULT_DASHBOARD_URL = "https://saarathi.dev";

async function safeFetch(url, options = {}, timeoutMs = 10000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const resp = await fetch(url, { ...options, signal: controller.signal });
    clearTimeout(timer);
    return resp;
  } catch (err) {
    clearTimeout(timer);
    if (err && (err.name === "AbortError" || err.code === 20)) {
      const timeoutErr = new Error(`Request timed out after ${Math.max(1, Math.round(timeoutMs / 1000))}s. Check the Sarathi server and try again.`);
      timeoutErr.errorType = "TIMEOUT";
      throw timeoutErr;
    }
    throw err;
  }
}

// F9: tokens are short-lived JWTs. Never store an expired one, and keep
// them in chrome.storage.session (cleared when the browser closes) instead
// of persistent chrome.storage.local.
function isJwtExpired(token) {
  try {
    const parts = String(token).split(".");
    if (parts.length !== 3) return false; // not a JWT; leave validation to the server
    const payload = JSON.parse(atob(parts[1].replace(/-/g, "+").replace(/_/g, "/")));
    if (!payload || typeof payload.exp !== "number") return false;
    return payload.exp * 1000 <= Date.now();
  } catch {
    return false;
  }
}

async function storeAuthToken(token, user) {
  if (!token || isJwtExpired(token)) return false;
  await chrome.storage.session.set({ authToken: token, currentUser: user || null });
  return true;
}

async function clearAuthToken() {
  await chrome.storage.session.remove(["authToken", "currentUser"]);
}

async function getDashboardUrl() {
  const data = await chrome.storage.local.get(["dashboardUrl"]);
  let url = (data.dashboardUrl || DEFAULT_DASHBOARD_URL).trim();
  if (!url) {
    url = DEFAULT_DASHBOARD_URL;
    await chrome.storage.local.set({ dashboardUrl: url });
  }
  return url.replace(/\/+$/, "");
}

/**
 * Automatically inspects browser cookies or open dashboard tabs to harvest JWT token
 * without requiring the user to manually type credentials into the extension popup.
 */
let inFlightSessionSync = null;

async function syncSessionFromActiveTabs(baseUrl) {
  if (inFlightSessionSync) return inFlightSessionSync;
  inFlightSessionSync = syncSessionFromActiveTabsInner(baseUrl).finally(() => {
    inFlightSessionSync = null;
  });
  return inFlightSessionSync;
}

async function syncSessionFromActiveTabsInner(baseUrl) {
  // 1. Try checking chrome.cookies for access_token or session
  try {
    if (chrome.cookies) {
      for (const cookieName of ["karriere_auth_token"]) {
        const cookie = await chrome.cookies.get({ url: baseUrl, name: cookieName });
        if (cookie && cookie.value && (await storeAuthToken(cookie.value))) {
          return { success: true, token: cookie.value, source: "cookie" };
        }
      }
    }
  } catch (err) {
    console.debug("[Sarathi] Cookie inspection notice:", err.message);
  }

  // 2. Query open tabs matching cloud dashboard (no ports in match patterns)
  try {
    if (chrome.tabs && chrome.scripting) {
      const targetUrls = [
        "https://saarathi.dev/*",
        "https://dev.saarathi.dev/*",
        "https://karriere-pipeline.duckdns.org/*",
        "https://*.duckdns.org/*",
      ];
      try {
        const u = new URL(baseUrl);
        targetUrls.push(`${u.protocol}//${u.hostname}/*`);
      } catch {}

      const tabs = await chrome.tabs.query({ url: Array.from(new Set(targetUrls)) });

      for (const tab of tabs) {
        if (!tab.id || !tab.url) continue;
        const isMatch = tab.url.includes("duckdns.org") || tab.url.startsWith(baseUrl);
        if (!isMatch) continue;
        try {
          const results = await chrome.scripting.executeScript({
            target: { tabId: tab.id },
            func: () => {
              // 1. Primary Karriere Pipeline JWT (stored on Google OAuth or Email login)
              // F9: only the exact Karriere key (generic "token"/"jwt" keys
              // can belong to another app on a shared origin).
              let token = localStorage.getItem("karriere_auth_token");

              let user = null;
              try {
                const uStr = localStorage.getItem("karriere_user") || localStorage.getItem("user") || localStorage.getItem("currentUser");
                if (uStr) user = JSON.parse(uStr);
              } catch { }

              // 2. Supabase GoTrue Auth storage (sb-<project>-auth-token)
              if (!token) {
                for (let i = 0; i < localStorage.length; i++) {
                  const k = localStorage.key(i);
                  if (k && k.startsWith("sb-") && k.endsWith("-auth-token")) {
                    try {
                      const parsed = JSON.parse(localStorage.getItem(k));
                      if (parsed && parsed.access_token) {
                        token = parsed.access_token;
                        if (!user && parsed.user) {
                          user = {
                            id: parsed.user.id,
                            email: parsed.user.email,
                            full_name: parsed.user.user_metadata?.full_name || parsed.user.email?.split("@")[0],
                          };
                        }
                        break;
                      }
                    } catch { }
                  }
                }
              }
              return { token, user, origin: window.location.origin };
            },
          });

          const res = results?.[0]?.result;
          if (res && res.token && (await storeAuthToken(res.token, res.user))) {
            const safeOrigin = res.origin && !res.origin.includes("localhost") && !res.origin.includes("127.0.0.1")
              ? res.origin
              : DEFAULT_DASHBOARD_URL;
            await chrome.storage.local.set({ dashboardUrl: safeOrigin });
            return { success: true, token: res.token, user: res.user, source: "tab_localStorage" };
          }
        } catch {
          // Tab might be loading or privileged, continue to next tab
        }
      }
    }
  } catch (err) {
    console.debug("[Sarathi] Tab script execution notice:", err.message);
  }

  return { success: false };
}

async function getAuthHeaders(extraHeaders = {}) {
  const sessionData = await chrome.storage.session.get(["authToken"]);
  const localData = await chrome.storage.local.get(["dashboardUrl"]);
  let token = sessionData.authToken;

  // F9: never send an expired JWT; re-sync instead.
  if (token && isJwtExpired(token)) {
    await clearAuthToken();
    token = null;
  }

  if (!token) {
    const baseUrl = (localData.dashboardUrl || DEFAULT_DASHBOARD_URL).trim().replace(/\/+$/, "");
    const syncRes = await syncSessionFromActiveTabs(baseUrl);
    if (syncRes.success && syncRes.token) {
      token = syncRes.token;
    }
  }

  const headers = { ...extraHeaders };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  return headers;
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  const handler = async () => {
    const baseUrl = await getDashboardUrl();

    switch (message.action) {
      case "check_health": {
        try {
          const headers = await getAuthHeaders();
          const resp = await safeFetch(`${baseUrl}/api/health`, { method: "GET", headers });
          if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
          const data = await resp.json();
          return { success: true, url: baseUrl, data };
        } catch (err) {
          return { success: false, url: baseUrl, error: err.message };
        }
      }

      case "sync_session": {
        const syncRes = await syncSessionFromActiveTabs(baseUrl);
        if (syncRes.success) {
          return { success: true, token: syncRes.token, user: syncRes.user, source: syncRes.source };
        }
        return { success: false, message: "No active dashboard tab found to sync." };
      }

      case "auto_sync_dashboard_session": {
        if (message.token && (await storeAuthToken(message.token, message.user))) {
          const safeOrigin = message.origin && !message.origin.includes("localhost") && !message.origin.includes("127.0.0.1")
            ? message.origin
            : DEFAULT_DASHBOARD_URL;
          await chrome.storage.local.set({ dashboardUrl: safeOrigin });
          return { success: true, token: message.token, user: message.user };
        }
        return { success: false };
      }

      case "auth_login": {
        try {
          const resp = await safeFetch(`${baseUrl}/api/auth/login`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ email: message.email, password: message.password }),
          });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.detail || data.error || `HTTP ${resp.status}`);
          if (data.token) {
            await storeAuthToken(data.token, data.user);
          }
          return { success: true, token: data.token, user: data.user };
        } catch (err) {
          return { success: false, error: err.message };
        }
      }

      case "auth_register": {
        try {
          const resp = await safeFetch(`${baseUrl}/api/auth/register`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              email: message.email,
              password: message.password,
              full_name: message.full_name || "",
            }),
          });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.detail || data.error || `HTTP ${resp.status}`);
          if (data.token) {
            await storeAuthToken(data.token, data.user);
          }
          return { success: true, token: data.token, user: data.user };
        } catch (err) {
          return { success: false, error: err.message };
        }
      }

      case "auth_google": {
        try {
          const resp = await safeFetch(`${baseUrl}/api/auth/google`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ credential: message.credential }),
          });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.detail || data.error || `HTTP ${resp.status}`);
          if (data.token) {
            await storeAuthToken(data.token, data.user);
          }
          return { success: true, token: data.token, user: data.user };
        } catch (err) {
          return { success: false, error: err.message };
        }
      }

      case "auth_me": {
        try {
          // Only sync when the cached token is missing or expired (handled in getAuthHeaders).
          let headers = await getAuthHeaders();
          let resp = await safeFetch(`${baseUrl}/api/auth/me`, { method: "GET", headers });
          if (resp.status === 401) {
            await clearAuthToken();
            const syncRes = await syncSessionFromActiveTabs(baseUrl);
            if (syncRes.success && syncRes.token) {
              headers = await getAuthHeaders();
              resp = await safeFetch(`${baseUrl}/api/auth/me`, { method: "GET", headers });
            }
          }
          if (resp.ok) {
            const data = await resp.json();
            if (data.user) {
              await chrome.storage.session.set({ currentUser: data.user });
            }
            return { success: true, data };
          }
          return { success: false, error: `HTTP ${resp.status}` };
        } catch (err) {
          return { success: false, error: err.message };
        }
      }

      case "auth_logout": {
        await clearAuthToken();
        return { success: true };
      }

      case "fetch_profile": {
        try {
          const headers = await getAuthHeaders();
          const resp = await safeFetch(`${baseUrl}/api/profile`, { method: "GET", headers });
          if (resp.ok) {
            const data = await resp.json();
            if (data && data.has_profile && data.personal_info?.name) {
              return { success: true, data };
            }
            return {
              success: false,
              errorType: "PROFILE_EMPTY",
              error: "Profile not configured in dashboard. Please complete your profile.",
              data: null,
            };
          }

          if (resp.status === 401) {
            return {
              success: false,
              errorType: "UNAUTHORIZED",
              error: "Authentication required. Please sign in to Sarathi.",
              data: null,
            };
          }

          return {
            success: false,
            errorType: "SERVER_ERROR",
            error: `Server error (${resp.status}). Please check server status.`,
            data: null,
          };
        } catch (err) {
          return {
            success: false,
            errorType: "NETWORK_ERROR",
            error: err.message || "Failed to reach Sarathi server. Please check your connection.",
            data: null,
          };
        }
      }

      case "lookup_application": {
        try {
          const params = new URLSearchParams();
          if (message.url) params.set("url", message.url);
          // Pass the referrer so the backend can walk redirect chains
          // (CRM → LinkedIn → final ATS page) when the current URL no longer
          // matches the CRM row's stored job_url.
          if (message.referrer) params.set("referrer", message.referrer);
          if (message.company) params.set("company", message.company);
          if (message.position) params.set("position", message.position);
          const headers = await getAuthHeaders();
          const resp = await safeFetch(`${baseUrl}/api/applications/lookup?${params.toString()}`, { headers });
          if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
          const data = await resp.json();
          return { success: true, data };
        } catch (err) {
          return { success: false, error: err.message };
        }
      }

      case "mark_application_status": {
        try {
          const headers = await getAuthHeaders({ "Content-Type": "application/json" });
          const resp = await safeFetch(`${baseUrl}/api/applications`, {
            method: "PATCH",
            headers,
            body: JSON.stringify({
              company: message.company || "",
              position: message.position || "",
              job_url: message.job_url || "",
              status: message.status || "Applied",
            }),
          });
          const data = await resp.json();
          return { success: resp.ok, data };
        } catch (err) {
          return { success: false, error: err.message };
        }
      }

      case "auto_mark_applied": {
        try {
          const headers = await getAuthHeaders({ "Content-Type": "application/json" });
          const resp = await safeFetch(`${baseUrl}/api/applications/auto-mark-applied`, {
            method: "POST",
            headers,
            body: JSON.stringify({
              job_url: message.job_url || "",
              referrer: message.referrer || "",
              company: message.company || "",
              page_title: message.page_title || "",
            }),
          });
          let data = {};
          try { data = await resp.json(); } catch { }
          if (!resp.ok) {
            return { success: false, error: data.error || data.detail || `HTTP ${resp.status}` };
          }
          return { success: true, data };
        } catch (err) {
          return { success: false, error: err.message };
        }
      }

      case "undo_auto_applied": {
        try {
          const headers = await getAuthHeaders({ "Content-Type": "application/json" });
          const resp = await safeFetch(`${baseUrl}/api/applications/undo-auto-applied`, {
            method: "POST",
            headers,
            body: JSON.stringify({
              application_id: message.application_id,
              previous_status: message.previous_status || "Prepared",
              previous_applied_at: message.previous_applied_at || "",
            }),
          });
          let data = {};
          try { data = await resp.json(); } catch { }
          if (!resp.ok) {
            return { success: false, error: data.error || data.detail || `HTTP ${resp.status}` };
          }
          return { success: true, data };
        } catch (err) {
          return { success: false, error: err.message };
        }
      }

      case "fetch_pdf_base64": {
        try {
          let path = message.path || "";
          if (!path.startsWith("/")) path = "/" + path;
          const fullUrl = `${baseUrl}${path}`;
          const headers = await getAuthHeaders();
          const resp = await safeFetch(fullUrl, { headers }, 10000);
          if (!resp.ok) throw new Error(`Failed to fetch PDF: HTTP ${resp.status}`);
          const buffer = await resp.arrayBuffer();
          let binary = "";
          const bytes = new Uint8Array(buffer);
          const len = bytes.byteLength;
          const chunkSize = 0x8000;
          for (let i = 0; i < len; i += chunkSize) {
            binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunkSize));
          }
          const base64 = btoa(binary);
          return { success: true, base64 };
        } catch (err) {
          return { success: false, error: err.message };
        }
      }

      case "answer_question":
      case "ask_form_copilot": {
        try {
          const headers = await getAuthHeaders({ "Content-Type": "application/json" });
          const questionText = message.question || message.field_label || message.field_context || "";
          if (!questionText) {
            return { success: false, error: "Question cannot be empty." };
          }
          const resp = await safeFetch(`${baseUrl}/api/answer-form-question`, {
            method: "POST",
            headers,
            body: JSON.stringify({
              question: questionText,
              company: message.company || "",
              position: message.position || "",
              description: message.description || message.field_context || "",
              language: message.language || "de",
            }),
          }, 15000);
          const data = await resp.json();
          if (!resp.ok) {
            throw new Error(data.message || data.error || data.detail || `HTTP ${resp.status}`);
          }
          return { success: true, answer: data.answer || "", data };
        } catch (err) {
          return { success: false, error: err.message };
        }
      }

      case "ai_form_autofill": {
        try {
          const headers = await getAuthHeaders({ "Content-Type": "application/json" });
          const resp = await safeFetch(`${baseUrl}/api/ai-form-autofill`, {
            method: "POST",
            headers,
            body: JSON.stringify({
              url: message.url || "",
              company: message.company || "",
              position: message.position || "",
              description: message.description || "",
              fields: message.fields || [],
            }),
          }, 35000);
          const data = await resp.json();
          if (!resp.ok || data.success === false) {
            throw new Error(data.message || data.error || data.detail || `HTTP ${resp.status}`);
          }
          return { success: true, resolutions: data.resolutions || [], data };
        } catch (err) {
          return { success: false, error: err.message };
        }
      }

      case "get_learned_fields": {
        try {
          const local = await chrome.storage.local.get(["learned_fields"]);
          let fields = local.learned_fields || {};

          try {
            const headers = await getAuthHeaders();
            const resp = await safeFetch(`${baseUrl}/api/profile/custom-fields`, { method: "GET", headers });
            if (resp.ok) {
              const data = await resp.json();
              if (data && data.fields) {
                fields = { ...fields, ...data.fields };
                await chrome.storage.local.set({ learned_fields: fields });
              }
            }
          } catch {
            // Dashboard offline, use local storage
          }

          return { success: true, fields };
        } catch (err) {
          return { success: false, error: err.message };
        }
      }

      case "save_learned_fields": {
        try {
          const newFields = message.fields || {};
          const local = await chrome.storage.local.get(["learned_fields"]);
          const merged = { ...(local.learned_fields || {}), ...newFields };
          await chrome.storage.local.set({ learned_fields: merged });

          try {
            const headers = await getAuthHeaders({ "Content-Type": "application/json" });
            await safeFetch(`${baseUrl}/api/profile/custom-fields`, {
              method: "POST",
              headers,
              body: JSON.stringify({ fields: newFields }),
            });
          } catch {
            // Dashboard offline, local storage preserved
          }

          return { success: true, count: Object.keys(merged).length, fields: merged };
        } catch (err) {
          return { success: false, error: err.message };
        }
      }

      case "clear_learned_fields": {
        try {
          await chrome.storage.local.set({ learned_fields: {} });
          try {
            const headers = await getAuthHeaders();
            await safeFetch(`${baseUrl}/api/profile/custom-fields`, {
              method: "DELETE",
              headers,
            });
          } catch {
            // Dashboard offline, local cleared
          }
          return { success: true };
        } catch (err) {
          return { success: false, error: err.message };
        }
      }

      case "discover_seed": {
        try {
          const headers = await getAuthHeaders({ "Content-Type": "application/json" });
          const resp = await safeFetch(`${baseUrl}/api/seeds/discover`, {
            method: "POST",
            headers,
            body: JSON.stringify({
              url: message.url || "",
              ats_type: message.ats_type || "",
              slug: message.slug || "",
              company: message.company || "",
              source: message.source || "extension",
            }),
          });
          if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
          const data = await resp.json();
          return { success: true, data };
        } catch (err) {
          return { success: false, error: err.message };
        }
      }

      default:
        return { success: false, error: `Unknown action: ${message.action}` };
    }
  };

  handler()
    .then((res) => {
      sendResponse(res || { success: true });
    })
    .catch((err) => {
      console.error("[Sarathi] Uncaught background error:", err);
      sendResponse({ success: false, error: err?.message || String(err) });
    });
  return true; // Keep message channel open for async response
});
