/**
 * Sarathi Content Script
 * Auto-fills ATS job application forms, uploads tailored CV/Cover Letter PDFs,
 * and provides inline AI Copilot buttons for custom open-ended questions.
 */

(() => {
  "use strict";

  // Guard against multiple injections
  if (window.__sarathi_injected) return;
  window.__sarathi_injected = true;

  // ── Auto-Sync Session from Karriere Pipeline Dashboard (Google OAuth & JWT) ──
  function checkAndBroadcastDashboardSession() {
    try {
      const isDashboard =
        document.querySelector(".kjc-app-header") ||
        document.querySelector(".kjc-pipeline-mark") ||
        document.querySelector("#kjc-auth-container") ||
        (document.title && document.title.includes("Karriere Pipeline")) ||
        window.location.port === "8000" ||
        window.location.port === "8001";

      if (!isDashboard) return false;

      let token =
        localStorage.getItem("karriere_auth_token") ||
        localStorage.getItem("token") ||
        localStorage.getItem("authToken") ||
        localStorage.getItem("jwt");

      let user = null;
      try {
        const uStr = localStorage.getItem("karriere_user") || localStorage.getItem("user") || localStorage.getItem("currentUser");
        if (uStr) user = JSON.parse(uStr);
      } catch { }

      // Check Supabase GoTrue Auth storage (sb-*-auth-token)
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

      if (token) {
        chrome.runtime.sendMessage({
          action: "auto_sync_dashboard_session",
          token,
          user,
          origin: window.location.origin,
        }).catch(() => { });
        return true;
      }
    } catch { }
    return false;
  }

  try {
    checkAndBroadcastDashboardSession();
    window.addEventListener("storage", (e) => {
      if (e.key === "karriere_auth_token" || e.key === "karriere_user" || (e.key && e.key.startsWith("sb-"))) {
        checkAndBroadcastDashboardSession();
      }
    });
    window.addEventListener("karriere_auth_changed", () => {
      checkAndBroadcastDashboardSession();
    });
  } catch { }

  // ── Fuzzy Text Matching (Adapted from auto-apply) ──
  function fuzzyScore(needle, haystack) {
    if (!needle || !haystack) return 0;
    const a = String(needle).toLowerCase().trim();
    const b = String(haystack).toLowerCase().trim();
    if (a === b) return 1.0;
    const escaped = a.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    if (new RegExp(`(?:^|\\s|[_-])${escaped}(?:$|\\s|[_-])`, "i").test(b)) return 0.85;
    const aWords = a.split(/\s+/).filter(w => w.length > 1);
    const bWords = b.split(/\s+/).filter(w => w.length > 1);
    if (aWords.length === 0 || bWords.length === 0) return 0;
    const overlap = aWords.filter(w => bWords.some(bw => bw === w));
    return (overlap.length / Math.max(aWords.length, bWords.length)) * 0.7;
  }

  // ── Standards-Based ISO-3166 & Telephony & Address Engine ──

  const ISO_COUNTRIES = {
    "DE": ["deutschland", "germany", "de", "deu", "federal republic of germany", "allemagne"],
    "AT": ["österreich", "oesterreich", "austria", "at", "aut"],
    "CH": ["schweiz", "suisse", "switzerland", "svizzera", "ch", "che"],
    "GB": ["united kingdom", "uk", "great britain", "gb", "gbr", "england"],
    "US": ["united states", "united states of america", "usa", "us"],
    "CA": ["canada", "ca", "can"],
    "IN": ["india", "in", "ind", "bharat"],
    "NP": ["nepal", "np", "npl"],
    "FR": ["france", "fr", "fra", "frankreich"],
    "NL": ["netherlands", "niederlande", "nl", "nld", "holland"],
    "PL": ["poland", "polen", "pl", "pol"],
    "ES": ["spain", "spanien", "es", "esp", "españa"],
    "IT": ["italy", "italien", "it", "ita", "italia"],
  };

  const ISO_GERMAN_STATES = {
    "DE-NW": ["nordrhein-westfalen", "nrw", "north rhine-westphalia", "nordrhein westfalen"],
    "DE-BY": ["bayern", "bavaria"],
    "DE-BW": ["baden-württemberg", "baden-wuerttemberg", "baden wuerttemberg"],
    "DE-BE": ["berlin"],
    "DE-BB": ["brandenburg"],
    "DE-HB": ["bremen"],
    "DE-HH": ["hamburg"],
    "DE-HE": ["hessen", "hesse"],
    "DE-MV": ["mecklenburg-vorpommern"],
    "DE-NI": ["niedersachsen", "lower saxony"],
    "DE-RP": ["rheinland-pfalz", "rhineland-palatinate"],
    "DE-SL": ["saarland"],
    "DE-SN": ["sachsen", "saxony"],
    "DE-ST": ["sachsen-anhalt", "saxony-anhalt"],
    "DE-SH": ["schleswig-holstein"],
    "DE-TH": ["thüringen", "thueringen", "thuringia"],
  };

  function getCountryCode(countryStr) {
    const s = String(countryStr || "").trim().toLowerCase();
    if (!s) return "";
    for (const [code, aliases] of Object.entries(ISO_COUNTRIES)) {
      if (s === code.toLowerCase() || aliases.includes(s)) return code;
    }
    return "";
  }

  function getCountryAliases(countryStr) {
    const code = getCountryCode(countryStr);
    if (!code) {
      const s = String(countryStr || "").trim().toLowerCase();
      return s ? [s] : [];
    }
    return Array.from(new Set([code.toLowerCase(), ...ISO_COUNTRIES[code]]));
  }

  function getStateAliases(stateStr, postalCode = "") {
    const s = String(stateStr || "").trim().toLowerCase();
    if (s) {
      for (const [code, aliases] of Object.entries(ISO_GERMAN_STATES)) {
        if (s === code.toLowerCase() || aliases.includes(s)) return aliases;
      }
      return [s];
    }
    const p = String(postalCode || "").trim();
    if (!p) return [];
    if (p.startsWith("4")) return ISO_GERMAN_STATES["DE-NW"];
    if (p.startsWith("8") || p.startsWith("9")) return ISO_GERMAN_STATES["DE-BY"];
    if (p.startsWith("1")) return ISO_GERMAN_STATES["DE-BE"];
    if (p.startsWith("7")) return ISO_GERMAN_STATES["DE-BW"];
    if (p.startsWith("6")) return ISO_GERMAN_STATES["DE-HE"];
    if (p.startsWith("2")) return ISO_GERMAN_STATES["DE-HH"];
    if (p.startsWith("0")) return ISO_GERMAN_STATES["DE-SN"];
    if (p.startsWith("3")) return ISO_GERMAN_STATES["DE-NI"];
    if (p.startsWith("5")) return ISO_GERMAN_STATES["DE-RP"];
    return [];
  }

  function isPlaceholderName(value) {
    const v = String(value || "").trim();
    if (!v || v.includes("@")) return true;
    if (/^your\b.*\bname$/i.test(v)) return true;
    return /^(your\s+(full\s+)?name|full\s+name|first\s+name|last\s+name|candidate\s+name|john\s+doe|jane\s+doe)$/i.test(v);
  }

  function isPlaceholderEmail(value) {
    const v = String(value || "").trim();
    if (!v) return true;
    return /^(your\.email@example\.(com|org)|you@example\.(com|org)|email@example\.(com|org)|name@example\.(com|org))$/i.test(v);
  }

  function cleanProfileIdentity(profile) {
    return {
      name: isPlaceholderName(profile.name) ? "" : String(profile.name || "").trim(),
      email: isPlaceholderEmail(profile.email) ? "" : String(profile.email || "").trim(),
    };
  }

  function toTriBool(value) {
    if (value === true || value === false) return value;
    if (value === 1 || value === 0) return Boolean(value);
    const s = String(value ?? "").trim().toLowerCase();
    if (["true", "yes", "ja", "1", "y"].includes(s)) return true;
    if (["false", "no", "nein", "0", "n"].includes(s)) return false;
    return null;
  }

  function isTravelReady(value) {
    const tri = toTriBool(value);
    if (tri !== null) return tri;
    const s = String(value ?? "").trim().toLowerCase();
    if (!s) return false;
    if (/\b(no|nein|none|nicht|kein|keine|not)\b/.test(s) || s === "0") return false;
    return /\b(yes|ja|reisebereit|willing|ready|flexible|occasional|limited|full|25|50|100)\b/.test(s);
  }

  function computeAdult(birthday) {
    const m = String(birthday || "").trim().match(/^(\d{4})[-./](\d{1,2})[-./](\d{1,2})$/) ||
      String(birthday || "").trim().match(/^(\d{1,2})[-./](\d{1,2})[-./](\d{4})$/);
    if (!m) return null;
    let year, month, day;
    if (m[1].length === 4) { year = parseInt(m[1], 10); month = parseInt(m[2], 10); day = parseInt(m[3], 10); }
    else { day = parseInt(m[1], 10); month = parseInt(m[2], 10); year = parseInt(m[3], 10); }
    if (!year || !month || !day) return null;
    const today = new Date();
    let age = today.getFullYear() - year;
    const beforeBirthday = (today.getMonth() + 1 < month) || (today.getMonth() + 1 === month && today.getDate() < day);
    if (beforeBirthday) age--;
    return age >= 18;
  }

  async function setFieldValue(el, value, aliases) {
    if (!el) return false;
    const tag = el.tagName;
    const role = el.getAttribute("role") || "";
    const isCustom = tag === "BUTTON" || role === "combobox" || role === "listbox" ||
      el.classList.contains("select") || Boolean(el.closest(".select__container, [class*='select-container'], .sapMSlt"));
    if (isCustom) {
      const ok = await handleCustomDropdown(el, aliases || value);
      if (ok) return true;
      if (tag === "SELECT" || tag === "INPUT" || tag === "TEXTAREA") return setNativeValue(el, value);
      return false;
    }
    if (tag === "SELECT") return setNativeValue(el, aliases || value);
    if (tag === "INPUT" || tag === "TEXTAREA" || el.isContentEditable) return setNativeValue(el, value);
    return false;
  }

  function parsePhoneNumber(rawPhone, defaultCountry = "DE") {
    const raw = String(rawPhone || "").trim();
    const cleaned = raw.replace(/[^\d+]/g, "");

    let dialCode = "+49";
    let dialCodeDigits = "49";
    let nationalDigits = "";

    if (cleaned.startsWith("+49")) {
      dialCode = "+49";
      dialCodeDigits = "49";
      nationalDigits = cleaned.substring(3).replace(/^0+/, "");
    } else if (cleaned.startsWith("0049")) {
      dialCode = "+49";
      dialCodeDigits = "49";
      nationalDigits = cleaned.substring(4).replace(/^0+/, "");
    } else if (cleaned.startsWith("+")) {
      const m = cleaned.match(/^(\+\d{1,3})(\d+)$/);
      if (m) {
        dialCode = m[1];
        dialCodeDigits = m[1].replace("+", "");
        nationalDigits = m[2];
      }
    } else if (cleaned.startsWith("0")) {
      dialCode = "+49";
      dialCodeDigits = "49";
      nationalDigits = cleaned.substring(1);
    } else {
      dialCode = "+49";
      dialCodeDigits = "49";
      nationalDigits = cleaned;
    }

    const formattedNational = nationalDigits.length >= 10
      ? `${nationalDigits.slice(0, 3)} ${nationalDigits.slice(3, 6)} ${nationalDigits.slice(6)}`
      : nationalDigits;

    return {
      raw,
      dialCode,
      dialCodeDigits,
      nationalNumber: formattedNational,
      nationalDigits,
      leadingZero: "0" + nationalDigits,
      e164: `${dialCode}${nationalDigits}`,
      international: `${dialCode} ${formattedNational}`,
    };
  }

  function parseAddress(profile) {
    const locStr = String(profile.location || "").trim();
    const rawStreet = String(profile.street || "").trim();
    const rawCity = String(profile.city || "").trim();
    const rawPostal = String(profile.postal_code || profile.postal || "").trim();
    const rawState = String(profile.state || profile.bundesland || "").trim();
    const parts = locStr.split(",").map((p) => p.trim()).filter(Boolean);

    // Never invent an address. Only use values present in the profile or location string.
    let countryRaw = String(profile.country || "").trim();
    if (!countryRaw) {
      for (const part of parts) {
        if (getCountryCode(part)) { countryRaw = part; break; }
      }
    }
    if (!countryRaw && locStr) {
      const lower = locStr.toLowerCase();
      for (const [code, aliases] of Object.entries(ISO_COUNTRIES)) {
        const found = aliases.find((alias) => alias.length > 2 && new RegExp(`(^|[^a-zäöüß])${alias.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}([^a-zäöüß]|$)`, "i").test(lower));
        if (found) { countryRaw = found; break; }
      }
    }

    const postal = rawPostal || (locStr.match(/\b\d{5}\b/)?.[0] || "");
    const streetKeyword = /(?:strasse|straße|street|str\.?|ave|avenue|road|rd\.?|lane|ln\.?|drive|dr\.?|boulevard|weg|allee|platz|gasse|ring|damm|ufer)\b/i;
    let streetFull = rawStreet;
    if (!streetFull) {
      const streetPart = parts.find((p) =>
        !/^\d{5}(?:\s|$)/.test(p) &&
        !getCountryCode(p) &&
        /\d/.test(p) &&
        streetKeyword.test(p)
      );
      if (streetPart) streetFull = streetPart;
    }

    let streetName = streetFull;
    let houseNumber = "";
    if (streetFull) {
      const deMatch = streetFull.match(/^(.*?)\s+(\d+[\s\/\-\w]*)$/);
      if (deMatch) {
        streetName = deMatch[1].trim();
        houseNumber = deMatch[2].trim();
      } else {
        const usMatch = streetFull.match(/^(\d+[\w\-]*)\s+(.*)$/);
        if (usMatch) {
          houseNumber = usMatch[1].trim();
          streetName = usMatch[2].trim();
        }
      }
    }

    let city = rawCity;
    if (!city && postal) {
      const postalPart = parts.find((p) => p.includes(postal));
      if (postalPart) city = postalPart.replace(postal, "").replace(/^[\s,.-]+|[\s,.-]+$/g, "").trim();
    }
    if (!city) {
      const cityPart = parts.find((p) =>
        p !== streetFull &&
        getCountryCode(p) === "" &&
        !/\d/.test(p) &&
        !streetKeyword.test(p)
      );
      if (cityPart) city = cityPart;
    }

    const stateAliases = getStateAliases(rawState, postal);
    const countryAliases = getCountryAliases(countryRaw);

    return {
      streetFull,
      streetName,
      houseNumber,
      line1: streetFull,
      line2: "", // NEVER duplicate line 1
      city,
      postalCode: postal,
      state: stateAliases[0] ? stateAliases[0].replace(/\b\w/g, l => l.toUpperCase()) : "",
      stateAliases,
      country: countryRaw,
      countryAliases,
    };
  }

  // Universal option selectors for custom dropdowns (React Select, Ashby, Lever, Workday, SAP UI5)
  const OPTION_SELECTORS = [
    '.select__option',                      // React Select (Greenhouse, Ashby)
    '[role="option"]',                       // ARIA standard (Lever, Ashby, Greenhouse)
    '[data-automation-id="menu-item"]',     // Workday popup menu items
    '[data-automation-id="promptOption"]',  // Workday prompt options
    '[data-automation-id*="select-item"]',  // Workday select items
    '[data-automation-id="searchResult"]',  // Workday search results
    '.select2-results__option',              // Select2 (legacy ATS)
    '[class*="menu"] [class*="option"]',     // CSS module pattern
    '[class*="listbox"] [class*="option"]',  // ARIA listbox pattern
    'li[class*="option"]',                   // Lever, BambooHR
    '.dropdown-item',                        // Bootstrap-based ATS
    'div[data-value]',                       // Workday custom selects
    '.css-option, [class*="-option"]',       // Emotion/styled-components
    'ul.dropdown-content li',                // Materialize-based
    '[class*="MenuItem"]',                   // MUI Select
    '.sapMSelectListItem',                   // SAP UI5 Select (SuccessFactors)
    '.sapMSelectListItemBase',               // SAP UI5 Base item
    '#sap-ui-static [role="option"]',        // SAP UI5 static container options
    '#sap-ui-static li',                     // SAP UI5 popup list items
  ];

  // React/Vue/Angular/SAP UI5 friendly native value setter (supports input, textarea, select with alias matching)
  function setNativeValue(element, value) {
    if (!element || value === undefined || value === null) return false;
    const isEmpty = Array.isArray(value) ? value.length === 0 : String(value).trim() === "";
    if (isEmpty) return false;
    if (!["INPUT", "TEXTAREA", "SELECT"].includes(element.tagName) && !element.isContentEditable) return false;
    try {
      // ── Semantic Type Safety & Browser Autofill Guards ──
      if (typeof value === "string") {
        const keyInfo = extractFieldKey(element);
        const comb = keyInfo.combined || "";

        // 1. Name fields (Vorname, Nachname, First Name, Last Name): MUST NEVER CONTAIN DIGITS 0-9
        const isNameField = /\b(name|vorname|nachname|firstname|lastname|surname|familienname)\b/i.test(comb) &&
          !/\b(company|employer|school|university|institution|firm|organization|user|file|username)\b/i.test(comb);
        if (isNameField) {
          const stripped = value.replace(/[0-9]/g, "").trim();
          if (!stripped) return false; // Pure numbers rejected from name
          value = stripped;
        }

        // 2. Postal code fields (PLZ / Postleitzahl / ZIP): MUST BE DIGITS, NEVER STREET ADDRESS
        const isPostalField = /\b(postal|zip|plz|postleitzahl)\b/i.test(comb) || comb.includes("postalcode");
        if (isPostalField) {
          if (/[a-zA-Z]/.test(value) || value.length > 10 || /\b(str|straße|strasse|street)\b/i.test(value)) {
            const m = String(value).match(/\b\d{5}\b/);
            value = m ? m[0] : (value.replace(/\D/g, "").slice(0, 5) || "");
            if (!value) return false;
          }
        }

        // 3. City / Ort fields: MUST NEVER CONTAIN STREET NAMES OR DIGITS
        const isCityField = (/\b(city|ort|stadt)\b/i.test(comb) || comb.includes("addresssection_city")) && !/\b(country|land|staat|street|straße|postal|plz)\b/i.test(comb);
        if (isCityField) {
          if (/\b(str|straße|strasse|street|ave|road|weg|gasse|\d+)\b/i.test(value)) {
            const cleanCity = value.replace(/\b(str|straße|strasse|street|ave|road|weg|gasse|\d+)\b.*/i, "").trim().replace(/[ ,.-]+$/, "");
            if (cleanCity) value = cleanCity;
          }
        }

        // 4. Phone extension (Durchwahl / ext): NEVER FULL PHONE NUMBER
        const isExtField = /\b(extension|ext|durchwahl)\b/i.test(comb);
        if (isExtField) {
          if (value.replace(/\D/g, "").length > 5) return false; // Reject full phone number
        }
      }

      if (element.tagName === "SELECT") {
        let bestIdx = -1;
        let bestScore = 0;
        const targets = (Array.isArray(value) ? value : [value])
          .map(v => String(v).toLowerCase().trim())
          .filter(Boolean);

        for (let i = 0; i < element.options.length; i++) {
          const opt = element.options[i];
          const optVal = (opt.value || "").toLowerCase().trim();
          const optText = (opt.textContent || "").toLowerCase().trim();

          for (const target of targets) {
            if (optVal === target || optText === target) {
              bestIdx = i;
              bestScore = 1.0;
              break;
            }
            if (optText.startsWith(target) || optVal.startsWith(target)) {
              if (bestScore < 0.95) {
                bestScore = 0.95;
                bestIdx = i;
              }
            }
            if (optText.includes(target) || optVal.includes(target)) {
              if (bestScore < 0.85) {
                bestScore = 0.85;
                bestIdx = i;
              }
            }
            const s = Math.max(fuzzyScore(target, optVal), fuzzyScore(target, optText));
            if (s > bestScore) {
              bestScore = s;
              bestIdx = i;
            }
          }
          if (bestScore === 1.0) break;
        }

        if (bestIdx >= 0 && bestScore >= 0.4) {
          element.selectedIndex = bestIdx;
          element.dispatchEvent(new Event("change", { bubbles: true }));
          element.dispatchEvent(new Event("input", { bubbles: true }));
        } else if (element.options.length > 0 && typeof value === "string") {
          const exact = Array.from(element.options).find((opt) => opt.value === value || String(opt.textContent || "").trim() === value);
          if (!exact) return false;
          element.value = exact.value;
          element.dispatchEvent(new Event("change", { bubbles: true }));
        } else {
          return false;
        }
      } else {
        const isTextarea = element.tagName === "TEXTAREA";
        const fallbackProto = isTextarea ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
        const descriptor = Object.getOwnPropertyDescriptor(fallbackProto, "value") || Object.getOwnPropertyDescriptor(Object.getPrototypeOf(element), "value");
        element.focus?.();
        if (descriptor && descriptor.set) {
          descriptor.set.call(element, value);
        } else {
          element.value = value;
        }

        element.dispatchEvent(new Event("focus", { bubbles: true }));
        element.dispatchEvent(new Event("input", { bubbles: true }));
        element.dispatchEvent(new Event("change", { bubbles: true }));
        element.dispatchEvent(new KeyboardEvent("keyup", { bubbles: true }));
        element.dispatchEvent(new Event("blur", { bubbles: true }));
      }

      element.classList.add("sarathi-auto-filled");
      element.dataset.sarathiFilled = "true";
      return true;
    } catch (e) {
      console.warn("[Sarathi] setNativeValue failed:", e);
      return false;
    }
  }

  // Handle custom dropdowns (React Select, ARIA combobox, listboxes, Workday, SAP UI5 with multi-alias support)
  // Handle custom dropdowns (React Select, ARIA combobox, listboxes, Workday, SAP UI5 with multi-alias support)
  async function handleCustomDropdown(element, valueOrAliases) {
    if (!element || !valueOrAliases) return false;
    const targets = (Array.isArray(valueOrAliases) ? valueOrAliases : [valueOrAliases])
      .map(v => String(v).trim().toLowerCase())
      .filter(Boolean);
    if (targets.length === 0) return false;

    try {
      if (element.tagName === "SELECT") {
        return setNativeValue(element, targets);
      }

      // 1. Locate container, control wrapper, and input element
      const container = element.closest(
        ".select__container, .select-shell, .select, [class*='select-container'], div[data-automation-id*='select'], .sapMSelect, .sapMSlt, div[data-sap-ui*='Select']"
      ) || element.parentElement;
      const control = container?.querySelector(".select__control, .select-shell, [class*='control'], .sapMSltArrow, .sapMSlt") || element;
      const inputEl = element.tagName === "INPUT" ? element : container?.querySelector("input") || element.querySelector("input");

      element.scrollIntoView({ behavior: "instant", block: "nearest" });

      // 2. Open dropdown menu
      if (control) {
        control.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
        control.dispatchEvent(new MouseEvent("mouseup", { bubbles: true, cancelable: true }));
        control.click?.();
      }

      if (inputEl) {
        inputEl.focus?.();
        inputEl.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", code: "ArrowDown", keyCode: 40, bubbles: true }));
      }

      // 3. If popup search exists (Workday, Select2, SAP), fill search query
      const primaryTarget = targets[0];
      let popupSearch = null;
      for (let w = 0; w < 2; w++) {
        popupSearch = document.querySelector(
          "input[data-automation-id='searchBox'], input[data-automation-id='promptSearchInput'], [role='dialog'] input[type='search'], [role='listbox'] input, .sapMSearchField input"
        );
        if (popupSearch) break;
        await new Promise(r => setTimeout(r, 30));
      }

      if (popupSearch) {
        setNativeValue(popupSearch, primaryTarget);
        popupSearch.dispatchEvent(new Event("input", { bubbles: true }));
        popupSearch.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", bubbles: true }));
        popupSearch.dispatchEvent(new KeyboardEvent("keyup", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true }));
        await new Promise(r => setTimeout(r, 60));
      } else if (inputEl && inputEl.type === "text" && primaryTarget.length > 1) {
        setNativeValue(inputEl, primaryTarget.substring(0, 10));
      }

      // 4. Adaptive wait with scoped listbox resolution (up to 280ms timeout)
      const controlsId = element.getAttribute("aria-controls") || element.getAttribute("aria-owns");
      const selector = OPTION_SELECTORS.join(", ");

      function getScopedOptions() {
        if (controlsId) {
          const controlled = document.getElementById(controlsId);
          if (controlled) {
            const opts = Array.from(controlled.querySelectorAll(selector));
            if (opts.length > 0) return opts;
          }
        }
        if (container) {
          const scopedMenu = container.querySelector("[role='listbox'], ul.select__menu-list, .select__menu, [class*='listbox']");
          if (scopedMenu) {
            const opts = Array.from(scopedMenu.querySelectorAll(selector));
            if (opts.length > 0) return opts;
          }
        }
        const activeListbox = document.querySelector(
          "[role='listbox']:not([aria-hidden='true']), [role='menu']:not([aria-hidden='true']), .select__menu, [data-automation-id*='select-menu']"
        );
        if (activeListbox) {
          const opts = Array.from(activeListbox.querySelectorAll(selector));
          if (opts.length > 0) return opts;
        }
        return Array.from(document.querySelectorAll(selector));
      }

      let options = [];
      const startTime = Date.now();
      while (Date.now() - startTime < 280) {
        options = getScopedOptions();
        if (options.length > 0) break;
        await new Promise(r => setTimeout(r, 35));
      }

      let bestOption = null;
      let bestScore = 0;

      for (const opt of options) {
        const text = (opt.textContent || "").trim();
        if (!text || text === "No options" || text === "Select...") continue;
        const textLower = text.toLowerCase();
        const dataVal = (opt.getAttribute("data-value") || opt.getAttribute("value") || "").toLowerCase().trim();

        for (const target of targets) {
          let score = 0;
          if (textLower === target || dataVal === target) {
            score = 1.0;
          } else if (new RegExp(`(^|\\W)${target.replace(/[-/\\^$*+?.()|[\]{}]/g, '\\$&')}($|\\W)`, 'i').test(textLower)) {
            score = 0.95;
          } else if (textLower.startsWith(target) || (dataVal && dataVal.startsWith(target))) {
            score = 0.9;
          } else if (textLower.includes(target) || (dataVal && dataVal.includes(target))) {
            score = 0.8;
          } else if (target.includes(textLower) && textLower.length >= 3) {
            score = 0.75;
          } else {
            const f = fuzzyScore(target, text);
            if (f >= 0.65) score = f;
          }

          if (score > bestScore) {
            bestScore = score;
            bestOption = opt;
          }
          if (bestScore === 1.0) break;
        }
        if (bestScore === 1.0) break;
      }

      if (bestOption && bestScore >= 0.65) {
        bestOption.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
        bestOption.dispatchEvent(new MouseEvent("mouseup", { bubbles: true, cancelable: true }));
        bestOption.click?.();
        if (inputEl) {
          inputEl.dispatchEvent(new Event("change", { bubbles: true }));
          inputEl.blur?.();
        }
        return true;
      }

      // Close menu if open and no match found
      if (inputEl) {
        inputEl.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", keyCode: 27, bubbles: true }));
        inputEl.blur?.();
      }
    } catch (e) {
      console.warn("[Sarathi] Custom dropdown error:", e);
    }
    return false;
  }

  // Ashby & modern ATS Yes/No button handler
  function handleYesNoButtons(candidate) {
    let clickedCount = 0;
    const selector = "[class*='field'], [class*='question'], [class*='Field'], [class*='Question'], fieldset, div[data-field], div[data-automation-id*='formField']";
    const containers = Array.from(new Set(
      getActiveFormContainers().flatMap((root) => Array.from(root.querySelectorAll(selector)))
    ));

    for (const container of containers) {
      const buttons = Array.from(container.querySelectorAll("button, [role='button'], label.btn, div[class*='button']"));
      const yesBtn = buttons.find(b => /^(yes|ja|true)$/i.test((b.textContent || "").trim()));
      const noBtn = buttons.find(b => /^(no|nein|false)$/i.test((b.textContent || "").trim()));

      if (!yesBtn && !noBtn) continue;

      const isSelected = (btn) => btn && (
        btn.classList.contains("active") ||
        btn.classList.contains("selected") ||
        btn.getAttribute("aria-pressed") === "true" ||
        btn.getAttribute("data-selected") === "true" ||
        btn.getAttribute("aria-checked") === "true"
      );

      if (isSelected(yesBtn) || isSelected(noBtn)) continue;

      const qText = (container.textContent || "").toLowerCase();

      // Only answer when the profile has an explicit value. Unknown stays blank.
      // 1. Work authorization in EU/Germany
      if (/\b(authorized|authorization|arbeitserlaubnis|berechtigt|eligible to work|legal right to work)\b/i.test(qText)) {
        if (candidate.work_auth_eu === true && yesBtn) {
          yesBtn.click();
          clickedCount++;
        }
        // 2. Visa sponsorship requirement
      } else if (/\b(sponsorship|require\s*sponsorship|visum|visa|sponsoring)\b/i.test(qText)) {
        if (candidate.work_auth_eu === true && noBtn) {
          noBtn.click();
          clickedCount++;
        }
        // 3. Relocation readiness
      } else if (/\b(relocat|umzug|willing to relocate)\b/i.test(qText)) {
        if (candidate.relocation === true && yesBtn) {
          yesBtn.click();
          clickedCount++;
        }
        // 4. Age 18+
      } else if (/\b(18|volljährig|legal age)\b/i.test(qText)) {
        if (candidate.adult === true && yesBtn) {
          yesBtn.click();
          clickedCount++;
        }
        // 5. Travel readiness (Reisebereitschaft)
      } else if (/\b(reisebereit|willingness\s*to\s*travel|travel\s*readiness)\b/i.test(qText)) {
        if (candidate.travelReady === true && yesBtn) {
          yesBtn.click();
          clickedCount++;
        }
      }
    }
    return clickedCount;
  }

  // Radio button Yes/No questions
  function handleRadioQuestions(candidate) {
    let clickedCount = 0;
    const radioGroups = {};
    const scopedRadios = new Set();
    getActiveFormContainers().forEach((root) => {
      root.querySelectorAll("input[type='radio']").forEach((r) => scopedRadios.add(r));
    });
    scopedRadios.forEach(r => {
      const name = r.name || "unnamed";
      if (!radioGroups[name]) radioGroups[name] = [];
      radioGroups[name].push(r);
    });

    for (const [name, radios] of Object.entries(radioGroups)) {
      if (radios.some(r => r.checked)) continue;

      const container = radios[0].closest("fieldset, [class*='field'], [class*='question'], tr, div") || radios[0].parentElement;
      const qText = (container ? container.textContent : "").toLowerCase();

      let yesRadio = null;
      let noRadio = null;
      for (const r of radios) {
        let rLbl = "";
        if (r.id) {
          try {
            const l = document.querySelector(`label[for='${CSS.escape(r.id)}']`);
            if (l) rLbl = l.textContent.trim();
          } catch { }
        }
        if (!rLbl) {
          const p = r.closest("label");
          if (p) rLbl = p.textContent.trim();
        }
        const val = (r.value || "").trim();
        const comb = `${val} ${rLbl}`.toLowerCase();
        if (/^(yes|ja|true|1)\b/i.test(comb)) yesRadio = r;
        if (/^(no|nein|false|0)\b/i.test(comb)) noRadio = r;
      }

      if (!yesRadio && !noRadio) continue;

      if (/\b(authorized|authorization|arbeitserlaubnis|eligible to work|legal right)\b/i.test(qText)) {
        if (candidate.work_auth_eu === true && yesRadio) { yesRadio.click(); clickedCount++; }
      } else if (/\b(sponsorship|require\s*sponsorship|visum|visa)\b/i.test(qText)) {
        if (candidate.work_auth_eu === true && noRadio) { noRadio.click(); clickedCount++; }
      } else if (/\b(relocat|umzug)\b/i.test(qText)) {
        if (candidate.relocation === true && yesRadio) { yesRadio.click(); clickedCount++; }
      } else if (/\b(18|volljährig)\b/i.test(qText)) {
        if (candidate.adult === true && yesRadio) { yesRadio.click(); clickedCount++; }
      } else if (/\b(reisebereit|travel\s*readiness|willingness\s*to\s*travel)\b/i.test(qText)) {
        if (candidate.travelReady === true && yesRadio) { yesRadio.click(); clickedCount++; }
      }
    }
    return clickedCount;
  }

  // Phone country picker (intl-tel-input)
  function handlePhoneCountry() {
    try {
      const itiFlags = document.querySelectorAll(".iti__flag-container, .iti__selected-flag, [class*='country-picker']");
      for (const flag of itiFlags) {
        const selected = flag.querySelector(".iti__selected-dial-code, [class*='selected']");
        if (selected && selected.textContent.includes("+49")) continue;

        const trigger = flag.querySelector(".iti__selected-flag") || flag;
        trigger.click();

        const deOption = document.querySelector(".iti__country[data-country-code='de'], .iti__country[data-dial-code='49'], li[data-country-code='de']");
        if (deOption) {
          deOption.click();
          return true;
        }
        const searchInp = document.querySelector(".iti__search-input");
        if (searchInp) {
          setNativeValue(searchInp, "Germany");
          const firstRes = document.querySelector(".iti__country:not(.iti__hidden)");
          if (firstRes) {
            firstRes.click();
            return true;
          }
        }
      }
    } catch { }
    return false;
  }

  // Mandatory Application Checkboxes Handler (Privacy policies, acknowledgment, terms)
  function handleCheckboxes() {
    let checkedCount = 0;
    const scoped = new Set();
    getActiveFormContainers().forEach((root) => {
      root.querySelectorAll("input[type='checkbox']").forEach((box) => scoped.add(box));
    });
    const checkboxes = Array.from(scoped);
    for (const chk of checkboxes) {
      if (chk.checked) continue;
      const { combined } = extractFieldKey(chk);
      if (/\b(acknowledge|confirm|privacy|policy|datenschutz|terms|consent|einverstanden|richtig|accurate|wahrheitsgemäß|declaration|condition)\b/i.test(combined)) {
        chk.click();
        chk.checked = true;
        chk.dispatchEvent(new Event("input", { bubbles: true }));
        chk.dispatchEvent(new Event("change", { bubbles: true }));
        checkedCount++;
      }
    }
    return checkedCount;
  }

  // Smart ATS Date Formatter
  function formatCandidateDate(year, month, day, inputEl) {
    const type = (inputEl.getAttribute("type") || "text").toLowerCase();
    const DD = String(day).padStart(2, "0");
    const MM = String(month).padStart(2, "0");
    const YYYY = String(year);

    // 1. Native HTML5 date input strictly requires ISO YYYY-MM-DD
    if (type === "date") {
      return `${YYYY}-${MM}-${DD}`;
    }

    const placeholder = (inputEl.getAttribute("placeholder") || "").toLowerCase();
    const aria = (inputEl.getAttribute("aria-label") || "").toLowerCase();
    const pattern = (inputEl.getAttribute("pattern") || "").toLowerCase();
    const label = (inputEl.closest("label, div")?.textContent || "").toLowerCase();
    const lang = (document.documentElement.lang || navigator.language || "").toLowerCase();
    const isGerman = lang.startsWith("de") || window.location.hostname.endsWith(".de") || /geburt|datum|deutsch|tt\.mm/.test(label + " " + placeholder);

    const hints = `${placeholder} ${aria} ${pattern}`;

    // 2. US Format: MM/DD/YYYY or MM-DD-YYYY
    if (hints.includes("mm/dd") || hints.includes("mm-dd") || hints.includes("mm.dd")) {
      return `${MM}/${DD}/${YYYY}`;
    }

    // 3. UK / International Slash: DD/MM/YYYY
    if (hints.includes("dd/mm") || hints.includes("dd-mm")) {
      return `${DD}/${MM}/${YYYY}`;
    }

    // 4. German Dots: TT.MM.JJJJ or DD.MM.YYYY
    if (hints.includes("tt") || hints.includes("jjjj") || hints.includes("dd.mm") || isGerman) {
      return `${DD}.${MM}.${YYYY}`;
    }

    // Default to German format on German portals, ISO otherwise
    return isGerman ? `${DD}.${MM}.${YYYY}` : `${YYYY}-${MM}-${DD}`;
  }

  // Convert Base64 string from background worker to File object
  function base64ToFile(base64, filename, mimeType = "application/pdf") {
    const byteCharacters = atob(base64);
    const byteNumbers = new Array(byteCharacters.length);
    for (let i = 0; i < byteCharacters.length; i++) {
      byteNumbers[i] = byteCharacters.charCodeAt(i);
    }
    const byteArray = new Uint8Array(byteNumbers);
    const blob = new Blob([byteArray], { type: mimeType });
    return new File([blob], filename, { type: mimeType, lastModified: Date.now() });
  }

  // Programmatically attach File object (or array of Files) to <input type="file">
  function attachFileToInput(fileInput, files) {
    if (!fileInput || !files) return false;
    try {
      const fileList = Array.isArray(files) ? files.filter(Boolean) : [files];
      if (fileList.length === 0) return false;

      // Never place the same file twice in one upload input.
      const uniqueFiles = [];
      const seenFiles = new Set();
      for (const f of fileList) {
        const fingerprint = `${f.name}|${f.size}|${f.lastModified}`;
        if (seenFiles.has(fingerprint)) continue;
        seenFiles.add(fingerprint);
        uniqueFiles.push(f);
      }

      const dataTransfer = new DataTransfer();
      for (const f of uniqueFiles) {
        dataTransfer.items.add(f);
      }
      fileInput.files = dataTransfer.files;

      // Fire only the standard input/change events. A synthetic drop event on the
      // parent zone made forms with both change and drop handlers upload twice.
      fileInput.dispatchEvent(new Event("change", { bubbles: true }));
      fileInput.dispatchEvent(new Event("input", { bubbles: true }));

      // Verify the live input received exactly the expected filenames.
      if (!fileInput.files || fileInput.files.length !== uniqueFiles.length) return false;
      const expectedNames = uniqueFiles.map((f) => f.name).sort().join("\n");
      const actualNames = Array.from(fileInput.files).map((f) => f.name).sort().join("\n");
      if (expectedNames !== actualNames) return false;
      return true;
    } catch (e) {
      console.warn("[Sarathi] Error attaching file:", e);
      return false;
    }
  }

  // Detect current ATS portal or job aggregator. Uses shared rules in form_engine.js.
  function detectPortal() {
    const engine = typeof globalThis !== "undefined" ? globalThis.SarathiFormEngine : null;
    if (engine && typeof engine.detectPortal === "function") {
      return engine.detectPortal(window.location.href);
    }
    const host = window.location.hostname.toLowerCase();
    const url = window.location.href.toLowerCase();
    if (host.includes("linkedin.com")) return "linkedin";
    if (host.includes("xing.com")) return "xing";
    if (host.includes("indeed.com") || host.includes("indeed.de")) return "indeed";
    if (host.includes("stepstone.de") || host.includes("stepstone.com")) return "stepstone";
    if (host.includes("arbeitsagentur.de")) return "ba";
    if (host.includes("bund.de")) return "bund";
    if (host.includes("arbeitnow.com")) return "arbeitnow";
    if (host.includes("freehire.me")) return "freehire";
    if (url.includes("greenhouse.io") || url.includes("gh_jid")) return "greenhouse";
    if (url.includes("personio.de") || url.includes("personio.com") || host.includes("personio.")) return "personio";
    if (url.includes("ashbyhq.com") || url.includes("ashby")) return "ashby";
    if (url.includes("myworkdayjobs.com") || url.includes("workday.com") || url.includes("workday")) return "workday";
    if (url.includes("jobs.lever.co") || url.includes("lever.co")) return "lever";
    if (url.includes("smartrecruiters.com")) return "smartrecruiters";
    if (url.includes("apply.workable.com") || url.includes("workable.com")) return "workable";
    if (url.includes("bamboohr.com")) return "bamboohr";
    if (url.includes("recruitee.com")) return "recruitee";
    if (url.includes("taleo.net")) return "taleo";
    if (url.includes("successfactors.eu") || url.includes("successfactors.com") || url.includes("jobs2web.com")) return "successfactors";
    if (url.includes("icims.com")) return "icims";
    if (url.includes("rexx-recruitment.com") || url.includes("finest-jobs.com") || url.includes("analytical-software.de") || host.includes("rexx") || host.includes("finest-jobs")) return "rexx";
    if (url.includes("d-vinci-easy.com") || url.includes("d-vinci")) return "dvinci";
    if (url.includes("softgarden.io")) return "softgarden";
    if (url.includes("join.com")) return "join";
    if (url.includes("breezy.hr")) return "breezy";
    if (url.includes("teamtailor.com")) return "teamtailor";
    if (url.includes("jobvite.com")) return "jobvite";
    return "generic";
  }

  function isAggregatorPortal(portal) {
    const engine = typeof globalThis !== "undefined" ? globalThis.SarathiFormEngine : null;
    if (engine && typeof engine.isAggregator === "function") return engine.isAggregator(portal);
    return ["linkedin", "indeed", "xing", "stepstone", "ba", "bund", "arbeitnow", "freehire"].includes(portal);
  }

  // Check if current page is likely a job application form
  function isJobFormPresent() {
    const portal = detectPortal();
    // Do not show form filling pill on job boards / aggregators
    if (isAggregatorPortal(portal)) return false;
    const hasInputs = document.querySelectorAll("input[type='text'], input[type='email'], input[type='file'], textarea").length >= 2;
    const isATS = portal !== "generic";
    return hasInputs || isATS;
  }

  // Strict application-form URL gate: only show the widget / copilot on pages
  // that are actually an application form, not arbitrary pages with a couple of
  // text inputs (search bars, generic contact forms, etc.).
  function isApplicationFormUrl() {
    const path = (window.location.pathname || "").toLowerCase();
    const portal = detectPortal();

    // Aggregator pages are job boards, never application forms themselves.
    if (isAggregatorPortal(portal)) return false;

    // Explicit application path segments used by modern ATS portals (bounded regex)
    const appPathPatterns = [
      /\/(?:job-)?applications?(?:\/|$)/i,
      /\/(?:jobs?\/|postings?\/)?apply(?:\/|$)/i,
      /\/(?:vacanc(?:y|ies)|openings?|positions?|requisitions?|req)(?:\/|$)/i,
      /\/(?:stellen(?:bewerbung)?|bewerbung(?:en)?)(?:\/|$)/i,
      /\/(?:careers?|candidates?|onboarding)(?:\/|$)/i,
    ];
    if (appPathPatterns.some((rx) => rx.test(path))) return true;

    // File-upload present = strong application signal
    if (document.querySelector("input[type='file']")) return true;

    // Known ATS hosts are always application contexts
    if (portal !== "generic") return true;

    return false;
  }

  // Show in-page toast notification
  let toastHideTimer = null;
  function showToast(message, type = "success") {
    let toast = document.getElementById("sarathi-toast");
    if (!toast) {
      toast = document.createElement("div");
      toast.id = "sarathi-toast";
      document.body.appendChild(toast);
    }
    if (toastHideTimer) clearTimeout(toastHideTimer);
    toast.className = type;
    toast.textContent = message;
    toast.style.display = "flex";

    toastHideTimer = setTimeout(() => {
      if (toast) toast.style.display = "none";
    }, 4500);
  }

  function showActionToast(message, type, actionLabel, onAction, timeoutMs = 12000) {
    let toast = document.getElementById("sarathi-toast");
    if (!toast) {
      toast = document.createElement("div");
      toast.id = "sarathi-toast";
      document.body.appendChild(toast);
    }
    if (toastHideTimer) clearTimeout(toastHideTimer);
    toast.className = type;
    toast.textContent = "";
    const text = document.createElement("span");
    text.textContent = message;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.id = "sarathi-toast-undo";
    btn.className = "sarathi-toast-action";
    btn.textContent = actionLabel;
    btn.addEventListener("click", () => {
      btn.disabled = true;
      btn.textContent = "...";
      try {
        Promise.resolve(onAction()).catch(() => { });
      } catch { }
    });
    toast.append(text, btn);
    toast.style.display = "flex";
    toastHideTimer = setTimeout(() => {
      if (toast) toast.style.display = "none";
    }, timeoutMs);
  }

  // Extract canonical field key with 8-tier label resolution & Workday automation id
  function extractFieldKey(inp) {
    let label = "";

    // 1. label[for="id"]
    if (inp.id) {
      try {
        const lbl = document.querySelector(`label[for='${CSS.escape(inp.id)}']`);
        if (lbl) label = lbl.textContent.trim();
      } catch { }
    }

    // 2. closest label
    if (!label) {
      const parentLbl = inp.closest("label");
      if (parentLbl) label = parentLbl.textContent.trim();
    }

    // 3. aria-labelledby
    if (!label) {
      const labelledBy = inp.getAttribute("aria-labelledby");
      if (labelledBy) {
        const ids = labelledBy.split(/\s+/);
        const parts = [];
        for (const i of ids) {
          const el = document.getElementById(i);
          if (el) parts.push(el.textContent.trim());
        }
        if (parts.length > 0) label = parts.join(" ");
      }
    }

    // 4. aria-label
    if (!label) {
      label = inp.getAttribute("aria-label") || "";
    }

    // 5. Hierarchy automation IDs & wrappers (e.g. Workday addressSection_addressLine1, addressSection_postalCode)
    const automationId = (inp.getAttribute("data-automation-id") || "").toLowerCase();
    const parentAutoIds = [];
    let curr = inp.parentElement;
    let depth = 0;
    while (curr && depth < 6) {
      const aid = (curr.getAttribute("data-automation-id") || "").toLowerCase();
      if (aid && !parentAutoIds.includes(aid)) {
        parentAutoIds.push(aid);
      }
      curr = curr.parentElement;
      depth++;
    }
    const containerAutoId = parentAutoIds.join(" ");

    // 6. Direct previous sibling (element or parent's previous element)
    if (!label) {
      const prev = inp.previousElementSibling;
      if (prev && (prev.tagName === "LABEL" || prev.tagName === "SPAN" || prev.tagName === "DIV" || prev.tagName === "P")) {
        const text = prev.textContent.trim();
        if (text && text.length < 80) label = text;
      }
    }

    // 7. Parent's previous sibling (common pattern: <div class="label-wrapper"><label>PLZ</label></div><div class="input-wrapper"><input></div>)
    if (!label && inp.parentElement) {
      const parentPrev = inp.parentElement.previousElementSibling;
      if (parentPrev) {
        const prevLbl = parentPrev.matches("label") ? parentPrev : parentPrev.querySelector("label, [data-automation-id='formLabel'], span, p");
        if (prevLbl) {
          const text = prevLbl.textContent.trim();
          if (text && text.length < 80) label = text;
        }
      }
    }

    // 8. Direct field wrapper (innermost container that contains ONLY this input)
    if (!label) {
      const directWrapper = inp.closest("[data-automation-id*='_'], [data-automation-id*='Section'], [data-automation-id*='formField'], [data-automation-id*='field'], .form-group, .field, [class*='formField']");
      if (directWrapper) {
        const otherInputs = directWrapper.querySelectorAll("input:not([type='hidden']), textarea, select");
        if (otherInputs.length <= 1) {
          const titleEl = directWrapper.querySelector("label, [data-automation-id='formLabel'], span.label, span.title, [class*='Label']");
          if (titleEl) label = titleEl.textContent.trim();
        }
      }
    }

    // 9. Parent text nodes
    if (!label && inp.parentElement) {
      const textNode = Array.from(inp.parentElement.childNodes).find(n => n.nodeType === 3 && n.textContent.trim());
      if (textNode) label = textNode.textContent.trim();
    }

    // 10. Broad container fallback ONLY if container has exactly 1 input (prevents first label bleeding to all fields in section)
    if (!label) {
      const broadContainer = inp.closest("div[class*='field'], div[class*='form-group'], fieldset, div[data-field], div[data-automation-id*='formField']");
      if (broadContainer) {
        const totalInputs = broadContainer.querySelectorAll("input:not([type='hidden']), textarea, select");
        if (totalInputs.length === 1) {
          const titleEl = broadContainer.querySelector("label, span.label, span.title, h3, h4, legend, [class*='Label']");
          if (titleEl) label = titleEl.textContent.trim();
        }
      }
    }

    // 11. Placeholder fallback
    if (!label) {
      label = inp.getAttribute("placeholder") || "";
    }

    const fkitId = (inp.closest("[data-fkit-id]")?.getAttribute("data-fkit-id") || inp.getAttribute("data-fkit-id") || "").toLowerCase();
    const name = inp.getAttribute("name") || "";
    const id = inp.getAttribute("id") || "";
    const placeholder = inp.getAttribute("placeholder") || "";
    const aria = inp.getAttribute("aria-label") || "";
    const autocomplete = (inp.getAttribute("autocomplete") || "").toLowerCase().trim();
    const dataUi = (inp.getAttribute("data-ui") || "").toLowerCase();
    const dataQa = (inp.getAttribute("data-qa") || "").toLowerCase();
    const dataTestid = (inp.getAttribute("data-testid") || "").toLowerCase();

    const raw = `${label || name || id || autocomplete || automationId || containerAutoId || fkitId || dataUi || dataQa || dataTestid || placeholder || aria}`.toLowerCase().trim();
    const cleanKey = (label || raw).toLowerCase().replace(/[*:?]/g, "").replace(/\s+/g, " ").trim();
    return {
      key: cleanKey,
      label,
      name,
      id,
      placeholder,
      aria,
      autocomplete,
      automationId,
      containerAutoId,
      fkitId,
      dataUi,
      dataQa,
      dataTestid,
      combined: `${name} ${id} ${autocomplete} ${automationId} ${containerAutoId} ${fkitId} ${dataUi} ${dataQa} ${dataTestid} ${placeholder} ${aria} ${label}`.toLowerCase(),
    };
  }

  // Sensitive field keywords that should NEVER be stored or learned
  const SENSITIVE_FIELD_PATTERN = /\b(card|credit|debit|cvv|cvc|ssn|social\s*security|pin|passcode|secret|security\s*question|bank|account|iban|bic|routing|tax\s*id|password)\b/i;

  // Scan all manual user inputs on the page and save to Sarathi Learned Memory
  async function snapshotManualAnswers() {
    const portal = detectPortal();
    // Only learn on verified ATS forms or job application pages
    if (portal === "generic" && !isJobFormPresent()) {
      return { success: false, message: "Only application forms can be saved." };
    }

    const inputs = Array.from(document.querySelectorAll("input:not([type='hidden']):not([type='password']):not([type='file']):not([type='submit']):not([type='button']), textarea, select"));
    const toSave = {};

    for (const inp of inputs) {
      const type = (inp.getAttribute("type") || "").toLowerCase();
      // Skip unchecked checkbox or radio inputs so we do not save unselected values
      if ((type === "checkbox" || type === "radio") && !inp.checked) continue;

      const val = inp.value ? inp.value.trim() : "";
      if (!val || val.length < 2) continue;

      const { key, combined } = extractFieldKey(inp);
      if (!key || key.length < 3) continue;

      // Restrict sensitive credentials, payment, or security fields
      if (SENSITIVE_FIELD_PATTERN.test(key) || SENSITIVE_FIELD_PATTERN.test(combined)) {
        continue;
      }

      // Skip base contact identity and address fields which are already anchored in Profile
      if (/\b(name|vorname|nachname|firstname|lastname|email|phone|tel|telefon|mobil|street|straße|strasse|address|adresse|postal|plz|postleitzahl|zip|city|stadt|ort|country|land)\b/i.test(key) ||
          /\b(name|email|phone|street|postal|city|country)\b/i.test(combined)) {
        continue;
      }

      toSave[key] = val;
    }

    if (Object.keys(toSave).length === 0) {
      return { success: false, message: "No filled custom fields found to save." };
    }

    const resp = await chrome.runtime.sendMessage({
      action: "save_learned_fields",
      fields: toSave,
    });

    return {
      success: true,
      count: Object.keys(toSave).length,
      keys: Object.keys(toSave),
    };
  }

  // ── Multi-Signal Field Classifier Engine (Simplify & Bitwarden Model) ──
  function tokenizeKeyInfo(keyInfo) {
    const rawString = `${keyInfo.id} ${keyInfo.name} ${keyInfo.automationId} ${keyInfo.label} ${keyInfo.aria} ${keyInfo.placeholder}`;
    const tokens = rawString
      .replace(/([a-z])([A-Z])/g, "$1 $2")
      .replace(/[^a-zA-Z0-9äöüÄÖÜß]/g, " ")
      .toLowerCase()
      .split(/\s+/)
      .filter(Boolean);
    return new Set(tokens);
  }

  const FieldClassifier = {
    qualifiers: [
      // 1. Postal Code (CRITICAL - Tier 1)
      {
        id: "postal_code",
        tier: 1,
        autocompletes: ["postal-code"],
        includeRegex: /\b(postal|postcode|postal_code|zip|zipcode|zip_code|plz|postleitzahl|pcode|cap|cp)\b/i,
        excludeRegex: /\b(promo|discount|coupon|tax|billing_phone|org|code_review|referral)\b/i,
        score: function(keyInfo, el, tokens) {
          if (this.excludeRegex.test(keyInfo.combined)) return 0;
          if (keyInfo.autocomplete && this.autocompletes.includes(keyInfo.autocomplete)) return 1.0;
          let s = 0;
          if (tokens.has("postalcode") || tokens.has("postcode") || tokens.has("plz") || tokens.has("postleitzahl") || tokens.has("zipcode") || tokens.has("pcode")) s += 0.95;
          else if (tokens.has("zip") || tokens.has("postal")) s += 0.90;
          else if (this.includeRegex.test(keyInfo.id) || this.includeRegex.test(keyInfo.name) || this.includeRegex.test(keyInfo.automationId)) s += 0.85;
          else if (this.includeRegex.test(keyInfo.label) || this.includeRegex.test(keyInfo.aria)) s += 0.80;
          else if (this.includeRegex.test(keyInfo.containerAutoId) && !/\b(city|ort|stadt|country|land)\b/i.test(keyInfo.id + " " + keyInfo.name)) s += 0.70;
          return s;
        },
        fill: async function(el, candidate) {
          if (!candidate.postal) return false;
          return await setFieldValue(el, candidate.postal);
        }
      },

      // 2. Country (CRITICAL - Tier 1)
      {
        id: "country",
        tier: 1,
        autocompletes: ["country", "country-name"],
        includeRegex: /\b(country|country_name|countrydropdown|land|staat|nationalitaet|nationality)\b/i,
        excludeRegex: /\b(county|country_phone_code|dial_code|phone_country|countryphonecode|vorwahl)\b/i,
        score: function(keyInfo, el, tokens) {
          if (this.excludeRegex.test(keyInfo.combined)) return 0;
          if (keyInfo.autocomplete && this.autocompletes.includes(keyInfo.autocomplete)) return 1.0;
          let s = 0;
          if (tokens.has("country") || tokens.has("land") || tokens.has("staat") || keyInfo.automationId.includes("country")) s += 0.95;
          else if (this.includeRegex.test(keyInfo.id) || this.includeRegex.test(keyInfo.name) || this.includeRegex.test(keyInfo.automationId)) s += 0.85;
          else if (this.includeRegex.test(keyInfo.label) || this.includeRegex.test(keyInfo.aria)) s += 0.80;
          else if (this.includeRegex.test(keyInfo.containerAutoId) && !/\b(phone|tel|telefon)\b/i.test(keyInfo.combined)) s += 0.70;
          return s;
        },
        fill: async function(el, candidate) {
          if (!candidate.country || !candidate.countryAliases || candidate.countryAliases.length === 0) return false;
          return await setFieldValue(el, candidate.country, candidate.countryAliases);
        }
      },

      // 3. City / Town / Ort / Stadt (CRITICAL - Tier 1)
      {
        id: "city",
        tier: 1,
        autocompletes: ["address-level2"],
        includeRegex: /\b(city|stadt|ort|residence_city|wohnort)\b/i,
        excludeRegex: /\b(country|state|postal|plz|zip|street|strasse|address|addressline)\b/i,
        score: function(keyInfo, el, tokens) {
          if (this.excludeRegex.test(keyInfo.id + " " + keyInfo.name + " " + keyInfo.autocomplete)) return 0;
          if (keyInfo.autocomplete && this.autocompletes.includes(keyInfo.autocomplete)) return 1.0;
          let s = 0;
          if (tokens.has("city") || tokens.has("stadt") || tokens.has("wohnort") || keyInfo.automationId.includes("city")) s += 0.95;
          else if (tokens.has("ort") && !tokens.has("standort") && !tokens.has("antwort")) s += 0.85;
          else if (this.includeRegex.test(keyInfo.id) || this.includeRegex.test(keyInfo.name) || this.includeRegex.test(keyInfo.automationId)) s += 0.85;
          else if (this.includeRegex.test(keyInfo.label) || this.includeRegex.test(keyInfo.aria)) s += 0.80;
          else if (keyInfo.containerAutoId.includes("city")) s += 0.70;
          return s;
        },
        fill: async function(el, candidate) {
          if (!candidate.city) return false;
          return await setFieldValue(el, candidate.city);
        }
      },

      // 4. State / Bundesland / Region (Tier 1)
      {
        id: "state",
        tier: 1,
        autocompletes: ["address-level1"],
        includeRegex: /\b(state|bundesland|region|province|kanton)\b/i,
        excludeRegex: /\b(country|city|postal|zip|street|united)\b/i,
        score: function(keyInfo, el, tokens) {
          if (this.excludeRegex.test(keyInfo.id + " " + keyInfo.name)) return 0;
          if (keyInfo.autocomplete && this.autocompletes.includes(keyInfo.autocomplete)) return 1.0;
          let s = 0;
          if (tokens.has("state") || tokens.has("bundesland") || tokens.has("province")) s += 0.95;
          else if (this.includeRegex.test(keyInfo.id) || this.includeRegex.test(keyInfo.name) || this.includeRegex.test(keyInfo.automationId)) s += 0.85;
          else if (this.includeRegex.test(keyInfo.label) || this.includeRegex.test(keyInfo.aria)) s += 0.80;
          return s;
        },
        fill: async function(el, candidate) {
          if (!candidate.state && (!candidate.stateAliases || candidate.stateAliases.length === 0)) return false;
          return await setFieldValue(el, candidate.state, candidate.stateAliases && candidate.stateAliases.length ? candidate.stateAliases : candidate.state);
        }
      },

      // 5. Street Line 2 / Zusatz (Tier 1)
      {
        id: "street_line2",
        tier: 1,
        autocompletes: ["address-line2"],
        includeRegex: /\b(address_line_2|addressline2|address2|adresszeile_2|adresszusatz|zusatz|apartment|suite|unit|app)\b/i,
        score: function(keyInfo, el, tokens) {
          if (keyInfo.autocomplete && this.autocompletes.includes(keyInfo.autocomplete)) return 1.0;
          if (keyInfo.automationId.includes("addressline2") || keyInfo.containerAutoId.includes("addressline2")) return 0.95;
          if (this.includeRegex.test(keyInfo.combined)) return 0.90;
          return 0;
        },
        fill: async function(el, candidate) {
          if (!candidate.line2) return false;
          return setNativeValue(el, candidate.line2);
        }
      },

      // 6. House Number / Hausnummer (Tier 1)
      {
        id: "house_number",
        tier: 1,
        includeRegex: /\b(house_number|hausnummer|hausnr|hnr)\b/i,
        score: function(keyInfo, el, tokens) {
          if (tokens.has("hausnummer") || tokens.has("hausnr") || tokens.has("hnr")) return 0.95;
          if (this.includeRegex.test(keyInfo.combined)) return 0.85;
          return 0;
        },
        fill: async function(el, candidate) {
          if (!candidate.houseNumber) return false;
          return setNativeValue(el, candidate.houseNumber);
        }
      },

      // 7. Street Line 1 / Straße (Tier 1)
      {
        id: "street_line1",
        tier: 1,
        autocompletes: ["address-line1", "street-address"],
        includeRegex: /\b(street|address_line_1|addressline1|address1|stra[ßs]e|anschrift|street_address|street_name|stra[ßs]enname)\b/i,
        excludeRegex: /\b(postal|zip|plz|postleitzahl|city|stadt|ort|country|land|email|phone|line_2|line2|zusatz|unit|apartment)\b/i,
        score: function(keyInfo, el, tokens) {
          if (this.excludeRegex.test(keyInfo.id + " " + keyInfo.name)) return 0;
          if (keyInfo.autocomplete && this.autocompletes.includes(keyInfo.autocomplete)) return 1.0;
          let s = 0;
          if (tokens.has("street") || tokens.has("strasse") || tokens.has("straße") || tokens.has("anschrift") || keyInfo.automationId.includes("addressline1")) s += 0.95;
          else if (this.includeRegex.test(keyInfo.id) || this.includeRegex.test(keyInfo.name) || this.includeRegex.test(keyInfo.automationId)) s += 0.85;
          else if (this.includeRegex.test(keyInfo.label) || this.includeRegex.test(keyInfo.aria)) s += 0.80;
          else if ((keyInfo.containerAutoId.includes("addressline1") || keyInfo.label === "address") && !this.excludeRegex.test(keyInfo.combined)) s += 0.70;
          return s;
        },
        fill: async function(el, candidate) {
          const hasSeparateHnr = Boolean(document.querySelector("input[name*='house'], input[id*='house'], input[name*='hausnummer'], input[id*='hausnummer']"));
          const streetValue = hasSeparateHnr ? candidate.streetName : candidate.street;
          if (!streetValue) return false;
          return setNativeValue(el, streetValue);
        }
      },

      // 8. First Name / Vorname (Tier 1)
      {
        id: "first_name",
        tier: 1,
        autocompletes: ["given-name"],
        includeRegex: /\b(first_name|firstname|first|vorname)\b/i,
        excludeRegex: /\b(last|nachname|surname|full|company|school|university)\b/i,
        score: function(keyInfo, el, tokens) {
          if (this.excludeRegex.test(keyInfo.id + " " + keyInfo.name)) return 0;
          if (keyInfo.autocomplete && this.autocompletes.includes(keyInfo.autocomplete)) return 1.0;
          let s = 0;
          if (tokens.has("firstname") || tokens.has("vorname") || keyInfo.automationId.includes("firstname")) s += 0.95;
          else if (tokens.has("first") && !tokens.has("last")) s += 0.90;
          else if (this.includeRegex.test(keyInfo.id) || this.includeRegex.test(keyInfo.name)) s += 0.85;
          else if (this.includeRegex.test(keyInfo.label) || this.includeRegex.test(keyInfo.aria)) s += 0.80;
          return s;
        },
        fill: async function(el, candidate) {
          if (!candidate.firstName) return false;
          return setNativeValue(el, candidate.firstName);
        }
      },

      // 9. Last Name / Nachname (Tier 1)
      {
        id: "last_name",
        tier: 1,
        autocompletes: ["family-name"],
        includeRegex: /\b(last_name|lastname|last|nachname|surname|familienname)\b/i,
        excludeRegex: /\b(first|vorname|full|company|school|university)\b/i,
        score: function(keyInfo, el, tokens) {
          if (this.excludeRegex.test(keyInfo.id + " " + keyInfo.name)) return 0;
          if (keyInfo.autocomplete && this.autocompletes.includes(keyInfo.autocomplete)) return 1.0;
          let s = 0;
          if (tokens.has("lastname") || tokens.has("nachname") || tokens.has("surname") || keyInfo.automationId.includes("lastname")) s += 0.95;
          else if (tokens.has("last") && !tokens.has("first")) s += 0.90;
          else if (this.includeRegex.test(keyInfo.id) || this.includeRegex.test(keyInfo.name)) s += 0.85;
          else if (this.includeRegex.test(keyInfo.label) || this.includeRegex.test(keyInfo.aria)) s += 0.80;
          return s;
        },
        fill: async function(el, candidate) {
          if (!candidate.lastName) return false;
          return setNativeValue(el, candidate.lastName);
        }
      },

      // 10. Full Name (Tier 1)
      {
        id: "full_name",
        tier: 1,
        autocompletes: ["name"],
        includeRegex: /\b(full_name|fullname|your_name|candidate_name|applicant_name)\b/i,
        excludeRegex: /\b(first|last|vorname|nachname|company|employer|school|university|firm|organization)\b/i,
        score: function(keyInfo, el, tokens) {
          if (this.excludeRegex.test(keyInfo.combined)) return 0;
          if (keyInfo.autocomplete === "name") return 1.0;
          if (tokens.has("fullname") || keyInfo.automationId.includes("fullname")) return 0.95;
          if (this.includeRegex.test(keyInfo.id) || this.includeRegex.test(keyInfo.name)) return 0.85;
          if (this.includeRegex.test(keyInfo.label) || this.includeRegex.test(keyInfo.aria)) return 0.80;
          if (keyInfo.key === "name" && !this.excludeRegex.test(keyInfo.combined)) return 0.70;
          return 0;
        },
        fill: async function(el, candidate) {
          if (!candidate.fullName) return false;
          return setNativeValue(el, candidate.fullName);
        }
      },

      // 11. Email Address (Tier 1)
      {
        id: "email",
        tier: 1,
        autocompletes: ["email"],
        includeRegex: /\b(email|e_mail|mail)\b/i,
        excludeRegex: /\b(company_email|referrer)\b/i,
        score: function(keyInfo, el, tokens) {
          if (el.type === "email" || keyInfo.autocomplete === "email") return 1.0;
          if (tokens.has("email") || tokens.has("mail") || keyInfo.automationId.includes("email")) return 0.95;
          if (this.includeRegex.test(keyInfo.id) || this.includeRegex.test(keyInfo.name)) return 0.85;
          if (this.includeRegex.test(keyInfo.label) || this.includeRegex.test(keyInfo.aria)) return 0.80;
          return 0;
        },
        fill: async function(el, candidate) {
          if (!candidate.email) return false;
          return setNativeValue(el, candidate.email);
        }
      },

      // 12. Phone Country Code / Vorwahl (Tier 1)
      {
        id: "phone_country_code",
        tier: 1,
        autocompletes: ["tel-country-code"],
        includeRegex: /\b(dial_code|country_code|calling_code|area_code|vorwahl|countryphonecode)\b/i,
        score: function(keyInfo, el, tokens) {
          if (keyInfo.autocomplete === "tel-country-code") return 1.0;
          if (this.includeRegex.test(keyInfo.combined)) return 0.90;
          return 0;
        },
        fill: async function(el, candidate) {
          if (!candidate.phoneInfo || !candidate.phoneInfo.dialCode) return false;
          const dialAliases = [candidate.phoneInfo.dialCode, candidate.phoneInfo.dialCodeDigits, ...(candidate.countryAliases || [])];
          return await setFieldValue(el, candidate.phoneInfo.dialCode, dialAliases);
        }
      },

      // 13. Phone Number / Telefon (Tier 1)
      {
        id: "phone",
        tier: 1,
        autocompletes: ["tel", "tel-national"],
        includeRegex: /\b(phone|telephone|telefon|mobil|mobile_phone|handy)\b/i,
        excludeRegex: /\b(extension|ext|durchwahl|country_code|dial_code|calling_code|device_type)\b/i,
        score: function(keyInfo, el, tokens) {
          if (this.excludeRegex.test(keyInfo.combined)) return 0;
          if (el.type === "tel" || (keyInfo.autocomplete && this.autocompletes.includes(keyInfo.autocomplete))) return 1.0;
          if (tokens.has("phone") || tokens.has("telefon") || tokens.has("mobil") || tokens.has("mobile") || keyInfo.automationId.includes("phone")) return 0.95;
          if (this.includeRegex.test(keyInfo.id) || this.includeRegex.test(keyInfo.name)) return 0.85;
          if (this.includeRegex.test(keyInfo.label) || this.includeRegex.test(keyInfo.aria)) return 0.80;
          return 0;
        },
        fill: async function(el, candidate, hasSeparateCountryCode) {
          if (!candidate.phoneInfo) return false;
          let phoneToFill;
          if (el.getAttribute("pattern") === "[0-9]+" || /\b(national|local|ohne\s*vorwahl)\b/i.test(el.name + " " + el.id)) {
            phoneToFill = candidate.phoneInfo.nationalDigits;
          } else {
            phoneToFill = hasSeparateCountryCode ? candidate.phoneInfo.nationalDigits : (candidate.phoneInfo.international || candidate.phone);
          }
          if (!phoneToFill) return false;
          return setNativeValue(el, phoneToFill);
        }
      },

      // 14. LinkedIn URL (Tier 2)
      {
        id: "linkedin",
        tier: 2,
        includeRegex: /\b(linkedin|linked_in)\b/i,
        score: function(keyInfo, el, tokens) {
          if (tokens.has("linkedin") || keyInfo.combined.includes("linkedin")) return 0.95;
          return 0;
        },
        fill: async function(el, candidate) {
          if (!candidate.linkedin) return false;
          return setNativeValue(el, candidate.linkedin);
        }
      },

      // 15. GitHub URL (Tier 2)
      {
        id: "github",
        tier: 2,
        includeRegex: /\b(github|git_repo|git_repository)\b/i,
        score: function(keyInfo, el, tokens) {
          if (tokens.has("github") || keyInfo.combined.includes("github")) return 0.95;
          return 0;
        },
        fill: async function(el, candidate) {
          if (!candidate.github) return false;
          return setNativeValue(el, candidate.github);
        }
      },

      // 16. Portfolio / Personal Website (Tier 2)
      {
        id: "portfolio",
        tier: 2,
        includeRegex: /\b(website|webseite|portfolio|homepage|blog)\b/i,
        excludeRegex: /\b(linkedin|github)\b/i,
        score: function(keyInfo, el, tokens) {
          if (this.excludeRegex.test(keyInfo.combined)) return 0;
          if (tokens.has("portfolio") || tokens.has("website") || tokens.has("webseite") || tokens.has("homepage")) return 0.90;
          if (this.includeRegex.test(keyInfo.combined)) return 0.80;
          return 0;
        },
        fill: async function(el, candidate) {
          const val = candidate.portfolio || candidate.website || candidate.github;
          if (!val) return false;
          return setNativeValue(el, val);
        }
      },

      // 17. University / School (Tier 2)
      {
        id: "university",
        tier: 2,
        includeRegex: /\b(university|universitaet|hochschule|college|school)\b/i,
        excludeRegex: /\b(degree|abschluss|field_of_study)\b/i,
        score: function(keyInfo, el, tokens) {
          if (this.excludeRegex.test(keyInfo.id + " " + keyInfo.name)) return 0;
          if (tokens.has("university") || tokens.has("universitaet") || tokens.has("hochschule") || keyInfo.id.includes("school")) return 0.90;
          if (this.includeRegex.test(keyInfo.combined)) return 0.75;
          return 0;
        },
        fill: async function(el, candidate) {
          if (!candidate.university) return false;
          return await setFieldValue(el, candidate.university);
        }
      },

      // 18. Degree / Abschluss (Tier 2)
      {
        id: "degree",
        tier: 2,
        includeRegex: /\b(degree|abschluss|academic_degree)\b/i,
        score: function(keyInfo, el, tokens) {
          if (tokens.has("degree") || tokens.has("abschluss") || keyInfo.id.includes("degree")) return 0.90;
          if (this.includeRegex.test(keyInfo.combined)) return 0.75;
          return 0;
        },
        fill: async function(el, candidate) {
          if (!candidate.degree) return false;
          return await setFieldValue(el, candidate.degree);
        }
      },

      // 19. Current Employer / Organization (Tier 2)
      {
        id: "current_company",
        tier: 2,
        autocompletes: ["organization"],
        includeRegex: /\b(current_company|current_employer|aktueller_arbeitgeber|organization)\b/i,
        excludeRegex: /\b(school|university|college)\b/i,
        score: function(keyInfo, el, tokens) {
          if (this.excludeRegex.test(keyInfo.combined)) return 0;
          if (keyInfo.autocomplete === "organization") return 1.0;
          if (keyInfo.name === "org" || keyInfo.id === "org" || keyInfo.automationId.includes("currentcompany")) return 0.95;
          if (this.includeRegex.test(keyInfo.combined)) return 0.80;
          return 0;
        },
        fill: async function(el, candidate) {
          if (!candidate.currentEmployer) return false;
          return setNativeValue(el, candidate.currentEmployer);
        }
      },

      // 20. Salary Expectations (Tier 2)
      {
        id: "salary",
        tier: 2,
        includeRegex: /\b(salary|gehalt|verguetung|desired_salary|gehaltserwartung)\b/i,
        score: function(keyInfo, el, tokens) {
          if (tokens.has("salary") || tokens.has("gehalt") || tokens.has("verguetung")) return 0.90;
          if (this.includeRegex.test(keyInfo.combined)) return 0.75;
          return 0;
        },
        fill: async function(el, candidate) {
          if (!candidate.salary) return false;
          return setNativeValue(el, candidate.salary);
        }
      },

      // 21. Earliest Start Date / Availability (Tier 2)
      {
        id: "availability",
        tier: 2,
        includeRegex: /\b(start_date|earliest_start|available_from|verfuegbar|verfuegbarkeit|eintritt|notice_period|kuendigungsfrist)\b/i,
        score: function(keyInfo, el, tokens) {
          if (this.includeRegex.test(keyInfo.combined)) return 0.85;
          return 0;
        },
        fill: async function(el, candidate) {
          if (el.type === "date" && candidate.availabilityDate) {
            const dParts = candidate.availabilityDate.split(/[-./]/);
            if (dParts.length === 3) {
              const yr = dParts[0].length === 4 ? parseInt(dParts[0], 10) : parseInt(dParts[2], 10);
              const mo = parseInt(dParts[1], 10);
              const da = dParts[0].length === 4 ? parseInt(dParts[2], 10) : parseInt(dParts[0], 10);
              return setNativeValue(el, formatCandidateDate(yr, mo, da, el));
            }
          }
          if (candidate.availability) return setNativeValue(el, candidate.availability);
          return false;
        }
      },

      // 22. Work Authorization (Yes, authorized) (Tier 3)
      {
        id: "work_auth",
        tier: 3,
        includeRegex: /\b(authoriz|permit|arbeitserlaubnis|eligible|visum|visa_status|berechtigt)\b/i,
        excludeRegex: /\b(sponsorship|sponsoring|require_sponsorship)\b/i,
        score: function(keyInfo, el, tokens) {
          if (this.excludeRegex.test(keyInfo.combined)) return 0;
          if (this.includeRegex.test(keyInfo.combined)) return 0.85;
          return 0;
        },
        fill: async function(el, candidate) {
          if (candidate.work_auth_eu !== true) return false;
          return await setFieldValue(el, "Yes", ["Yes", "Ja", "Authorized", "Berechtigt"]);
        }
      },

      // 23. Visa Sponsorship (No sponsorship required) (Tier 3)
      {
        id: "visa_sponsorship",
        tier: 3,
        includeRegex: /\b(sponsorship|sponsoring|require_sponsorship)\b/i,
        score: function(keyInfo, el, tokens) {
          if (this.includeRegex.test(keyInfo.combined)) return 0.90;
          return 0;
        },
        fill: async function(el, candidate) {
          if (candidate.work_auth_eu !== true) return false;
          return await setFieldValue(el, "No", ["No", "Nein", "Does not require sponsorship", "Keine Sponsoring erforderlich"]);
        }
      },

      // 24. Relocation (Willing to relocate) (Tier 3)
      {
        id: "relocation",
        tier: 3,
        includeRegex: /\b(relocat|umzug)\b/i,
        score: function(keyInfo, el, tokens) {
          if (this.includeRegex.test(keyInfo.combined)) return 0.85;
          return 0;
        },
        fill: async function(el, candidate) {
          if (candidate.relocation !== true) return false;
          return await setFieldValue(el, "Yes", ["willing to relocate", "relocate", "Yes", "Ja"]);
        }
      },

      // 25. Demographics & EEO (Tier 5: Strictly Consent-Gated)
      {
        id: "demographics_eeo",
        tier: 5,
        includeRegex: /\b(gender|geschlecht|race|ethnicity|hispanic|latino|veteran|military|disability)\b/i,
        score: function(keyInfo, el, tokens, eeoPolicy) {
          // If policy is 'skip' (default), NEVER qualify!
          if (!eeoPolicy || eeoPolicy === "skip") return 0;
          if (this.includeRegex.test(keyInfo.combined)) return 0.90;
          return 0;
        },
        fill: async function(el, candidate, hasSeparateCountryCode, eeoPolicy) {
          if (!eeoPolicy || eeoPolicy === "skip") return false;
          if (eeoPolicy === "decline") {
            return await handleCustomDropdown(el, ["Decline", "I do not wish to answer", "Keine Angabe", "Prefer not to say", "No"]);
          }
          if (eeoPolicy === "fill") {
            const isGender = /\b(gender|geschlecht)\b/i.test(el.name + " " + el.id);
            if (isGender && candidate.gender) {
              const aliases = candidate.gender === "male" ? ["Male", "Männlich", "Herr"] : (candidate.gender === "female" ? ["Female", "Weiblich", "Frau"] : [candidate.gender, "Diverse"]);
              return await handleCustomDropdown(el, aliases);
            }
            return await handleCustomDropdown(el, ["Decline", "I do not wish to answer", "Keine Angabe", "Prefer not to say", "No"]);
          }
          return false;
        }
      }
    ],

    classify: function(keyInfo, el, eeoPolicy = "skip") {
      const tokens = tokenizeKeyInfo(keyInfo);
      let bestMatch = null;
      let highestScore = 0;

      for (const q of this.qualifiers) {
        const sc = q.score(keyInfo, el, tokens, eeoPolicy);
        if (sc > highestScore && sc >= 0.65) {
          highestScore = sc;
          bestMatch = q;
        }
      }

      return bestMatch ? { qualifier: bestMatch, score: highestScore } : null;
    }
  };

  // Mount floating "Auto-Fill" button at bottom right (Compact, Draggable & Minimizable)
function mountFloatingWidget() {
    // Only mount floating UI in top-level window (prevent duplicate buttons inside iframes)
    if (window.self !== window.top) return;
    if (document.getElementById("sarathi-floating-pill")) return;
    if (!isJobFormPresent()) return;
    if (!isApplicationFormUrl()) return;
    if (sessionStorage.getItem("sarathi_pill_closed") === "true") return;

    const pill = document.createElement("div");
    pill.id = "sarathi-floating-pill";

    // AI-Only mode: hide heuristic auto-fill / remember buttons from the pill.
    // Read from chrome.storage (popup writes there) without polling host page localStorage.
    let aiOnly = false;
    try {
      chrome.storage.local.get(["aiOnlyMode", "sarathi_pill_minimized"]).then((res) => {
        if (res && res.aiOnlyMode) {
          aiOnly = true;
          pill.classList.add("ai-only");
        }
        if (res && res.sarathi_pill_minimized) {
          pill.classList.add("minimized");
        }
      });
    } catch { }

    const isMinimized = false;
    if (isMinimized) {
      pill.classList.add("minimized");
    }

    pill.innerHTML = `
      <div class="sarathi-drag-handle" title="Drag to reposition">⋮⋮</div>
      <div class="sarathi-pill-content">
        <span class="sarathi-pulse-indicator" title="Active on application form"></span>
        <button type="button" class="sarathi-pill-btn sarathi-pill-unified" id="sarathi-quick-fill" title="1-Click Auto-Fill Application with AI">
          <span class="bolt"></span>
        </button>
        <button type="button" class="sarathi-pill-btn sarathi-pill-remember" id="sarathi-remember-btn" title="Snapshot and save filled answers to learned memory">
          <span class="bolt"></span>
        </button>
        <button type="button" class="sarathi-pill-action sarathi-pill-minimize" id="sarathi-minimize-pill" title="Collapse to edge orb">—</button>
        <button type="button" class="sarathi-pill-action sarathi-pill-close" id="sarathi-close-pill" title="Dismiss">✕</button>
      </div>
      <div class="sarathi-minimized-icon" title="Click to expand Auto-Fill"></div>
    `;

    document.body.appendChild(pill);

    // Draggable Implementation (right/bottom anchored so expanding or collapsing NEVER shifts position)
    let isDragging = false;
    let dragStartX = 0;
    let dragStartY = 0;
    let pillStartRight = 24;
    let pillStartBottom = 24;

    const handle = pill.querySelector(".sarathi-drag-handle");
    if (handle) {
      handle.addEventListener("mousedown", (e) => {
        isDragging = true;
        dragStartX = e.clientX;
        dragStartY = e.clientY;
        const rect = pill.getBoundingClientRect();
        pillStartRight = window.innerWidth - rect.right;
        pillStartBottom = window.innerHeight - rect.bottom;
        e.preventDefault();
      });

      document.addEventListener("mousemove", (e) => {
        if (!isDragging) return;
        const dx = e.clientX - dragStartX;
        const dy = e.clientY - dragStartY;
        const newRight = Math.max(8, Math.min(window.innerWidth - pill.offsetWidth - 8, pillStartRight - dx));
        const newBottom = Math.max(8, Math.min(window.innerHeight - pill.offsetHeight - 8, pillStartBottom - dy));
        pill.style.left = "auto";
        pill.style.top = "auto";
        pill.style.right = `${newRight}px`;
        pill.style.bottom = `${newBottom}px`;
      });

      document.addEventListener("mouseup", () => {
        isDragging = false;
      });
    }

    // Minimize & Restore
    document.getElementById("sarathi-minimize-pill")?.addEventListener("click", (e) => {
      e.stopPropagation();
      pill.classList.add("minimized");
      try { chrome.storage.local.set({ sarathi_pill_minimized: true }); } catch { }
    });

    pill.addEventListener("click", () => {
      if (pill.classList.contains("minimized")) {
        pill.classList.remove("minimized");
        try { chrome.storage.local.set({ sarathi_pill_minimized: false }); } catch { }
      }
    });

    // Dismiss / Close
    document.getElementById("sarathi-close-pill")?.addEventListener("click", (e) => {
      e.stopPropagation();
      try {
        sessionStorage.setItem("sarathi_pill_closed", "true");
      } catch { }
      window.__sarathi_pill_closed = true;
      pill.remove();
    });

    // Reject synthetic clicks from untrusted host pages (e.isTrusted check)
    document.getElementById("sarathi-quick-fill")?.addEventListener("click", async (e) => {
      if (!e.isTrusted) {
        console.warn("[Sarathi] Rejected untrusted synthetic click on auto-fill button.");
        return;
      }
      const btn = document.getElementById("sarathi-quick-fill");
      const originalHtml = btn ? btn.innerHTML : "";
      const originalTitle = btn ? btn.title : "";
      if (btn) {
        btn.disabled = true;
        btn.innerHTML = `<span class="bolt">⏳</span>`;
        btn.title = "Filling application with AI...";
      }
      const isAiOnly = pill.classList.contains("ai-only");
      const res = isAiOnly ? await executeAiAutoFill() : await executeAutoFill("full");
      if (btn) {
        btn.disabled = false;
        btn.innerHTML = originalHtml;
        btn.title = originalTitle;
      }
      if (res.success) {
        const fileNames = res.attachedFiles && res.attachedFiles.length > 0 ? ` (${res.attachedFiles.join(", ")})` : "";
        const aiInfo = res.aiFilledCount ? ` (${res.aiFilledCount} with AI)` : "";
        showToast(`✓ Auto-Fill Complete: ${res.filledCount} fields filled${aiInfo}, ${res.attachedCount} documents uploaded!${fileNames}`, "success");
      } else {
        showToast(`${res.error || "Fill failed"}`, "error");
      }
    });

    document.getElementById("sarathi-remember-btn")?.addEventListener("click", async (e) => {
      if (!e.isTrusted) return;
      const remBtn = document.getElementById("sarathi-remember-btn");
      const origHtml = remBtn ? remBtn.innerHTML : "";
      const origTitle = remBtn ? remBtn.title : "";
      if (remBtn) {
        remBtn.disabled = true;
        remBtn.innerHTML = `<span class="bolt">⏳</span>`;
        remBtn.title = "Saving answers to learned memory...";
      }
      try {
        const res = await snapshotManualAnswers();
        if (res && res.success) {
          showToast(`Remembered ${res.count} custom form answer(s)!`, "success");
        } else {
          showToast(`ℹ️ ${res?.message || "No custom answers found to save."}`, "info");
        }
      } catch (err) {
        showToast(`Failed to save answers: ${err.message}`, "error");
      } finally {
        if (remBtn) {
          remBtn.disabled = false;
          remBtn.innerHTML = origHtml;
          remBtn.title = origTitle;
        }
      }
    });
  }

  function attachCopilotToElement(el) {
    if (el.getAttribute("data-sarathi-copilot")) return;
    el.setAttribute("data-sarathi-copilot", "true");

    const parent = el.parentElement;
    if (!parent) return;

    const computedPos = window.getComputedStyle(parent).position;
    if (computedPos === "static") {
      parent.style.position = "relative";
    }

    const copilotContainer = document.createElement("div");
    copilotContainer.className = "sarathi-copilot-container";

    const copilotBtn = document.createElement("button");
    copilotBtn.type = "button";
    copilotBtn.className = "sarathi-copilot-trigger";
    copilotBtn.innerHTML = `<span>AI Copilot</span>`;
    copilotBtn.title = "Generate tailored answer with Gemini grounded in your verified experience";

    copilotContainer.appendChild(copilotBtn);

    copilotBtn.addEventListener("click", async (e) => {
      e.preventDefault();
      e.stopPropagation();

      const keyInfo = extractFieldKey(el);
      let question = keyInfo.label || keyInfo.name || el.getAttribute("placeholder") || el.getAttribute("aria-label") || "Describe your relevant experience.";

      let position = "";
      let company = "";
      const h1 = document.querySelector("h1, [class*='job-title'], [class*='posting-headline']");
      if (h1 && h1.textContent.trim()) {
        position = h1.textContent.trim();
      }
      const titleParts = document.title.split(/[-–|]/);
      if (titleParts.length > 1) {
        company = titleParts[0].trim();
        if (!position) position = titleParts[1].trim();
      } else {
        company = document.title.trim();
      }

      copilotBtn.disabled = true;
      copilotBtn.innerHTML = `<span>⏳ Thinking...</span>`;

      try {
        const resp = await chrome.runtime.sendMessage({
          action: "answer_question",
          question,
          company,
          position,
          language: /[\u00E4\u00F6\u00FC\u00DF]/i.test(question) || /warum|erfahrung|kenntnisse/i.test(question) ? "de" : "en",
        });

        if (resp && resp.success && resp.answer) {
          setNativeValue(el, resp.answer);
          copilotBtn.innerHTML = `<span>✓ Generated!</span>`;
          showToast("AI answer generated & filled!", "success");
          setTimeout(() => {
            copilotBtn.innerHTML = `<span>AI Copilot</span>`;
            copilotBtn.disabled = false;
          }, 3000);
        } else {
          throw new Error(resp?.error || "AI could not generate answer");
        }
      } catch (err) {
        copilotBtn.innerHTML = `<span>Error</span>`;
        showToast(`Copilot Error: ${err.message}`, "error");
        setTimeout(() => {
          copilotBtn.innerHTML = `<span>AI Copilot</span>`;
          copilotBtn.disabled = false;
        }, 3000);
      }
    });

    parent.appendChild(copilotContainer);
  }

    // Scoped active form container detection (dialogs, application forms, step panes)
  function getActiveFormContainers() {
    const dialogs = Array.from(document.querySelectorAll(
      "[role='dialog']:not([aria-hidden='true']), .modal.show, .modal.open, .application-modal, " +
      "[data-automation-id*='application'], form, [role='form'], " +
      ".application-form, #application-form, .jobs-apply-form, [data-testid*='application-form']"
    )).filter((el) => {
      if (el.offsetWidth === 0 && el.offsetHeight === 0) return false;
      return !!el.querySelector("input, textarea, select");
    });

    // Deduplicate nested containers so outermost active boundary wins
    const rootContainers = dialogs.filter((el) => !dialogs.some((other) => other !== el && other.contains(el)));

    if (rootContainers.length > 0) {
      return rootContainers;
    }
    return [document.body];
  }

  // Helper to fetch and construct File using real filesystem filename and local cache
  async function getPreparedFileObj(path, filename, preparedFiles = {}) {
    if (!path) return null;
    if (preparedFiles[path]) return preparedFiles[path];
    const diskName = basenameFromPath(path);
    const targetFilename = diskName && diskName.toLowerCase().endsWith(".pdf") ? diskName : (filename || "document.pdf");
    const resp = await chrome.runtime.sendMessage({ action: "fetch_pdf_base64", path });
    if (resp && resp.success && resp.base64) {
      const fileObj = base64ToFile(resp.base64, targetFilename);
      if (fileObj) {
        preparedFiles[path] = fileObj;
        return fileObj;
      }
    }
    return null;
  }

  // Extract company name intelligently from URL subdomain, meta tags, and page title
  function extractCompanyFromPage() {
    // 1. Check ATS subdomain / URL path
    try {
      const host = window.location.hostname.toLowerCase();
      const path = window.location.pathname;

      // Workday (e.g. mesalvo.wd103.myworkdayjobs.com or /de-DE/Mesalvo/...)
      const workdayHost = host.match(/^([a-z0-9-]+)\.(?:[a-z0-9-]+\.)?myworkdayjobs\.com$/);
      if (workdayHost && workdayHost[1] && workdayHost[1] !== "jobs" && workdayHost[1] !== "www") {
        return workdayHost[1].replace(/-/g, " ");
      }
      const workdayPath = path.match(/^\/(?:[a-z]{2}(?:-[a-z]{2})?\/)?([a-z0-9-]+)\//i);
      if (workdayPath && workdayPath[1] && !/^(job|jobs|apply|careers?|search)$/i.test(workdayPath[1])) {
        return workdayPath[1].replace(/-/g, " ");
      }

      // Personio / Recruitee / Join
      const personioMatch = host.match(/^([a-z0-9-]+)\.(?:jobs\.personio\.(?:de|com)|personio\.(?:de|com)|recruitee\.com|join\.com)$/);
      if (personioMatch && personioMatch[1] && !/^(jobs|www|apply|app)$/.test(personioMatch[1])) {
        return personioMatch[1].replace(/-/g, " ");
      }

      // Ashby / Greenhouse / Lever / Workable / SmartRecruiters / Teamtailor
      const slugMatch = (host + path).match(/(?:apply\.workable\.com|jobs\.lever\.co|boards\.greenhouse\.io|jobs\.ashbyhq\.com|jobs\.smartrecruiters\.com)\/([a-z0-9-]+)/);
      if (slugMatch && slugMatch[1]) {
        return slugMatch[1].replace(/-/g, " ");
      }
      const ashbyHost = host.match(/^([a-z0-9-]+)\.ashbyhq\.com$/);
      if (ashbyHost && ashbyHost[1]) return ashbyHost[1].replace(/-/g, " ");
      const teamtailorHost = host.match(/^([a-z0-9-]+)\.teamtailor\.com$/);
      if (teamtailorHost && teamtailorHost[1]) return teamtailorHost[1].replace(/-/g, " ");

      // Rexx / finest-jobs / d-vinci / analytical-software
      const rexxMatch = host.match(/^([a-z0-9-]+)\.(?:rexx-recruitment\.com|finest-jobs\.com|d-vinci-easy\.com)$/);
      if (rexxMatch && rexxMatch[1] && !/^(jobs|www|apply|karriere)$/.test(rexxMatch[1])) {
        return rexxMatch[1].replace(/-/g, " ");
      }
      if (host.includes("analytical-software.de")) {
        return "HMS";
      }
    } catch { }

    // 2. Check DOM elements (company logo, structured company headers)
    try {
      const logoAlt = document.querySelector('[data-automation-id="company-logo"] img, header img, [class*="logo"] img')?.getAttribute("alt");
      if (logoAlt && logoAlt.trim().length > 1 && !/logo/i.test(logoAlt.trim())) {
        return logoAlt.trim();
      }
      const coHeader = document.querySelector('[data-automation-id="jobPostingHeader"] [class*="company"], [class*="company-name"], [class*="employer"]')?.textContent;
      if (coHeader && coHeader.trim()) return coHeader.trim();
    } catch { }

    // 3. Check meta tags
    const ogSite = document.querySelector('meta[property="og:site_name"]')?.getAttribute("content");
    if (ogSite && ogSite.trim()) return ogSite.trim();

    // 4. Check document title intelligently (skip leading job titles or check "bei / at <Company>")
    const rawTitle = document.title || "";
    const beiMatch = rawTitle.match(/\b(?:stellenangebote\s+(?:bei|für)|jobs?\s+(?:bei|at)|careers?\s+at)\s+([A-Za-z0-9\s&.-]+)$/i);
    if (beiMatch && beiMatch[1]) {
      return beiMatch[1].trim();
    }
    const parts = rawTitle.split(/[-–|•·]/).map((s) => s.trim()).filter(Boolean);
    if (parts.length > 1) {
      const isJobTitleFirst = /\b(m\/w\/d|f\/m\/d|engineer|entwickler|developer|manager|specialist|analyst|intern|werkstudent)\b/i.test(parts[0]);
      if (isJobTitleFirst) {
        return parts[parts.length - 1];
      }
      return parts[0];
    }
    return rawTitle.trim();
  }

  // Extract the current job title for title-aware CRM lookup.
  function extractPositionFromPage() {
    const clean = (raw) => String(raw || "").replace(/\s+/g, " ").trim();
    const companyLower = (extractCompanyFromPage() || "").trim().toLowerCase();
    const genericRe = /^(?:job\s+application(?:\s+form)?|application(?:\s+form)?|apply(?:\s+now)?|apply\s+for\s+this\s+(?:job|position|role)|careers?|karriere|jobs?|bewerbung|bewerbungsformular|stellenangebot|open\s+positions?|home)$/i;
    const jobTitleHintRe = /\b(?:engineer|developer|entwickler|manager|consultant|analyst|architect|designer|specialist|lead|intern|werkstudent|scientist|administrator|devops|sre|technician|assistant|referent|berater|sachbearbeiter|informatiker|software|data|cloud|security|product|project|sales|marketing|finance|accountant|nurse|pfleger|arzt|doctor)\b/i;
    const normalizeTitle = (raw) => {
      const cleaned = clean(raw);
      if (!cleaned || genericRe.test(cleaned)) return "";
      let text = cleaned.replace(/^(?:job\s+application\s+for|application\s+for|apply\s+for(?:\s+the)?(?:\s+position)?(?:\s+of)?|bewerbung\s+als|bewerbung\s+für)\s+/i, "");
      text = text.replace(/\s+(?:at|bei|@)\s+.+$/i, "").trim();
      if (!text || genericRe.test(text) || text.length < 2 || text.length > 140) return "";
      if (companyLower && text.toLowerCase() === companyLower && !jobTitleHintRe.test(text)) return "";
      return text;
    };

    const candidates = [];
    const addCandidate = (raw, priority) => {
      const text = normalizeTitle(raw);
      if (text) candidates.push({ text, priority: jobTitleHintRe.test(text) ? priority + 1 : priority });
    };

    const titleSelectors = "[data-automation-id*='jobTitle' i], [data-automation-id='jobPostingHeader'], [class*='job-title' i], [class*='jobTitle' i], [class*='posting-headline' i], [class*='JobTitle' i]";
    try {
      document.querySelectorAll(titleSelectors).forEach((el) => {
        if (el.closest("#sarathi-floating-pill, #sarathi-toast, .sarathi-copilot-container")) return;
        if (el.offsetWidth === 0 && el.offsetHeight === 0) return;
        addCandidate(el.textContent, 3);
      });
      document.querySelectorAll("h1, h2").forEach((el) => {
        if (el.closest("#sarathi-floating-pill, #sarathi-toast, .sarathi-copilot-container")) return;
        if (el.offsetWidth === 0 && el.offsetHeight === 0) return;
        addCandidate(el.textContent, 2);
      });
    } catch { }

    const ogTitle = document.querySelector("meta[property='og:title'], meta[name='twitter:title']")?.getAttribute("content");
    if (ogTitle) addCandidate(ogTitle, 2);

    const rawTitle = document.title || "";
    if (rawTitle) {
      addCandidate(rawTitle, 1);
      rawTitle.split(/[-–|•·]/).forEach((part) => addCandidate(part, 1));
    }

    if (candidates.length === 0) return "";
    candidates.sort((a, b) => b.priority - a.priority);
    return candidates[0].text;
  }

  // ── Auto-mark Prepared → Applied after a confirmed application submit ──
  const AUTO_MARK_PENDING_KEY = "sarathi_pending_submission";
  const AUTO_MARK_WINDOW_MS = 45000;
  const AUTO_MARK_CLICK_RE = /\b(submit application|submit my application|submit|apply now|apply for this job|apply for this position|send application|send my application|bewerbung absenden|bewerbung senden|bewerbung einreichen|jetzt bewerben|absenden|abschicken)\b|^\s*apply\s*$/i;
  const AUTO_MARK_CONFIRM_URL_RE = /(thank[-_]?you|thanks|success|successful|confirm(?:ation)?|submitted|application[-_]?received|application[-_]?complete|bewerbung[-_]?(?:eingegangen|erfolgreich|erhalten|abgeschlossen))/i;
  const AUTO_MARK_CONFIRM_TEXT_RE = /(thank\s+you\s+for\s+(?:applying|your\s+application)|application\s+(?:has\s+been\s+)?(?:submitted|received|sent)|submitted\s+successfully|successfully\s+(?:submitted|applied)|we(?:'|’)?ve\s+received\s+your\s+application|we\s+have\s+received\s+your\s+application|your\s+application\s+(?:has\s+been\s+|was\s+)?(?:received|submitted|sent)|bewerbung\s+(?:wurde\s+)?(?:erfolgreich\s+)?(?:eingegangen|erhalten|abgeschickt|gesendet|abgeschlossen)|vielen\s+dank\s+f(?:ü|ue)r\s+(?:ihre|deine)\s+bewerbung|danke\s+f(?:ü|ue)r\s+(?:ihre|deine)\s+bewerbung|wir\s+haben\s+(?:ihre|deine)\s+bewerbung\s+erhalten)/i;

  let pendingSubmission = null;
  let submissionCheckTimer = null;
  let autoMarkInFlight = false;

  function isConfirmationUrl() {
    try {
      return AUTO_MARK_CONFIRM_URL_RE.test(`${window.location.pathname}${window.location.search}`);
    } catch { return false; }
  }

  function getConfirmationTextSignals() {
    const signals = [];
    const addSignal = (raw) => {
      const text = String(raw || "").replace(/\s+/g, " ").trim();
      if (!text || text.length > 280) return;
      if (!AUTO_MARK_CONFIRM_TEXT_RE.test(text)) return;
      const key = text.toLowerCase();
      if (!signals.includes(key)) signals.push(key);
    };
    if (document.title) addSignal(document.title);
    if (!document.body) return signals;
    const nodes = document.body.querySelectorAll("h1, h2, h3, h4, h5, p, li, span, strong, div, section, main, article");
    for (const el of nodes) {
      if (el.closest("#sarathi-floating-pill, #sarathi-toast, .sarathi-copilot-container")) continue;
      if (el.style && el.style.display === "none") continue;
      if (el.offsetWidth === 0 && el.offsetHeight === 0) continue;
      if (el.children && el.children.length > 6) continue;
      addSignal(el.textContent);
    }
    return signals;
  }

  function clearPendingSubmission() {
    pendingSubmission = null;
    if (submissionCheckTimer) {
      clearTimeout(submissionCheckTimer);
      submissionCheckTimer = null;
    }
    try { sessionStorage.removeItem(AUTO_MARK_PENDING_KEY); } catch { }
  }

  function scheduleSubmissionCheck() {
    if (submissionCheckTimer) clearTimeout(submissionCheckTimer);
    submissionCheckTimer = null;
    if (!pendingSubmission) return;
    submissionCheckTimer = setTimeout(checkPendingSubmission, 800);
  }

  function restorePendingSubmission() {
    if (pendingSubmission) return;
    try {
      const raw = sessionStorage.getItem(AUTO_MARK_PENDING_KEY);
      if (!raw) return;
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed.ts !== "number" || Date.now() - parsed.ts > AUTO_MARK_WINDOW_MS) {
        sessionStorage.removeItem(AUTO_MARK_PENDING_KEY);
        return;
      }
      pendingSubmission = {
        ...parsed,
        baselineTextSignals: Array.isArray(parsed.baselineTextSignals) ? parsed.baselineTextSignals : [],
      };
      scheduleSubmissionCheck();
    } catch {
      try { sessionStorage.removeItem(AUTO_MARK_PENDING_KEY); } catch { }
    }
  }

  function armSubmissionWatch() {
    try {
      if (isAggregatorPortal(detectPortal())) return;
      if (!isApplicationFormUrl() || !isJobFormPresent()) return;
      const pending = {
        ts: Date.now(),
        submitUrl: window.location.href,
        referrer: document.referrer || "",
        company: extractCompanyFromPage() || "",
        pageTitle: document.title || "",
        baselineUrlMatch: isConfirmationUrl(),
        baselineTextSignals: getConfirmationTextSignals(),
      };
      pendingSubmission = pending;
      try { sessionStorage.setItem(AUTO_MARK_PENDING_KEY, JSON.stringify(pending)); } catch { }
      scheduleSubmissionCheck();
    } catch { }
  }

  function checkPendingSubmission() {
    submissionCheckTimer = null;
    if (!pendingSubmission) return;
    if (Date.now() - pendingSubmission.ts > AUTO_MARK_WINDOW_MS) {
      clearPendingSubmission();
      return;
    }
    if (autoMarkInFlight) {
      scheduleSubmissionCheck();
      return;
    }
    const urlChangedToConfirmation = isConfirmationUrl() && (
      window.location.href !== pendingSubmission.submitUrl || !pendingSubmission.baselineUrlMatch
    );
    const currentSignals = getConfirmationTextSignals();
    const baseline = pendingSubmission.baselineTextSignals || [];
    const hasNewTextSignal = currentSignals.some((signal) => !baseline.includes(signal));
    if (!urlChangedToConfirmation && !hasNewTextSignal) {
      scheduleSubmissionCheck();
      return;
    }
    const pending = pendingSubmission;
    clearPendingSubmission();
    void markAppliedAfterSubmit(pending);
  }

  async function markAppliedAfterSubmit(pending) {
    if (autoMarkInFlight) return;
    autoMarkInFlight = true;
    try {
      const resp = await chrome.runtime.sendMessage({
        action: "auto_mark_applied",
        job_url: pending.submitUrl || window.location.href,
        referrer: pending.referrer || document.referrer || "",
        company: pending.company || extractCompanyFromPage() || "",
        page_title: pending.pageTitle || document.title || "",
      });
      if (!resp || !resp.success) {
        showToast(`Application submitted, but status was not updated: ${resp?.error || "Unknown error"}`, "error");
        return;
      }
      const data = resp.data || {};
      if (data.marked) {
        const label = data.company ? ` for ${data.company}` : "";
        showActionToast(`✓ Marked as Applied${label}`, "success", "Undo", () => undoAutoApplied(data), 15000);
      } else if (data.reason === "already_applied") {
        // Already Applied or Sent: keep it quiet.
      } else if (data.reason === "status_kept") {
        showToast(`Application submitted. Kept current CRM status: ${data.status || "unchanged"}.`, "info");
      } else if (data.reason === "not_found") {
        showToast("Application submitted, but no matching CRM application was found.", "warning");
      } else {
        showToast("Application submitted, but the CRM status was not changed.", "warning");
      }
    } catch (err) {
      showToast(`Application submitted, but status was not updated: ${err?.message || String(err)}`, "error");
    } finally {
      autoMarkInFlight = false;
    }
  }

  async function undoAutoApplied(data) {
    try {
      const resp = await chrome.runtime.sendMessage({
        action: "undo_auto_applied",
        application_id: data.application_id,
        previous_status: data.previous_status || "Prepared",
        previous_applied_at: data.previous_applied_at || "",
      });
      if (!resp || !resp.success) {
        showToast(`Could not undo Applied status: ${resp?.error || "Unknown error"}`, "error");
        return;
      }
      const result = resp.data || {};
      if (result.restored) {
        showToast(`Status restored to ${result.status || "Prepared"}.`, "info");
      } else if (result.reason === "status_changed") {
        showToast(`Status is now ${result.status || "another stage"}. Not undone.`, "warning");
      } else {
        showToast("Applied status was not undone.", "warning");
      }
    } catch (err) {
      showToast(`Could not undo Applied status: ${err?.message || String(err)}`, "error");
    }
  }

  function installSubmissionTracker() {
    if (window.__sarathi_submission_tracker_installed) return;
    window.__sarathi_submission_tracker_installed = true;
    document.addEventListener("submit", (event) => {
      const form = event.target;
      if (!form || form.tagName !== "FORM") return;
      armSubmissionWatch();
    }, true);
    document.addEventListener("click", (event) => {
      const target = event.target;
      if (!target || typeof target.closest !== "function") return;
      const button = target.closest("button, input[type='submit'], input[type='button'], a[role='button'], [role='button']");
      if (!button) return;
      if (button.closest("#sarathi-floating-pill, #sarathi-toast, .sarathi-copilot-container, .sarathi-copilot-panel")) return;
      const type = (button.getAttribute("type") || "").toLowerCase();
      const text = `${button.textContent || ""} ${button.value || ""} ${button.getAttribute("aria-label") || ""}`.toLowerCase().replace(/\s+/g, " ").trim();
      if (type !== "submit" && !AUTO_MARK_CLICK_RE.test(text)) return;
      armSubmissionWatch();
    }, true);
  }

  // Centralized CRM application lookup. Passes both the current URL and the
  // document.referrer so the backend can walk redirect chains
  // (CRM → LinkedIn → final ATS page) when the live URL no longer matches
  // the CRM row's stored job_url.
  async function lookupAppData(company = "", position = "") {
    try {
      const targetCo = company || extractCompanyFromPage();
      const targetPosition = position || extractPositionFromPage();
      const lookupResp = await chrome.runtime.sendMessage({
        action: "lookup_application",
        url: window.location.href,
        referrer: document.referrer || "",
        company: targetCo,
        position: targetPosition,
      });
      if (lookupResp && lookupResp.success && lookupResp.data) {
        cachedAppDataForHints = lookupResp.data;
        return lookupResp.data;
      }
    } catch (e) {
      console.warn("[Sarathi] lookup_application error:", e);
    }
    return null;
  }

  // Check if a document is already rendered as an uploaded chip on the page
  function isFileAlreadyUploadedInDom(filename, fileInput) {
    if (!filename) return false;
    const lowerFilename = filename.toLowerCase();
    const base = lowerFilename.replace(/\.pdf$/i, "");
    const escapedBase = base.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const baseTokenRe = new RegExp(`(^|[\\s/\\\\:])${escapedBase}(?=$|[\\s.,;:()\\[\\]/\\\\])`);
    const container = fileInput?.closest("fieldset, [class*='form-group'], [class*='upload'], [class*='file'], section, form") || document;
    const elements = Array.from(container.querySelectorAll("[class*='file'], [class*='upload'], [class*='chip'], [class*='item'], [class*='tag'], [class*='name'], span, p, div, li"));
    return elements.some((el) => {
      if (el === fileInput || el.contains(fileInput)) return false;
      if (el.children.length > 2) return false;
      const text = (el.textContent || "").toLowerCase().trim();
      if (!text || text.length > 220) return false;
      if (text.includes(lowerFilename)) return true;
      if (base.length <= 5) return false;
      const cls = typeof el.className === "string" ? el.className.toLowerCase() : "";
      if (el.tagName === "LABEL" || /(label|caption|hint|title)/.test(cls)) return false;
      const isUploadItem = /(chip|uploaded|file-item|file-preview|selected-file|attachment-item|file-name)/.test(cls);
      if (!isUploadItem) return false;
      return baseTokenRe.test(text);
    });
  }

  // ── Document Upload Intent Matching ────────────────────────────────
  const DOC_INTENT_META = {
    cv: { key: "cv", fallbackFilename: "CV.pdf" },
    cover: { key: "cover", fallbackFilename: "Cover_Letter.pdf" },
    references: { key: "references", fallbackFilename: "Arbeitszeugnisse.pdf" },
    degree: { key: "urkunde", fallbackFilename: "Master_Urkunde.pdf" },
    transcripts: { key: "transcripts", fallbackFilename: "Transcript_of_Records.pdf" },
    certificates: { key: "other_certs", fallbackFilename: "Other_Certificates.pdf" },
  };

  const DOC_INTENT_PATTERNS = [
    ["cover", /\b(?:cover(?:ing)?\s*letter|coverletter|letter\s+of\s+(?:motivation|application)|motivation\s+letter|motivationsschreiben|bewerbungsschreiben|bewerbungsanschreiben|begleitschreiben|anschreiben|cover|motivation)\b/i],
    ["transcripts", /\b(?:transcripts?|transcript\s+of\s+records?|noten(?:spiegel|übersicht|zeugnis|liste)?|coursework|grades|leistungsnachweis(?:e)?|leistungsschein(?:e)?)\b/i],
    ["cv", /\b(?:resume|r[eé]sum[eé]|cv|curriculum\s+vitae|curriculum|lebenslauf|bewerbungslebenslauf)\b/i],
    ["degree", /\b(?:urkunde(?:n)?|masterurkunde|bachelorurkunde|diplomurkunde|diploma(?:s)?|diplom(?:e)?|degree|abschluss(?:zeugnis)?|hochschulabschluss|hochschulzeugnis|studienabschluss|studienzeugnis|bachelor|master|graduation)\b/i],
    ["references", /\b(?:arbeitszeugnis(?:se)?|dienstzeugnis(?:se)?|referenz(?:en)?|reference(?:s)?|empfehlung(?:sschreiben)?|recommendation(?:s)?|zeugnis(?:se)?)\b/i],
    ["certificates", /\b(?:certificates?|certifications?|zertifikat(?:e)?|bescheinigung(?:en)?)\b/i],
    ["other", /\b(?:other|others|andere[rsn]?|sonstig(?:e|es|er|en)?|weitere[rsn]?|additional|misc|miscellaneous|anlage(?:n)?|anh(?:a|ä)ng(?:e)?|attachments?|documents?|dokument(?:e|en)?|datei(?:en)?|unterlagen|bewerbungsunterlagen|optional)\b/i],
  ];

  // Upload fields for photos, signatures, videos, portfolios or police certificates
  // must stay empty: none of the tailored candidate documents belongs there.
  const NON_DOCUMENT_FIELD_RE = /\b(?:photo(?:graph)?|foto|bewerbungsfoto|avatar|profile\s*(?:picture|image)|passport|id\s*card|identity\s*(?:card|document)|ausweis|signature|unterschrift|video|portfolio|work\s*sample|writing\s*sample|arbeitsprobe|führungszeugnis|polizeiliches\s+führungszeugnis|bild)\b/i;

  function inputAcceptsPdf(fileInput) {
    const accept = (fileInput.getAttribute("accept") || "").toLowerCase().trim();
    if (!accept) return true;
    const parts = accept.split(",").map((p) => p.trim()).filter(Boolean);
    if (parts.length === 0) return true;
    return parts.some((p) => p.includes("pdf") || p === "*/*" || p === "application/*" || p.includes("octet-stream"));
  }

  function detectDocumentIntents(text) {
    const value = String(text || "").toLowerCase();
    if (!value.trim()) return [];
    const found = [];
    for (const [intent, pattern] of DOC_INTENT_PATTERNS) {
      if (pattern.test(value)) found.push(intent);
    }
    return found;
  }

  function pickPrimaryDocumentIntent(intents) {
    if (!intents || intents.length === 0) return "";
    // A combined "CV and Cover Letter" field prefers the CV when only one file fits;
    // a multi-file input can also take the cover letter (handled by the orchestrator).
    if (intents.includes("cv") && intents.includes("cover")) return "cv";
    return intents[0];
  }

  function basenameFromPath(path) {
    const clean = String(path || "").split("?")[0].split("#")[0];
    return clean.split("/").filter(Boolean).pop() || "";
  }

  // Collect file inputs from the document and open shadow roots.
  function collectFileInputs() {
    const found = [];
    const seen = new Set();
    const selector = "input[type='file'], input[id$='-fu'], [data-sap-ui*='FileUploader'] input, .sapUiFldUpload input";
    const visit = (scope) => {
      if (!scope || typeof scope.querySelectorAll !== "function") return;
      scope.querySelectorAll(selector).forEach((el) => {
        if (seen.has(el)) return;
        if ((el.getAttribute("type") || "").toLowerCase() !== "file") return;
        seen.add(el);
        found.push(el);
      });
      scope.querySelectorAll("*").forEach((el) => {
        if (el.shadowRoot) visit(el.shadowRoot);
      });
    };
    visit(document);
    return found;
  }

  // A file input can be visually hidden (opacity/zero size) by design, so only
  // skip inputs that live inside an inactive step or hidden ancestor container.
  function isFileInputInActiveStep(fileInput) {
    if (!fileInput || fileInput.disabled) return false;
    if (fileInput.getAttribute("aria-disabled") === "true") return false;
    let cur = fileInput.parentElement;
    while (cur && cur !== document.body && cur !== document.documentElement) {
      if (cur.hidden || cur.getAttribute("aria-hidden") === "true") return false;
      const inline = cur.style;
      if (inline && (inline.display === "none" || inline.visibility === "hidden")) return false;
      try {
        const cs = window.getComputedStyle ? window.getComputedStyle(cur) : null;
        if (cs && (cs.display === "none" || cs.visibility === "hidden")) return false;
      } catch { }
      cur = cur.parentElement;
    }
    return true;
  }

  // Read the label, legend or question title of the single field wrapper around a file input.
  function extractFileContextText(fileInput) {
    const parts = [];
    const selector = "legend, label, h1, h2, h3, h4, h5, h6, [data-automation-id*='label' i], [data-automation-id*='formLabel' i], [class*='label' i], [class*='title' i], [class*='question' i], [class*='heading' i]";
    const addCandidate = (cand) => {
      if (!cand || cand === fileInput || cand.contains(fileInput)) return false;
      if (["INPUT", "BUTTON", "SELECT", "TEXTAREA"].includes(cand.tagName)) return false;
      if (cand.querySelector && cand.querySelector("input:not([type='hidden']), textarea, select")) return false;
      const forId = cand.getAttribute && cand.getAttribute("for");
      if (forId && forId !== fileInput.id) {
        const target = cand.ownerDocument.getElementById(forId);
        if (target && target !== fileInput) return false;
      }
      const text = (cand.textContent || "").replace(/\s+/g, " ").trim();
      if (!text || text.length > 160) return false;
      if (detectDocumentIntents(text).length === 0 && !NON_DOCUMENT_FIELD_RE.test(text)) return false;
      if (!parts.some((p) => p.toLowerCase() === text.toLowerCase())) parts.push(text);
      return true;
    };

    const fieldset = fileInput.closest("fieldset");
    if (fieldset && fieldset.querySelectorAll("input[type='file']").length <= 1) {
      addCandidate(fieldset.querySelector("legend"));
    }
    if (parts.length > 0) return parts.join(" ");

    let cur = fileInput.parentElement;
    let depth = 0;
    while (cur && cur !== document.body && cur !== document.documentElement && depth < 6) {
      if (cur.querySelectorAll("input[type='file']").length <= 1) {
        for (const cand of Array.from(cur.querySelectorAll(selector))) {
          if (addCandidate(cand)) return parts.join(" ");
        }
      }
      cur = cur.parentElement;
      depth++;
    }
    return parts.join(" ");
  }

  // Classify what kind of document a file input asks for.
  // Direct field attributes beat wrapper attributes, and wrapper attributes beat AI intent.
  function classifyFileField(fileInput) {
    const keyInfo = extractFieldKey(fileInput);
    if (!inputAcceptsPdf(fileInput)) {
      return { keyInfo, intents: [], intent: "ignore", source: "accept" };
    }
    const className = typeof fileInput.className === "string" ? fileInput.className : (fileInput.getAttribute("class") || "");
    const directParts = [
      keyInfo.label,
      fileInput.getAttribute("aria-label") || "",
      keyInfo.placeholder,
      keyInfo.name,
      keyInfo.id,
      keyInfo.automationId,
      keyInfo.fkitId,
      keyInfo.dataUi,
      keyInfo.dataQa,
      keyInfo.dataTestid,
      fileInput.getAttribute("title") || "",
      className,
    ].filter(Boolean);

    let intents = [];
    let source = "";
    for (const part of directParts) {
      if (NON_DOCUMENT_FIELD_RE.test(part)) {
        return { keyInfo, intents: [], intent: "ignore", source: "field" };
      }
      const found = detectDocumentIntents(part);
      if (found.length > 0) { intents = found; source = "field"; break; }
    }
    if (intents.length === 0) {
      let cur = fileInput.parentElement;
      let depth = 0;
      while (cur && cur !== document.body && cur !== document.documentElement && depth < 6) {
        const attrs = [
          cur.getAttribute("data-automation-id") || "",
          cur.getAttribute("data-testid") || "",
          cur.getAttribute("data-qa") || "",
          cur.getAttribute("id") || "",
          cur.getAttribute("name") || "",
          typeof cur.className === "string" ? cur.className : (cur.getAttribute("class") || ""),
        ].join(" ");
        if (NON_DOCUMENT_FIELD_RE.test(attrs)) {
          return { keyInfo, intents: [], intent: "ignore", source: "ancestor" };
        }
        const found = detectDocumentIntents(attrs);
        if (found.length > 0) { intents = found; source = "ancestor"; break; }
        cur = cur.parentElement;
        depth++;
      }
    }
    if (intents.length === 0) {
      const contextText = extractFileContextText(fileInput);
      if (contextText && NON_DOCUMENT_FIELD_RE.test(contextText)) {
        return { keyInfo, intents: [], intent: "ignore", source: "context" };
      }
      const found = detectDocumentIntents(contextText);
      if (found.length > 0) { intents = found; source = "context"; }
    }
    return { keyInfo, intents, intent: pickPrimaryDocumentIntent(intents), source };
  }

  function getDocumentSources(appData) {
    const extraDocs = appData?.extra_documents || {};
    const first = (...values) => values.find((v) => typeof v === "string" && v.trim()) || "";
    return {
      cv: first(appData?.cv_path),
      cvFilename: first(appData?.cv_filename),
      cover: first(appData?.cover_path, appData?.cover_letter_path, appData?.cl_path),
      coverFilename: first(appData?.cover_filename),
      references: first(extraDocs.job_references, extraDocs.references_path),
      degree: first(extraDocs.master_urkunde, extraDocs.degree_certificate, extraDocs.urkunde_path),
      transcripts: first(extraDocs.transcripts, extraDocs.transcripts_path, extraDocs.transcript_path),
      certificates: first(extraDocs.other_certificates, extraDocs.certifications, extraDocs.certificates_path),
    };
  }

  function getDocumentSpec(intent, sources) {
    const meta = DOC_INTENT_META[intent];
    if (!meta) return null;
    let path = "";
    let filenameHint = "";
    if (intent === "cv") { path = sources.cv; filenameHint = sources.cvFilename; }
    else if (intent === "cover") { path = sources.cover; filenameHint = sources.coverFilename; }
    else if (intent === "references") { path = sources.references; }
    else if (intent === "degree") { path = sources.degree; }
    else if (intent === "transcripts") { path = sources.transcripts; }
    else if (intent === "certificates") { path = sources.certificates || sources.degree; }
    if (!path) return null;
    const diskName = basenameFromPath(path);
    const filename = diskName && diskName.toLowerCase().endsWith(".pdf")
      ? diskName
      : (filenameHint || meta.fallbackFilename);
    return {
      path,
      filename,
      key: meta.key,
      intent,
    };
  }

  function normalizeFileIdentity(value) {
    return String(value || "").split("?")[0].split("#")[0].trim().toLowerCase();
  }

  function fileIdentityTokens(spec) {
    if (!spec) return [];
    const tokens = [];
    const path = normalizeFileIdentity(spec.path);
    if (path) tokens.push(`path:${path}`);
    const filename = normalizeFileIdentity(spec.filename || basenameFromPath(spec.path));
    if (filename) tokens.push(`file:${filename}`);
    return tokens;
  }

  function documentIdentityTokens(spec) {
    if (!spec) return [];
    const tokens = fileIdentityTokens(spec);
    if (spec.key) tokens.unshift(String(spec.key).toLowerCase());
    return Array.from(new Set(tokens));
  }

  function isDocumentMarkedAttached(spec, attachedDocKeys) {
    if (!spec || !attachedDocKeys) return false;
    return documentIdentityTokens(spec).some((token) => attachedDocKeys.has(token));
  }

  function markDocumentAttached(spec, attachedDocKeys) {
    if (!spec || !attachedDocKeys) return;
    for (const token of documentIdentityTokens(spec)) attachedDocKeys.add(token);
  }

  // In-memory ledger for this page. It survives React/Vue input re-renders and
  // repeated button clicks, but resets on reload so a fresh form can be filled.
  const uploadLedger = new Map();
  const UPLOAD_LEDGER_MAX_APPS = 8;

  function getUploadLedgerKey(appData) {
    const docSig = [
      appData?.cv_path || "",
      appData?.cover_path || appData?.cover_letter_path || appData?.cl_path || "",
    ].join("|");
    const jobSig = appData?.job_url || appData?.position || "";
    return `${window.location.origin}${window.location.pathname}${window.location.search}::${jobSig}::${docSig}`;
  }

  function rememberUploadedDocument(appData, spec) {
    if (!appData || !spec) return;
    const key = getUploadLedgerKey(appData);
    let entry = uploadLedger.get(key);
    if (!entry) {
      entry = { ts: Date.now(), docs: new Set() };
      uploadLedger.set(key, entry);
      while (uploadLedger.size > UPLOAD_LEDGER_MAX_APPS) {
        const oldest = Array.from(uploadLedger.entries()).sort((a, b) => a[1].ts - b[1].ts)[0];
        if (!oldest) break;
        uploadLedger.delete(oldest[0]);
      }
    }
    entry.ts = Date.now();
    for (const token of fileIdentityTokens(spec)) entry.docs.add(token);
  }

  function isDocumentUploadedInLedger(appData, spec) {
    if (!appData || !spec) return false;
    const entry = uploadLedger.get(getUploadLedgerKey(appData));
    if (!entry) return false;
    return fileIdentityTokens(spec).some((token) => entry.docs.has(token));
  }

  function markDocumentsByFileNames(names, sources, attachedDocKeys, appData = null, remember = false) {
    const nameSet = new Set((names || []).map(normalizeFileIdentity).filter(Boolean));
    if (nameSet.size === 0) return;
    for (const intent of ["cv", "cover", "degree", "references", "transcripts", "certificates"]) {
      const spec = getDocumentSpec(intent, sources);
      if (!spec) continue;
      if (nameSet.has(normalizeFileIdentity(spec.filename)) || nameSet.has(normalizeFileIdentity(basenameFromPath(spec.path)))) {
        markDocumentAttached(spec, attachedDocKeys);
        if (remember) rememberUploadedDocument(appData, spec);
      }
    }
  }

  function markDocumentsMatchingInputFiles(fileInput, sources, attachedDocKeys, appData) {
    const names = Array.from(fileInput?.files || []).map((f) => normalizeFileIdentity(f?.name)).filter(Boolean);
    markDocumentsByFileNames(names, sources, attachedDocKeys, appData, true);
  }

  function documentAlreadyAttached(fileInput, spec, attachedDocKeys, appData = null) {
    if (!spec || !spec.path) return { attached: false, reason: "no_document" };
    if (isDocumentMarkedAttached(spec, attachedDocKeys)) {
      return { attached: true, reason: "already_attached_elsewhere" };
    }
    const filenameLower = normalizeFileIdentity(spec.filename);
    const inputNames = Array.from(fileInput?.files || []).map((f) => normalizeFileIdentity(f?.name)).filter(Boolean);
    if (filenameLower && inputNames.includes(filenameLower)) {
      markDocumentAttached(spec, attachedDocKeys);
      return { attached: true, reason: "already_in_input" };
    }
    if (isDocumentUploadedInLedger(appData, spec)) {
      markDocumentAttached(spec, attachedDocKeys);
      return { attached: true, reason: "already_uploaded_this_page" };
    }
    if (isFileAlreadyUploadedInDom(spec.filename, fileInput)) {
      markDocumentAttached(spec, attachedDocKeys);
      return { attached: true, reason: "already_uploaded_in_dom" };
    }
    return { attached: false, reason: "" };
  }

  async function attachSpecificDocument(fileInput, spec, attachedDocKeys, preparedFiles, appData = null) {
    if (!fileInput || !spec || !spec.path) return { success: false, reason: "no_document" };
    const prior = documentAlreadyAttached(fileInput, spec, attachedDocKeys, appData);
    if (prior.attached) return { success: false, reason: prior.reason };
    const file = await getPreparedFileObj(spec.path, spec.filename, preparedFiles);
    if (!file) return { success: false, reason: "download_failed" };
    if (attachFileToInput(fileInput, file)) {
      markDocumentAttached(spec, attachedDocKeys);
      rememberUploadedDocument(appData, spec);
      fileInput.dataset.sarathiAttached = spec.key || spec.intent;
      fileInput.dataset.sarathiAttachedFiles = spec.filename || basenameFromPath(spec.path) || "";
      return { success: true, key: spec.key || spec.intent, file, count: 1 };
    }
    return { success: false, reason: "attach_failed" };
  }

  async function attachDocumentBundle(fileInput, specs, attachedDocKeys, preparedFiles, appData = null) {
    const usable = [];
    const selectedIdentities = new Set();
    for (const spec of specs || []) {
      if (!spec || !spec.path) continue;
      const prior = documentAlreadyAttached(fileInput, spec, attachedDocKeys, appData);
      if (prior.attached) continue;
      const identities = fileIdentityTokens(spec);
      if (identities.some((token) => selectedIdentities.has(token))) continue;
      const file = await getPreparedFileObj(spec.path, spec.filename, preparedFiles);
      if (file) {
        usable.push({ file, key: spec.key || spec.intent, spec });
        identities.forEach((token) => selectedIdentities.add(token));
      }
    }
    if (usable.length === 0) return { success: false, reason: "no_document" };
    if (!attachFileToInput(fileInput, usable.map((u) => u.file))) return { success: false, reason: "attach_failed" };
    usable.forEach((u) => {
      markDocumentAttached(u.spec, attachedDocKeys);
      rememberUploadedDocument(appData, u.spec);
    });
    fileInput.dataset.sarathiAttached = usable.map((u) => u.key).join(",");
    fileInput.dataset.sarathiAttachedFiles = usable.map((u) => u.spec.filename || basenameFromPath(u.spec.path)).filter(Boolean).join("|");
    return { success: true, key: usable.map((u) => u.key).join(","), files: usable.map((u) => u.file), count: usable.length };
  }

  // Two-pass attachment: fill specific fields first, then give leftover documents to generic upload fields.
  async function attachDocumentsToForm({ appData, attachedDocKeys = new Set(), preparedFiles = {} }) {
    if (!appData) return { attachedCount: 0, files: [] };
    const sources = getDocumentSources(appData);
    const fileInputs = collectFileInputs().filter(isFileInputInActiveStep);
    const classified = fileInputs.map((el) => ({ el, ...classifyFileField(el) }));
    const specificOrder = ["cv", "cover", "references", "degree", "transcripts", "certificates"];
    const hasDedicatedCoverField = classified.some((c) => c.intent === "cover");
    // Seed the per-run set from the page ledger so a repeated click does not
    // run side effects (such as clicking an Add upload button) for files that
    // were already uploaded on this page.
    for (const intent of specificOrder) {
      const spec = getDocumentSpec(intent, sources);
      if (spec && isDocumentUploadedInLedger(appData, spec)) {
        markDocumentAttached(spec, attachedDocKeys);
      }
    }
    const results = [];
    let attachedCount = 0;
    const record = (res) => {
      if (res && res.success) {
        attachedCount += (res.count || 1);
        results.push(res);
      }
    };

    // If the user or a previous run already put a file in a field, mark its
    // physical document identity so no other field uploads the same PDF again.
    for (const item of classified) {
      const hasAttachedMarker = Boolean(item.el.dataset?.sarathiAttached);
      const hasInputFiles = Boolean(item.el.files && item.el.files.length > 0);
      if (!hasAttachedMarker && !hasInputFiles) continue;
      if (hasAttachedMarker) {
        const markedNames = String(item.el.dataset?.sarathiAttachedFiles || "").split("|");
        markDocumentsByFileNames(markedNames, sources, attachedDocKeys, appData, true);
      }
      if (hasInputFiles) {
        markDocumentsMatchingInputFiles(item.el, sources, attachedDocKeys, appData);
      }
      if (item.intent && item.intent !== "ignore") {
        const spec = getDocumentSpec(item.intent, sources);
        if (spec) {
          markDocumentAttached(spec, attachedDocKeys);
          if (hasInputFiles) rememberUploadedDocument(appData, spec);
        }
      }
    }

    const genericItems = [];
    // Pass 1: fields with a clear document label get their exact document.
    for (const item of classified) {
      if (item.intent === "ignore") continue;
      if (!specificOrder.includes(item.intent)) { genericItems.push(item); continue; }
      if (item.el.dataset?.sarathiAttached || (item.el.files && item.el.files.length > 0)) continue;
      const spec = getDocumentSpec(item.intent, sources);
      if (!spec) continue;
      const prior = documentAlreadyAttached(item.el, spec, attachedDocKeys, appData);
      if (prior.attached) continue;

      // A true multi-file CV field with no dedicated cover letter field can take both files.
      if (item.intent === "cv" && item.el.multiple === true && !hasDedicatedCoverField && !attachedDocKeys.has("cover")) {
        const coverSpec = getDocumentSpec("cover", sources);
        if (coverSpec) {
          const bundleRes = await attachDocumentBundle(item.el, [spec, coverSpec], attachedDocKeys, preparedFiles, appData);
          if (bundleRes.success) { record(bundleRes); continue; }
        }
      }
      const res = await attachSpecificDocument(item.el, spec, attachedDocKeys, preparedFiles, appData);
      record(res);
    }

    // Pass 2: generic ("Other/Additional documents" or unlabeled) fields take the remaining documents.
    const leftoverOrder = ["cv", "cover", "degree", "references", "transcripts", "certificates"];
    const getLeftovers = () => {
      const seen = new Set();
      const leftovers = [];
      for (const intent of leftoverOrder) {
        const spec = getDocumentSpec(intent, sources);
        if (!spec || isDocumentMarkedAttached(spec, attachedDocKeys)) continue;
        const identities = fileIdentityTokens(spec);
        if (identities.some((token) => seen.has(token))) continue;
        identities.forEach((token) => seen.add(token));
        leftovers.push(spec);
      }
      return leftovers;
    };

    for (const item of genericItems) {
      if (item.el.dataset?.sarathiAttached || (item.el.files && item.el.files.length > 0)) continue;
      const leftovers = getLeftovers();
      if (leftovers.length === 0) break;
      if (item.el.multiple === true) {
        const bundleRes = await attachDocumentBundle(item.el, leftovers, attachedDocKeys, preparedFiles, appData);
        record(bundleRes);
      } else {
        const res = await attachSpecificDocument(item.el, leftovers[0], attachedDocKeys, preparedFiles, appData);
        record(res);
      }
    }

    return { attachedCount, files: results.flatMap((r) => r.files || (r.file ? [r.file] : [])) };
  }

  function findAddUploadButton(activeInputs) {
    if (!activeInputs || activeInputs.length === 0) return null;
    const uploadContainerSelector = "[data-automation-id*='attachment' i], [data-automation-id*='file-upload' i], [data-automation-id*='fileUpload' i], [class*='attachment' i], [class*='upload' i], [class*='file-upload' i], [id*='attachment' i], [id*='upload' i]";
    const addTextRe = /^(?:add|add another|add file|add another file|add document|add attachment|hinzufügen|weitere datei|datei hinzufügen|weitere hinzufügen|anlage hinzufügen|weitere anlage hinzufügen)$/i;
    const candidates = new Set();
    for (const input of activeInputs) {
      let cur = input.parentElement;
      let depth = 0;
      while (cur && cur !== document.body && depth < 6) {
        cur.querySelectorAll("button, [role='button']").forEach((btn) => candidates.add(btn));
        cur = cur.parentElement;
        depth++;
      }
      const area = input.closest(uploadContainerSelector);
      if (area) area.querySelectorAll("button, [role='button']").forEach((btn) => candidates.add(btn));
    }
    document.querySelectorAll("[data-automation-id*='attachment' i] button, [data-automation-id*='file-upload' i] button, [class*='attachment' i] button, [class*='upload' i] button").forEach((btn) => candidates.add(btn));

    for (const btn of candidates) {
      if (!isFileInputInActiveStep(btn)) continue;
      if (btn.disabled) continue;
      const text = (btn.textContent || "").replace(/\s+/g, " ").trim();
      const aria = (btn.getAttribute("aria-label") || "").trim();
      const title = (btn.getAttribute("title") || "").trim();
      const aid = (btn.getAttribute("data-automation-id") || "").trim();
      const matches = addTextRe.test(text) || addTextRe.test(aria) || addTextRe.test(title) || /add-button/i.test(aid);
      if (!matches) continue;
      const candidateArea = btn.parentElement ? btn.parentElement.closest(uploadContainerSelector) : null;
      const area = candidateArea && candidateArea !== btn ? candidateArea : null;
      if (area && activeInputs.some((input) => area.contains(input))) return btn;
      const fieldWrapper = btn.closest("fieldset, [data-field], [data-automation-id*='formField'], [class*='form-group'], [class*='field']");
      if (fieldWrapper && activeInputs.some((input) => fieldWrapper.contains(input))) return btn;
      const form = btn.closest("form");
      const btnClass = typeof btn.className === "string" ? btn.className : "";
      const strongAddMatch = /(?:file|document|attachment|upload|datei|anlage|unterlage)/i.test(`${text} ${aria} ${title} ${aid} ${btn.id || ""} ${btnClass}`);
      if (!area && !fieldWrapper && strongAddMatch && form && activeInputs.some((input) => form.contains(input)) && activeInputs.length <= 1) return btn;
    }
    return null;
  }

  async function attachCoverLetterViaAddButton({ appData, attachedDocKeys = new Set(), preparedFiles = {} }) {
    if (!appData || attachedDocKeys.has("cover")) return 0;
    const sources = getDocumentSources(appData);
    if (!sources.cover) return 0;
    const activeInputs = collectFileInputs().filter(isFileInputInActiveStep);
    const addBtn = findAddUploadButton(activeInputs);
    if (!addBtn) return 0;
    const inputsBeforeClick = new Set(collectFileInputs());
    addBtn.click();
    await new Promise((r) => setTimeout(r, 200));
    const freshInputs = collectFileInputs()
      .filter((el) => !inputsBeforeClick.has(el) && isFileInputInActiveStep(el))
      .filter((el) => !el.dataset?.sarathiAttached && (!el.files || el.files.length === 0));
    if (freshInputs.length === 0) return 0;
    const res = await resolveAndAttachDocument({
      fileInput: freshInputs[0],
      intentOrText: "cover letter anschreiben",
      appData,
      attachedDocKeys,
      preparedFiles,
      allowSingleFileFallback: true,
    });
    return res.success ? (res.count || 1) : 0;
  }

  async function attachAllDocumentsWithAddFallback({ appData, attachedDocKeys = new Set(), preparedFiles = {} }) {
    if (!appData) return { attachedCount: 0, files: [] };
    const formAttach = await attachDocumentsToForm({ appData, attachedDocKeys, preparedFiles });
    let attachedCount = formAttach.attachedCount;
    const files = [...formAttach.files];
    const sources = getDocumentSources(appData);
    if (!attachedDocKeys.has("cover") && sources.cover) {
      // Only click an "Add" button when the page has no dedicated cover letter field.
      const hasCoverField = collectFileInputs().some((el) => classifyFileField(el).intent === "cover");
      if (!hasCoverField) {
        attachedCount += await attachCoverLetterViaAddButton({ appData, attachedDocKeys, preparedFiles });
      }
    }
    return { attachedCount, files };
  }

  // Resolve one explicit upload field (AI attach_document resolution or add-button fallback).
  async function resolveAndAttachDocument({
    fileInput,
    intentOrText = "",
    appData,
    attachedDocKeys = new Set(),
    preparedFiles = {},
    allowSingleFileFallback = false,
  }) {
    if (!fileInput || !appData) return { success: false };
    if (fileInput.dataset?.sarathiAttached) return { success: false, reason: "already_attached_by_sarathi" };
    if (fileInput.files && fileInput.files.length > 0) return { success: false, reason: "already_attached" };

    const sources = getDocumentSources(appData);
    const fieldInfo = classifyFileField(fileInput);
    if (fieldInfo.intent === "ignore") return { success: false, reason: "ignored_field" };
    const aiIntents = detectDocumentIntents(intentOrText);
    const aiSpecific = aiIntents.find((i) => i !== "other");
    let intent = fieldInfo.intent;
    // A clear DOM label wins over AI text. AI intent helps only for generic or unlabeled fields.
    if (!intent || intent === "other") {
      if (aiSpecific) intent = aiSpecific;
      else if (!intent && aiIntents.includes("other")) intent = "other";
    }
    if ((!intent || intent === "other") && allowSingleFileFallback) {
      if (!attachedDocKeys.has("cv") && sources.cv) intent = "cv";
      else if (!attachedDocKeys.has("cover") && sources.cover) intent = "cover";
    }
    if (!intent || intent === "other") return { success: false, reason: "generic_or_unknown_field" };
    const spec = getDocumentSpec(intent, sources);
    if (!spec) return { success: false, reason: "no_document" };
    return attachSpecificDocument(fileInput, spec, attachedDocKeys, preparedFiles, appData);
  }

  // ── Target Document On-Page Helpers for Manual Upload ─────────────
  let cachedAppDataForHints = null;
  let fetchingAppDataForHints = false;

  async function getOrFetchAppDataForHints() {
    if (cachedAppDataForHints) return cachedAppDataForHints;
    if (fetchingAppDataForHints) return null;
    fetchingAppDataForHints = true;
    try {
      cachedAppDataForHints = await lookupAppData(extractCompanyFromPage(), extractPositionFromPage());
      return cachedAppDataForHints;
    } catch {
      // offline / not matching
    } finally {
      fetchingAppDataForHints = false;
    }
    return null;
  }



  // Inject inline AI Copilot buttons next to open-ended textareas
  function injectCopilotButtons() {
    if (isAggregatorPortal(detectPortal()) || !isApplicationFormUrl()) return;
    const containers = getActiveFormContainers();

    containers.forEach((container) => {
      const textareas = container.querySelectorAll("textarea:not([data-sarathi-copilot])");
      textareas.forEach((ta) => {
        if (ta.offsetWidth === 0 && ta.offsetHeight === 0) return;
        attachCopilotToElement(ta);
      });
    });
  }

  // Primary Form Filling Execution
  async function executeAutoFill(mode = "full") {
    let filledCount = 0;
    let attachedCount = 0;
    const attachedFileResults = [];
    if (!isApplicationFormUrl()) {
      return { success: false, filledCount: 0, attachedCount: 0, error: "This page is not an application form. Open a job application form first." };
    }

    // 1. Fetch Profile Facts from Dashboard via Background Worker
    let profile = null;
    let fullProfileData = null;
    let fetchErrorType = null;
    try {
      const pResp = await chrome.runtime.sendMessage({ action: "fetch_profile" });
      if (pResp && pResp.success && pResp.data?.personal_info?.name) {
        fullProfileData = pResp.data;
        profile = pResp.data.personal_info;
      } else if (pResp && pResp.errorType) {
        fetchErrorType = pResp.errorType;
      }
    } catch {
      // Handled by fallback below
    }

    // Fail safely if unauthenticated or profile missing (strict multi-user isolation)
    if (!profile || !profile.name) {
      if (fetchErrorType === "UNAUTHORIZED") {
        showToast("Authentication required: Please log in to Sarathi to sync your profile.", "warning");
      } else if (fetchErrorType === "PROFILE_EMPTY") {
        showToast("Profile not configured: Please complete your profile in Sarathi dashboard.", "warning");
      } else {
        showToast("Connection error: Sarathi server unreachable. Please check connection.", "warning");
      }
      return { success: false, filledCount: 0, attachedCount: 0, error: "Profile missing or unauthenticated" };
    }

    const rawName = String(profile.name || "").trim();
    const rawEmail = String(profile.email || "").trim();
    if (isPlaceholderName(rawName) || (rawEmail && isPlaceholderEmail(rawEmail))) {
      const placeholderError = "Profile has placeholder name or email. Update your profile in Sarathi first.";
      showToast(placeholderError, "warning");
      return { success: false, filledCount: 0, attachedCount: 0, error: placeholderError };
    }

    const nameParts = rawName.split(/\s+/);
    const firstName = profile.first_name || (nameParts.length > 1 ? nameParts.slice(0, -1).join(" ") : nameParts[0]);
    const lastName = profile.last_name || (nameParts.length > 1 ? nameParts[nameParts.length - 1] : "");
    const locationStr = profile.location || "";

    // Parse structured telephony and German address via standards engine
    const phoneInfo = parsePhoneNumber(profile.phone || "");
    const addrInfo = parseAddress(profile);

    // Multi-tenant Candidate Profile Normalization (strictly derived from authenticated user's profile)
    const rawLangs = fullProfileData?.languages || profile.languages || {};
    const langMap = {};
    if (typeof rawLangs === "object" && rawLangs !== null) {
      for (const [k, v] of Object.entries(rawLangs)) {
        langMap[k.toLowerCase()] = String(v);
      }
    }
    const candGermanLevel = langMap["german"] || langMap["deutsch"] || profile.german_level || "";
    const candEnglishLevel = langMap["english"] || langMap["englisch"] || profile.english_level || "";
    const candGender = (profile.gender || "").toLowerCase();
    const candSalutation = profile.salutation || profile.anrede || (candGender === "male" ? "Herr" : (candGender === "female" ? "Frau" : ""));
    const candPronouns = profile.pronouns || (candGender === "male" ? "he/him" : (candGender === "female" ? "she/her" : ""));
    const candNoticePeriod = profile.notice_period || profile.available_from || fullProfileData?.job_search_preferences?.notice_period || "";
    const candTravel = profile.travel_readiness || fullProfileData?.job_search_preferences?.travel_readiness || "";

    const c = {
      firstName: firstName.replace(/[0-9]/g, "").trim(),
      lastName: lastName.replace(/[0-9]/g, "").trim(),
      fullName: rawName.replace(/[0-9]/g, "").trim(),
      email: rawEmail && !isPlaceholderEmail(rawEmail) ? rawEmail : "",
      phone: phoneInfo.e164 || profile.phone || "",
      phoneInfo,
      addrInfo,
      street: addrInfo.line1,
      streetName: addrInfo.streetName,
      houseNumber: addrInfo.houseNumber,
      line2: addrInfo.line2,
      location: locationStr,
      city: addrInfo.city,
      state: addrInfo.state,
      stateAliases: addrInfo.stateAliases,
      postal: addrInfo.postalCode,
      country: addrInfo.country,
      countryAliases: addrInfo.countryAliases,
      linkedin: profile.linkedin_url ? (profile.linkedin_url.startsWith("http") ? profile.linkedin_url : `https://${profile.linkedin_url}`) : "",
      github: profile.github_url ? (profile.github_url.startsWith("http") ? profile.github_url : `https://${profile.github_url}`) : "",
      university: profile.education?.[0]?.institution || fullProfileData?.education?.[0]?.university || "",
      degree: profile.education?.[0]?.degree || fullProfileData?.education?.[0]?.degree || "",
      salary: profile.salary_expectations || fullProfileData?.job_search_preferences?.expected_salary || "",
      availability: candNoticePeriod || profile.available_from || "",
      availabilityDate: profile.available_from || "",
      currentEmployer: profile.current_employer || profile.experience?.[0]?.company || fullProfileData?.experience?.[0]?.company || "",
      birthday: profile.birthday || profile.dob || "",
      work_auth_eu: toTriBool(profile.work_auth_eu ?? fullProfileData?.job_search_preferences?.work_auth_eu),
      relocation: toTriBool(profile.relocation ?? fullProfileData?.job_search_preferences?.willing_to_relocate),
      adult: computeAdult(profile.birthday || profile.dob || ""),
      travelReady: isTravelReady(candTravel),
      gender: candGender,
      salutation: candSalutation,
      pronouns: candPronouns,
      germanLevel: candGermanLevel,
      englishLevel: candEnglishLevel,
      noticePeriod: candNoticePeriod,
      travelReadiness: candTravel,
    };

    const platform = detectPortal();

    let bDay = "", bMonth = "", bYear = "";
    if (c.birthday) {
      const m = c.birthday.match(/(\d{1,4})[-./](\d{1,2})[-./](\d{1,4})/);
      if (m) {
        if (m[1].length === 4) { [bYear, bMonth, bDay] = [m[1], m[2], m[3]]; }
        else { [bDay, bMonth, bYear] = [m[1], m[2], m[3]]; }
      }
    }

    // Load learned fields, EEO policy and application data in parallel (saves one round trip each).
    let learnedFields = {};
    let eeoPolicy = "skip";
    let appData = null;
    const prefetchResults = await Promise.allSettled([
      chrome.runtime.sendMessage({ action: "get_learned_fields" }),
      chrome.storage.local.get(["eeo_policy"]),
      lookupAppData(extractCompanyFromPage(), extractPositionFromPage()),
    ]);
    if (prefetchResults[0].status === "fulfilled" && prefetchResults[0].value?.success && prefetchResults[0].value.fields) {
      learnedFields = prefetchResults[0].value.fields;
    }
    if (prefetchResults[1].status === "fulfilled" && prefetchResults[1].value?.eeo_policy) {
      eeoPolicy = prefetchResults[1].value.eeo_policy;
    }
    if (prefetchResults[2].status === "fulfilled" && prefetchResults[2].value) {
      appData = prefetchResults[2].value;
    }

    // 2. Pre-fill helpers, Text Inputs, Custom Dropdowns & Comboboxes if mode == "full"
    if (mode === "full") {
      try {
        handlePhoneCountry();
        const yesNoCount = handleYesNoButtons(c);
        filledCount += yesNoCount;
        const radioCount = handleRadioQuestions(c);
        filledCount += radioCount;
        const chkCount = handleCheckboxes();
        filledCount += chkCount;
      } catch (e) {
        console.warn("[Sarathi] Pre-fill helpers error:", e);
      }

      // 3.0 Unknown screening questions (former employee, relatives, criminal record) stay blank for the user.

      const hasSeparateCountryCode = Boolean(
        document.querySelector("input[id*='countryPhoneCode'], [data-automation-id*='countryPhoneCode'], [data-automation-id*='country-phone-code']") ||
        document.querySelector("button[id*='country--country'], button[data-automation-id*='country']")
      );

      const activeContainers = getActiveFormContainers();
      const inputSelector = "input:not([type='hidden']):not([type='checkbox']):not([type='radio']):not([type='file']):not([type='submit']):not([type='button']):not([type='reset']):not([type='password']):not([type='image']), textarea, select, button[data-automation-id*='Prompt'], button[data-automation-id*='country'], button[data-automation-id*='phone-device-type'], button[id*='country'], button[id*='phoneType'], button[id*='hereditary'], button[role='combobox']";
      const inputs = Array.from(new Set(activeContainers.flatMap((container) => Array.from(container.querySelectorAll(inputSelector)))));

      for (const inp of inputs) {
        const type = (inp.getAttribute("type") || inp.tagName).toLowerCase();
        if (inp.disabled || inp.getAttribute("aria-disabled") === "true") continue;

        // Skip anonymous internal inputs inside Workday custom button-driven dropdowns to preserve internal state
        if (!inp.id && !inp.name && inp.closest("div[class*='css-'], div[data-automation-id*='formField']")?.querySelector("button")) {
          continue;
        }

        // Skip hereditary name prefix (title / suffix)
        if (inp.id && inp.id.includes("hereditary")) {
          continue;
        }

        // Skip already-filled inputs or active dropdown selections
        if (inp.value && inp.value.trim().length > 0) continue;
        if (inp.querySelector?.(".select__single-value, [class*='singleValue'], [class*='multiValue']")) continue;

        const keyInfo = extractFieldKey(inp);
        const { key, label, name, id, autocomplete, automationId, containerAutoId, fkitId, combined } = keyInfo;
        const hasFieldIdentity = Boolean(id || name || automationId || autocomplete || label || inp.getAttribute("placeholder") || inp.getAttribute("aria-label"));
        if (!hasFieldIdentity) continue; // Leave unlabeled inputs for the user.

        // ── 1. Multi-Signal Dynamic Classifier (Simplify & Bitwarden Model) ──
        const classification = FieldClassifier.classify(keyInfo, inp, eeoPolicy);
        if (classification) {
          const filled = await classification.qualifier.fill(inp, c, hasSeparateCountryCode, eeoPolicy);
          if (filled !== false) {
            inp.dataset.sarathiFilled = "standard";
            inp.classList.add("sarathi-auto-filled");
            filledCount++;
            continue;
          }
        }

        const markStandard = () => {
          inp.dataset.sarathiFilled = "standard";
          inp.classList.add("sarathi-auto-filled");
          filledCount++;
        };

        // ── 2. Fallback Resolution Engine for Unclassified Domain Fields ──
        if (autocomplete === "bday" && bYear && bMonth && bDay) {
          if (setNativeValue(inp, formatCandidateDate(parseInt(bYear, 10), parseInt(bMonth, 10), parseInt(bDay, 10), inp))) {
            markStandard();
            continue;
          }
        }

        if (automationId.includes("phone-device-type") || automationId.includes("devicetype")) {
          if (await setFieldValue(inp, "Mobile")) { markStandard(); continue; }
        }

        if (/(?:dial|country\s*code|calling\s*code|area\s*code|vorwahl|countryphonecode)/i.test(combined)) {
          if (phoneInfo.dialCode && await setFieldValue(inp, phoneInfo.dialCode, [phoneInfo.dialCode, phoneInfo.dialCodeDigits, ...c.countryAliases])) {
            markStandard();
            continue;
          }
        }

        // "How did you hear about us?" has no profile source. Leave it empty instead of guessing LinkedIn.

        if (c.university && (id.includes("school") || /university|universität|hochschule/i.test(combined))) {
          if (await setFieldValue(inp, c.university)) { markStandard(); continue; }
        }

        if (c.degree && (id.includes("degree") || /degree|abschluss/i.test(combined))) {
          if (await setFieldValue(inp, c.degree)) { markStandard(); continue; }
        }

        if (c.salary && /salary|gehalt|vergütung/i.test(combined)) {
          if (setNativeValue(inp, c.salary)) { markStandard(); continue; }
        }

        if (/start|available|verfügbar|eintritt/i.test(combined)) {
          let applied = false;
          if (type === "date" && c.availabilityDate) {
            const dParts = c.availabilityDate.split(/[-./]/);
            if (dParts.length === 3) {
              const yr = dParts[0].length === 4 ? parseInt(dParts[0], 10) : parseInt(dParts[2], 10);
              const mo = parseInt(dParts[1], 10);
              const da = dParts[0].length === 4 ? parseInt(dParts[2], 10) : parseInt(dParts[0], 10);
              applied = setNativeValue(inp, formatCandidateDate(yr, mo, da, inp));
            }
          } else if (c.availability) {
            applied = setNativeValue(inp, c.availability);
          }
          if (applied) { markStandard(); continue; }
        }

        if (/\b(birth|geburt)\b/.test(combined) && /\b(day|tag|dd)\b/.test(combined)) {
          if (bDay && setNativeValue(inp, bDay.padStart(2, "0"))) { markStandard(); continue; }
        }
        if (/\b(birth|geburt)\b/.test(combined) && /\b(month|monat|mm)\b/.test(combined)) {
          if (bMonth && setNativeValue(inp, bMonth.padStart(2, "0"))) { markStandard(); continue; }
        }
        if (/\b(birth|geburt)\b/.test(combined) && /\b(year|jahr|yyyy|jjjj)\b/.test(combined)) {
          if (bYear && setNativeValue(inp, bYear)) { markStandard(); continue; }
        }
        if (id === "field-birthday" || (type === "date" && combined.includes("birth")) || /\b(birthday|birth|geburt|geburtsdatum|dob)\b/i.test(combined)) {
          if (bYear && bMonth && bDay && setNativeValue(inp, formatCandidateDate(parseInt(bYear, 10), parseInt(bMonth, 10), parseInt(bDay, 10), inp))) {
            markStandard();
            continue;
          }
        }

        if (/\b(sponsorship|sponsoring|require\s*sponsorship)\b/i.test(combined)) {
          if (c.work_auth_eu === true && await setFieldValue(inp, "No", ["No", "Nein", "Does not require sponsorship"])) { markStandard(); continue; }
        }

        if (/\b(authoriz|permit|arbeitserlaubnis|eligible|visum|visa|berechtigt)\b/i.test(combined)) {
          if (c.work_auth_eu === true && await setFieldValue(inp, "Yes", ["Yes", "Ja", "Authorized", "Berechtigt"])) { markStandard(); continue; }
        }

        if (/\b(relocat|umzug)\b/i.test(combined)) {
          if (c.relocation === true && await setFieldValue(inp, "Yes", ["willing to relocate", "relocate", "Yes", "Ja"])) { markStandard(); continue; }
        }

        // Demographics / EEO: strictly isolated by eeoPolicy
        if (eeoPolicy !== "skip") {
          if (/\b(gender|geschlecht)\b/i.test(combined)) {
            let applied = false;
            if (eeoPolicy === "fill") {
              if (c.gender === "male") applied = await setFieldValue(inp, "Male", ["Male", "Männlich", "Herr"]);
              else if (c.gender === "female") applied = await setFieldValue(inp, "Female", ["Female", "Weiblich", "Frau"]);
              else if (c.gender) applied = await setFieldValue(inp, c.gender, [c.gender, "Diverse", "Divers"]);
            }
            if (!applied && (eeoPolicy === "decline" || eeoPolicy === "fill")) {
              applied = await setFieldValue(inp, "Decline", ["Decline", "I do not wish to answer", "Keine Angabe", "Prefer not to say", "No"]);
            }
            if (applied) { markStandard(); continue; }
          }
          if (/\b(hispanic|latino|race|ethnicity|veteran|military)\b/i.test(combined) && eeoPolicy === "decline") {
            if (await setFieldValue(inp, "Decline", ["Decline", "Prefer not to say", "I do not wish to answer", "No", "I am not a protected veteran"])) { markStandard(); continue; }
          }
        }

        if (/\b(salutation|anrede)\b/i.test(combined) || (/\b(title|titel)\b/i.test(combined) && !combined.includes("job") && !combined.includes("position") && !combined.includes("posting"))) {
          if (c.salutation) {
            const salutationAliases = [c.salutation, c.salutation.toLowerCase() === "herr" ? "Mr." : (c.salutation.toLowerCase() === "frau" ? "Ms." : c.salutation)];
            if (await setFieldValue(inp, c.salutation, salutationAliases)) { markStandard(); continue; }
          }
        }

        if (/\b(pronoun|pronouns|pronomen)\b/i.test(combined)) {
          if (c.pronouns && await setFieldValue(inp, c.pronouns)) { markStandard(); continue; }
        }

        if (/\b(deutsch|german)\b/i.test(combined) && /\b(level|kenntnis|sprach|proficiency|fluency|skill|grade)\b/i.test(combined)) {
          if (c.germanLevel && await setFieldValue(inp, c.germanLevel)) { markStandard(); continue; }
        }

        if (/\b(englisch|english)\b/i.test(combined) && /\b(level|kenntnis|sprach|proficiency|fluency|skill|grade)\b/i.test(combined)) {
          if (c.englishLevel && await setFieldValue(inp, c.englishLevel)) { markStandard(); continue; }
        }

        if (/\b(kündigung|notice|kündigungsfrist|notice\s*period)\b/i.test(combined)) {
          const targetNotice = c.noticePeriod || c.availability;
          if (targetNotice && await setFieldValue(inp, targetNotice)) { markStandard(); continue; }
        }

        if (/\b(reisebereit|travel\s*readiness|willingness\s*to\s*travel)\b/i.test(combined)) {
          if (c.travelReady === true) {
            const travelValue = c.travelReadiness || "Yes";
            if (await setFieldValue(inp, travelValue, [travelValue, "Yes", "Ja", "Reisebereit"])) { markStandard(); continue; }
          }
        }

        // Currency and salary period are not in the profile. Leave them for the user or AI.

        // M. Cover Letter Textarea (paste tailored cover letter if present)
        if (inp.tagName === "TEXTAREA" && /\b(cover|anschreiben|motivation|why|comments|additional|notes)\b/i.test(combined) && appData && appData.cover_text) {
          if (setNativeValue(inp, appData.cover_text)) { markStandard(); continue; }
        }

        // N. Self-Learning Field Memory Matcher (strict scoring threshold >= 0.75)
        const isStdField = /\b(name|vorname|nachname|firstname|lastname|email|phone|tel|telefon|mobil|street|straße|strasse|address|adresse|postal|plz|postleitzahl|zip|city|stadt|ort|country|land)\b/i.test(combined);
        if (!isStdField) {
          for (const [rawLearnedKey, learnedVal] of Object.entries(learnedFields)) {
            const lk = rawLearnedKey.toLowerCase().trim();
            if (lk.length < 3) continue;

            const score = Math.max(
              fuzzyScore(lk, key),
              fuzzyScore(lk, label),
              fuzzyScore(lk, combined)
            );

            if (score >= 0.75) {
              const applied = await setFieldValue(inp, learnedVal);
              if (!applied) continue;
              markStandard();
              console.log(`[Sarathi Learned] Auto-filled "${label || name || id}" with "${learnedVal}" (score: ${score.toFixed(2)})`);
              break;
            }
          }
        }
      }
    }

    // 3. Attach Documents (CV, Cover Letter, Master Urkunde, Job References, Transcripts)
    const preparedFiles = {};
    const attachedDocKeys = new Set();
    try {
      if (!appData) {
        appData = await lookupAppData(extractCompanyFromPage(), extractPositionFromPage());
      }

      // If no CRM entry exists, notify user that no tailored documents are available
      if (!appData) {
        showToast("ℹ️ No tailored documents found in CRM for this application.", "info");
      }

      if (appData) {
        const attachSummary = await attachAllDocumentsWithAddFallback({ appData, attachedDocKeys, preparedFiles });
        attachedCount += attachSummary.attachedCount;
        attachedFileResults.push(...(attachSummary.files || []));
      }
    } catch (fErr) {
      console.warn("[Sarathi] Document attachment error:", fErr);
    }

    // 4. Unified AI Assistance Pass: only required unfilled fields, grouped and capped for speed.
    let aiFilledCount = 0;
    let aiAttempted = false;
    let aiError = "";
    if (mode === "full") {
      try {
        const remainingFields = inspectApplicationFormForAI(true, { requiredOnly: true, maxFields: 12 });
        if (remainingFields && remainingFields.length > 0) {
          aiAttempted = true;
          showToast(`AI resolving ${remainingFields.length} required fields...`, "info");
          const aiRes = await executeAiAutoFill(remainingFields, appData, attachedDocKeys, preparedFiles);
          if (aiRes && aiRes.success) {
            aiFilledCount = aiRes.filledCount || 0;
            filledCount += aiFilledCount;
            attachedCount += (aiRes.attachedCount || 0);
          } else if (aiRes && aiRes.error) {
            aiError = aiRes.error;
            showToast(`AI could not fill some fields: ${aiError}`, "warning");
          }
        }
      } catch (aiErr) {
        aiAttempted = true;
        aiError = aiErr.message || "AI pass failed";
        console.warn("[Sarathi] Unified AI pass error:", aiErr);
        showToast(`AI could not fill some fields: ${aiError}`, "warning");
      }
    }

    // STRICT SAFETY CONTRACT: Never submit automatically!
    const attachedFileNames = attachedFileResults.map((f) => f && f.name).filter(Boolean);
    const totalFilled = filledCount + attachedCount;
    return {
      success: totalFilled > 0,
      platform,
      filledCount,
      aiFilledCount,
      aiAttempted,
      aiError,
      attachedCount,
      attachedFiles: attachedFileNames,
    };
  }

  // ── Auto-Discovery & Seed Harvester ───────────────────────────
  let lastDiscoveredUrl = "";

  // 1. Direct ATS Page Visitor (Auto-registers when candidate lands on Personio, Greenhouse, Ashby, Workday, Lever, etc.)
  function autoDiscoverAtsOnPage() {
    const portal = detectPortal();
    if (portal === "generic" || isAggregatorPortal(portal)) return;

    const currentUrl = window.location.href;
    if (currentUrl === lastDiscoveredUrl) return;

    let slug = "";
    const hostname = window.location.hostname.toLowerCase();
    const pathname = window.location.pathname;

    if (portal === "personio") {
      const m = hostname.match(/^([a-zA-Z0-9\-]+)\.(?:jobs\.)?personio\.(?:de|com)$/i);
      if (m && !["www", "jobs", "app", "login", "feedback"].includes(m[1].toLowerCase())) {
        slug = m[1];
      } else {
        const pm = pathname.match(/^\/([a-zA-Z0-9\-]+)/i);
        if (pm && !["job", "jobs", "login", "en", "de"].includes(pm[1].toLowerCase())) {
          slug = pm[1];
        }
      }
    } else if (portal === "greenhouse") {
      const params = new URLSearchParams(window.location.search);
      if (params.get("for")) {
        slug = params.get("for");
      } else {
        const m = pathname.match(/^\/(?:(?:boards|job-boards|embed\/job_board)\/)?([a-zA-Z0-9\-]+)/i);
        if (m && !["jobs", "embed"].includes(m[1].toLowerCase())) slug = m[1];
      }
    } else if (portal === "ashby") {
      const m = pathname.match(/^\/([a-zA-Z0-9\-]+)/i);
      if (m && !["jobs", "api"].includes(m[1].toLowerCase())) slug = m[1];
    } else if (portal === "workday") {
      const m = hostname.match(/^([a-zA-Z0-9\-]+)\.(?:wd[0-9]+\.)?myworkdayjobs\.com$/i);
      if (m) slug = m[1];
    } else if (portal === "lever") {
      const m = pathname.match(/^\/([a-zA-Z0-9\-]+)/i);
      if (m) slug = m[1];
    } else if (portal === "smartrecruiters") {
      const m = hostname.match(/^([a-zA-Z0-9\-]+)\.smartrecruiters\.com$/i);
      if (m && !["www", "jobs", "careers", "api"].includes(m[1].toLowerCase())) {
        slug = m[1];
      } else {
        const pm = pathname.match(/^\/([a-zA-Z0-9\-]+)/i);
        if (pm) slug = pm[1];
      }
    } else if (portal === "recruitee") {
      const m = hostname.match(/^([a-zA-Z0-9\-]+)\.recruitee\.com$/i);
      if (m && !["www", "app", "api"].includes(m[1].toLowerCase())) slug = m[1];
    } else if (portal === "softgarden") {
      const m = hostname.match(/^([a-zA-Z0-9\-]+)\.softgarden\.(?:io|de)$/i);
      if (m && !["www", "app", "api"].includes(m[1].toLowerCase())) slug = m[1];
    } else if (portal === "join") {
      const m = pathname.match(/^\/companies\/([a-zA-Z0-9\-]+)/i);
      if (m) slug = m[1];
    } else if (portal === "workable") {
      const m = pathname.match(/^\/([a-zA-Z0-9\-]+)/i);
      if (m && !["jobs", "api"].includes(m[1].toLowerCase())) slug = m[1];
    } else if (portal === "bamboohr") {
      const m = hostname.match(/^([a-zA-Z0-9\-]+)\.bamboohr\.com$/i);
      if (m && !["www", "app"].includes(m[1].toLowerCase())) slug = m[1];
    } else if (portal === "teamtailor") {
      const m = hostname.match(/^([a-zA-Z0-9\-]+)\.teamtailor\.com$/i);
      if (m && !["www", "app"].includes(m[1].toLowerCase())) slug = m[1];
    } else if (portal === "breezy") {
      const m = hostname.match(/^([a-zA-Z0-9\-]+)\.breezy\.hr$/i);
      if (m && !["www", "app"].includes(m[1].toLowerCase())) slug = m[1];
    } else if (portal === "jobvite") {
      const m = pathname.match(/^\/([a-zA-Z0-9\-]+)/i);
      if (m) slug = m[1];
    }

    lastDiscoveredUrl = currentUrl;
    chrome.runtime.sendMessage({
      action: "discover_seed",
      url: currentUrl,
      ats_type: portal,
      slug: slug,
      source: "ats_page_visit",
    }).then((res) => {
      if (res && res.success && res.data) {
        if (res.data.added) {
          showToast(
            `New ATS Seed Discovered: "${res.data.slug}" (${res.data.ats_type.toUpperCase()}) added to crawler seeds.`,
            "success"
          );
        } else if (res.data.already_known) {
          showToast(
            `ATS Seed Active: "${res.data.slug}" (${res.data.ats_type.toUpperCase()}) in crawler pool`,
            "info"
          );
        }
      }
    }).catch(() => { });
  }

  // 2. Job board Easy Apply vs External Apply Harvester
  function checkAggregatorApplyButtons() {
    const portal = detectPortal();
    if (portal === "linkedin") {
      handleLinkedInApply();
    } else if (portal === "xing") {
      handleXingApply();
    } else if (portal === "indeed") {
      handleIndeedApply();
    } else if (["stepstone", "ba", "bund", "arbeitnow", "freehire"].includes(portal)) {
      handleGenericAggregatorApply(portal);
    }
  }

  // External apply links on database job boards. Never fills inside the job board.
  function handleGenericAggregatorApply(portal) {
    const selectors = {
      stepstone: 'a[data-testid*="apply"], a[href*="apply"], button[data-testid*="apply"]',
      ba: 'a[href*="/jobsuche/jobdetail/"], a[href*="externer"], a[data-testid*="apply"]',
      bund: 'a[href*="bewerb"], a[href*="apply"], a[data-testid*="apply"]',
      arbeitnow: 'a[href*="/apply"], a[href*="redirect"], a[data-testid*="apply"]',
      freehire: 'a[href*="/apply"], a[target="_blank"], a[data-testid*="apply"]',
    };
    const links = Array.from(document.querySelectorAll(selectors[portal] || "")).slice(0, 8);
    for (const link of links) {
      if (link.__sarathi_listener_attached) continue;
      const href = link.href || link.getAttribute("href") || "";
      if (!/^https?:\/\//i.test(href)) continue;
      link.__sarathi_listener_attached = true;
      link.addEventListener("click", () => {
        chrome.runtime.sendMessage({
          action: "discover_seed",
          url: href,
          source: `${portal}_click`,
        }).catch(() => { });
      });
    }
  }

  function handleLinkedInApply() {
    const applyButtons = Array.from(document.querySelectorAll(
      ".jobs-apply-button, button.jobs-apply-button--top-card, [data-control-name='jobdetails_topcard_inapply'], .jobs-s-apply button, [aria-label*='Apply'], [aria-label*='bewerben']"
    ));
    if (applyButtons.length === 0) return;

    // Check if ANY button is Easy Apply ("Einfach bewerben" / "Easy Apply")
    const isEasyApply = applyButtons.some((btn) => {
      const txt = (btn.innerText || btn.textContent || "").toLowerCase();
      const aria = (btn.getAttribute("aria-label") || "").toLowerCase();
      return txt.includes("easy apply") || txt.includes("einfach bewerben") || aria.includes("easy apply") || aria.includes("einfach bewerben");
    });

    // RULE: If Easy Apply in LinkedIn -> don't do anything
    if (isEasyApply) {
      return;
    }

    // Otherwise: External apply button!
    const externalBtn = applyButtons.find((btn) => {
      const txt = (btn.innerText || btn.textContent || "").toLowerCase();
      return txt.includes("apply") || txt.includes("bewerben") || btn.closest("a");
    }) || applyButtons[0];

    // Check for inline code snippet or href
    let targetUrl = "";
    const anchor = externalBtn.closest("a") || (externalBtn.tagName === "A" ? externalBtn : null);
    if (anchor && anchor.href && !anchor.href.startsWith("javascript:")) {
      targetUrl = anchor.href;
    }

    if (!targetUrl) {
      const codeEl = document.querySelector("code#applyUrl, code[id*='applyUrl']");
      if (codeEl) {
        const m = codeEl.textContent.match(/"(https?:\/\/[^"]+)"/);
        if (m) targetUrl = m[1];
      }
    }

    // Attach click listener to external apply button to track outgoing navigation
    if (!externalBtn.__sarathi_listener_attached) {
      externalBtn.__sarathi_listener_attached = true;
      externalBtn.addEventListener("click", () => {
        let dest = targetUrl;
        if (!dest) {
          const a = externalBtn.closest("a");
          if (a && a.href) dest = a.href;
        }
        if (dest) {
          chrome.runtime.sendMessage({
            action: "discover_seed",
            url: dest,
            source: "linkedin_click",
          }).then((res) => {
            if (res && res.success && res.data) {
              if (res.data.added) {
                showToast(`Discovered new seed: "${res.data.slug}" (${res.data.ats_type.toUpperCase()}) saved to Supabase!`, "success");
              } else if (res.data.already_known) {
                showToast(`ATS Seed Active: "${res.data.slug}" (${res.data.ats_type.toUpperCase()}) in crawler pool`, "info");
              }
            }
          }).catch(() => { });
        }
      });
    }

    if (targetUrl && targetUrl !== lastDiscoveredUrl) {
      lastDiscoveredUrl = targetUrl;
      chrome.runtime.sendMessage({
        action: "discover_seed",
        url: targetUrl,
        source: "linkedin_preview",
      }).then((res) => {
        if (res && res.success && res.data) {
          if (res.data.added) {
            showToast(
              `New Seed Discovered: "${res.data.slug}" (${res.data.ats_type.toUpperCase()}) saved to Supabase!`,
              "success"
            );
          } else if (res.data.already_known) {
            showToast(
              `ATS Seed Active: "${res.data.slug}" (${res.data.ats_type.toUpperCase()}) in crawler pool`,
              "info"
            );
          }
        }
      }).catch(() => { });
    }
  }

  function handleXingApply() {
    const applyBtn = document.querySelector("[data-testid*='apply'], a[href*='xing.com/jobs/external/'], a[href*='apply']");
    if (!applyBtn || applyBtn.__sarathi_listener_attached) return;
    applyBtn.__sarathi_listener_attached = true;

    const href = applyBtn.href || applyBtn.getAttribute("href");
    if (href && !href.includes("xing.com/jobs/apply/internal")) {
      applyBtn.addEventListener("click", () => {
        chrome.runtime.sendMessage({
          action: "discover_seed",
          url: href,
          source: "xing_click",
        }).catch(() => { });
      });
    }
  }

  function handleIndeedApply() {
    const applyBtn = document.querySelector("#applyButton, a[href*='/rc/clk'], a[href*='applyUrl']");
    if (!applyBtn || applyBtn.__sarathi_listener_attached) return;
    applyBtn.__sarathi_listener_attached = true;

    const isInternal = document.querySelector(".ia-IndeedApply, [data-indeed-apply-joburl]");
    if (isInternal) return; // Indeed Easy Apply -> skip

    const href = applyBtn.href || applyBtn.getAttribute("href");
    if (href) {
      applyBtn.addEventListener("click", () => {
        chrome.runtime.sendMessage({
          action: "discover_seed",
          url: href,
          source: "indeed_click",
        }).catch(() => { });
      });
    }
  }

  // ── AI-Powered Form Inspection & Resolution ─────────────────────────
  function inspectApplicationFormForAI(onlyUnfilled = false, options = {}) {
    const { requiredOnly = false, maxFields = 0 } = options;
    const containers = getActiveFormContainers();
    const selector = "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='reset']):not([type='password']):not([type='image']), textarea, select, [role='combobox'], button[aria-haspopup='listbox'], button[aria-haspopup='true'], button[data-automation-id*='select'], button[data-automation-id*='prompt']";
    const seenElements = new Set();
    const rawElements = [];
    for (const container of containers) {
      for (const el of container.querySelectorAll(selector)) {
        if (seenElements.has(el)) continue;
        seenElements.add(el);
        rawElements.push(el);
      }
    }
    const fields = [];
    const seenRadioGroups = new Set();
    let fieldIdx = 0;

    for (const el of rawElements) {
      const type = (el.getAttribute("type") || el.tagName).toLowerCase();
      // Files are attached separately. Hidden, password, disabled and unlabeled fields are never sent to AI.
      if (["file", "hidden", "password", "submit", "button", "reset", "image"].includes(type)) continue;
      if (el.disabled || el.getAttribute("aria-disabled") === "true") continue;

      const rectHidden = el.offsetWidth === 0 && el.offsetHeight === 0;
      if (rectHidden && type !== "radio" && type !== "checkbox") continue;
      if (rectHidden && (type === "radio" || type === "checkbox")) {
        const visibleWrapper = el.closest("label, fieldset, [role='radiogroup'], [class*='field'], [class*='form-group']");
        if (!visibleWrapper || (visibleWrapper.offsetWidth === 0 && visibleWrapper.offsetHeight === 0)) continue;
      }

      // Skip anonymous internal inputs inside Workday custom button-driven dropdowns
      if (!el.id && !el.name && el.closest("div[class*='css-'], div[data-automation-id*='formField']")?.querySelector("button")) {
        continue;
      }

      if (el.dataset.sarathiFilled === "true" || el.dataset.sarathiFilled === "standard" || el.classList.contains("sarathi-auto-filled") || el.classList.contains("sarathi-ai-filled")) {
        continue;
      }

      const keyInfo = extractFieldKey(el);
      const rawLabel = keyInfo.label || keyInfo.placeholder || el.getAttribute("aria-label") || "";
      if (!rawLabel.trim() && !keyInfo.autocomplete) continue; // Leave unlabeled inputs for the user.

      const isStd = /\b(name|vorname|nachname|firstname|lastname|email|phone|tel|telefon|mobil|street|straße|strasse|address|adresse|postal|plz|postleitzahl|zip|city|stadt|ort|country|land)\b/i.test(keyInfo.combined);
      if (onlyUnfilled && isStd) {
        if (el.value && String(el.value).trim().length > 0) continue;
        if (/\b(extension|ext|durchwahl|hereditary|prefix)\b/i.test(keyInfo.combined)) continue;
      }

      if (type === "radio") {
        const groupName = el.name || `radio_${fieldIdx}`;
        if (seenRadioGroups.has(groupName)) continue;
        seenRadioGroups.add(groupName);
      }

      if (onlyUnfilled) {
        if (el.tagName === "SELECT" && el.value && el.value !== "---" && el.selectedIndex > 0) continue;
        if (type === "radio") {
          if (el.name && document.querySelector(`input[type='radio'][name="${CSS.escape(el.name)}"]:checked`)) continue;
          if (el.checked) continue;
        }
        if (type === "checkbox" && el.checked) continue;
        // Radio and checkbox inputs always have a default value like "yes" or "on".
        if (type !== "radio" && type !== "checkbox" && el.value && String(el.value).trim().length > 0) continue;
      }

      const tag = el.tagName.toLowerCase();

      // Collect options if select or combobox or radio group
      const options = [];
      if (tag === "select" && el.options) {
        for (let i = 0; i < el.options.length; i++) {
          const opt = el.options[i];
          const text = (opt.textContent || opt.value || "").trim();
          if (text) options.push(text);
        }
      } else if (el.getAttribute("role") === "combobox" || el.classList.contains("select") || el.closest(".select__container, [class*='select']")) {
        const parent = el.closest(".select__container, [class*='select'], [class*='form-group'], fieldset") || el.parentElement;
        if (parent) {
          const optNodes = parent.querySelectorAll(OPTION_SELECTORS.join(", "));
          optNodes.forEach(o => {
            const txt = (o.textContent || "").trim();
            if (txt && !options.includes(txt)) options.push(txt);
          });
        }
      } else if (type === "radio" && el.name) {
        const siblings = Array.from(document.querySelectorAll(`input[type='radio'][name="${CSS.escape(el.name)}"]`));
        for (const sib of siblings) {
          const sibKey = extractFieldKey(sib);
          const optText = (sibKey.label || sib.value || sib.getAttribute("aria-label") || "").trim();
          if (optText && !options.includes(optText)) options.push(optText);
        }
      }

      // Group context (legend, fieldset, section headline, question container)
      let context = "";
      const fieldset = el.closest("fieldset");
      if (fieldset) {
        const legend = fieldset.querySelector("legend");
        if (legend) context = legend.textContent.trim();
      }
      if (!context) {
        const group = el.closest(
          "fieldset, [role='radiogroup'], [role='group'], .form-group, [class*='form-group'], [class*='fieldContainer'], [class*='field-container'], [data-automation-id*='formField'], [data-automation-id*='question'], .application-question, .element-block, [class*='question'], [class*='form-item'], .field"
        );
        if (group) {
          const title = group.querySelector(
            "legend, [data-automation-id*='formLabel'], [data-automation-id*='question'], h2, h3, h4, h5, [class*='title'], [class*='question'], [class*='header'], p"
          );
          if (title && !title.contains(el) && title.textContent.trim().length > 1) {
            context = title.textContent.trim();
          }
        }
      }

      let required = Boolean(el.required || el.getAttribute("aria-required") === "true" || (keyInfo.label && keyInfo.label.includes("*")) || rawLabel.includes("*"));
      if (type === "radio" && el.name) {
        const siblings = Array.from(document.querySelectorAll(`input[type='radio'][name="${CSS.escape(el.name)}"]`));
        if (siblings.some((sib) => sib.required || sib.getAttribute("aria-required") === "true")) required = true;
      }
      if (requiredOnly && !required) continue;
      if (type === "checkbox" && !required) continue;

      const fieldId = `ai_f_${fieldIdx++}`;
      el.setAttribute("data-sarathi-field-id", fieldId);

      const effectiveLabel = (type === "radio" && context) ? context : rawLabel;

      fields.push({
        field_id: fieldId,
        tag: tag,
        type: type,
        name: keyInfo.name || el.getAttribute("name") || "",
        id: keyInfo.id || el.id || "",
        label: effectiveLabel,
        context: context,
        placeholder: el.getAttribute("placeholder") || "",
        options: options.slice(0, 20),
        required: required,
        current_value: el.value ? String(el.value).slice(0, 100) : "",
      });
    }

    // Required fields first, then cap the batch so one request stays small and fast.
    fields.sort((a, b) => Number(b.required) - Number(a.required));
    const limit = maxFields > 0 ? maxFields : 35;
    return fields.slice(0, limit);
  }

  async function executeAiAutoFill(presetFields = null, presetAppData = null, attachedDocKeys = new Set(), preparedFiles = {}) {
    if (!presetFields && !isApplicationFormUrl()) {
      const guardError = "This page is not an application form. Open a job application form first.";
      showToast(guardError, "error");
      return { success: false, filledCount: 0, attachedCount: 0, resolvedCount: 0, error: guardError };
    }
    const fields = presetFields || inspectApplicationFormForAI(false, { requiredOnly: false, maxFields: 35 });
    if (!fields || fields.length === 0) {
      const emptyError = "No visible form fields found to resolve.";
      if (!presetFields) showToast(emptyError, "error");
      return { success: false, filledCount: 0, attachedCount: 0, resolvedCount: 0, error: emptyError };
    }

    if (!presetFields) {
      showToast(`⏳ AI inspecting and resolving ${fields.length} form fields...`, "info");
    }

    let company = extractCompanyFromPage();
    let position = extractPositionFromPage();

    const descEl = document.querySelector(".job-description, #job-description, [data-automation-id*='jobPostingDescription'], main, article");
    const description = descEl ? descEl.textContent.trim().slice(0, 3000) : "";

    let resp;
    try {
      resp = await chrome.runtime.sendMessage({
        action: "ai_form_autofill",
        url: window.location.href,
        company,
        position,
        description,
        fields,
      });
    } catch (e) {
      if (!presetFields) showToast(`AI Auto-Fill Error: ${e.message}`, "error");
      return { success: false, error: e.message };
    }

    if (!resp || !resp.success || !resp.resolutions) {
      const err = resp?.error || "Failed to resolve form fields with AI.";
      if (!presetFields) showToast(`${err}`, "error");
      return { success: false, error: err };
    }

    // Lookup application data for document attaching if needed
    let appData = presetAppData;
    if (!appData) {
      try {
        appData = await lookupAppData(company, position);
      } catch { }
    }

    let filledCount = 0;
    let attachedCount = 0;
    const attachedFileResults = [];

    for (const res of resp.resolutions) {
      if (!res.field_id || res.action === "skip") continue;
      if (res.action !== "click" && res.action !== "attach_document" && (!res.value || String(res.value).trim() === "")) continue;

      const el = document.querySelector(`[data-sarathi-field-id="${res.field_id}"]`);
      if (!el) continue;

      try {
        const isRadio = el.type === "radio";
        const isCheckbox = el.type === "checkbox";
        const isSelect = el.tagName === "SELECT" || el.getAttribute("role") === "combobox" || el.classList.contains("select") || el.getAttribute("aria-haspopup") === "listbox" || el.tagName === "BUTTON";
        const markAi = (target, note) => {
          target.classList.add("sarathi-ai-filled");
          target.title = note;
          filledCount++;
        };

        if (isRadio) {
          // The field is one radio group. Find the option that matches the AI answer.
          const valLower = String(res.value || "").trim().toLowerCase();
          const groupRadios = el.name
            ? Array.from(document.querySelectorAll(`input[type='radio'][name="${CSS.escape(el.name)}"]`))
            : [el];
          const optionText = (radio) => `${radio.value || ""} ${extractFieldKey(radio).label || ""} ${radio.getAttribute("aria-label") || ""}`.trim().toLowerCase();
          let target = groupRadios.find((radio) => {
            const hay = optionText(radio);
            return valLower && (hay === valLower || hay.split(/\s+/).includes(valLower));
          });
          if (!target && valLower) {
            target = groupRadios.find((radio) => new RegExp(`(^|\\W)${valLower.replace(/[-/\\^$*+?.()|[\]{}]/g, "\\$&")}($|\\W)`, "i").test(optionText(radio)));
          }
          if (!target && ["yes", "ja", "true", "1", "agree", "accept"].includes(valLower)) {
            target = groupRadios.find((radio) => /^(yes|ja|true|1|agree|accept)\b/i.test(`${radio.value} ${extractFieldKey(radio).label}`.trim()));
          }
          if (!target && ["no", "nein", "false", "0"].includes(valLower)) {
            target = groupRadios.find((radio) => /^(no|nein|false|0)\b/i.test(`${radio.value} ${extractFieldKey(radio).label}`.trim()));
          }
          if (!target && res.action === "click") target = el;
          if (target) {
            target.checked = true;
            target.click();
            target.dispatchEvent(new Event("input", { bubbles: true }));
            target.dispatchEvent(new Event("change", { bubbles: true }));
            markAi(target, `AI Resolved (${Math.round((res.confidence || 1) * 100)}%): ${res.reasoning || res.semantic_intent}`);
          }
        } else if (isCheckbox) {
          const valLower = String(res.value || "").trim().toLowerCase();
          const shouldCheck = res.action === "click" || ["yes", "ja", "true", "1", "agree", "accept", "checked", "click"].includes(valLower);
          if (shouldCheck && !el.checked) {
            el.checked = true;
            el.click();
            el.dispatchEvent(new Event("input", { bubbles: true }));
            el.dispatchEvent(new Event("change", { bubbles: true }));
            markAi(el, `AI Checked: ${res.reasoning || res.semantic_intent}`);
          }
        } else if (isSelect || res.action === "select_option") {
          const ok = await setFieldValue(el, res.value);
          if (ok) markAi(el, `AI Selected Option: ${res.value}`);
        } else if (res.action === "click") {
          el.click();
          markAi(el, `AI Clicked: ${res.reasoning || res.semantic_intent}`);
        } else if (res.action === "set_value") {
          if (setNativeValue(el, res.value)) {
            el.classList.add("sarathi-ai-filled");
            el.title = `AI Resolved (${Math.round((res.confidence || 1) * 100)}%): ${res.reasoning || res.semantic_intent}`;
            filledCount++;
          }
        } else if (res.action === "attach_document" && appData) {
          const attachRes = await resolveAndAttachDocument({
            fileInput: el,
            intentOrText: `${res.semantic_intent || ""} ${res.value || ""}`,
            appData,
            attachedDocKeys,
            preparedFiles,
          });
          if (attachRes.success) {
            attachedCount += (attachRes.count || 1);
            if (attachRes.files) attachedFileResults.push(...attachRes.files);
            else if (attachRes.file) attachedFileResults.push(attachRes.file);
            el.classList.add("sarathi-ai-filled");
            el.title = `AI Attached: ${attachRes.key}`;
          }
        }
      } catch (err) {
        console.warn(`[Sarathi AI] Error resolving field ${res.field_id}:`, err);
      }
    }

      // Proactive document attachment pass (explicit AI fill only; full auto pass already attached files).
      if (!presetFields) {
      try {
        if (!appData) {
          appData = await lookupAppData(company, position);
        }

        if (appData) {
          const attachSummary = await attachAllDocumentsWithAddFallback({ appData, attachedDocKeys, preparedFiles });
          attachedCount += attachSummary.attachedCount;
          attachedFileResults.push(...(attachSummary.files || []));
        }
      } catch (fErr) {
        console.warn("[Sarathi AI] Document attachment error:", fErr);
      }
      }

    const totalApplied = filledCount + attachedCount;
    if (totalApplied === 0 && resp.resolutions.length > 0) {
      const applyError = "AI returned values that could not be applied to this form.";
      if (!presetFields) showToast(applyError, "error");
      return {
        success: false,
        error: applyError,
        filledCount,
        attachedCount,
        attachedFiles: attachedFileResults.map((f) => f && f.name).filter(Boolean),
        totalInspected: fields.length,
        resolvedCount: resp.resolutions.length,
      };
    }
    if (!presetFields) {
      showToast(`AI Auto-Fill Complete: ${filledCount} fields populated, ${attachedCount} documents attached!`, "success");
    }
    return {
      success: true,
      filledCount,
      attachedCount,
      attachedFiles: attachedFileResults.map((f) => f && f.name).filter(Boolean),
      totalInspected: fields.length,
      resolvedCount: resp.resolutions.length,
    };
  }

  // Serialize fill runs so a double click (popup + floating pill) cannot attach
  // the same documents twice at the same time.
  let autoFillInFlight = false;
  async function runExclusiveAutoFill(task) {
    if (autoFillInFlight) {
      return { success: false, error: "Auto-fill is already running on this page." };
    }
    autoFillInFlight = true;
    try {
      return await task();
    } finally {
      autoFillInFlight = false;
    }
  }

  // Listen for trigger events from extension popup
  chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
    if (request.action === "trigger_ai_auto_fill") {
      runExclusiveAutoFill(() => executeAiAutoFill())
        .then(sendResponse)
        .catch((err) => sendResponse({ success: false, error: err.message }));
      return true; // Keep channel open for async response
    }

    if (request.action === "trigger_auto_fill") {
      runExclusiveAutoFill(() => executeAutoFill(request.mode || "full"))
        .then(sendResponse)
        .catch((err) => sendResponse({ success: false, error: err.message }));
      return true; // Keep channel open for async response
    }

    if (request.action === "snapshot_manual_answers") {
      snapshotManualAnswers()
        .then(sendResponse)
        .catch((err) => sendResponse({ success: false, error: err.message }));
      return true; // Keep channel open for async response
    }

    if (request.action === "inspect_fields") {
      try {
        const inputs = Array.from(document.querySelectorAll("input, textarea, select"));
        const inspected = [];
        const seen = new Set();

        for (const el of inputs) {
          if (el.type === "hidden" || el.offsetWidth === 0 && el.offsetHeight === 0) continue;
          const keyInfo = extractFieldKey(el);
          const tag = el.tagName.toLowerCase();
          const type = (el.getAttribute("type") || tag).toLowerCase();
          const label = keyInfo.label || keyInfo.placeholder || keyInfo.name || keyInfo.id || "Unlabeled input";
          const uniqueKey = `${tag}-${label.toLowerCase().slice(0, 30)}`;

          if (!seen.has(uniqueKey)) {
            seen.add(uniqueKey);
            inspected.push({
              tag,
              type,
              label: label.slice(0, 60),
              name: keyInfo.name || keyInfo.id || "",
            });
          }
        }

        const fileInputs = document.querySelectorAll("input[type='file']").length;
        const textareas = document.querySelectorAll("textarea").length;

        sendResponse({
          success: true,
          count: inspected.length,
          fields: inspected.slice(0, 30),
          fileInputs,
          textareas,
        });
      } catch (err) {
        sendResponse({ success: false, error: err.message });
      }
      return true;
    }
  });

  // Initialize on page load (support immediate run under document_idle)
  function init() {
    mountFloatingWidget();
    injectCopilotButtons();
    autoDiscoverAtsOnPage();
    checkAggregatorApplyButtons();
    installSubmissionTracker();
    restorePendingSubmission();
  }

  if (document.readyState === "complete" || document.readyState === "interactive") {
    init();
  } else {
    window.addEventListener("load", init);
  }

  // Re-scan dynamically on DOM mutation with debounce and URL-gated discovery
  let observerDebounceTimer = null;
  let lastDiscoveryUrl = "";

  function handleDebouncedMutations() {
    if (observerDebounceTimer) clearTimeout(observerDebounceTimer);
    observerDebounceTimer = setTimeout(() => {
      mountFloatingWidget();
      injectCopilotButtons();
      if (pendingSubmission) checkPendingSubmission();
      const currentUrl = window.location.href;
      if (currentUrl !== lastDiscoveryUrl) {
        lastDiscoveryUrl = currentUrl;
        autoDiscoverAtsOnPage();
        checkAggregatorApplyButtons();
      }
    }, 250);
  }

  const observer = new MutationObserver(handleDebouncedMutations);
  if (document.body) {
    observer.observe(document.body, { childList: true, subtree: true });
  } else {
    document.addEventListener("DOMContentLoaded", () => {
      if (document.body) observer.observe(document.body, { childList: true, subtree: true });
    });
  }
})();

