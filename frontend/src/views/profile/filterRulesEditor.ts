import type { FilterRules } from "../../api/types";
import { escapeHtml } from "../../utils";
import { renderIcon } from "../../ui/icons";

export interface FilterRulesEditorOptions {
  onSave?: (rules: FilterRules) => void | Promise<void>;
  onAutoTune?: () => void | Promise<void>;
  isAutoTuned?: boolean;
}

type TagCategory = "target_titles" | "inclusion_keywords" | "exclusion_keywords";

export function renderFilterRulesEditor(
  container: HTMLElement,
  initialRules: FilterRules,
  options: FilterRulesEditorOptions = {}
): {
  getRules: () => FilterRules;
  updateRules: (newRules: FilterRules) => void;
  setAutoTuned?: (val: boolean) => void;
} {
  let isAutoTuned = Boolean(
    options.isAutoTuned ||
      initialRules.summary ||
      (initialRules.discipline && initialRules.discipline !== "General Engineering")
  );

  let rules: FilterRules = {
    discipline: initialRules.discipline || "General Engineering",
    target_titles: [...(initialRules.target_titles || [])],
    inclusion_keywords: [...(initialRules.inclusion_keywords || [])],
    exclusion_keywords: [...(initialRules.exclusion_keywords || [])],
    seniority_level: initialRules.seniority_level || "Junior/Mid",
    min_years_experience: initialRules.min_years_experience ?? 0,
    max_years_experience: initialRules.max_years_experience ?? 3,
    summary: initialRules.summary || "",
  };

  function setStatus(message: string, isError = false): void {
    const statusEl = container.querySelector<HTMLElement>("#kjc-rules-status");
    if (!statusEl) return;
    statusEl.textContent = message;
    statusEl.classList.toggle("is-error", isError);
    statusEl.hidden = !message;
  }

  function tagPill(tag: string, category: TagCategory, tone: "primary" | "success" | "danger"): string {
    return `
      <span class="kjc-tag-pill kjc-tag-${tone}">
        ${escapeHtml(tag)}
        <button type="button" class="kjc-tag-remove" data-remove-tag="${escapeHtml(tag)}" data-category="${category}" aria-label="Remove ${escapeHtml(tag)}">×</button>
      </span>
    `;
  }

  function tagGroup(
    category: TagCategory,
    label: string,
    hint: string,
    tags: string[],
    tone: "primary" | "success" | "danger",
    placeholder: string,
    countLabel: string
  ): string {
    const countLabelText = tags.length === 1 ? countLabel.replace(/s$/, "") : countLabel;
    return `
      <div class="kjc-rule-group">
        <div class="kjc-rule-group-head">
          <span class="kjc-rule-label">${label}</span>
          <span class="kjc-rule-count">${tags.length} ${countLabelText}</span>
        </div>
        <div class="kjc-tags-container">
          ${tags.map((tag) => tagPill(tag, category, tone)).join("")}
          <input type="text" class="kjc-tag-input" data-tag-input="${category}" placeholder="${placeholder}" aria-label="${placeholder}" />
        </div>
        <div class="kjc-rule-hint">${hint}</div>
      </div>
    `;
  }

  function render(): void {
    container.innerHTML = `
      <section class="kjc-dash-section kjc-filter-rules-section" aria-label="Discovery and AI matching rules">
        <div class="kjc-rule-head">
          <div class="kjc-rule-head-text">
            <div class="kjc-section-title">
              ${renderIcon("Target", { size: 16 })}
              <span>Discovery &amp; AI matching rules</span>
              ${isAutoTuned ? `<span class="kjc-autotune-badge">${renderIcon("Sparkles", { size: 11 })} AI Auto-Tuned from Resume</span>` : ""}
            </div>
            <p class="kjc-section-desc">
              ${rules.discipline ? `Active discipline: <strong>${escapeHtml(rules.discipline)}</strong>. ` : ""}Discovery and AI matching use these rules. Edit the tags, or use Auto-Tune to infer them from your CV.
            </p>
          </div>
          <div class="kjc-rule-actions">
            <button type="button" id="kjc-auto-tune-rules-btn" class="kjc-btn">
              ${renderIcon("Sparkles", { size: 13 })} Auto-Tune from Resume
            </button>
            <button type="button" id="kjc-save-rules-btn" class="kjc-btn kjc-btn-primary">
              Save Filter Rules
            </button>
          </div>
        </div>

        <div class="kjc-rule-meta-grid">
          <label class="kjc-rule-field" for="kjc-discipline-input">
            <span class="kjc-rule-label">Discipline</span>
            <input type="text" id="kjc-discipline-input" class="kjc-input" value="${escapeHtml(rules.discipline || "")}" placeholder="e.g. Civil Engineering" />
          </label>
          <label class="kjc-rule-field" for="kjc-seniority-select">
            <span class="kjc-rule-label">Seniority</span>
            <select id="kjc-seniority-select" class="kjc-input kjc-select">
              <option value="Junior" ${rules.seniority_level === "Junior" ? "selected" : ""}>Junior (0-2 yrs)</option>
              <option value="Junior/Mid" ${rules.seniority_level === "Junior/Mid" || !rules.seniority_level ? "selected" : ""}>Junior/Mid (1-3 yrs)</option>
              <option value="Mid" ${rules.seniority_level === "Mid" ? "selected" : ""}>Mid-Level (2-5 yrs)</option>
              <option value="Senior" ${rules.seniority_level === "Senior" ? "selected" : ""}>Senior (5+ yrs)</option>
            </select>
          </label>
        </div>

        ${tagGroup(
          "target_titles",
          "Target job titles",
          "Used to search connected job portals for matching roles.",
          rules.target_titles,
          "primary",
          "+ Add title (press Enter)",
          "active titles"
        )}

        ${tagGroup(
          "inclusion_keywords",
          "Essential keywords",
          "Core skills and domain terms that a matching job should mention.",
          rules.inclusion_keywords,
          "success",
          "+ Add keyword (press Enter)",
          "keywords"
        )}

        ${tagGroup(
          "exclusion_keywords",
          "Exclusion keywords",
          "Jobs that mention these terms are filtered out before AI scoring.",
          rules.exclusion_keywords,
          "danger",
          "+ Add exclusion (press Enter)",
          "negative rules"
        )}

        <div id="kjc-rules-status" class="kjc-rule-status" role="status" hidden></div>
      </section>
    `;

    bindEvents();
  }

  function bindEvents(): void {
    const discInput = container.querySelector<HTMLInputElement>("#kjc-discipline-input");
    discInput?.addEventListener("change", () => {
      rules.discipline = discInput.value.trim();
    });

    const senSelect = container.querySelector<HTMLSelectElement>("#kjc-seniority-select");
    senSelect?.addEventListener("change", () => {
      rules.seniority_level = senSelect.value;
    });

    container.querySelectorAll<HTMLButtonElement>("[data-remove-tag]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tag = btn.getAttribute("data-remove-tag");
        const category = btn.getAttribute("data-category") as TagCategory;
        if (tag && category && Array.isArray(rules[category])) {
          rules[category] = rules[category].filter((t) => t !== tag);
          render();
          setStatus("Removed. Changes saved automatically.");
          void Promise.resolve(options.onSave?.(rules)).catch((err) => {
            setStatus(`Could not save rules: ${err instanceof Error ? err.message : String(err)}`, true);
          });
        }
      });
    });

    container.querySelectorAll<HTMLInputElement>("[data-tag-input]").forEach((input) => {
      const category = input.getAttribute("data-tag-input") as TagCategory;
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === ",") {
          e.preventDefault();
          const val = input.value.trim().replace(/^,+|,+$/g, "");
          if (val && !rules[category].includes(val)) {
            rules[category].push(val);
            render();
            setStatus("Added. Changes saved automatically.");
            void Promise.resolve(options.onSave?.(rules)).catch((err) => {
              setStatus(`Could not save rules: ${err instanceof Error ? err.message : String(err)}`, true);
            });
          }
        }
      });
    });

    const autoTuneBtn = container.querySelector<HTMLButtonElement>("#kjc-auto-tune-rules-btn");
    autoTuneBtn?.addEventListener("click", async () => {
      if (!options.onAutoTune) return;
      autoTuneBtn.disabled = true;
      const originalContent = autoTuneBtn.innerHTML;
      autoTuneBtn.textContent = "Auto-tuning…";
      setStatus("");
      try {
        await options.onAutoTune();
        setStatus("Rules updated from your resume.");
      } catch (err) {
        setStatus(`Auto-tune failed: ${err instanceof Error ? err.message : String(err)}`, true);
      } finally {
        autoTuneBtn.disabled = false;
        autoTuneBtn.innerHTML = originalContent;
      }
    });

    const saveBtn = container.querySelector<HTMLButtonElement>("#kjc-save-rules-btn");
    saveBtn?.addEventListener("click", async () => {
      if (!options.onSave) return;
      saveBtn.disabled = true;
      const originalContent = saveBtn.innerHTML;
      saveBtn.textContent = "Saving…";
      setStatus("");
      try {
        await options.onSave(rules);
        saveBtn.textContent = "Saved";
        setStatus("Filter rules saved.");
        setTimeout(() => {
          saveBtn.innerHTML = originalContent;
          saveBtn.disabled = false;
        }, 1500);
      } catch (err) {
        setStatus(`Could not save rules: ${err instanceof Error ? err.message : String(err)}`, true);
        saveBtn.disabled = false;
        saveBtn.innerHTML = originalContent;
      }
    });
  }

  render();

  return {
    getRules: () => ({ ...rules }),
    updateRules: (newRules: FilterRules) => {
      rules = {
        discipline: newRules.discipline || rules.discipline,
        target_titles: [...(newRules.target_titles || [])],
        inclusion_keywords: [...(newRules.inclusion_keywords || [])],
        exclusion_keywords: [...(newRules.exclusion_keywords || [])],
        seniority_level: newRules.seniority_level || rules.seniority_level,
        min_years_experience: newRules.min_years_experience ?? rules.min_years_experience,
        max_years_experience: newRules.max_years_experience ?? rules.max_years_experience,
        summary: newRules.summary || rules.summary,
      };
      isAutoTuned = true;
      render();
    },
    setAutoTuned: (val: boolean) => {
      isAutoTuned = val;
      render();
    },
  };
}
