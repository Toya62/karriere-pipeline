import "./profile.css";
import { api } from "../../api/client";
import type { CandidateProfileResponse, FilterRules, ScreeningAnswers } from "../../api/types";
import { renderIcon } from "../../ui/icons";
import { escapeHtml } from "../../utils";
import { mountAiCopilotDialog } from "./aiCopilotDialog";
import { mountResumeUploader } from "./resumeUploader";
import { renderFilterRulesEditor } from "./filterRulesEditor";
import { renderAiKeysManager } from "./aiKeysManager";

const PROFILE_NAME_PLACEHOLDER = /^your(\s+full)?\s+name$/i;
const PROFILE_EMAIL_PLACEHOLDER = /^your\.email@example\.com$/i;

export interface ProfileCompletenessInput {
  personal_info?: { name?: string | null; email?: string | null };
  education?: unknown[];
  experience?: unknown[];
  skills?: Record<string, unknown>;
  projects?: unknown[];
  filter_rules?: {
    discipline?: string | null;
    target_titles?: string[];
    inclusion_keywords?: string[];
  } | null;
}

export interface ProfileCompleteness {
  percent: number;
  completed: number;
  total: number;
  missing: string[];
  isComplete: boolean;
}

/**
 * Score how much of the profile is filled in. Every check maps to a section
 * that the matching pipeline actually reads, so the meter never shows a
 * decorative "100%" when data is missing.
 */
export function computeProfileCompleteness(
  profile?: ProfileCompletenessInput | null
): ProfileCompleteness {
  const p = profile || {};
  const personal = p.personal_info || {};
  const skills = p.skills || {};
  const hasSkills = Object.values(skills).some((value) =>
    Array.isArray(value)
      ? value.some((item) => String(item ?? "").trim().length > 0)
      : String(value ?? "").trim().length > 0
  );
  const rawName = String(personal.name || "").trim();
  const rawEmail = String(personal.email || "").trim();
  const hasName = Boolean(rawName && !PROFILE_NAME_PLACEHOLDER.test(rawName));
  const hasEmail = Boolean(rawEmail && !PROFILE_EMAIL_PLACEHOLDER.test(rawEmail));
  const rules = p.filter_rules || {};
  const hasRules = Boolean(
    (Array.isArray(rules.target_titles) && rules.target_titles.length > 0) ||
      (Array.isArray(rules.inclusion_keywords) && rules.inclusion_keywords.length > 0) ||
      (rules.discipline && rules.discipline !== "General Engineering")
  );

  const checks: Array<{ label: string; done: boolean }> = [
    { label: "contact details", done: hasName || hasEmail },
    { label: "education", done: Array.isArray(p.education) && p.education.length > 0 },
    { label: "work experience", done: Array.isArray(p.experience) && p.experience.length > 0 },
    { label: "skills", done: hasSkills },
    { label: "projects", done: Array.isArray(p.projects) && p.projects.length > 0 },
    { label: "matching rules", done: hasRules },
  ];
  const completed = checks.filter((check) => check.done).length;
  const total = checks.length;

  return {
    percent: total > 0 ? Math.round((completed / total) * 100) : 0,
    completed,
    total,
    missing: checks.filter((check) => !check.done).map((check) => check.label),
    isComplete: completed === total,
  };
}

type ProfileTabId = "profile" | "matching" | "ai";

const PROFILE_TABS: Array<{ id: ProfileTabId; label: string; icon: "User" | "Target" | "FileText" }> = [
  { id: "profile", label: "Profile", icon: "User" },
  { id: "matching", label: "Job matching", icon: "Target" },
  { id: "ai", label: "AI & documents", icon: "FileText" },
];

export async function mountProfileView(root: HTMLElement): Promise<void> {
  root.innerHTML = `
    <div class="kjc-profile-shell">
      <div id="kjc-profile-loading" class="kjc-profile-loading" role="status">Loading candidate profile…</div>
    </div>
  `;

  const container = root.querySelector<HTMLDivElement>(".kjc-profile-shell");
  if (!container) return;

  try {
    // Load the rules in parallel so the completeness meter counts them on first paint.
    const [profileRes, rulesRes] = await Promise.allSettled([api.candidateProfile(), api.getFilterRules()]);
    if (profileRes.status === "rejected") throw profileRes.reason;
    const profile: CandidateProfileResponse = profileRes.value;
    if (rulesRes.status === "fulfilled" && rulesRes.value && !profile.filter_rules) {
      profile.filter_rules = rulesRes.value;
    }
    if (!profile.has_profile) {
      container.innerHTML = "";
      mountResumeUploader(container, {
        onSuccess: (parsedProfile, recs) => {
          renderProfile(container, parsedProfile, recs);
        },
      });
    } else {
      renderProfile(container, profile);
    }
  } catch (error) {
    container.innerHTML = `
      <div class="kjc-profile-loading kjc-inline-error" role="alert">
        Failed to load profile: ${escapeHtml(error instanceof Error ? error.message : String(error))}
      </div>
    `;
  }
}

function renderEducation(education: CandidateProfileResponse["education"]): string {
  if (!education || education.length === 0) {
    return `<div class="kjc-profile-empty">No formal education entries yet. Upload a CV to add your academic background.</div>`;
  }
  return `
    <div class="kjc-edu-list">
      ${education
        .map((edu) => {
          const degree = edu.degree || "Degree";
          const uni = edu.university || (edu as { institution?: string }).institution || "";
          const year = edu.graduation_year || (edu as { period?: string }).period || "";
          const details =
            edu.details ||
            (edu as { thesis?: string }).thesis ||
            (Array.isArray((edu as { coursework_highlights?: string[] }).coursework_highlights)
              ? (edu as { coursework_highlights?: string[] }).coursework_highlights!.join(" • ")
              : "");
          return `
            <div class="kjc-edu-card">
              <div class="kjc-edu-head">
                <span class="kjc-edu-degree">${escapeHtml(degree)}</span>
                ${year ? `<span class="kjc-edu-year">${escapeHtml(String(year))}</span>` : ""}
              </div>
              ${uni ? `<div class="kjc-edu-uni">${escapeHtml(uni)}</div>` : ""}
              ${details ? `<div class="kjc-edu-details">${escapeHtml(String(details))}</div>` : ""}
            </div>
          `;
        })
        .join("")}
    </div>
  `;
}

function renderExperience(experience: NonNullable<CandidateProfileResponse["experience"]>): string {
  if (!experience || experience.length === 0) {
    return `<div class="kjc-profile-empty">No work experience recorded yet. Upload a CV to extract your verified work history.</div>`;
  }
  return `
    <div class="kjc-timeline">
      ${experience
        .map((exp) => {
          const role = exp.role || (exp as { title?: string }).title || (exp as { position?: string }).position || "Professional Experience";
          const company = exp.company || (exp as { employer?: string }).employer || (exp as { organization?: string }).organization || "";
          const period = exp.period || (exp as { dates?: string }).dates || "";
          let desc = exp.description || "";
          if (!desc && (exp as { responsibilities?: string | string[] }).responsibilities) {
            const resp = (exp as { responsibilities?: string | string[] }).responsibilities;
            desc = Array.isArray(resp) ? resp.join(" • ") : String(resp);
          }
          const meta = [company, period].filter(Boolean).join(" • ");
          return `
            <div class="kjc-timeline-item">
              <div class="kjc-timeline-title">${escapeHtml(String(role))}</div>
              ${meta ? `<div class="kjc-timeline-meta">${escapeHtml(meta)}</div>` : ""}
              ${desc ? `<p class="kjc-timeline-desc">${escapeHtml(String(desc))}</p>` : ""}
            </div>
          `;
        })
        .join("")}
    </div>
  `;
}

function renderProjects(projects: CandidateProfileResponse["projects"]): string {
  if (!projects || projects.length === 0) {
    return `<div class="kjc-profile-empty">No highlighted projects yet. Add them to strengthen your application stories.</div>`;
  }
  return `
    <div class="kjc-project-grid">
      ${projects
        .map(
          (p) => `
            <div class="kjc-project-card">
              <div class="kjc-project-name">${escapeHtml(p.name || "Project")}</div>
              ${p.repo ? `<a href="https://${escapeHtml(p.repo)}" target="_blank" rel="noopener" class="kjc-project-link">${escapeHtml(p.repo)} ${renderIcon("ExternalLink", { size: 12 })}</a>` : ""}
              ${p.description ? `<p class="kjc-project-desc">${escapeHtml(p.description)}</p>` : ""}
            </div>
          `
        )
        .join("")}
    </div>
  `;
}

function renderSkills(skills: CandidateProfileResponse["skills"]): string {
  const entries = skills ? Object.entries(skills) : [];
  const groups = entries
    .map(([category, list]) => {
      const arr = Array.isArray(list) ? list : String(list ?? "").split(", ");
      const items = arr.map((s) => String(s).trim()).filter(Boolean);
      return { category, items };
    })
    .filter((group) => group.items.length > 0);
  if (groups.length === 0) {
    return `<div class="kjc-profile-empty">No skills detected yet. Upload a CV to build your skill list.</div>`;
  }
  return groups
    .map(({ category, items }) => {
      return `
        <div class="kjc-skill-category">
          <div class="kjc-skill-category-title">${escapeHtml(category.replace(/_/g, " "))}</div>
          <div class="kjc-skill-pills">
            ${items.map((s) => `<span class="kjc-skill-pill">${escapeHtml(s)}</span>`).join("")}
          </div>
        </div>
      `;
    })
    .join("");
}

export function renderProfile(
  container: HTMLElement,
  profile: CandidateProfileResponse,
  recommendations?: any
): void {
  const personal_info = profile?.personal_info || ({} as CandidateProfileResponse["personal_info"]);
  const education = Array.isArray(profile?.education) ? profile.education : [];
  const experience = Array.isArray(profile?.experience) ? profile.experience : [];
  const skills = profile?.skills || {};
  const projects = Array.isArray(profile?.projects) ? profile.projects : [];
  const integrity_status = profile?.integrity_status || "Verified profile facts";
  const profileName = personal_info.name && !PROFILE_NAME_PLACEHOLDER.test(personal_info.name.trim()) ? personal_info.name.trim() : "";
  const profileEmail = personal_info.email && !PROFILE_EMAIL_PLACEHOLDER.test(personal_info.email.trim()) ? personal_info.email.trim() : "";
  const hasProfile = Boolean(
    profile?.has_profile ||
      personal_info?.name ||
      experience.length > 0 ||
      education.length > 0 ||
      Object.keys(skills).length > 0
  );
  const target_titles =
    Array.isArray(profile?.target_titles) && profile.target_titles.length > 0
      ? profile.target_titles
      : Array.isArray(profile?.filter_rules?.target_titles) && profile.filter_rules!.target_titles.length > 0
        ? profile.filter_rules!.target_titles
        : [];

  const targetTitlesText =
    target_titles.length > 0 ? target_titles.join(" • ") : "No target titles set yet";

  const completeness = computeProfileCompleteness(profile);
  const percent = hasProfile ? completeness.percent : 0;

  const metaChips = [
    personal_info.location
      ? `<span class="kjc-profile-meta-chip">${renderIcon("MapPin", { size: 13 })} ${escapeHtml(personal_info.location)}</span>`
      : "",
    personal_info.relocation
      ? `<span class="kjc-profile-meta-chip">${renderIcon("Globe", { size: 13 })} ${escapeHtml(personal_info.relocation)}</span>`
      : "",
    profileEmail
      ? `<span class="kjc-profile-meta-chip">${renderIcon("User", { size: 13 })} ${escapeHtml(profileEmail)}</span>`
      : "",
    personal_info.phone
      ? `<span class="kjc-profile-meta-chip">${escapeHtml(personal_info.phone)}</span>`
      : "",
  ]
    .filter(Boolean)
    .join("");

  const meterNote = completeness.isComplete
    ? integrity_status
    : `Missing: ${completeness.missing.join(", ")}`;

  container.innerHTML = `
    <header class="kjc-profile-hero">
      <div class="kjc-profile-hero-main">
        <span class="kjc-eyebrow">Candidate profile</span>
        <div class="kjc-profile-title-row">
          <h1 class="kjc-profile-name">${escapeHtml(profileName || "Candidate Profile")}</h1>
          <button type="button" id="kjc-reupload-btn" class="kjc-btn kjc-btn-sm">
            ${renderIcon("RefreshCw", { size: 13 })} Update / Re-analyze CV
          </button>
        </div>
        <div class="kjc-profile-target">${escapeHtml(targetTitlesText)}</div>
        ${metaChips ? `<div class="kjc-profile-meta">${metaChips}</div>` : ""}
      </div>

      <div class="kjc-profile-meter-box">
        <div class="kjc-profile-meter-top">
          <span>Profile completeness</span>
          <strong>${hasProfile ? `${percent}%` : "Pending CV"}</strong>
        </div>
        <div class="kjc-meter-track" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${hasProfile ? percent : 0}" aria-label="Profile completeness">
          <div class="kjc-meter-fill" style="width: ${percent}%;"></div>
        </div>
        <div class="kjc-profile-meter-note ${completeness.isComplete ? "is-complete" : ""}">
          ${escapeHtml(`${completeness.completed}/${completeness.total} sections · ${meterNote}`)}
        </div>
      </div>
    </header>

    <div class="kjc-profile-tabs" role="tablist" aria-label="Candidate profile sections">
      ${PROFILE_TABS.map(
        (tab, index) => `
          <button
            type="button"
            class="kjc-profile-tab${index === 0 ? " active" : ""}"
            id="kjc-profile-tab-${tab.id}"
            role="tab"
            aria-selected="${index === 0 ? "true" : "false"}"
            aria-controls="kjc-profile-panel-${tab.id}"
            tabindex="${index === 0 ? "0" : "-1"}"
            data-profile-tab="${tab.id}"
          >
            ${renderIcon(tab.icon, { size: 14 })}
            <span>${tab.label}</span>
          </button>
        `
      ).join("")}
    </div>

    <section class="kjc-profile-panel" id="kjc-profile-panel-profile" role="tabpanel" aria-labelledby="kjc-profile-tab-profile">
      <div class="kjc-profile-grid">
        <div class="kjc-profile-col">
          <section class="kjc-dash-section" id="kjc-experience-section">
            <div class="kjc-section-title">${renderIcon("Briefcase", { size: 16 })} Experience</div>
            ${renderExperience(experience)}
          </section>
          <section class="kjc-dash-section" id="kjc-education-section">
            <div class="kjc-section-title">${renderIcon("Landmark", { size: 16 })} Education</div>
            ${renderEducation(education)}
          </section>
        </div>
        <div class="kjc-profile-col">
          <section class="kjc-dash-section" id="kjc-skills-section">
            <div class="kjc-section-title">${renderIcon("Zap", { size: 16 })} Skills &amp; competencies</div>
            <div class="kjc-skills-list">${renderSkills(skills)}</div>
          </section>
          <section class="kjc-dash-section" id="kjc-projects-section">
            <div class="kjc-section-title">${renderIcon("FolderArchive", { size: 16 })} Technical projects</div>
            ${renderProjects(projects)}
          </section>
          <section class="kjc-dash-section kjc-guardrails" aria-label="Integrity guardrails">
            <div class="kjc-section-title">${renderIcon("Lock", { size: 16 })} Integrity guardrails</div>
            <p class="kjc-guardrails-text">Every CV and application uses only verified facts from this profile. No invented tools and no inflated seniority.</p>
          </section>
        </div>
      </div>
    </section>

    <section class="kjc-profile-panel" id="kjc-profile-panel-matching" role="tabpanel" aria-labelledby="kjc-profile-tab-matching" hidden>
      <div class="kjc-profile-grid kjc-profile-grid--matching">
        <div class="kjc-profile-col">
          <div id="kjc-filter-rules-slot"></div>
          <section class="kjc-dash-section" id="kjc-screening-answers-section" aria-label="Work authorization and autofill answers">
            <div class="kjc-section-title">${renderIcon("Lock", { size: 16 })} Work Authorization, Filters &amp; Autofill Answers</div>
            <p class="kjc-section-desc">Used by job filters, AI matching, and Sarathi form autofill. Unset fields are skipped (never guessed).</p>
            <div class="kjc-screening-grid">
              <label class="kjc-screening-field">
                <span>Citizenship / Work Auth</span>
                <select id="sa-citizenship" class="kjc-input">
                  <option value="">Not set</option>
                  <option value="de">German Citizen (DE)</option>
                  <option value="eu">EU / EEA Citizen</option>
                  <option value="non_eu">Non-EU (Visa / Permit)</option>
                </select>
              </label>
              <label class="kjc-screening-field">
                <span>Visa Sponsorship Required</span>
                <select id="sa-visa" class="kjc-input">
                  <option value="">Not set</option>
                  <option value="false">No</option>
                  <option value="true">Yes</option>
                </select>
              </label>
              <label class="kjc-screening-field">
                <span>Security Clearance Eligible (Ü2/SÜ2)</span>
                <select id="sa-clearance" class="kjc-input">
                  <option value="">Not set</option>
                  <option value="false">No</option>
                  <option value="true">Yes</option>
                </select>
              </label>
              <label class="kjc-screening-field">
                <span>German Level (CEFR)</span>
                <select id="sa-german" class="kjc-input">
                  <option value="">Not set</option>
                  <option value="none">None</option>
                  <option value="A1">A1</option>
                  <option value="A2">A2</option>
                  <option value="B1">B1</option>
                  <option value="B2">B2</option>
                  <option value="C1">C1</option>
                  <option value="C2">C2</option>
                  <option value="native">Native</option>
                </select>
              </label>
              <label class="kjc-screening-field">
                <span>English Level (CEFR)</span>
                <select id="sa-english" class="kjc-input">
                  <option value="">Not set</option>
                  <option value="A1">A1</option>
                  <option value="A2">A2</option>
                  <option value="B1">B1</option>
                  <option value="B2">B2</option>
                  <option value="C1">C1</option>
                  <option value="C2">C2</option>
                  <option value="native">Native</option>
                </select>
              </label>
              <label class="kjc-screening-field">
                <span>Expected Salary (EUR/yr)</span>
                <input id="sa-salary" class="kjc-input" type="number" min="0" step="1000" placeholder="e.g. 60000" />
              </label>
              <label class="kjc-screening-field">
                <span>Notice Period</span>
                <input id="sa-notice" class="kjc-input" type="text" placeholder="e.g. 1 month" />
              </label>
              <label class="kjc-screening-field">
                <span>Available From</span>
                <input id="sa-available" class="kjc-input" type="text" placeholder="e.g. 2027-02-01" />
              </label>
              <label class="kjc-screening-field">
                <span>Relocation Willingness</span>
                <select id="sa-relocation" class="kjc-input">
                  <option value="">Not set</option>
                  <option value="yes">Yes (Anywhere)</option>
                  <option value="country_only">Within Germany Only</option>
                  <option value="no">No</option>
                </select>
              </label>
              <label class="kjc-screening-field">
                <span>Travel Readiness (%)</span>
                <input id="sa-travel" class="kjc-input" type="number" min="0" max="100" step="5" placeholder="e.g. 20" />
              </label>
              <label class="kjc-screening-field">
                <span>Driving License</span>
                <select id="sa-license" class="kjc-input">
                  <option value="">Not set</option>
                  <option value="none">None</option>
                  <option value="B">Class B</option>
                  <option value="BE">Class BE</option>
                  <option value="C">Class C</option>
                  <option value="other">Other</option>
                </select>
              </label>
              <label class="kjc-screening-field">
                <span>Default Application Source</span>
                <input id="sa-source" class="kjc-input" type="text" placeholder="e.g. LinkedIn" />
              </label>
            </div>
            <div class="kjc-screening-actions">
              <button type="button" id="kjc-save-screening-btn" class="kjc-btn kjc-btn-primary">Save Screening Answers</button>
              <span id="kjc-screening-status" class="kjc-screening-status" role="status"></span>
            </div>
          </section>
        </div>
        <div class="kjc-profile-col">
          <div id="kjc-copilot-slot"></div>
          <section class="kjc-dash-section kjc-automation-note" id="kjc-cron-schedule-slot" aria-label="Automated discovery">
            <div class="kjc-section-title">${renderIcon("Calendar", { size: 16 })} Automated discovery</div>
            <p class="kjc-section-desc">One automated scrape runs each day at 07:00 UTC on the server. New jobs are then scored with AI. An administrator manages this schedule.</p>
            <p class="kjc-section-desc">Need fresh roles now? Run discovery or matching on demand.</p>
            <button type="button" id="kjc-open-scraper-from-profile" class="kjc-btn">
              ${renderIcon("Play", { size: 13 })} Open Job Scraper
            </button>
          </section>
        </div>
      </div>
    </section>

    <section class="kjc-profile-panel" id="kjc-profile-panel-ai" role="tabpanel" aria-labelledby="kjc-profile-tab-ai" hidden>
      <div class="kjc-profile-grid kjc-profile-grid--ai">
        <div class="kjc-profile-col">
          <div id="kjc-ai-keys-slot"></div>
        </div>
        <div class="kjc-profile-col">
          <section class="kjc-dash-section" id="kjc-docs-section">
            <div class="kjc-section-title">${renderIcon("FileText", { size: 16 })} Candidate documents <span class="kjc-section-hint">ATS auto-upload</span></div>
            <p class="kjc-section-desc">Official certificates and PDFs are uploaded to Personio, Greenhouse and Ashby portals.</p>
            <div id="kjc-docs-status" class="kjc-docs-status" role="status" hidden></div>
            <div id="kjc-docs-list" class="kjc-docs-list">
              <div class="kjc-muted-note">Loading documents…</div>
            </div>
          </section>
        </div>
      </div>
    </section>
  `;

  // Tab switching: all panels stay mounted so data loads once and state is kept.
  const tabs = Array.from(container.querySelectorAll<HTMLButtonElement>(".kjc-profile-tab"));
  const panels = Array.from(container.querySelectorAll<HTMLElement>(".kjc-profile-panel"));

  const activateTab = (tabId: string, focus = false) => {
    tabs.forEach((tab) => {
      const isActive = tab.dataset.profileTab === tabId;
      tab.classList.toggle("active", isActive);
      tab.setAttribute("aria-selected", String(isActive));
      tab.tabIndex = isActive ? 0 : -1;
      if (isActive && focus) tab.focus();
    });
    panels.forEach((panel) => {
      panel.hidden = panel.id !== `kjc-profile-panel-${tabId}`;
    });
  };

  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => activateTab(tab.dataset.profileTab || "profile"));
    tab.addEventListener("keydown", (e) => {
      let nextIndex = index;
      if (e.key === "ArrowRight") nextIndex = (index + 1) % tabs.length;
      else if (e.key === "ArrowLeft") nextIndex = (index - 1 + tabs.length) % tabs.length;
      else if (e.key === "Home") nextIndex = 0;
      else if (e.key === "End") nextIndex = tabs.length - 1;
      else return;
      e.preventDefault();
      activateTab(tabs[nextIndex].dataset.profileTab || "profile", true);
    });
  });

  // Mount sub-widgets once, regardless of the active tab.
  const copilotSlot = container.querySelector<HTMLElement>("#kjc-copilot-slot");
  if (copilotSlot) {
    mountAiCopilotDialog(copilotSlot, { profile, recommendations });
  }

  const reuploadBtn = container.querySelector<HTMLButtonElement>("#kjc-reupload-btn");
  if (reuploadBtn) {
    reuploadBtn.addEventListener("click", () => {
      container.innerHTML = "";
      mountResumeUploader(container, {
        title: "Re-analyze Candidate Resume",
        subtitle: "Upload a fresh PDF resume to re-extract your work history and update your matching preferences.",
        onSuccess: (newProfile, newRecs) => {
          renderProfile(container, newProfile, newRecs);
        },
      });
    });
  }

  const openScraperBtn = container.querySelector<HTMLButtonElement>("#kjc-open-scraper-from-profile");
  if (openScraperBtn) {
    openScraperBtn.addEventListener("click", () => {
      const scraperTab = document.querySelector<HTMLButtonElement>("[data-view='scraper']");
      if (scraperTab) {
        scraperTab.click();
      } else {
        window.location.search = "?view=scraper";
      }
    });
  }

  setupDocumentsManager(container);
  setupFilterRulesEditor(container, profile?.filter_rules);
  setupScreeningAnswersForm(container, profile);

  const aiKeysSlot = container.querySelector<HTMLElement>("#kjc-ai-keys-slot");
  if (aiKeysSlot) {
    void renderAiKeysManager(aiKeysSlot);
  }
}

export function setupFilterRulesEditor(
  container: HTMLElement,
  initialRules?: FilterRules
): { getRules: () => FilterRules; updateRules: (newRules: FilterRules) => void } | undefined {
  const slot = container.querySelector<HTMLElement>("#kjc-filter-rules-slot");
  if (!slot) return undefined;

  let activeEditor: { getRules: () => FilterRules; updateRules: (newRules: FilterRules) => void } | undefined;

  const createEditor = (rules: FilterRules, isAutoTuned: boolean) => {
    activeEditor = renderFilterRulesEditor(slot, rules, {
      isAutoTuned,
      onSave: async (updatedRules) => {
        await api.saveFilterRules(updatedRules);
      },
      onAutoTune: async () => {
        const res = await api.generateFilterRules();
        if (res && res.filter_rules) {
          activeEditor?.updateRules(res.filter_rules);
        }
      },
    });
    return activeEditor;
  };

  if (initialRules) {
    const isAutoTuned = Boolean(
      initialRules.summary || (initialRules.discipline && initialRules.discipline !== "General Engineering")
    );
    return createEditor(initialRules, isAutoTuned);
  }

  api
    .getFilterRules()
    .then((rules) => {
      const isAutoTuned = Boolean(rules.discipline && rules.discipline !== "General Engineering");
      createEditor(rules, isAutoTuned);
    })
    .catch((err) => {
      slot.innerHTML = `<div class="kjc-dash-section kjc-inline-error" role="alert">Could not load filter rules: ${escapeHtml(err instanceof Error ? err.message : String(err))}</div>`;
    });

  return activeEditor;
}

async function setupDocumentsManager(container: HTMLElement): Promise<void> {
  const listEl = container.querySelector<HTMLElement>("#kjc-docs-list");
  const statusEl = container.querySelector<HTMLElement>("#kjc-docs-status");
  if (!listEl) return;

  function setStatus(message: string, isError = false): void {
    if (!statusEl) return;
    statusEl.hidden = !message;
    statusEl.textContent = message;
    statusEl.classList.toggle("is-error", isError);
  }

  async function refresh(): Promise<void> {
    try {
      const res = await api.listDocuments();
      renderDocsList(res.documents);
    } catch (e) {
      if (listEl) {
        listEl.innerHTML = `<div class="kjc-inline-error" role="alert">Failed to load documents: ${escapeHtml(e instanceof Error ? e.message : String(e))}</div>`;
      }
    }
  }

  function renderDocsList(docs: any[]): void {
    if (!listEl) return;
    if (!docs || docs.length === 0) {
      listEl.innerHTML = `<div class="kjc-profile-empty">No documents yet. Upload certificates or a CV to reuse them in applications.</div>`;
      return;
    }
    listEl.innerHTML = docs
      .map(
        (doc) => `
        <div class="kjc-doc-card">
          <div class="kjc-doc-main">
            <div class="kjc-doc-title">${escapeHtml(doc.title)}</div>
            <div class="kjc-doc-desc">${escapeHtml(doc.description)}</div>
          </div>
          <span class="kjc-doc-status ${doc.exists ? "is-ready" : "is-missing"}">
            ${doc.exists ? `${renderIcon("Check", { size: 12 })} ${escapeHtml(doc.size_human)}` : "Not uploaded"}
          </span>
          <div class="kjc-doc-actions">
            ${
              doc.exists && doc.download_url
                ? `<a href="${escapeHtml(doc.download_url)}" target="_blank" rel="noopener" class="kjc-btn kjc-btn-sm">${renderIcon("Eye", { size: 13 })} View PDF</a>`
                : `<span class="kjc-doc-unavailable">${renderIcon("Eye", { size: 13 })} No PDF yet</span>`
            }
            <label tabindex="0" role="button" aria-label="${doc.exists ? "Replace PDF for " + escapeHtml(doc.title) : "Upload PDF for " + escapeHtml(doc.title)}" class="kjc-btn kjc-btn-sm kjc-doc-file-label">
              <span>${doc.exists ? `${renderIcon("RefreshCw", { size: 13 })} Replace PDF` : `${renderIcon("Upload", { size: 13 })} Upload PDF`}</span>
              <input type="file" accept=".pdf" data-category="${escapeHtml(doc.key)}" class="kjc-doc-file-input" tabindex="-1" hidden>
            </label>
            ${
              doc.exists
                ? `<button type="button" class="kjc-btn kjc-btn-sm kjc-btn-danger kjc-doc-delete-btn" data-category="${escapeHtml(doc.key)}" data-title="${escapeHtml(doc.title)}">${renderIcon("Trash2", { size: 13 })} Delete</button>`
                : ""
            }
          </div>
        </div>
      `
      )
      .join("");

    listEl.querySelectorAll<HTMLButtonElement>(".kjc-doc-delete-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const category = btn.getAttribute("data-category");
        const title = btn.getAttribute("data-title") || "this document";
        if (!category) return;
        if (!confirm(`Are you sure you want to delete ${title}?`)) return;

        btn.disabled = true;
        btn.textContent = "Deleting…";
        try {
          await api.deleteDocument(category);
          setStatus(`${title} deleted.`);
          await refresh();
        } catch (err) {
          setStatus(`Failed to delete document: ${err instanceof Error ? err.message : String(err)}`, true);
          btn.disabled = false;
          btn.textContent = "Delete";
        }
      });
    });

    listEl.querySelectorAll<HTMLLabelElement>(".kjc-doc-file-label").forEach((label) => {
      label.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          label.querySelector<HTMLInputElement>(".kjc-doc-file-input")?.click();
        }
      });
    });

    listEl.querySelectorAll<HTMLInputElement>(".kjc-doc-file-input").forEach((input) => {
      input.addEventListener("change", async () => {
        const file = input.files?.[0];
        const category = input.getAttribute("data-category");
        if (!file || !category) return;

        if (!file.name.toLowerCase().endsWith(".pdf")) {
          setStatus("Only PDF files are supported.", true);
          return;
        }

        const card = input.closest(".kjc-doc-card");
        card?.classList.add("is-busy");
        setStatus(`Uploading ${file.name}…`);
        try {
          const b64 = await new Promise<string>((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(reader.result as string);
            reader.onerror = () => reject(new Error("Failed to read file."));
            reader.readAsDataURL(file);
          });
          await api.uploadDocument(category, file.name, b64);
          setStatus(`${file.name} uploaded.`);
          await refresh();
        } catch (err) {
          setStatus(`Upload failed: ${err instanceof Error ? err.message : String(err)}`, true);
          card?.classList.remove("is-busy");
        }
      });
    });
  }

  await refresh();
}

function parseOptionalBool(value: string): boolean | null {
  if (value === "true") return true;
  if (value === "false") return false;
  return null;
}

function setupScreeningAnswersForm(container: HTMLElement, profile: CandidateProfileResponse): void {
  const section = container.querySelector<HTMLElement>("#kjc-screening-answers-section");
  if (!section) return;

  const sa: ScreeningAnswers = profile?.screening_answers || {};
  const setVal = (sel: string, val: string) => {
    const el = section.querySelector<HTMLInputElement | HTMLSelectElement>(sel);
    if (el) el.value = val;
  };

  setVal("#sa-citizenship", sa.citizenship_status || "");
  setVal("#sa-visa", sa.visa_sponsorship_required === true ? "true" : sa.visa_sponsorship_required === false ? "false" : "");
  setVal("#sa-clearance", sa.security_clearance_eligible === true ? "true" : sa.security_clearance_eligible === false ? "false" : "");
  setVal("#sa-german", sa.german_level || "");
  setVal("#sa-english", sa.english_level || "");
  setVal("#sa-salary", sa.expected_salary_eur != null ? String(sa.expected_salary_eur) : "");
  setVal("#sa-notice", sa.notice_period || "");
  setVal("#sa-available", sa.available_from || "");
  setVal("#sa-relocation", sa.relocation_willingness || "");
  setVal("#sa-travel", sa.travel_readiness_pct != null ? String(sa.travel_readiness_pct) : "");
  setVal("#sa-license", sa.driving_license || "");
  setVal("#sa-source", sa.default_source || "");

  const saveBtn = section.querySelector<HTMLButtonElement>("#kjc-save-screening-btn");
  const statusEl = section.querySelector<HTMLElement>("#kjc-screening-status");
  if (!saveBtn) return;

  saveBtn.addEventListener("click", async () => {
    const getVal = (sel: string) => (section.querySelector<HTMLInputElement | HTMLSelectElement>(sel)?.value || "").trim();
    const salaryRaw = getVal("#sa-salary");
    const travelRaw = getVal("#sa-travel");

    const updated: ScreeningAnswers = {
      ...sa,
      citizenship_status: getVal("#sa-citizenship") as ScreeningAnswers["citizenship_status"],
      visa_sponsorship_required: parseOptionalBool(getVal("#sa-visa")),
      security_clearance_eligible: parseOptionalBool(getVal("#sa-clearance")),
      german_level: getVal("#sa-german"),
      english_level: getVal("#sa-english"),
      expected_salary_eur: salaryRaw ? Number(salaryRaw) : null,
      notice_period: getVal("#sa-notice"),
      available_from: getVal("#sa-available"),
      relocation_willingness: getVal("#sa-relocation") as ScreeningAnswers["relocation_willingness"],
      travel_readiness_pct: travelRaw ? Number(travelRaw) : null,
      driving_license: getVal("#sa-license") as ScreeningAnswers["driving_license"],
      default_source: getVal("#sa-source"),
    };

    saveBtn.disabled = true;
    if (statusEl) {
      statusEl.textContent = "Saving…";
      statusEl.classList.remove("is-error");
    }
    try {
      await api.saveCandidateProfile({ ...profile, screening_answers: updated });
      profile.screening_answers = updated;
      if (statusEl) statusEl.textContent = "Saved.";
    } catch (err) {
      if (statusEl) {
        statusEl.textContent = `Save failed: ${err instanceof Error ? err.message : String(err)}`;
        statusEl.classList.add("is-error");
      }
    } finally {
      saveBtn.disabled = false;
    }
  });
}
