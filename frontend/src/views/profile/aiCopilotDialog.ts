import { api } from "../../api/client";
import type { CandidateProfileResponse, JobSearchPreferences } from "../../api/types";
import { escapeHtml } from "../../utils";
import { renderIcon } from "../../ui/icons";

export interface AiCopilotDialogOptions {
  profile: CandidateProfileResponse;
  recommendations?: any;
  onNavigateToScraper?: (query: string, titles: string[], country: string) => void;
}

const GLOBAL_COUNTRIES = [
  { name: "Germany", flag: "🇩🇪" },
  { name: "Canada", flag: "🇨🇦" },
  { name: "United States", flag: "🇺🇸" },
  { name: "United Kingdom", flag: "🇬🇧" },
  { name: "Nepal", flag: "🇳🇵" },
  { name: "India", flag: "🇮🇳" },
  { name: "Switzerland", flag: "🇨🇭" },
  { name: "Austria", flag: "🇦🇹" },
  { name: "Netherlands", flag: "🇳🇱" },
  { name: "Australia", flag: "🇦🇺" },
  { name: "Remote (Germany / EU)", flag: "🇪🇺" },
];

const COUNTRY_CHIPS = [
  { name: "Germany", label: "🇩🇪 Germany" },
  { name: "Canada", label: "🇨🇦 Canada" },
  { name: "United States", label: "🇺🇸 United States" },
  { name: "Nepal", label: "🇳🇵 Nepal" },
  { name: "Remote (Germany / EU)", label: "🇪🇺 Remote (Germany / EU)" },
];

function formatArchetypeLabel(value: string): string {
  return value
    .replace(/[_-]+/g, " ")
    .trim()
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

export function mountAiCopilotDialog(
  container: HTMLElement,
  options: AiCopilotDialogOptions
): void {
  const profile = options.profile;
  const recs = options.recommendations || profile.job_search_preferences || {};

  const targetTitles: string[] =
    profile.target_titles && profile.target_titles.length > 0
      ? profile.target_titles
      : recs.titles && recs.titles.length > 0
        ? recs.titles
        : [];

  const branch =
    recs.branch ||
    (profile.archetype ? formatArchetypeLabel(profile.archetype) : "Engineering & Technology");

  let defaultCountry =
    recs.suggested_countries && recs.suggested_countries.length > 0
      ? recs.suggested_countries[0]
      : profile.job_search_preferences?.countries?.[0] || "Germany";

  const loc = (profile.personal_info?.location || "").toLowerCase();
  if (!recs.suggested_countries || recs.suggested_countries.length === 0) {
    if (loc.includes("canada") || loc.includes("toronto") || loc.includes("ontario")) defaultCountry = "Canada";
    else if (loc.includes("nepal") || loc.includes("kathmandu")) defaultCountry = "Nepal";
    else if (loc.includes("united states") || loc.includes("usa") || loc.includes("new york")) defaultCountry = "United States";
  }

  const defaultCities =
    recs.cities && recs.cities.length > 0
      ? recs.cities.join(", ")
      : (profile.job_search_preferences?.cities || []).join(", ");

  const defaultMode = recs.default_mode || recs.remote || "hybrid";

  const isCountryActive = (name: string) =>
    name.toLowerCase().includes("remote")
      ? defaultCountry.toLowerCase().includes("remote")
      : defaultCountry.toLowerCase() === name.toLowerCase();

  container.innerHTML = `
    <section class="kjc-dash-section kjc-copilot-card" aria-label="AI career copilot">
      <div class="kjc-copilot-header">
        <span class="kjc-copilot-badge">
          ${renderIcon("Sparkles", { size: 12 })} AI Career Copilot
        </span>
        <span class="kjc-copilot-status-tag">Profile match active</span>
      </div>

      <div class="kjc-copilot-hook">
        ${targetTitles.length > 0
          ? `<span>Your verified profile fits:</span><strong>${escapeHtml(targetTitles.join(" • "))}</strong>`
          : `<span>Set your target titles below to rank matching roles.</span>`}
      </div>

      <p class="kjc-copilot-desc">
        Save your target role, titles, country and work model. We use them to rank new jobs in Opportunities.
      </p>

      <form id="kjc-copilot-form" class="kjc-copilot-form" onsubmit="return false;">
        <div class="kjc-copilot-field">
          <label class="kjc-copilot-label" for="kjc-copilot-branch">Target industry / domain</label>
          <input
            type="text"
            id="kjc-copilot-branch"
            class="kjc-copilot-input"
            value="${escapeHtml(String(branch))}"
            placeholder="e.g. Mechanical Engineering, Cloud DevOps, AI/ML"
          />
        </div>

        <div class="kjc-copilot-field">
          <label class="kjc-copilot-label" for="kjc-copilot-titles">Job titles from your CV</label>
          <input
            type="text"
            id="kjc-copilot-titles"
            class="kjc-copilot-input"
            value="${escapeHtml(targetTitles.join(", "))}"
            placeholder="e.g. Mechanical Design Engineer, CAD Specialist"
          />
        </div>

        <div class="kjc-copilot-field">
          <label class="kjc-copilot-label" for="kjc-copilot-country-select">Target country / region</label>
          <select id="kjc-copilot-country-select" class="kjc-copilot-input kjc-copilot-select">
            ${GLOBAL_COUNTRIES.map(
              (c) => `
                <option value="${c.name}" ${defaultCountry.toLowerCase() === c.name.toLowerCase() ? "selected" : ""}>
                  ${c.flag} ${c.name}
                </option>
              `
            ).join("")}
          </select>
          <div class="kjc-copilot-chips" id="kjc-country-chips" role="group" aria-label="Suggested countries">
            ${COUNTRY_CHIPS.map(
              (c) => `
                <button
                  type="button"
                  class="kjc-copilot-chip${isCountryActive(c.name) ? " active" : ""}"
                  data-country="${escapeHtml(c.name)}"
                  aria-pressed="${isCountryActive(c.name)}"
                >${c.label}</button>
              `
            ).join("")}
          </div>
        </div>

        <div class="kjc-copilot-field">
          <label class="kjc-copilot-label" for="kjc-copilot-cities">Preferred cities (optional)</label>
          <input
            type="text"
            id="kjc-copilot-cities"
            class="kjc-copilot-input"
            value="${escapeHtml(defaultCities)}"
            placeholder="e.g. Toronto, New York, Kathmandu, Munich"
          />
        </div>

        <div class="kjc-copilot-field">
          <span class="kjc-copilot-label">Work model</span>
          <div class="kjc-copilot-chips" id="kjc-mode-chips" role="group" aria-label="Work model">
            <button type="button" class="kjc-copilot-chip${defaultMode === "hybrid" ? " active" : ""}" data-mode="hybrid" aria-pressed="${defaultMode === "hybrid"}">Hybrid</button>
            <button type="button" class="kjc-copilot-chip${defaultMode === "remote" ? " active" : ""}" data-mode="remote" aria-pressed="${defaultMode === "remote"}">100% Remote</button>
            <button type="button" class="kjc-copilot-chip${defaultMode === "on-site" ? " active" : ""}" data-mode="on-site" aria-pressed="${defaultMode === "on-site"}">On-Site</button>
          </div>
        </div>

        <button type="button" id="kjc-copilot-scrape-btn" class="kjc-copilot-cta">
          Find Matching Opportunities
        </button>

        <div id="kjc-copilot-status" class="kjc-copilot-status" role="status" hidden></div>
      </form>
    </section>
  `;

  // State
  let selectedCountry = defaultCountry;
  let selectedMode = defaultMode;

  const countrySelect = container.querySelector<HTMLSelectElement>("#kjc-copilot-country-select");
  const countryChips = Array.from(container.querySelectorAll<HTMLButtonElement>("#kjc-country-chips .kjc-copilot-chip"));

  if (countrySelect) {
    countrySelect.addEventListener("change", () => {
      selectedCountry = countrySelect.value;
      countryChips.forEach((chip) => {
        const active = (chip.dataset.country || "").toLowerCase() === selectedCountry.toLowerCase();
        chip.classList.toggle("active", active);
        chip.setAttribute("aria-pressed", String(active));
      });
    });
  }

  countryChips.forEach((chip) => {
    chip.addEventListener("click", () => {
      countryChips.forEach((c) => {
        c.classList.remove("active");
        c.setAttribute("aria-pressed", "false");
      });
      chip.classList.add("active");
      chip.setAttribute("aria-pressed", "true");
      selectedCountry = chip.dataset.country || "Germany";
      if (countrySelect) {
        countrySelect.value = selectedCountry;
      }
    });
  });

  const modeChips = Array.from(container.querySelectorAll<HTMLButtonElement>("#kjc-mode-chips .kjc-copilot-chip"));
  modeChips.forEach((chip) => {
    chip.addEventListener("click", () => {
      modeChips.forEach((c) => {
        c.classList.remove("active");
        c.setAttribute("aria-pressed", "false");
      });
      chip.classList.add("active");
      chip.setAttribute("aria-pressed", "true");
      selectedMode = chip.dataset.mode || "hybrid";
    });
  });

  const scrapeBtn = container.querySelector<HTMLButtonElement>("#kjc-copilot-scrape-btn");
  const branchInput = container.querySelector<HTMLInputElement>("#kjc-copilot-branch");
  const titlesInput = container.querySelector<HTMLInputElement>("#kjc-copilot-titles");
  const citiesInput = container.querySelector<HTMLInputElement>("#kjc-copilot-cities");
  const statusEl = container.querySelector<HTMLDivElement>("#kjc-copilot-status");

  if (!scrapeBtn) return;

  const setStatus = (message: string, tone: "info" | "success" | "error") => {
    if (!statusEl) return;
    statusEl.hidden = !message;
    statusEl.textContent = message;
    statusEl.classList.toggle("is-success", tone === "success");
    statusEl.classList.toggle("is-error", tone === "error");
  };

  scrapeBtn.addEventListener("click", async () => {
    scrapeBtn.disabled = true;
    setStatus("Saving search preferences and finding jobs…", "info");

    const titlesRaw = titlesInput?.value || "";
    const titles = titlesRaw
      .split(/[,•\n]/)
      .map((t) => t.trim())
      .filter(Boolean);

    const citiesRaw = citiesInput?.value || "";
    const cities = citiesRaw
      .split(/[,•\n]/)
      .map((c) => c.trim())
      .filter(Boolean);

    const branchVal = branchInput?.value.trim() || branch;

    const prefs: JobSearchPreferences = {
      branch: branchVal,
      titles: titles.length > 0 ? titles : targetTitles,
      countries: [selectedCountry],
      cities: cities,
      remote: selectedMode,
    };

    try {
      await api.saveProfilePreferences(prefs);
      setStatus("Preferences saved. Opening Opportunities…", "success");

      setTimeout(() => {
        const primaryTitle = titles[0] || targetTitles[0] || "";
        if (options.onNavigateToScraper) {
          options.onNavigateToScraper(primaryTitle, titles, selectedCountry);
        } else {
          const params = new URLSearchParams(window.location.search);
          params.set("view", "opportunities");
          if (primaryTitle) params.set("q", primaryTitle);
          window.location.href = `${window.location.pathname}?${params.toString()}`;
        }
      }, 700);
    } catch (err: any) {
      scrapeBtn.disabled = false;
      setStatus(`Failed to save preferences: ${err?.message || String(err)}`, "error");
    }
  });
}
