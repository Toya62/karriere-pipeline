/**
 * @vitest-environment jsdom
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computeProfileCompleteness, mountProfileView, renderProfile } from "./profileView";

describe("profileView", () => {
  let root: HTMLDivElement;

  beforeEach(() => {
    root = document.createElement("div");
    document.body.appendChild(root);
  });

  afterEach(() => {
    root.remove();
    vi.unstubAllGlobals();
  });

  it("renders resume uploader when user has no active profile", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url.includes("/api/profile")) {
          return Promise.resolve({
            ok: true,
            json: async () => ({
              has_profile: false,
              user_id: 0,
              personal_info: { name: "", email: "" },
              education: [],
              experience: [],
              skills: {},
            }),
          });
        }
        return Promise.resolve({
          ok: true,
          json: async () => ({ documents: [] }),
        });
      })
    );

    await mountProfileView(root);

    expect(root.querySelector(".kjc-resume-dropzone-card")).not.toBeNull();
    expect(root.textContent).toContain("Upload Resume to Build Candidate Profile");
    // Ensure no private Toyanath data leaked
    expect(root.textContent).not.toContain("Bosch Engineering");
    expect(root.textContent).not.toContain("pandeytoya22@gmail.com");
  });

  it("renders candidate profile and side copilot when profile exists", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url.includes("/api/profile")) {
          return Promise.resolve({
            ok: true,
            json: async () => ({
              has_profile: true,
              user_id: 12,
              target_titles: ["Robotics Automation Engineer"],
              archetype: "robotics_embedded",
              personal_info: {
                name: "Maria Garcia",
                email: "maria@example.com",
                location: "Stuttgart, Germany",
                relocation: "Ready to relocate",
              },
              education: [
                {
                  degree: "M.Sc. Mechatronics",
                  university: "University of Stuttgart",
                  graduation_year: "2024",
                  details: "Robotics thesis",
                },
              ],
              experience: [
                {
                  role: "Robotics Engineer",
                  company: "RoboTech AG",
                  period: "2023 - 2024",
                  description: "ROS2 navigation stack development.",
                },
              ],
              skills: {
                Robotics: ["ROS2", "MoveIt"],
                Languages: ["C++", "Python"],
              },
            }),
          });
        }
        return Promise.resolve({
          ok: true,
          json: async () => ({ documents: [] }),
        });
      })
    );

    await mountProfileView(root);

    expect(root.querySelector(".kjc-profile-name")?.textContent).toBe("Maria Garcia");
    expect(root.textContent).toContain("Robotics Automation Engineer");
    expect(root.querySelector(".kjc-copilot-card")).not.toBeNull();
    expect(root.textContent).toContain("Find Matching Opportunities");
    expect(root.textContent).not.toContain("Worldwide");
    expect(root.textContent).toContain("🇩🇪 Germany");
    expect(root.textContent).toContain("🇪🇺 Remote (Germany / EU)");
  });

  it("renders auto-tuned filter rules immediately after resume upload", async () => {
    const container = document.createElement("div");
    const fakeParsedProfile = {
      personal_info: { name: "Maria Civil" },
      education: [],
      experience: [],
      skills: {},
      filter_rules: {
        discipline: "Civil Engineering",
        target_titles: ["Bauingenieur", "Statiker"],
        inclusion_keywords: ["BIM", "AutoCAD"],
        exclusion_keywords: ["Maler", "Gerüstbau"],
        seniority_level: "Junior/Mid",
        min_years_experience: 1,
        max_years_experience: 3,
        summary: "Civil engineer specializing in structural design.",
      },
    };

    renderProfile(container, fakeParsedProfile as any);

    expect(container.textContent).toContain("Civil Engineering");
    expect(container.textContent).toContain("Bauingenieur");
    expect(container.textContent).toContain("Statiker");
    expect(container.textContent).toContain("BIM");
    expect(container.textContent).toContain("AutoCAD");
    expect(container.textContent).toContain("Maler");
    expect(container.textContent).toContain("Gerüstbau");
    expect(container.textContent).toContain("AI Auto-Tuned from Resume");
  });

  it("computes profile completeness from real sections instead of a fixed 100%", () => {
    expect(computeProfileCompleteness(null)).toMatchObject({ percent: 0, completed: 0, total: 6, isComplete: false });
    expect(computeProfileCompleteness(null).missing).toContain("work experience");

    const partial = computeProfileCompleteness({
      personal_info: { email: "maria@example.com" },
      education: [{ degree: "M.Sc." }],
      skills: { Robotics: [], Languages: ["C++"] },
      filter_rules: { discipline: "General Engineering", target_titles: [], inclusion_keywords: [] },
    });
    expect(partial.completed).toBe(3);
    expect(partial.percent).toBe(50);
    expect(partial.missing).toEqual(["work experience", "projects", "matching rules"]);

    const complete = computeProfileCompleteness({
      personal_info: { name: "Maria Garcia" },
      education: [{ degree: "M.Sc." }],
      experience: [{ role: "Engineer" }],
      skills: { Robotics: ["ROS2"] },
      projects: [{ name: "Rover" }],
      filter_rules: { discipline: "Robotics", target_titles: ["Robotics Engineer"], inclusion_keywords: [] },
    });
    expect(complete).toMatchObject({ percent: 100, isComplete: true });
    expect(complete.missing).toEqual([]);
  });

  it("renders a tabbed workspace and keeps all panels mounted", () => {
    const container = document.createElement("div");
    const profile = {
      has_profile: true,
      target_titles: ["Robotics Engineer"],
      personal_info: { name: "Maria Garcia", email: "maria@example.com", location: "Stuttgart", relocation: "Ready to relocate" },
      education: [],
      experience: [{ role: "Robotics Engineer", company: "RoboTech", period: "2024", description: "Built ROS2 stacks." }],
      skills: { Robotics: ["ROS2"] },
      projects: [],
      filter_rules: {
        discipline: "Robotics",
        target_titles: ["Robotics Engineer"],
        inclusion_keywords: ["ROS2"],
        exclusion_keywords: [],
      },
      integrity_status: "Verified profile facts",
    };

    renderProfile(container, profile as any);

    const tabs = container.querySelectorAll<HTMLButtonElement>(".kjc-profile-tab");
    expect(tabs.length).toBe(3);
    expect(container.querySelectorAll(".kjc-profile-panel").length).toBe(3);

    const profilePanel = container.querySelector<HTMLElement>("#kjc-profile-panel-profile")!;
    const matchingPanel = container.querySelector<HTMLElement>("#kjc-profile-panel-matching")!;
    const aiPanel = container.querySelector<HTMLElement>("#kjc-profile-panel-ai")!;
    expect(profilePanel.hidden).toBe(false);
    expect(matchingPanel.hidden).toBe(true);
    expect(aiPanel.hidden).toBe(true);

    // Every widget is mounted even while its tab is hidden.
    expect(matchingPanel.querySelector("#kjc-copilot-slot .kjc-copilot-card")).not.toBeNull();
    expect(matchingPanel.querySelector("#kjc-filter-rules-slot .kjc-filter-rules-section")).not.toBeNull();
    expect(aiPanel.querySelector("#kjc-ai-keys-slot .kjc-ai-keys-card")).not.toBeNull();
    expect(aiPanel.querySelector("#kjc-docs-list")).not.toBeNull();

    tabs[1].click();
    expect(matchingPanel.hidden).toBe(false);
    expect(profilePanel.hidden).toBe(true);
    expect(tabs[1].getAttribute("aria-selected")).toBe("true");
    expect(tabs[1].tabIndex).toBe(0);

    tabs[2].click();
    expect(aiPanel.hidden).toBe(false);
    expect(matchingPanel.hidden).toBe(true);
  });

  it("shows the real completeness meter and an honest scraper link instead of the removed cron form", () => {
    const container = document.createElement("div");
    renderProfile(container, {
      has_profile: true,
      target_titles: ["Robotics Engineer"],
      personal_info: { name: "Maria Garcia", email: "maria@example.com", location: "Stuttgart, Germany" },
      education: [],
      experience: [],
      skills: {},
      projects: [],
    } as any);

    expect(container.querySelector(".kjc-profile-meter-top")?.textContent).toContain("17%");
    expect(container.querySelector(".kjc-meter-fill")?.getAttribute("style")).toContain("width: 17%");
    expect(container.textContent).not.toContain("Configure Scraper & Cron Schedule");
    expect(container.querySelector("#kjc-open-scraper-from-profile")?.textContent).toContain("Open Job Scraper");
    expect(container.textContent).toContain("07:00 UTC");
  });
});
