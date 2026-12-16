/**
 * Sarathi Popup Controller v1.1
 * Modern glassmorphism UI controller supporting automatic cross-tab session sync,
 * environment switching (Local vs Oracle Cloud), page form inspection, and learned memory management.
 */

document.addEventListener("DOMContentLoaded", async () => {
  // Status & Brand Elements
  const statusContainer = document.getElementById("server-status");
  const statusText = document.getElementById("status-text");
  const detectedPortalEl = document.getElementById("detected-portal");
  const appStatusEl = document.getElementById("app-status");
  const btnMarkApplied = document.getElementById("btn-mark-applied");
  const learnedCountEl = document.getElementById("learned-count");
  const resultBanner = document.getElementById("result-banner");

  // Job Context Elements (Simplify-style)
  const jobPositionEl = document.getElementById("job-position");
  const jobCompanyEl = document.getElementById("job-company");

  // Document Cards Elements (Simplify-style)
  const cvTypeBadge = document.getElementById("cv-type-badge");
  const docCvName = document.getElementById("doc-cv-name");
  const docCvStatus = document.getElementById("doc-cv-status");
  const coverTypeBadge = document.getElementById("cover-type-badge");
  const docCoverName = document.getElementById("doc-cover-name");
  const docCoverStatus = document.getElementById("doc-cover-status");
  const btnFillLabel = document.getElementById("btn-fill-label");

  // Cloud Dashboard Connection Element
  const btnOpenDashboard = document.getElementById("btn-open-dashboard");
  const inputDashboardUrl = document.getElementById("input-dashboard-url");
  const selectEeoPolicy = document.getElementById("select-eeo-policy");
  const btnSaveSettings = document.getElementById("btn-save-settings");

  // User Account Elements
  const userTierEl = document.getElementById("user-tier");
  const userEmailEl = document.getElementById("user-email");
  const btnSyncSession = document.getElementById("btn-sync-session");
  const btnAuthToggle = document.getElementById("btn-auth-toggle");

  // Auth Drawer Elements
  const authDrawer = document.getElementById("auth-drawer");
  const authTitle = document.getElementById("auth-title");
  const authEmailInput = document.getElementById("auth-email");
  const authPasswordInput = document.getElementById("auth-password");
  const btnSubmitAuth = document.getElementById("btn-submit-auth");
  const btnToggleRegister = document.getElementById("btn-toggle-register");
  const btnCloseAuth = document.getElementById("btn-close-auth");
  const authErrorEl = document.getElementById("auth-error");

  // Action Buttons
  const btnFillAll = document.getElementById("btn-fill-all");
  const btnAiAutofill = document.getElementById("btn-ai-autofill");
  const btnAttachFiles = document.getElementById("btn-attach-files");
  const btnInspectFields = document.getElementById("btn-inspect-fields");
  const btnRememberForm = document.getElementById("btn-remember-form");
  const btnViewMemory = document.getElementById("btn-view-memory");
  const chkAiOnly = document.getElementById("chk-ai-only");
  const aiOnlyHint = document.getElementById("ai-only-hint");
  const modeToggleRow = document.getElementById("mode-toggle-row");

  // Drawers
  const inspectDrawer = document.getElementById("inspect-drawer");
  const inspectContent = document.getElementById("inspect-content");
  const btnCloseInspect = document.getElementById("btn-close-inspect");

  const memoryDrawer = document.getElementById("memory-drawer");
  const memoryContent = document.getElementById("memory-content");
  const btnCloseMemory = document.getElementById("btn-close-memory");
  const btnClearMemory = document.getElementById("btn-clear-memory");

  let isRegisterMode = false;
  let isLoggedIn = false;
  let aiOnlyMode = false;

  // 1. Load active tab info
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const activeUrl = tab?.url || "";

  // 2. Identify portal
  const portal = detectPortal(activeUrl);
  detectedPortalEl.textContent = portal;

  // 3. Load saved dashboard URL and settings (default to Cloud Dashboard)
  const stored = await chrome.storage.local.get(["dashboardUrl", "eeo_policy"]);
  let currentDashboardUrl = stored.dashboardUrl || "https://karriere-pipeline.duckdns.org";
  inputDashboardUrl.value = currentDashboardUrl;
  if (selectEeoPolicy) {
    selectEeoPolicy.value = stored.eeo_policy || "skip";
    selectEeoPolicy.addEventListener("change", async () => {
      await chrome.storage.local.set({ eeo_policy: selectEeoPolicy.value });
    });
  }

  if (btnOpenDashboard) {
    btnOpenDashboard.addEventListener("click", () => {
      chrome.tabs.create({ url: currentDashboardUrl });
    });
  }

  // 4. Initial Checks in parallel (so none blocks the others)
  Promise.allSettled([
    loadAuthState(),
    checkHealth(),
    lookupApplication(),
    checkLearnedFields(),
  ]);

  // AI-Only mode toggle (hide heuristic auto-fill buttons, keep AI Fill + copilot)
  try {
    const saved = await chrome.storage.local.get(["aiOnlyMode"]);
    aiOnlyMode = !!saved.aiOnlyMode;
    chkAiOnly.checked = aiOnlyMode;
    applyAiOnlyUi();
  } catch { }

  chkAiOnly.addEventListener("change", async () => {
    aiOnlyMode = chkAiOnly.checked;
    await chrome.storage.local.set({ aiOnlyMode });
    // Also mirror to localStorage so the in-page content script can read it
    // synchronously without an async chrome.storage round-trip.
    try { localStorage.setItem("sarathi_ai_only_mode", String(aiOnlyMode)); } catch { }
    applyAiOnlyUi();
  });

  function applyAiOnlyUi() {
    if (aiOnlyMode) {
      if (btnFillLabel) btnFillLabel.textContent = "AI Autofill This Page";
      btnAttachFiles.style.display = "none";
      btnRememberForm.style.display = "none";
      if (aiOnlyHint) aiOnlyHint.textContent = "pure Gemini reasoning active";
    } else {
      if (btnFillLabel) btnFillLabel.textContent = "Autofill This Page";
      btnAttachFiles.style.display = "";
      btnRememberForm.style.display = "";
      if (aiOnlyHint) aiOnlyHint.textContent = "heuristic + AI active";
    }
  }

  // ── Session & Auth ──
  async function loadAuthState() {
    try {
      const resp = await chrome.runtime.sendMessage({ action: "auth_me" });
      if (resp && resp.success && resp.data?.user) {
        const u = resp.data.user;
        isLoggedIn = true;
        const isGoogle = u.auth_provider === "google" || Boolean(u.google_id);
        const displayName = u.full_name || u.email || "Active User";
        userEmailEl.innerHTML = isGoogle
          ? `<span title="Connected via Google OAuth (Synced with Cloud Dashboard)">${escapeHtml(displayName)}</span>`
          : escapeHtml(displayName);
        const tier = (u.tier || "PRO").toUpperCase();
        userTierEl.textContent = tier;
        userTierEl.className = `user-badge ${tier === "FREE" ? "free" : ""}`;
        btnAuthToggle.textContent = "Logout";
        btnAuthToggle.className = "btn btn-xs btn-outline";
      } else {
        isLoggedIn = false;
        userEmailEl.textContent = "Guest Mode";
        userTierEl.textContent = "GUEST";
        userTierEl.className = "user-badge free";
        btnAuthToggle.textContent = "Sign In";
        btnAuthToggle.className = "btn btn-xs btn-outline";
      }
    } catch {
      isLoggedIn = false;
      userEmailEl.textContent = "Offline Mode";
      userTierEl.textContent = "OFFLINE";
      userTierEl.className = "user-badge free";
      btnAuthToggle.textContent = "Sign In";
    }
  }

  // 1-Click Sync Session from Open Tab
  btnSyncSession.addEventListener("click", async () => {
    btnSyncSession.disabled = true;
    btnSyncSession.textContent = "⏳ Syncing...";
    try {
      const resp = await chrome.runtime.sendMessage({ action: "sync_session" });
      if (resp && resp.success && resp.token) {
        showBanner("success", `<strong>✓ Session Synced!</strong> Connected as <b>${resp.user?.email || "User"}</b>.`);
        await loadAuthState();
        lookupApplication();
        checkLearnedFields();
      } else {
        showBanner(
          "error",
          "No active dashboard tab found with a logged-in session. Open Karriere in your browser or sign in below."
        );
        authDrawer.classList.remove("hidden");
      }
    } catch (err) {
      showBanner("error", `Sync failed: ${err.message}`);
    } finally {
      btnSyncSession.disabled = false;
      btnSyncSession.textContent = "Sync";
    }
  });

  // Auth Toggle
  btnAuthToggle.addEventListener("click", async () => {
    if (isLoggedIn && btnAuthToggle.textContent === "Logout") {
      await chrome.runtime.sendMessage({ action: "auth_logout" });
      isLoggedIn = false;
      authDrawer.classList.add("hidden");
      await loadAuthState();
      lookupApplication();
    } else {
      authDrawer.classList.toggle("hidden");
      authErrorEl.classList.add("hidden");
      inspectDrawer.classList.add("hidden");
      memoryDrawer.classList.add("hidden");
    }
  });

  btnCloseAuth.addEventListener("click", () => {
    authDrawer.classList.add("hidden");
  });

  btnToggleRegister.addEventListener("click", () => {
    isRegisterMode = !isRegisterMode;
    authTitle.textContent = isRegisterMode ? "Create SaaS Account" : "Sign In to Karriere";
    btnSubmitAuth.textContent = isRegisterMode ? "Register" : "Sign In";
    btnToggleRegister.textContent = isRegisterMode ? "Already have account? Sign In" : "Create Account";
    authErrorEl.classList.add("hidden");
  });

  btnSubmitAuth.addEventListener("click", async () => {
    const email = authEmailInput.value.trim();
    const password = authPasswordInput.value.trim();
    if (!email || !password) {
      authErrorEl.textContent = "Email and password are required.";
      authErrorEl.classList.remove("hidden");
      return;
    }

    btnSubmitAuth.disabled = true;
    btnSubmitAuth.textContent = "Connecting...";
    authErrorEl.classList.add("hidden");

    try {
      const action = isRegisterMode ? "auth_register" : "auth_login";
      const resp = await chrome.runtime.sendMessage({
        action,
        email,
        password,
        full_name: isRegisterMode ? email.split("@")[0] : "",
      });

      if (resp && resp.success) {
        authDrawer.classList.add("hidden");
        authEmailInput.value = "";
        authPasswordInput.value = "";
        showBanner("success", `<strong>✓ Signed in</strong> as ${email}`);
        await loadAuthState();
        lookupApplication();
        checkLearnedFields();
      } else {
        authErrorEl.textContent = resp?.error || "Authentication failed.";
        authErrorEl.classList.remove("hidden");
      }
    } catch (err) {
      authErrorEl.textContent = err.message;
      authErrorEl.classList.remove("hidden");
    } finally {
      btnSubmitAuth.disabled = false;
      btnSubmitAuth.textContent = isRegisterMode ? "Register" : "Sign In";
    }
  });

  // ── Health & Context ──
  async function checkHealth() {
    try {
      const resp = await chrome.runtime.sendMessage({ action: "check_health" });
      if (resp && resp.success) {
        statusContainer.className = "sarathi-status connected";
        statusText.textContent = "Online";
      } else {
        statusContainer.className = "sarathi-status disconnected";
        statusText.textContent = "Offline";
      }
    } catch {
      statusContainer.className = "sarathi-status disconnected";
      statusText.textContent = "Offline";
    }
  }

  function copyTextToClipboard(text, btn) {
    if (!text) return;
    navigator.clipboard.writeText(text).then(() => {
      const orig = btn.textContent;
      btn.textContent = "✓ Copied";
      btn.classList.add("copied");
      setTimeout(() => {
        btn.textContent = orig;
        btn.classList.remove("copied");
      }, 1500);
    }).catch((err) => {
      console.warn("Clipboard copy failed:", err);
    });
  }

  let currentMatchedApp = null;

  async function lookupApplication() {
    if (!activeUrl || !activeUrl.startsWith("http")) {
      if (appStatusEl) appStatusEl.textContent = "Not a job page";
      if (jobPositionEl) jobPositionEl.textContent = "Browse to a job posting";
      if (jobCompanyEl) jobCompanyEl.textContent = "No portal active";
      btnMarkApplied?.classList.add("hidden");
      if (cvTypeBadge) {
        cvTypeBadge.className = "badge badge-subtle";
        cvTypeBadge.textContent = "Profile";
      }
      if (docCvName) docCvName.textContent = "Candidate_CV.pdf";
      if (docCvStatus) {
        docCvStatus.textContent = "● Ready";
        docCvStatus.className = "doc-status-indicator neutral";
      }
      if (coverTypeBadge) {
        coverTypeBadge.className = "badge badge-subtle";
        coverTypeBadge.textContent = "Optional";
      }
      if (docCoverName) docCoverName.textContent = "Optional";
      if (docCoverStatus) {
        docCoverStatus.textContent = "○ Optional";
        docCoverStatus.className = "doc-status-indicator muted";
      }
      return;
    }
    try {
      let pageDetails = { company: "", title: "", referrer: "" };
      if (tab?.id) {
        try {
          const [{ result }] = await chrome.scripting.executeScript({
            target: { tabId: tab.id },
            func: () => {
              const h1 = document.querySelector("h1, [data-automation-id*='jobTitle'], .job-title, [class*='JobTitle']");
              const metaCo = document.querySelector("meta[property='og:site_name'], meta[name='company']");
              let title = h1 ? (h1.innerText || "").trim() : "";
              if (!title && document.title) {
                title = document.title.split(/[-–|]/)[0].trim();
              }
              let company = metaCo ? (metaCo.getAttribute("content") || "").trim() : "";
              if (!company) {
                const host = window.location.hostname.toLowerCase();
                const mWd = host.match(/^([a-z0-9\-]+)\.(?:wd\d+\.)?myworkdayjobs\.com$/i);
                if (mWd && !["jobs", "www", "apply"].includes(mWd[1])) {
                  company = mWd[1].replace(/-/g, " ");
                }
                const mPer = host.match(/^([a-z0-9\-]+)\.(?:jobs\.personio\.de|personio\.de)$/i);
                if (mPer && !["jobs", "www"].includes(mPer[1])) {
                  company = mPer[1].replace(/-/g, " ");
                }
              }
              if (!company && /myworkdayjobs/i.test(window.location.hostname)) {
                const pathParts = window.location.pathname.split("/").filter(Boolean);
                const seg = pathParts.find(p => !/^[a-z]{2}(-[a-z]{2})?$/i.test(p) && !/^(job|jobs|apply)$/i.test(p));
                if (seg) company = seg.replace(/-/g, " ");
              }
              if (!company) {
                const logoImg = document.querySelector("header img, [class*='logo'] img, img[alt*='logo' i]");
                if (logoImg?.alt) company = logoImg.alt.replace(/logo/i, "").trim();
              }
              return {
                title: title || "",
                company: company || "",
                referrer: document.referrer || "",
              };
            },
          });
          if (result) pageDetails = result;
        } catch { }
      }

      // Fallback: extract ATS company slug directly from activeUrl if scripting returned empty
      let finalCompany = pageDetails.company || "";
      if (!finalCompany && activeUrl) {
        try {
          const u = new URL(activeUrl);
          const host = u.hostname.toLowerCase();
          const mWd = host.match(/^([a-z0-9\-]+)\.(?:wd\d+\.)?myworkdayjobs\.com$/i);
          if (mWd && !["jobs", "www", "apply"].includes(mWd[1])) {
            finalCompany = mWd[1].replace(/-/g, " ");
          }
          const mPer = host.match(/^([a-z0-9\-]+)\.(?:jobs\.personio\.de|personio\.de)$/i);
          if (mPer && !["jobs", "www"].includes(mPer[1])) {
            finalCompany = mPer[1].replace(/-/g, " ");
          }
          if (!finalCompany && /myworkdayjobs/i.test(host)) {
            const seg = u.pathname.split("/").filter(Boolean).find(p => !/^[a-z]{2}(-[a-z]{2})?$/i.test(p) && !/^(job|jobs|apply)$/i.test(p));
            if (seg) finalCompany = seg.replace(/-/g, " ");
          }
        } catch { }
      }

      const resp = await chrome.runtime.sendMessage({
        action: "lookup_application",
        url: activeUrl,
        referrer: pageDetails.referrer || "",
        company: finalCompany || "",
      });

      if (resp && resp.success && resp.data?.found) {
        currentMatchedApp = resp.data;
        const isApplied = (resp.data.status || "").toLowerCase() === "applied";
        if (jobPositionEl) jobPositionEl.textContent = resp.data.position || pageDetails.title || "Job Application";
        if (jobCompanyEl) jobCompanyEl.textContent = resp.data.company || "Tailored";

        if (appStatusEl) {
          appStatusEl.className = "badge success";
          appStatusEl.textContent = isApplied ? "✓ Applied" : "✓ Tailored Application Ready";
        }
        if (btnMarkApplied) {
          if (!isApplied) btnMarkApplied.classList.remove("hidden");
          else btnMarkApplied.classList.add("hidden");
        }

        if (cvTypeBadge) {
          cvTypeBadge.className = "badge success";
          cvTypeBadge.textContent = "Tailored";
        }
        if (docCvName) docCvName.textContent = resp.data.cv_filename || "Tailored_CV.pdf";
        if (docCvStatus) {
          docCvStatus.textContent = "● Ready (Tailored)";
          docCvStatus.className = "doc-status-indicator ready";
        }

        if (coverTypeBadge) {
          coverTypeBadge.className = resp.data.cover_filename ? "badge success" : "badge badge-subtle";
          coverTypeBadge.textContent = resp.data.cover_filename ? "Tailored" : "Optional";
        }
        if (docCoverName) {
          docCoverName.textContent = resp.data.cover_filename || "Not Required";
        }
        if (docCoverStatus) {
          docCoverStatus.textContent = resp.data.cover_filename ? "● Ready (Tailored)" : "○ Optional";
          docCoverStatus.className = resp.data.cover_filename ? "doc-status-indicator ready" : "doc-status-indicator muted";
        }
      } else {
        currentMatchedApp = null;
        if (jobPositionEl) jobPositionEl.textContent = pageDetails.title || "Job Application";
        if (jobCompanyEl) jobCompanyEl.textContent = pageDetails.company || portal;

        if (appStatusEl) {
          appStatusEl.className = "badge badge-subtle";
          appStatusEl.textContent = "Verified Profile Ready";
        }
        btnMarkApplied?.classList.add("hidden");

        if (cvTypeBadge) {
          cvTypeBadge.className = "badge badge-subtle";
          cvTypeBadge.textContent = "Profile";
        }
        if (docCvName) docCvName.textContent = "Candidate_CV.pdf";
        if (docCvStatus) {
          docCvStatus.textContent = "● Verified Profile";
          docCvStatus.className = "doc-status-indicator ready";
        }

        if (coverTypeBadge) {
          coverTypeBadge.className = "badge badge-subtle";
          coverTypeBadge.textContent = "Optional";
        }
        if (docCoverName) docCoverName.textContent = "Optional";
        if (docCoverStatus) {
          docCoverStatus.textContent = "○ Optional";
          docCoverStatus.className = "doc-status-indicator muted";
        }
      }
    } catch {
      if (appStatusEl) appStatusEl.textContent = "Offline Mode";
      btnMarkApplied?.classList.add("hidden");
      if (cvTypeBadge) {
        cvTypeBadge.className = "badge badge-subtle";
        cvTypeBadge.textContent = "Profile";
      }
      if (docCvName) docCvName.textContent = "Candidate_CV.pdf";
      if (docCvStatus) {
        docCvStatus.textContent = "● Ready";
        docCvStatus.className = "doc-status-indicator neutral";
      }
      if (coverTypeBadge) {
        coverTypeBadge.className = "badge badge-subtle";
        coverTypeBadge.textContent = "Optional";
      }
      if (docCoverName) docCoverName.textContent = "Optional";
      if (docCoverStatus) {
        docCoverStatus.textContent = "○ Optional";
        docCoverStatus.className = "doc-status-indicator muted";
      }
    }
  }

  btnMarkApplied?.addEventListener("click", async () => {
    if (!currentMatchedApp) return;
    btnMarkApplied.disabled = true;
    btnMarkApplied.textContent = "⏳ Updating...";
    try {
      const resp = await chrome.runtime.sendMessage({
        action: "mark_application_status",
        company: currentMatchedApp.company,
        position: currentMatchedApp.position,
        job_url: currentMatchedApp.job_url || activeUrl,
        status: "Applied",
      });
      if (resp && resp.success) {
        currentMatchedApp.status = "Applied";
        appStatusEl.textContent = `✓ Applied (${currentMatchedApp.company || "Tailored"})`;
        btnMarkApplied.classList.add("hidden");
        showBanner("success", `<strong>✓ Marked as Applied in CRM!</strong>`);
      } else {
        showBanner("error", `Could not update status: ${resp?.error || "Unknown error"}`);
      }
    } catch (err) {
      showBanner("error", `Failed: ${err.message}`);
    } finally {
      btnMarkApplied.disabled = false;
      btnMarkApplied.textContent = "✓ Mark Applied";
    }
  });

  async function checkLearnedFields() {
    try {
      const resp = await chrome.runtime.sendMessage({ action: "get_learned_fields" });
      if (resp && resp.success && resp.fields) {
        const count = Object.keys(resp.fields).length;
        learnedCountEl.className = count > 0 ? "badge success" : "badge badge-subtle";
        learnedCountEl.textContent = `${count} Saved`;
      } else {
        learnedCountEl.textContent = "0 Saved";
      }
    } catch {
      learnedCountEl.textContent = "Offline";
    }
  }

  function detectPortal(url) {
    const u = (url || "").toLowerCase();
    if (u.includes("greenhouse.io") || u.includes("gh_jid")) return "GREENHOUSE";
    if (u.includes("personio.de") || u.includes("personio.com") || u.includes("personio")) return "PERSONIO";
    if (u.includes("ashbyhq.com") || u.includes("ashby")) return "ASHBY";
    if (u.includes("myworkdayjobs.com") || u.includes("workday")) return "WORKDAY";
    if (u.includes("jobs.lever.co") || u.includes("lever.co")) return "LEVER";
    if (u.includes("smartrecruiters.com")) return "SMARTRECRUITERS";
    if (u.includes("apply.workable.com") || u.includes("workable.com")) return "WORKABLE";
    if (u.includes("bamboohr.com")) return "BAMBOOHR";
    if (u.includes("recruitee.com")) return "RECRUITEE";
    if (u.includes("taleo.net")) return "TALEO";
    if (u.includes("successfactors.eu") || u.includes("successfactors.com") || u.includes("jobs2web.com")) return "SUCCESSFACTORS";
    if (u.includes("icims.com")) return "ICIMS";
    if (u.includes("softgarden.io")) return "SOFTGARDEN";
    if (u.includes("join.com")) return "JOIN";
    if (u.includes("breezy.hr")) return "BREEZYHR";
    if (u.includes("teamtailor.com")) return "TEAMTAILOR";
    if (u.includes("jobvite.com")) return "JOBVITE";
    if (u.includes("linkedin.com")) return "LINKEDIN";
    if (u.includes("xing.com")) return "XING";
    if (u.includes("indeed.com") || u.includes("indeed.de")) return "INDEED";
    return "CAREER PORTAL";
  }

  function showBanner(type, message) {
    resultBanner.className = `result-banner ${type}`;
    resultBanner.innerHTML = message;
    resultBanner.classList.remove("hidden");
  }

  // ── Actions ──
  async function sendTabMessageWithRetry(tabId, message) {
    try {
      return await chrome.tabs.sendMessage(tabId, message);
    } catch (err) {
      if (err.message && err.message.includes("Receiving end does not exist")) {
        try {
          if (chrome.scripting) {
            await chrome.scripting.insertCSS({ target: { tabId }, files: ["content.css"] }).catch(() => {});
            await chrome.scripting.executeScript({ target: { tabId }, files: ["content.js"] });
            await new Promise((r) => setTimeout(r, 200));
            return await chrome.tabs.sendMessage(tabId, message);
          }
        } catch (injectErr) {
          throw new Error(`Content script auto-inject failed: ${injectErr.message}`);
        }
      }
      throw err;
    }
  }

  btnFillAll.addEventListener("click", async () => {
    btnFillAll.disabled = true;
    btnFillAll.innerHTML = `<span class="btn-icon">⏳</span><span class="btn-label">${aiOnlyMode ? "AI Autofilling..." : "Autofilling Application..."}</span>`;
    resultBanner.classList.add("hidden");

    try {
      const actionToTrigger = aiOnlyMode ? "trigger_ai_auto_fill" : "trigger_auto_fill";
      const response = await sendTabMessageWithRetry(tab.id, {
        action: actionToTrigger,
        mode: "full",
      });

      if (response && response.success) {
        const fileList = response.attachedFiles && response.attachedFiles.length > 0
          ? `<br><small style="opacity:0.9;font-size:11px;display:block;margin-top:4px;"><b>Attached:</b> ${response.attachedFiles.join(", ")}</small>`
          : "";
        const aiInfo = response.aiFilledCount ? ` (including <b>${response.aiFilledCount}</b> resolved by AI)` : "";
        showBanner(
          "success",
          `<strong>✓ Auto-Fill Complete!</strong> Filled <b>${response.filledCount}</b> fields${aiInfo} and attached <b>${response.attachedCount}</b> files.${fileList}`
        );
        if (response.attachedCount > 0) {
          if (docCvStatus) {
            docCvStatus.textContent = "● Attached";
            docCvStatus.className = "doc-status-indicator ready";
          }
          if (docCoverStatus && currentMatchedApp?.cover_filename) {
            docCoverStatus.textContent = "● Attached";
            docCoverStatus.className = "doc-status-indicator ready";
          }
        }
      } else {
        showBanner("error", response?.error || "Could not fill form on this tab. Ensure form is visible.");
      }
    } catch (err) {
      showBanner("error", `Could not connect to active page: ${err.message}. Refresh tab and retry.`);
    } finally {
      btnFillAll.disabled = false;
      btnFillAll.innerHTML = `<span class="btn-icon"></span><span class="btn-label" id="btn-fill-label">Autofill This Page</span>`;
    }
  });

  if (btnAiAutofill) {
    btnAiAutofill.addEventListener("click", async () => {
      btnFillAll.click();
    });
  }

  btnAttachFiles.addEventListener("click", async () => {
    btnAttachFiles.disabled = true;
    btnAttachFiles.innerHTML = `<span>⏳ Attaching...</span>`;
    resultBanner.classList.add("hidden");

    try {
      const response = await sendTabMessageWithRetry(tab.id, {
        action: "trigger_auto_fill",
        mode: "files_only",
      });

      if (response && response.success) {
        const fileList = response.attachedFiles && response.attachedFiles.length > 0
          ? `<br><small style="opacity:0.9;font-size:11px;display:block;margin-top:4px;"><b>Attached:</b> ${response.attachedFiles.join(", ")}</small>`
          : "";
        showBanner("success", `<strong>✓ Files Attached!</strong> Uploaded ${response.attachedCount} document(s).${fileList}`);
      } else {
        showBanner("error", response?.error || "Could not find file upload inputs on page.");
      }
    } catch (err) {
      showBanner("error", `Failed: ${err.message}`);
    } finally {
      btnAttachFiles.disabled = false;
      btnAttachFiles.innerHTML = `<span class="btn-icon"></span><span class="btn-label">Attach Documents</span>`;
    }
  });

  if (btnRememberForm) {
    btnRememberForm.addEventListener("click", async () => {
      btnRememberForm.disabled = true;
      btnRememberForm.innerHTML = `<span>⏳ Saving...</span>`;
      resultBanner.classList.add("hidden");

      try {
        const response = await sendTabMessageWithRetry(tab.id, {
          action: "snapshot_manual_answers",
        });

        if (response && response.success) {
          showBanner("success", `<strong>✓ Form Remembered!</strong> Saved ${response.count} custom answer(s) to memory.`);
          checkLearnedFields();
        } else {
          showBanner("info", response?.message || "No filled custom fields found to save.");
        }
      } catch (err) {
        showBanner("error", `Failed: ${err.message}`);
      } finally {
        btnRememberForm.disabled = false;
        btnRememberForm.innerHTML = `<span class="btn-icon"></span><span class="btn-label">Remember This Form</span>`;
      }
    });
  }

  // ── Inspect Form Drawer ──
  btnInspectFields.addEventListener("click", async () => {
    authDrawer.classList.add("hidden");
    memoryDrawer.classList.add("hidden");
    inspectDrawer.classList.toggle("hidden");

    if (inspectDrawer.classList.contains("hidden")) return;

    inspectContent.innerHTML = `<div style="padding:10px;text-align:center;color:#94a3b8;">Scanning active webpage...</div>`;

    try {
      const resp = await sendTabMessageWithRetry(tab.id, { action: "inspect_fields" });
      if (resp && resp.success && resp.fields) {
        if (resp.fields.length === 0) {
          inspectContent.innerHTML = `<div style="padding:10px;text-align:center;color:#94a3b8;">No interactive form fields detected on this page.</div>`;
          return;
        }

        inspectContent.innerHTML = `
          <div style="margin-bottom:6px;font-size:10px;color:#94a3b8;">
            Found <b>${resp.count}</b> fields (${resp.fileInputs} file uploaders, ${resp.textareas} textareas):
          </div>
          ${resp.fields
            .map(
              (f) => `
            <div class="field-inspect-item">
              <span class="field-inspect-key">${escapeHtml(f.label)}</span>
              <span class="field-inspect-tag">${escapeHtml(f.type || f.tag)}</span>
            </div>
          `
            )
            .join("")}
        `;
      } else {
        inspectContent.innerHTML = `<div style="padding:10px;color:#ef4444;">Could not inspect page: ${resp?.error || "Unknown error"}</div>`;
      }
    } catch (err) {
      inspectContent.innerHTML = `<div style="padding:10px;color:#ef4444;">Please refresh the job application tab and retry. (${err.message})</div>`;
    }
  });

  btnCloseInspect.addEventListener("click", () => {
    inspectDrawer.classList.add("hidden");
  });

  // ── Learned Memory Drawer ──
  btnViewMemory.addEventListener("click", async () => {
    authDrawer.classList.add("hidden");
    inspectDrawer.classList.add("hidden");
    memoryDrawer.classList.toggle("hidden");

    if (memoryDrawer.classList.contains("hidden")) return;

    memoryContent.innerHTML = `<div style="padding:10px;text-align:center;color:#94a3b8;">Loading saved answers...</div>`;

    try {
      const resp = await chrome.runtime.sendMessage({ action: "get_learned_fields" });
      if (resp && resp.success && resp.fields) {
        const entries = Object.entries(resp.fields);
        if (entries.length === 0) {
          memoryContent.innerHTML = `
            <div style="padding:10px;text-align:center;color:#94a3b8;">
              No custom answers saved yet. Click <b>"Remember"</b> on any filled job form to save answers for future applications.
            </div>
          `;
          return;
        }

        memoryContent.innerHTML = entries
          .map(
            ([key, val]) => `
          <div class="memory-item">
            <div style="overflow:hidden;padding-right:6px;">
              <div style="font-weight:600;color:#38bdf8;font-size:11px;">${escapeHtml(key)}</div>
              <div style="color:#94a3b8;font-size:10px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(String(val))}</div>
            </div>
          </div>
        `
          )
          .join("");
      }
    } catch (err) {
      memoryContent.innerHTML = `<div style="padding:10px;color:#ef4444;">Failed to load memory: ${err.message}</div>`;
    }
  });

  btnCloseMemory.addEventListener("click", () => {
    memoryDrawer.classList.add("hidden");
  });

  btnClearMemory.addEventListener("click", async () => {
    if (!confirm("Are you sure you want to clear all remembered form answers?")) return;
    try {
      await chrome.runtime.sendMessage({ action: "clear_learned_fields" });
      await chrome.storage.local.set({ learned_fields: {} });
      memoryContent.innerHTML = `<div style="padding:10px;text-align:center;color:#10b981;">✓ All custom memory cleared.</div>`;
      checkLearnedFields();
    } catch (err) {
      memoryContent.innerHTML = `<div style="padding:10px;color:#ef4444;">Failed to clear: ${err.message}</div>`;
    }
  });

  // Save Settings
  btnSaveSettings.addEventListener("click", async () => {
    let val = inputDashboardUrl.value.trim().replace(/\/+$/, "");
    if (!val) {
      val = "https://karriere-pipeline.duckdns.org";
    }
    const eeoVal = selectEeoPolicy?.value || "skip";
    await chrome.storage.local.set({ dashboardUrl: val, eeo_policy: eeoVal });
    inputDashboardUrl.value = val;
    currentDashboardUrl = val;
    btnSaveSettings.textContent = "✓ Saved";
    setTimeout(() => {
      btnSaveSettings.textContent = "Save";
    }, 1500);
    checkHealth();
    lookupApplication();
  });

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }
});
