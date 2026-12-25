import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";

const extensionDir = new URL("../../../extension/", import.meta.url);
const formEngineCode = readFileSync(new URL("form_engine.js", extensionDir), "utf8");
const contentCode = readFileSync(new URL("content.js", extensionDir), "utf8");

const DEFAULT_PROFILE = {
  personal_info: {
    name: "Test User",
    email: "test.user@example.org",
    phone: "+49 159 06377419",
    location: "Teststrasse 1, 12345 Teststadt",
  },
};

const APP_DATA = {
  found: true,
  is_tailored: true,
  company: "Acme",
  position: "Software Engineer",
  job_url: "https://boards.greenhouse.io/acme/jobs/123",
  status: "Prepared",
  cv_path: "/applications/2026-12-24/acme_cv.pdf",
  cv_filename: "acme_cv.pdf",
  cover_path: "/applications/2026-12-24/acme_cover.pdf",
  cover_filename: "acme_cover.pdf",
  extra_documents: {
    master_urkunde: "/api/documents/download/master_urkunde.pdf",
    degree_certificate: "/api/documents/download/master_urkunde.pdf",
    job_references: "/api/documents/download/job_references.pdf",
    transcripts: "/api/documents/download/transcripts.pdf",
    other_certificates: "/api/documents/download/other_certificates.pdf",
    certifications: "/api/documents/download/other_certificates.pdf",
  },
};

interface LoadOptions {
  profile?: any;
  appData?: any;
  messageHandler?: (msg: any) => any;
}

function loadExtension(url: string, bodyHtml: string, options: LoadOptions = {}) {
  const dom = new JSDOM(
    `<!doctype html><html><head><title>Application</title></head><body>${bodyHtml}</body></html>`,
    { url, runScripts: "outside-only", pretendToBeVisual: true }
  );
  const w = dom.window as any;

  Object.defineProperty(w.HTMLElement.prototype, "offsetWidth", {
    configurable: true,
    get(this: any) {
      return this.style && this.style.display === "none" ? 0 : 120;
    },
  });
  Object.defineProperty(w.HTMLElement.prototype, "offsetHeight", {
    configurable: true,
    get(this: any) {
      return this.style && this.style.display === "none" ? 0 : 32;
    },
  });
  w.HTMLElement.prototype.scrollIntoView = function () {};
  w.CSS = {
    escape: (value: string) => String(value).replace(/[^a-zA-Z0-9_-]/g, (c) => `\\${c}`),
  };

  // JSDOM has no DataTransfer and rejects assigning plain arrays to input.files.
  class FakeDataTransfer {
    _files: any[] = [];
    items = {
      add: (file: any) => {
        this._files.push(file);
      },
      clear: () => {
        this._files = [];
      },
    };
    get files() {
      return this._files;
    }
  }
  w.DataTransfer = FakeDataTransfer;
  Object.defineProperty(w.HTMLInputElement.prototype, "files", {
    configurable: true,
    get(this: any) {
      return this._sarathiFiles || [];
    },
    set(this: any, value: any) {
      this._sarathiFiles = Array.from(value || []);
    },
  });
  if (typeof w.DragEvent === "undefined") {
    w.DragEvent = class DragEvent extends w.Event {
      constructor(type: string, init: any = {}) {
        super(type, init);
        (this as any).dataTransfer = init.dataTransfer || null;
      }
    };
  }

  const messages: any[] = [];
  const listeners: any[] = [];
  const profile = options.profile || DEFAULT_PROFILE;
  const appData = options.appData === undefined ? APP_DATA : options.appData;
  const chrome = {
    runtime: {
      sendMessage: async (msg: any) => {
        messages.push(msg);
        if (options.messageHandler) {
          const custom = await options.messageHandler(msg);
          if (custom !== undefined) return custom;
        }
        switch (msg.action) {
          case "fetch_profile":
            return { success: true, data: profile };
          case "lookup_application":
            return appData ? { success: true, data: appData } : { success: false };
          case "get_learned_fields":
            return { success: true, fields: {} };
          case "fetch_pdf_base64": {
            const payload = Buffer.from(`%PDF-1.4 ${msg.path}`).toString("base64");
            return { success: true, base64: payload };
          }
          case "ai_form_autofill":
            return { success: true, resolutions: [] };
          default:
            return { success: true };
        }
      },
      onMessage: {
        addListener: (fn: any) => listeners.push(fn),
      },
    },
    storage: {
      local: { get: async () => ({}), set: async () => undefined },
      session: { get: async () => ({}), set: async () => undefined, remove: async () => undefined },
    },
  };
  w.chrome = chrome;

  w.eval(formEngineCode);
  w.eval(contentCode);
  return { dom, window: w, messages, listeners };
}

function trigger(listeners: any[], message: any): Promise<any> {
  return new Promise((resolve) => {
    const handled = listeners[0](message, {}, resolve);
    expect(handled).toBe(true);
  });
}

function namesOf(el: any): string[] {
  return Array.from(el?.files || []).map((f: any) => f.name);
}

function fileNamesById(win: any, id: string): string[] {
  return namesOf(win.document.getElementById(id));
}

const ATS_URL = "https://boards.greenhouse.io/acme/jobs/123";

describe("extension uploads — document fields get the right file", () => {
  it("attaches only the CV to a single-file CV input inside an Ashby-style dropzone", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div class="field">
          <label for="resume-input">Resume/CV</label>
          <div class="_dropzone_abc123">
            <input id="resume-input" name="resume" type="file" />
          </div>
        </div>
        <div class="field">
          <label for="cover-input">Cover Letter</label>
          <div class="_dropzone_abc123">
            <input id="cover-input" name="cover_letter" type="file" />
          </div>
        </div>
      </form>
      `
    );
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(fileNamesById(loaded.window, "resume-input")).toEqual(["acme_cv.pdf"]);
      expect(fileNamesById(loaded.window, "cover-input")).toEqual(["acme_cover.pdf"]);
      expect(res.attachedCount).toBe(2);
      expect(res.attachedFiles).toEqual(expect.arrayContaining(["acme_cv.pdf", "acme_cover.pdf"]));
    } finally {
      loaded.dom.window.close();
    }
  });

  it("does not let an Additional documents field steal the cover letter from a Cover Letter field later in the form", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <fieldset>
          <legend>Additional documents</legend>
          <input id="additional" name="additional_documents" type="file" />
        </fieldset>
        <div class="field">
          <label for="cv-field">Resume/CV</label>
          <input id="cv-field" name="resume" type="file" />
        </div>
        <div class="field">
          <label for="cover-field">Cover Letter</label>
          <input id="cover-field" name="cover_letter" type="file" />
        </div>
      </form>
      `
    );
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(fileNamesById(loaded.window, "cv-field")).toEqual(["acme_cv.pdf"]);
      expect(fileNamesById(loaded.window, "cover-field")).toEqual(["acme_cover.pdf"]);
      expect(fileNamesById(loaded.window, "additional")).toEqual(["master_urkunde.pdf"]);
      expect(res.attachedCount).toBe(3);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("matches German Personio file labels to the correct documents", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div class="field"><label>Lebenslauf</label><div class="upload"><input id="p-cv" name="documents[]" type="file" /></div></div>
        <div class="field"><label>Anschreiben</label><div class="upload"><input id="p-cover" name="documents[]" type="file" /></div></div>
        <div class="field"><label>Zeugnisse</label><div class="upload"><input id="p-refs" name="documents[]" type="file" /></div></div>
        <div class="field"><label>Zertifikate</label><div class="upload"><input id="p-certs" name="documents[]" type="file" /></div></div>
        <div class="field"><label>Sonstige Unterlagen</label><div class="upload"><input id="p-other" name="documents[]" type="file" /></div></div>
      </form>
      `
    );
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(fileNamesById(loaded.window, "p-cv")).toEqual(["acme_cv.pdf"]);
      expect(fileNamesById(loaded.window, "p-cover")).toEqual(["acme_cover.pdf"]);
      expect(fileNamesById(loaded.window, "p-refs")).toEqual(["job_references.pdf"]);
      expect(fileNamesById(loaded.window, "p-certs")).toEqual(["other_certificates.pdf"]);
      expect(fileNamesById(loaded.window, "p-other")).toEqual(["master_urkunde.pdf"]);
      expect(res.attachedCount).toBe(5);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("matches singular, plural and compound labels in English and German", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div class="field"><label for="cv2">Curriculum Vitae</label><input id="cv2" name="f1" type="file" /></div>
        <div class="field"><label for="cover2">Motivationsschreiben</label><input id="cover2" name="f2" type="file" /></div>
        <div class="field"><label for="certs2">Certificates</label><input id="certs2" name="f3" type="file" /></div>
        <div class="field"><label for="trans2">Transcript of Records</label><input id="trans2" name="f4" type="file" /></div>
        <div class="field"><label for="deg2">Hochschulabschluss</label><input id="deg2" name="f5" type="file" /></div>
      </form>
      `
    );
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(fileNamesById(loaded.window, "cv2")).toEqual(["acme_cv.pdf"]);
      expect(fileNamesById(loaded.window, "cover2")).toEqual(["acme_cover.pdf"]);
      expect(fileNamesById(loaded.window, "certs2")).toEqual(["other_certificates.pdf"]);
      expect(fileNamesById(loaded.window, "trans2")).toEqual(["transcripts.pdf"]);
      expect(fileNamesById(loaded.window, "deg2")).toEqual(["master_urkunde.pdf"]);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("reads the document label from the surrounding field wrapper when the input itself is unlabeled", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div class="form-field">
          <div class="field-label"><span>Curriculum Vitae</span></div>
          <div class="file-box"><input id="upload-a" name="file-1" type="file" /></div>
        </div>
        <div class="form-field">
          <div class="field-label"><span>Motivationsschreiben</span></div>
          <div class="file-box"><input id="upload-b" name="file-2" type="file" /></div>
        </div>
      </form>
      `
    );
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(fileNamesById(loaded.window, "upload-a")).toEqual(["acme_cv.pdf"]);
      expect(fileNamesById(loaded.window, "upload-b")).toEqual(["acme_cover.pdf"]);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("uses the nearest wrapper automation id when an outer wrapper name contains another document word", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div data-automation-id="cover-letter-section">
          <div data-automation-id="resume-upload">
            <input id="input-a" name="file" type="file" />
          </div>
        </div>
        <div data-automation-id="cover-letter-upload">
          <input id="input-b" name="file" type="file" />
        </div>
      </form>
      `
    );
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(fileNamesById(loaded.window, "input-a")).toEqual(["acme_cv.pdf"]);
      expect(fileNamesById(loaded.window, "input-b")).toEqual(["acme_cover.pdf"]);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("skips file inputs inside hidden inactive steps and fills the visible form", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div class="step" style="display:none">
          <div class="field"><label for="hidden-cv">Resume/CV</label><input id="hidden-cv" name="resume" type="file" /></div>
        </div>
        <div class="step">
          <div class="field"><label for="visible-cv">Resume/CV</label><input id="visible-cv" name="resume" type="file" /></div>
          <div class="field"><label for="visible-cover">Cover Letter</label><input id="visible-cover" name="cover_letter" type="file" /></div>
        </div>
      </form>
      `
    );
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(namesOf(loaded.window.document.getElementById("hidden-cv"))).toEqual([]);
      expect(fileNamesById(loaded.window, "visible-cv")).toEqual(["acme_cv.pdf"]);
      expect(fileNamesById(loaded.window, "visible-cover")).toEqual(["acme_cover.pdf"]);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("distributes leftover documents across two generic upload inputs", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div class="field"><label for="generic-a">Upload file</label><input id="generic-a" name="file" type="file" /></div>
        <div class="field"><label for="generic-b">Upload file</label><input id="generic-b" name="file" type="file" /></div>
      </form>
      `
    );
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(fileNamesById(loaded.window, "generic-a")).toEqual(["acme_cv.pdf"]);
      expect(fileNamesById(loaded.window, "generic-b")).toEqual(["acme_cover.pdf"]);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("attaches all available documents to a real multiple-file Attachments input", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div class="field"><label for="all-docs">Attachments</label><input id="all-docs" name="attachments" type="file" multiple /></div>
      </form>
      `
    );
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(fileNamesById(loaded.window, "all-docs")).toEqual([
        "acme_cv.pdf",
        "acme_cover.pdf",
        "master_urkunde.pdf",
        "job_references.pdf",
        "transcripts.pdf",
        "other_certificates.pdf",
      ]);
      expect(res.attachedCount).toBe(6);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("keeps a Reference Letter field separate from the Cover Letter field", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div class="field"><label for="ref-letter">Reference Letter</label><input id="ref-letter" name="refs" type="file" /></div>
        <div class="field"><label for="cover-letter">Cover Letter</label><input id="cover-letter" name="cover" type="file" /></div>
      </form>
      `
    );
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(fileNamesById(loaded.window, "ref-letter")).toEqual(["job_references.pdf"]);
      expect(fileNamesById(loaded.window, "cover-letter")).toEqual(["acme_cover.pdf"]);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("adds a second upload input for the cover letter only when a nearby Add button exists", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div data-automation-id="attachments">
          <div class="field">
            <label for="only-cv">Resume/CV</label>
            <input id="only-cv" name="resume" type="file" />
          </div>
          <button type="button" data-automation-id="add-button" id="add-upload">Add</button>
        </div>
        <div class="field">
          <label for="pre-photo">Profile Photo</label>
          <input id="pre-photo" name="photo" type="file" accept="image/*" />
        </div>
      </form>
      `
    );
    try {
      const doc = loaded.window.document;
      let clicked = 0;
      doc.getElementById("add-upload").addEventListener("click", () => {
        clicked += 1;
        const wrapper = doc.createElement("div");
        wrapper.className = "field";
        wrapper.innerHTML = `<label for="new-upload">Upload file</label><input id="new-upload" name="file" type="file" />`;
        doc.querySelector("[data-automation-id='attachments']").appendChild(wrapper);
      });
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(clicked).toBe(1);
      expect(fileNamesById(loaded.window, "only-cv")).toEqual(["acme_cv.pdf"]);
      expect(fileNamesById(loaded.window, "pre-photo")).toEqual([]);
      expect(fileNamesById(loaded.window, "new-upload")).toEqual(["acme_cover.pdf"]);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("does not click an unrelated Add button in another form section", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div data-automation-id="attachments">
          <div class="field">
            <label for="solo-cv">Resume/CV</label>
            <input id="solo-cv" name="resume" type="file" />
          </div>
        </div>
        <div id="education-section">
          <label>Education</label>
          <input id="school" name="school" type="text" />
          <button type="button" id="add-education">Add</button>
        </div>
      </form>
      `
    );
    try {
      let clicked = 0;
      loaded.window.document.getElementById("add-education").addEventListener("click", () => {
        clicked += 1;
      });
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(clicked).toBe(0);
      expect(fileNamesById(loaded.window, "solo-cv")).toEqual(["acme_cv.pdf"]);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("applies an AI attach_document resolution even when the AI returns an empty value", async () => {
    let aiFieldId = "";
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div class="field"><label for="question">Why do you want this role?</label><input id="question" name="question" type="text" required /></div>
        <input id="ai-file-a" name="file" type="file" data-sarathi-field-id="ai_file_attach" />
      </form>
      `,
      {
        messageHandler: (msg: any) => {
          if (msg.action !== "ai_form_autofill") return undefined;
          aiFieldId = msg.fields?.[0]?.field_id || "";
          return {
            success: true,
            resolutions: [
              { field_id: "ai_file_attach", action: "attach_document", semantic_intent: "cv", value: "" },
            ],
          };
        },
      }
    );
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_ai_auto_fill" });
      expect(res.success).toBe(true);
      expect(aiFieldId).toBeTruthy();
      expect(fileNamesById(loaded.window, "ai-file-a")).toEqual(["acme_cv.pdf"]);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("keeps the DOM label over conflicting AI intent when attaching a file", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div class="field"><label for="q2">Why us?</label><input id="q2" name="q2" type="text" required /></div>
        <div class="field">
          <label for="ai-cv-field">Resume/CV</label>
          <input id="ai-cv-field" name="resume" type="file" data-sarathi-field-id="ai_file_conflict" />
        </div>
        <div class="field">
          <label for="ai-cover-field">Cover Letter</label>
          <input id="ai-cover-field" name="cover" type="file" />
        </div>
      </form>
      `,
      {
        messageHandler: (msg: any) => {
          if (msg.action !== "ai_form_autofill") return undefined;
          return {
            success: true,
            resolutions: [
              { field_id: "ai_file_conflict", action: "attach_document", semantic_intent: "cover", value: "cover" },
            ],
          };
        },
      }
    );
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_ai_auto_fill" });
      expect(res.success).toBe(true);
      expect(fileNamesById(loaded.window, "ai-cv-field")).toEqual(["acme_cv.pdf"]);
      expect(fileNamesById(loaded.window, "ai-cover-field")).toEqual(["acme_cover.pdf"]);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("attaches documents during explicit AI fill when the AI returns no field resolutions", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div class="field"><label for="name-ai">First Name</label><input id="name-ai" name="first_name" type="text" /></div>
        <div class="field"><label for="ai-personio-cv">Lebenslauf</label><input id="ai-personio-cv" name="documents[]" type="file" /></div>
        <div class="field"><label for="ai-personio-cover">Anschreiben</label><input id="ai-personio-cover" name="documents[]" type="file" /></div>
      </form>
      `
    );
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_ai_auto_fill" });
      expect(res.success).toBe(true);
      expect(fileNamesById(loaded.window, "ai-personio-cv")).toEqual(["acme_cv.pdf"]);
      expect(fileNamesById(loaded.window, "ai-personio-cover")).toEqual(["acme_cover.pdf"]);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("finds and attaches files to an input inside an open shadow root", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form id="shadow-form">
        <div id="shadow-host"></div>
      </form>
      `
    );
    try {
      const doc = loaded.window.document;
      const host = doc.getElementById("shadow-host");
      const shadow = host.attachShadow({ mode: "open" });
      shadow.innerHTML = `
        <div class="form-field">
          <div class="field-label"><span>Resume/CV</span></div>
          <div class="file-box"><input id="shadow-input" name="resume" type="file" /></div>
        </div>
      `;
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(namesOf(shadow.getElementById("shadow-input"))).toEqual(["acme_cv.pdf"]);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("leaves photo, portfolio and image-only upload fields empty", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div class="field"><label for="cv-photo-form">Resume/CV</label><input id="cv-photo-form" name="resume" type="file" /></div>
        <div class="field"><label for="cover-photo-form">Cover Letter</label><input id="cover-photo-form" name="cover" type="file" /></div>
        <div class="field"><label for="photo-field">Profile Photo</label><input id="photo-field" name="photo" type="file" accept="image/*" /></div>
        <div class="field"><label for="portfolio-field">Portfolio</label><input id="portfolio-field" name="portfolio" type="file" /></div>
        <div class="field"><label for="image-only">Upload file</label><input id="image-only" name="upload" type="file" accept=".jpg,.jpeg,.png" /></div>
      </form>
      `
    );
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(fileNamesById(loaded.window, "cv-photo-form")).toEqual(["acme_cv.pdf"]);
      expect(fileNamesById(loaded.window, "cover-photo-form")).toEqual(["acme_cover.pdf"]);
      expect(fileNamesById(loaded.window, "photo-field")).toEqual([]);
      expect(fileNamesById(loaded.window, "portfolio-field")).toEqual([]);
      expect(fileNamesById(loaded.window, "image-only")).toEqual([]);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("does not mistake the Transcripts label for an already uploaded transcripts.pdf file", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div class="field"><label for="trans-field">Transcripts</label><input id="trans-field" name="transcript" type="file" /></div>
      </form>
      `
    );
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(fileNamesById(loaded.window, "trans-field")).toEqual(["transcripts.pdf"]);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("does not upload the same Urkunde to both degree and certificates fields", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div class="field"><label for="degree-dup">Hochschulabschluss</label><input id="degree-dup" name="degree" type="file" /></div>
        <div class="field"><label for="certs-dup">Zertifikate</label><input id="certs-dup" name="certificates" type="file" /></div>
      </form>
      `,
      {
        appData: {
          ...APP_DATA,
          extra_documents: {
            master_urkunde: "/api/documents/download/master_urkunde.pdf",
            degree_certificate: "/api/documents/download/master_urkunde.pdf",
          },
        },
      }
    );
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(fileNamesById(loaded.window, "degree-dup")).toEqual(["master_urkunde.pdf"]);
      expect(fileNamesById(loaded.window, "certs-dup")).toEqual([]);
      expect(res.attachedCount).toBe(1);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("deduplicates extra_documents aliases that point to the same PDF", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div class="field"><label for="all-aliases">Attachments</label><input id="all-aliases" name="attachments" type="file" multiple /></div>
      </form>
      `,
      {
        appData: {
          ...APP_DATA,
          cv_path: "",
          cover_path: "",
          extra_documents: {
            master_urkunde: "/api/documents/download/master_urkunde.pdf",
            degree_certificate: "/api/documents/download/master_urkunde.pdf",
            other_certificates: "/api/documents/download/master_urkunde.pdf",
            certifications: "/api/documents/download/master_urkunde.pdf",
          },
        },
      }
    );
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(fileNamesById(loaded.window, "all-aliases")).toEqual(["master_urkunde.pdf"]);
      expect(res.attachedCount).toBe(1);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("does not upload the same CV again after the form re-renders its file input", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div class="field"><label for="rerender-cv">Resume/CV</label><input id="rerender-cv" name="resume" type="file" /></div>
      </form>
      `
    );
    try {
      const first = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(first.success).toBe(true);
      expect(fileNamesById(loaded.window, "rerender-cv")).toEqual(["acme_cv.pdf"]);

      // Simulate React/Vue replacing the hidden input after the upload completes.
      const doc = loaded.window.document;
      const oldInput = doc.getElementById("rerender-cv");
      const field = oldInput.closest(".field");
      field.innerHTML = `<label for="rerender-cv">Resume/CV</label><input id="rerender-cv" name="resume" type="file" />`;

      const second = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(second.attachedCount).toBe(0);
      expect(fileNamesById(loaded.window, "rerender-cv")).toEqual([]);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("does not fire a synthetic drop event that can make a dropzone upload twice", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <form>
        <div class="upload-dropzone">
          <div class="field"><label for="drop-cv">Resume/CV</label><input id="drop-cv" name="resume" type="file" /></div>
        </div>
      </form>
      `
    );
    try {
      const doc = loaded.window.document;
      let changeEvents = 0;
      let dropEvents = 0;
      doc.getElementById("drop-cv").addEventListener("change", () => { changeEvents += 1; });
      doc.querySelector(".upload-dropzone").addEventListener("drop", () => { dropEvents += 1; });

      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(fileNamesById(loaded.window, "drop-cv")).toEqual(["acme_cv.pdf"]);
      expect(changeEvents).toBe(1);
      expect(dropEvents).toBe(0);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("sends the current job title with the application lookup request", async () => {
    const loaded = loadExtension(
      ATS_URL,
      `
      <h1>Senior Data Engineer</h1>
      <form>
        <div class="field"><label for="lookup-cv">Resume/CV</label><input id="lookup-cv" name="resume" type="file" /></div>
      </form>
      `
    );
    try {
      await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      const lookupMessages = loaded.messages.filter((msg: any) => msg.action === "lookup_application");
      expect(lookupMessages.length).toBeGreaterThan(0);
      expect(lookupMessages[0].position).toBe("Senior Data Engineer");
    } finally {
      loaded.dom.window.close();
    }
  });
});
