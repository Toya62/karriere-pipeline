(function (root) {
  "use strict";

  const ATS_SLUG_RE =
    /(?:boards\.greenhouse\.io|job-boards\.greenhouse\.io|jobs\.lever\.co|jobs\.ashbyhq\.com|jobs\.smartrecruiters\.com|apply\.workable\.com)\/([a-z0-9_-]+)|([a-z0-9-]+)\.(?:jobs\.personio\.(?:de|com)|myworkdayjobs\.com|bamboohr\.com|recruitee\.com|teamtailor\.com)/i;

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

  function hostMatches(host, domain) {
    return host === domain || host.endsWith("." + domain);
  }

  // Canonical portal IDs shared by content script, popup and tests.
  // Aggregators are job boards that usually redirect to an external ATS form.
  const PORTAL_RULES = [
    { id: "linkedin", label: "LinkedIn", aggregator: true, match: (host) => hostMatches(host, "linkedin.com") },
    { id: "indeed", label: "Indeed", aggregator: true, match: (host) => hostMatches(host, "indeed.com") || hostMatches(host, "indeed.de") },
    { id: "xing", label: "Xing", aggregator: true, match: (host) => hostMatches(host, "xing.com") },
    { id: "stepstone", label: "StepStone", aggregator: true, match: (host) => hostMatches(host, "stepstone.de") || hostMatches(host, "stepstone.com") || hostMatches(host, "stepstone.at") },
    { id: "ba", label: "Arbeitsagentur", aggregator: true, match: (host) => hostMatches(host, "arbeitsagentur.de") },
    { id: "bund", label: "Bund.de", aggregator: true, match: (host) => hostMatches(host, "bund.de") },
    { id: "arbeitnow", label: "Arbeitnow", aggregator: true, match: (host) => hostMatches(host, "arbeitnow.com") },
    { id: "freehire", label: "Freehire", aggregator: true, match: (host) => hostMatches(host, "freehire.me") || hostMatches(host, "freehire.com") },

    { id: "greenhouse", label: "Greenhouse", match: (host, url) => url.includes("greenhouse.io") || url.includes("gh_jid") },
    { id: "personio", label: "Personio", match: (host) => host.includes("personio.") || hostMatches(host, "personio.de") || hostMatches(host, "personio.com") },
    { id: "ashby", label: "Ashby", match: (host, url) => url.includes("ashbyhq.com") || hostMatches(host, "ashbyhq.com") || host.includes("ashby") },
    { id: "workday", label: "Workday", match: (host, url) => url.includes("myworkdayjobs.com") || url.includes("workday.com") || host.includes("workday") },
    { id: "lever", label: "Lever", match: (host) => hostMatches(host, "lever.co") },
    { id: "smartrecruiters", label: "SmartRecruiters", match: (host) => hostMatches(host, "smartrecruiters.com") },
    { id: "workable", label: "Workable", match: (host) => hostMatches(host, "workable.com") },
    { id: "bamboohr", label: "BambooHR", match: (host) => hostMatches(host, "bamboohr.com") },
    { id: "recruitee", label: "Recruitee", match: (host) => hostMatches(host, "recruitee.com") },
    { id: "taleo", label: "Taleo", match: (host) => hostMatches(host, "taleo.net") },
    { id: "successfactors", label: "SuccessFactors", match: (host) => hostMatches(host, "successfactors.eu") || hostMatches(host, "successfactors.com") || hostMatches(host, "jobs2web.com") },
    { id: "icims", label: "iCIMS", match: (host) => hostMatches(host, "icims.com") },
    { id: "rexx", label: "Rexx", match: (host, url) => url.includes("rexx-recruitment.com") || url.includes("finest-jobs.com") || url.includes("analytical-software.de") || host.includes("rexx") || host.includes("finest-jobs") },
    { id: "dvinci", label: "d.vinci", match: (host, url) => url.includes("d-vinci-easy.com") || url.includes("d-vinci") },
    { id: "softgarden", label: "Softgarden", match: (host) => hostMatches(host, "softgarden.io") || hostMatches(host, "softgarden.de") },
    { id: "join", label: "JOIN", match: (host) => hostMatches(host, "join.com") },
    { id: "breezy", label: "Breezy HR", match: (host) => hostMatches(host, "breezy.hr") },
    { id: "teamtailor", label: "Teamtailor", match: (host) => hostMatches(host, "teamtailor.com") },
    { id: "jobvite", label: "Jobvite", match: (host) => hostMatches(host, "jobvite.com") },
  ];

  function detectPortal(url) {
    const raw = String(url || "").trim();
    if (!raw) return "generic";
    let host = "";
    let href = raw.toLowerCase();
    try {
      host = new URL(raw).hostname.toLowerCase();
    } catch {
      host = href.replace(/^https?:\/\//, "").split("/")[0].split(":")[0];
    }
    for (const rule of PORTAL_RULES) {
      if (rule.match(host, href)) return rule.id;
    }
    return "generic";
  }

  function isAggregator(portal) {
    const id = String(portal || "").toLowerCase();
    return PORTAL_RULES.some((rule) => rule.id === id && rule.aggregator === true);
  }

  function getPortalLabel(portal) {
    const id = String(portal || "").toLowerCase();
    const rule = PORTAL_RULES.find((item) => item.id === id);
    return rule ? rule.label : "Career Portal";
  }

  const api = {
    extractAtsCompanySlug,
    sanitizeFieldValue,
    detectPortal,
    isAggregator,
    getPortalLabel,
    PORTAL_RULES,
  };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  } else {
    root.SarathiFormEngine = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
