import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";

const extensionDir = new URL("../../../extension/", import.meta.url);
const formEngineCode = readFileSync(new URL("form_engine.js", extensionDir), "utf8");
const contentCode = readFileSync(new URL("content.js", extensionDir), "utf8");
const manifest = JSON.parse(readFileSync(new URL("manifest.json", extensionDir), "utf8"));

interface LoadedExtension {
  dom: JSDOM;
  window: any;
  messages: any[];
  listeners: any[];
}

interface LoadOptions {
  profile?: any;
  messageHandler?: (msg: any) => any;
  session?: Record<string, string>;
}

const DEFAULT_PROFILE = {
  personal_info: {
    name: "Test User",
    email: "test.user@example.org",
    phone: "+49 159 06377419",
    location: "Teststrasse 1, 12345 Teststadt",
  },
};

function loadExtension(url: string, bodyHtml: string, options: LoadOptions = {}): LoadedExtension {
  const dom = new JSDOM(
    `<!doctype html><html><head><title>Application</title></head><body>${bodyHtml}</body></html>`,
    { url, runScripts: "outside-only", pretendToBeVisual: true }
  );
  const w = dom.window as any;

  // jsdom has no layout. Give visible elements a non-zero box for the form gates.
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

  const messages: any[] = [];
  const listeners: any[] = [];
  const profile = options.profile || DEFAULT_PROFILE;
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
          case "get_learned_fields":
            return { success: true, fields: {} };
          case "lookup_application":
            return { success: false };
          case "ai_form_autofill":
            return { success: true, resolutions: [] };
          case "discover_seed":
            return { success: true, data: { added: false } };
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

  if (options.session) {
    for (const [key, value] of Object.entries(options.session)) {
      w.sessionStorage.setItem(key, value);
    }
  }

  // Chrome injects the content script at document_idle, when the DOM is ready.
  Object.defineProperty(w.document, "readyState", { configurable: true, get: () => "complete" });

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

const AGGREGATOR_URLS = [
  "https://www.linkedin.com/jobs/view/123",
  "https://de.indeed.com/viewjob?jk=123",
  "https://www.xing.com/jobs/123",
  "https://www.stepstone.de/jobs/123",
  "https://www.arbeitsagentur.de/jobsuche/jobdetail/123",
  "https://www.service.bund.de/job/123",
  "https://www.arbeitnow.com/view/backend-123",
  "https://www.freehire.me/jobs/123",
];

const ATS_URL = "https://boards.greenhouse.io/acme/jobs/123";

const APPLICATION_FORM_HTML = `
<form id="apply-form">
  <label for="first_name">First Name *</label>
  <input id="first_name" name="first_name" type="text" required />

  <label for="email">Email *</label>
  <input id="email" name="email" type="email" required />

  <label for="country">Country</label>
  <input id="country" name="country" type="text" />

  <label for="hear">How did you hear about us?</label>
  <input id="hear" name="hear" type="text" />

  <label for="currency">Currency</label>
  <select id="currency" name="currency">
    <option value=""></option>
    <option value="EUR">EUR</option>
    <option value="USD">USD</option>
  </select>

  <label for="favorite_color">What is your favorite color? *</label>
  <input id="favorite_color" name="favorite_color" type="text" required />

  <fieldset>
    <legend>Are you legally authorized to work? *</legend>
    <label><input type="radio" name="work_auth" value="yes" required /> Yes</label>
    <label><input type="radio" name="work_auth" value="no" /> No</label>
  </fieldset>

  <label for="optional_note">Optional note</label>
  <input id="optional_note" name="optional_note" type="text" />

  <label for="attestation">Custom attestation *</label>
  <input id="attestation" name="attestation" type="checkbox" required />

  <label for="resume">Resume</label>
  <input id="resume" name="resume" type="file" />

  <label for="hidden_q">Hidden question *</label>
  <input id="hidden_q" name="hidden_q" type="text" required style="display:none" />

  <label for="disabled_q">Disabled question *</label>
  <input id="disabled_q" name="disabled_q" type="text" required disabled />

  <input id="unlabeled" type="text" required />

  <label for="password">Password *</label>
  <input id="password" name="password" type="password" required />
</form>
`;

describe("extension audit — portal coverage and UI gating", () => {
  it("covers every database portal in the manifest and detects aggregators correctly", () => {
    const databasePortals = ["linkedin", "indeed", "ba", "bund", "xing", "personio", "ashby", "greenhouse", "arbeitnow", "freehire"];
    const patterns: Record<string, string> = {
      linkedin: "https://*.linkedin.com/*",
      indeed: "https://*.indeed.com/*",
      ba: "https://*.arbeitsagentur.de/*",
      bund: "https://*.bund.de/*",
      xing: "https://*.xing.com/*",
      personio: "https://*.jobs.personio.de/*",
      ashby: "https://*.ashbyhq.com/*",
      greenhouse: "https://*.greenhouse.io/*",
      arbeitnow: "https://*.arbeitnow.com/*",
      freehire: "https://*.freehire.me/*",
    };
    const matches: string[] = manifest.content_scripts[0].matches;
    for (const portal of databasePortals) {
      expect(matches).toContain(patterns[portal]);
    }
    expect(matches).toContain("https://*.stepstone.de/*");

    const mod = { exports: {} as any };
    new Function("module", "exports", formEngineCode)(mod, mod.exports);
    const engine = mod.exports;
    const expected: Record<string, string> = {
      linkedin: "https://www.linkedin.com/jobs/view/1",
      indeed: "https://de.indeed.com/viewjob?jk=1",
      xing: "https://www.xing.com/jobs/1",
      stepstone: "https://www.stepstone.de/jobs/1",
      ba: "https://www.arbeitsagentur.de/jobsuche/jobdetail/1",
      bund: "https://www.service.bund.de/job/1",
      arbeitnow: "https://www.arbeitnow.com/view/1",
      freehire: "https://www.freehire.me/jobs/1",
      greenhouse: "https://boards.greenhouse.io/acme/jobs/1",
      personio: "https://acme.jobs.personio.de/job/1",
      ashby: "https://jobs.ashbyhq.com/acme/1",
    };
    for (const [portal, url] of Object.entries(expected)) {
      expect(engine.detectPortal(url)).toBe(portal);
    }
    for (const portal of ["linkedin", "indeed", "xing", "stepstone", "ba", "bund", "arbeitnow", "freehire"]) {
      expect(engine.isAggregator(portal)).toBe(true);
    }
    expect(engine.isAggregator(engine.detectPortal(ATS_URL))).toBe(false);
  });

  it(
    "shows no copilot or fill pill on database job boards and blocks filling there",
    async () => {
      for (const url of AGGREGATOR_URLS) {
        const loaded = loadExtension(
          url,
          `<form><label for="name">First Name</label><input id="name" type="text" /><textarea id="msg" aria-label="Message"></textarea></form>`
        );
        try {
          expect(loaded.window.document.querySelectorAll(".sarathi-copilot-trigger").length).toBe(0);
          expect(loaded.window.document.getElementById("sarathi-floating-pill")).toBeNull();
          const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "full" });
          expect(res.success).toBe(false);
          expect(String(res.error).toLowerCase()).toContain("not an application form");
        } finally {
          loaded.dom.window.close();
        }
      }
    },
    20000
  );
});

describe("extension audit — truthful filling", () => {
  it("rejects placeholder profile names and emails instead of filling them", async () => {
    const loaded = loadExtension(ATS_URL, APPLICATION_FORM_HTML, {
      profile: { personal_info: { name: "Your Name", email: "your.email@example.com" } },
    });
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "full" });
      expect(res.success).toBe(false);
      expect(String(res.error).toLowerCase()).toContain("placeholder");
      const first = loaded.window.document.getElementById("first_name") as HTMLInputElement;
      expect(first.value).toBe("");
      expect(loaded.messages.some((m) => m.action === "ai_form_autofill")).toBe(false);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("fills only profile facts and leaves unknown work auth, country, source and currency blank", async () => {
    const loaded = loadExtension(ATS_URL, APPLICATION_FORM_HTML);
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "full" });
      expect(res.success).toBe(true);
      const doc = loaded.window.document;
      expect((doc.getElementById("first_name") as HTMLInputElement).value).toBe("Test");
      expect((doc.getElementById("email") as HTMLInputElement).value).toBe("test.user@example.org");
      expect((doc.getElementById("country") as HTMLInputElement).value).toBe("");
      expect((doc.getElementById("hear") as HTMLInputElement).value).toBe("");
      expect((doc.getElementById("currency") as HTMLSelectElement).value).toBe("");
      expect((doc.querySelector("input[name='work_auth']:checked") as HTMLInputElement | null)).toBeNull();
      expect((doc.getElementById("optional_note") as HTMLInputElement).value).toBe("");
      expect((doc.getElementById("hidden_q") as HTMLInputElement).value).toBe("");
      expect((doc.getElementById("disabled_q") as HTMLInputElement).value).toBe("");
    } finally {
      loaded.dom.window.close();
    }
  });

  it("sends only required, labeled fields to AI, groups radios once, and skips files and optional fields", async () => {
    let aiRequest: any = null;
    const loaded = loadExtension(ATS_URL, APPLICATION_FORM_HTML, {
      messageHandler: (msg) => {
        if (msg.action !== "ai_form_autofill") return undefined;
        aiRequest = msg;
        const first = msg.fields[0];
        return {
          success: true,
          resolutions: first ? [{ field_id: first.field_id, action: "set_value", value: "Blue" }] : [],
        };
      },
    });
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "full" });
      expect(res.aiAttempted).toBe(true);
      expect(res.aiError).toBe("");
      expect(aiRequest).not.toBeNull();
      const fields: any[] = aiRequest.fields;
      expect(fields.every((f) => f.required === true)).toBe(true);
      expect(fields.some((f) => String(f.label).includes("favorite color"))).toBe(true);
      expect(fields.filter((f) => f.type === "radio").length).toBe(1);
      const radioField = fields.find((f) => f.type === "radio");
      expect(radioField.options).toEqual(expect.arrayContaining(["Yes", "No"]));
      expect(fields.some((f) => f.type === "file")).toBe(false);
      expect(fields.some((f) => f.type === "password")).toBe(false);
      expect(fields.some((f) => f.id === "optional_note")).toBe(false);
      expect(fields.some((f) => f.id === "hidden_q")).toBe(false);
      expect(fields.some((f) => f.id === "disabled_q")).toBe(false);
      expect(fields.some((f) => f.id === "unlabeled")).toBe(false);
      expect(fields.length).toBeLessThanOrEqual(12);
      expect((loaded.window.document.getElementById("favorite_color") as HTMLInputElement).value).toBe("Blue");
      expect(res.aiFilledCount).toBe(1);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("keeps AI errors visible and returns the provider message", async () => {
    let aiRequest: any = null;
    const loaded = loadExtension(ATS_URL, APPLICATION_FORM_HTML, {
      messageHandler: (msg) => {
        if (msg.action !== "ai_form_autofill") return undefined;
        aiRequest = msg;
        return {
          success: false,
          error: "All AI Router providers failed. Errors: No AI provider configured. Add a Gemini API key in Profile → AI Keys.",
        };
      },
    });
    try {
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "full" });
      expect(aiRequest).not.toBeNull();
      expect(res.aiAttempted).toBe(true);
      expect(String(res.aiError)).toContain("No AI provider configured");
      const toast = loaded.window.document.getElementById("sarathi-toast");
      expect(toast).not.toBeNull();
      expect(toast.textContent).toContain("No AI provider configured");
      expect(toast.className).toBe("warning");
    } finally {
      loaded.dom.window.close();
    }
  });

  it("sorts required fields first and caps explicit AI fills at 35 fields", async () => {
    const inputs = Array.from({ length: 40 }, (_, i) => {
      const req = i === 39 ? "required" : "";
      return `<label for="q_${i}">Question ${i}${i === 39 ? " *" : ""}</label><input id="q_${i}" name="q_${i}" type="text" ${req} />`;
    }).join("");
    let aiRequest: any = null;
    const loaded = loadExtension(ATS_URL, `<form>${inputs}</form>`, {
      messageHandler: (msg) => {
        if (msg.action !== "ai_form_autofill") return undefined;
        aiRequest = msg;
        return { success: true, resolutions: [] };
      },
    });
    try {
      await trigger(loaded.listeners, { action: "trigger_ai_auto_fill" });
      expect(aiRequest).not.toBeNull();
      expect(aiRequest.fields.length).toBe(35);
      expect(aiRequest.fields[0].id).toBe("q_39");
      expect(aiRequest.fields[0].required).toBe(true);
    } finally {
      loaded.dom.window.close();
    }
  });
});

async function waitFor(condition: () => boolean, timeoutMs = 3500): Promise<void> {
  const start = Date.now();
  while (!condition()) {
    if (Date.now() - start > timeoutMs) throw new Error("Timed out waiting for condition");
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

const MARK_FORM_HTML = `
<form id="apply-form">
  <label for="first_name">First Name *</label>
  <input id="first_name" name="first_name" type="text" required />
  <button type="submit" id="submit-btn">Submit Application</button>
</form>
`;

function markSuccess(appId: number) {
  return {
    success: true,
    data: {
      success: true,
      marked: true,
      reason: "marked_applied",
      application_id: appId,
      previous_status: "Prepared",
      previous_applied_at: "2026-12-20",
      status: "Applied",
      company: "Acme GmbH",
      position: "Backend Engineer",
      job_url: ATS_URL,
    },
  };
}

describe("extension audit — auto-mark Applied after confirmed submit", () => {
  it("marks Applied after submit confirmation and Undo restores Prepared", async () => {
    const markCalls: any[] = [];
    const undoCalls: any[] = [];
    const loaded = loadExtension(ATS_URL, MARK_FORM_HTML, {
      messageHandler: (msg) => {
        if (msg.action === "auto_mark_applied") {
          markCalls.push(msg);
          return markSuccess(11);
        }
        if (msg.action === "undo_auto_applied") {
          undoCalls.push(msg);
          return { success: true, data: { restored: true, status: "Prepared", application_id: 11 } };
        }
        return undefined;
      },
    });
    try {
      const doc = loaded.window.document;
      const form = doc.getElementById("apply-form") as HTMLFormElement;
      form.dispatchEvent(new loaded.window.Event("submit", { bubbles: true, cancelable: true }));
      doc.body.innerHTML = `<main><h1>Thank you for applying!</h1><p>Your application has been submitted.</p></main>`;
      await waitFor(() => markCalls.length === 1);
      expect(markCalls[0].action).toBe("auto_mark_applied");
      expect(markCalls[0].job_url).toBe(ATS_URL);
      expect(markCalls[0].company.toLowerCase()).toContain("acme");

      const toast = doc.getElementById("sarathi-toast");
      expect(toast).not.toBeNull();
      expect(toast!.textContent).toContain("Marked as Applied");
      const undoBtn = doc.getElementById("sarathi-toast-undo") as HTMLButtonElement;
      expect(undoBtn).not.toBeNull();
      undoBtn.click();
      await waitFor(() => undoCalls.length === 1);
      expect(undoCalls[0].application_id).toBe(11);
      expect(undoCalls[0].previous_status).toBe("Prepared");
      expect(undoCalls[0].previous_applied_at).toBe("2026-12-20");
      await waitFor(() => (doc.getElementById("sarathi-toast")?.textContent || "").includes("Status restored to Prepared"));
    } finally {
      loaded.dom.window.close();
    }
  });

  it("does not mark Applied on auto-fill or static thank-you text without a real submit", async () => {
    const loaded = loadExtension(ATS_URL, `<p>Thank you for applying!</p>${MARK_FORM_HTML}`);
    try {
      await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "full" });
      await sleep(900);
      expect(loaded.messages.some((m) => m.action === "auto_mark_applied")).toBe(false);
      const doc = loaded.window.document;
      (doc.getElementById("apply-form") as HTMLFormElement).addEventListener("submit", (e: Event) => e.preventDefault());
      (doc.getElementById("submit-btn") as HTMLButtonElement).click();
      await sleep(1000);
      expect(loaded.messages.some((m) => m.action === "auto_mark_applied")).toBe(false);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("marks Applied on SPA URL confirmation and sends the original form URL", async () => {
    const formUrl = "https://boards.greenhouse.io/acme/jobs/123/apply";
    const markCalls: any[] = [];
    const loaded = loadExtension(formUrl, MARK_FORM_HTML, {
      messageHandler: (msg) => {
        if (msg.action === "auto_mark_applied") {
          markCalls.push(msg);
          return markSuccess(12);
        }
        return undefined;
      },
    });
    try {
      const doc = loaded.window.document;
      const form = doc.getElementById("apply-form") as HTMLFormElement;
      form.dispatchEvent(new loaded.window.Event("submit", { bubbles: true, cancelable: true }));
      loaded.window.history.pushState({}, "", "/acme/jobs/123/thank-you");
      await waitFor(() => markCalls.length === 1, 4000);
      expect(markCalls[0].job_url).toBe(formUrl);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("restores a pending submit after a full page load on the confirmation page", async () => {
    const formUrl = "https://boards.greenhouse.io/acme/jobs/123/apply";
    const markCalls: any[] = [];
    const pending = {
      ts: Date.now(),
      submitUrl: formUrl,
      referrer: "",
      company: "acme",
      pageTitle: "Application",
      baselineUrlMatch: false,
      baselineTextSignals: [],
    };
    const loaded = loadExtension(
      "https://boards.greenhouse.io/acme/jobs/123/thanks",
      `<main><h1>Application submitted</h1></main>`,
      {
        session: { sarathi_pending_submission: JSON.stringify(pending) },
        messageHandler: (msg) => {
          if (msg.action === "auto_mark_applied") {
            markCalls.push(msg);
            return markSuccess(13);
          }
          return undefined;
        },
      }
    );
    try {
      await waitFor(() => markCalls.length === 1, 4000);
      expect(markCalls[0].job_url).toBe(formUrl);
      expect(loaded.window.sessionStorage.getItem("sarathi_pending_submission")).toBeNull();
    } finally {
      loaded.dom.window.close();
    }
  });

  it("marks after clicking Submit and accepts a German confirmation", async () => {
    const markCalls: any[] = [];
    const loaded = loadExtension(ATS_URL, MARK_FORM_HTML, {
      messageHandler: (msg) => {
        if (msg.action === "auto_mark_applied") {
          markCalls.push(msg);
          return markSuccess(14);
        }
        return undefined;
      },
    });
    try {
      const doc = loaded.window.document;
      const form = doc.getElementById("apply-form") as HTMLFormElement;
      form.addEventListener("submit", (e: Event) => e.preventDefault());
      (doc.getElementById("submit-btn") as HTMLButtonElement).click();
      doc.body.innerHTML = `<main><h1>Vielen Dank für Ihre Bewerbung!</h1><p>Ihre Bewerbung wurde erfolgreich eingegangen.</p></main>`;
      await waitFor(() => markCalls.length === 1);
      expect(markCalls[0].action).toBe("auto_mark_applied");
    } finally {
      loaded.dom.window.close();
    }
  });

  it("shows a warning and no Undo when a later CRM stage is kept", async () => {
    const loaded = loadExtension(ATS_URL, MARK_FORM_HTML, {
      messageHandler: (msg) => {
        if (msg.action === "auto_mark_applied") {
          return {
            success: true,
            data: { success: true, marked: false, reason: "status_kept", status: "Interviewed", application_id: 15 },
          };
        }
        return undefined;
      },
    });
    try {
      const doc = loaded.window.document;
      (doc.getElementById("apply-form") as HTMLFormElement).dispatchEvent(
        new loaded.window.Event("submit", { bubbles: true, cancelable: true })
      );
      doc.body.innerHTML = `<main><p>Application submitted successfully.</p></main>`;
      await waitFor(() => (doc.getElementById("sarathi-toast")?.textContent || "").includes("Interviewed"));
      expect(doc.getElementById("sarathi-toast")!.className).toBe("info");
      expect(doc.getElementById("sarathi-toast-undo")).toBeNull();
    } finally {
      loaded.dom.window.close();
    }
  });

  it("shows the server error when marking Applied fails", async () => {
    const loaded = loadExtension(ATS_URL, MARK_FORM_HTML, {
      messageHandler: (msg) => {
        if (msg.action === "auto_mark_applied") {
          return { success: false, error: "Authentication required. Please sign in to Sarathi." };
        }
        return undefined;
      },
    });
    try {
      const doc = loaded.window.document;
      (doc.getElementById("apply-form") as HTMLFormElement).dispatchEvent(
        new loaded.window.Event("submit", { bubbles: true, cancelable: true })
      );
      doc.body.innerHTML = `<main><p>Your application has been received.</p></main>`;
      await waitFor(() => (doc.getElementById("sarathi-toast")?.textContent || "").includes("Authentication required"));
      expect(doc.getElementById("sarathi-toast")!.className).toBe("error");
      expect(doc.getElementById("sarathi-toast-undo")).toBeNull();
    } finally {
      loaded.dom.window.close();
    }
  });

  it("ignores job-board pages even when a form submit and thank-you text appear", async () => {
    const loaded = loadExtension("https://www.linkedin.com/jobs/view/123", MARK_FORM_HTML);
    try {
      const doc = loaded.window.document;
      (doc.getElementById("apply-form") as HTMLFormElement).dispatchEvent(
        new loaded.window.Event("submit", { bubbles: true, cancelable: true })
      );
      doc.body.innerHTML = `<main><h1>Thank you for applying!</h1></main>`;
      await sleep(1000);
      expect(loaded.messages.some((m) => m.action === "auto_mark_applied")).toBe(false);
    } finally {
      loaded.dom.window.close();
    }
  });
});
