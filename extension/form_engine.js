(function (root) {
  "use strict";

  const ATS_SLUG_RE =
    /(?:boards\.greenhouse\.io|jobs\.lever\.co|jobs\.ashbyhq\.com|jobs\.smartrecruiters\.com|apply\.workable\.com)\/([a-z0-9_-]+)|([a-z0-9-]+)\.(?:jobs\.personio\.(?:de|com)|myworkdayjobs\.com|bamboohr\.com|recruitee\.com|teamtailor\.com)/i;

  function extractAtsCompanySlug(url) {
    if (!url || typeof url !== "string") return "";
    const m = url.match(ATS_SLUG_RE);
    if (!m) return "";
    const raw = (m[1] || m[2] || "").toLowerCase().trim();
    return raw.replace(/-(?:gmbh|ag|se|inc|corp)$/i, "");
  }

  function sanitizeFieldValue(val) {
    if (val === null || val === undefined) return "";
    return String(val).replace(/[\u0000-\u001F\u007F]/g, " ").trim();
  }

  const api = { extractAtsCompanySlug, sanitizeFieldValue };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  } else {
    root.SarathiFormEngine = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
