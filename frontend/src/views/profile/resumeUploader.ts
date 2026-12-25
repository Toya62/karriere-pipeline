import { api, ApiError, getAuthToken } from "../../api/client";
import type { CandidateProfileResponse } from "../../api/types";
import { openAuthModal } from "../common/authModal";

export interface ResumeUploaderOptions {
  onSuccess: (profile: CandidateProfileResponse, recommendations: any) => void;
  title?: string;
  subtitle?: string;
}

export function mountResumeUploader(
  container: HTMLElement,
  options: ResumeUploaderOptions
): void {
  const title = options.title || "Upload Resume to Build Candidate Profile";
  const subtitle =
    options.subtitle ||
    "Upload your CV (PDF). We extract your experience, suggest matching job titles and set up your discovery rules.";

  container.innerHTML = `
    <div class="kjc-onboarding-shell">
      <div class="kjc-resume-dropzone-card">
        <div class="kjc-dropzone-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
            <polyline points="14 2 14 8 20 8"></polyline>
            <line x1="12" y1="18" x2="12" y2="12"></line>
            <line x1="9" y1="15" x2="12" y2="12"></line>
            <line x1="15" y1="15" x2="12" y2="12"></line>
          </svg>
        </div>

        <div class="kjc-dropzone-copy">
          <h2 class="kjc-dropzone-title">${title}</h2>
          <p class="kjc-dropzone-sub">${subtitle}</p>
        </div>

        <div id="kjc-dropzone" class="kjc-dropzone" role="button" tabindex="0" aria-label="Upload resume PDF">
          <input type="file" id="kjc-resume-file-input" accept=".pdf,application/pdf" hidden />
          <div class="kjc-dropzone-primary">
            Drop your resume here, or <span class="kjc-dropzone-browse">browse</span>
          </div>
          <div class="kjc-dropzone-hint">
            Supports PDF files up to 10 MB. Engineering, business and finance profiles are supported.
          </div>
          <button type="button" id="kjc-browse-btn" class="kjc-upload-btn">
            Select PDF File
          </button>
        </div>

        <div id="kjc-parse-progress" class="kjc-parse-progress" role="status" hidden>
          <div class="kjc-progress-head">
            <span id="kjc-progress-title" class="kjc-progress-title">Analyzing resume…</span>
            <span id="kjc-progress-pct" class="kjc-progress-pct">30%</span>
          </div>
          <div class="kjc-progress-bar-track">
            <div id="kjc-progress-bar-fill" class="kjc-progress-bar-fill" style="width: 30%;"></div>
          </div>
          <div id="kjc-step-1" class="kjc-progress-step active">
            <span class="kjc-progress-dot" aria-hidden="true"></span>
            <span>Extracting document text and your career timeline…</span>
          </div>
          <div id="kjc-step-2" class="kjc-progress-step">
            <span class="kjc-progress-dot" aria-hidden="true"></span>
            <span>Analyzing work history, skills and domain…</span>
          </div>
          <div id="kjc-step-3" class="kjc-progress-step">
            <span class="kjc-progress-dot" aria-hidden="true"></span>
            <span>Building target job titles and matching rules…</span>
          </div>
        </div>

        <div id="kjc-upload-error" class="kjc-upload-error" role="alert" hidden></div>
      </div>
    </div>
  `;

  const dropzone = container.querySelector<HTMLDivElement>("#kjc-dropzone");
  const fileInput = container.querySelector<HTMLInputElement>("#kjc-resume-file-input");
  const browseBtn = container.querySelector<HTMLButtonElement>("#kjc-browse-btn");
  const progressBox = container.querySelector<HTMLDivElement>("#kjc-parse-progress");
  const progressPct = container.querySelector<HTMLSpanElement>("#kjc-progress-pct");
  const progressBarFill = container.querySelector<HTMLDivElement>("#kjc-progress-bar-fill");
  const errorBox = container.querySelector<HTMLDivElement>("#kjc-upload-error");

  const step1 = container.querySelector<HTMLDivElement>("#kjc-step-1");
  const step2 = container.querySelector<HTMLDivElement>("#kjc-step-2");
  const step3 = container.querySelector<HTMLDivElement>("#kjc-step-3");

  if (!dropzone || !fileInput || !browseBtn || !progressBox) return;

  browseBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    fileInput.click();
  });
  dropzone.addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });

  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });

  dropzone.addEventListener("dragleave", () => {
    dropzone.classList.remove("dragover");
  });

  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    const files = e.dataTransfer?.files;
    if (files && files.length > 0) {
      void handleFile(files[0]);
    }
  });

  fileInput.addEventListener("change", () => {
    if (fileInput.files && fileInput.files.length > 0) {
      void handleFile(fileInput.files[0]);
    }
  });

  async function handleFile(file: File) {
    if (errorBox) {
      errorBox.hidden = true;
      errorBox.textContent = "";
    }

    if (!file.name.toLowerCase().endsWith(".pdf")) {
      showError("Please upload a PDF document (.pdf).");
      return;
    }

    if (file.size > 10 * 1024 * 1024) {
      showError("File size exceeds the 10 MB limit.");
      return;
    }

    if (!getAuthToken()) {
      if (fileInput) fileInput.value = "";
      showError("Please sign in to upload your CV.");
      openAuthModal(() => void handleFile(file));
      return;
    }

    dropzone!.hidden = true;
    progressBox!.hidden = false;
    updateProgress(35, 1);

    const stepTimer1 = setTimeout(() => updateProgress(70, 2), 1500);
    const stepTimer2 = setTimeout(() => updateProgress(90, 3), 3200);

    try {
      const res = await api.parseResume(file);
      clearTimeout(stepTimer1);
      clearTimeout(stepTimer2);
      updateProgress(100, 3);

      setTimeout(() => {
        if (res.filter_rules && !res.profile.filter_rules) {
          res.profile.filter_rules = res.filter_rules;
        }
        res.profile.has_profile = true;
        options.onSuccess(res.profile, res.recommendations);
      }, 600);
    } catch (err: any) {
      clearTimeout(stepTimer1);
      clearTimeout(stepTimer2);
      progressBox!.hidden = true;
      dropzone!.hidden = false;
      let msg = "Failed to parse resume.";
      if (err instanceof ApiError) {
        msg = err.message;
        if (err.status === 401) {
          openAuthModal(() => void handleFile(file));
        }
      } else if (err?.message) {
        msg = err.message;
      }
      showError(msg);
    }
  }

  function updateProgress(pct: number, step: 1 | 2 | 3) {
    if (progressPct) progressPct.textContent = `${pct}%`;
    if (progressBarFill) progressBarFill.style.width = `${pct}%`;

    if (step === 1) {
      step1?.classList.add("active");
    } else if (step === 2) {
      step1?.classList.remove("active");
      step1?.classList.add("done");
      step2?.classList.add("active");
    } else if (step === 3) {
      step1?.classList.remove("active");
      step1?.classList.add("done");
      step2?.classList.remove("active");
      step2?.classList.add("done");
      step3?.classList.add("active");
    }
  }

  function showError(msg: string) {
    if (errorBox) {
      errorBox.textContent = msg;
      errorBox.hidden = false;
    }
  }
}
