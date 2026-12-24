"""
src/generators/application.py - ATS-Tailored Application Generator

Generates deeply tailored CV and Cover Letter LaTeX files for a specific job,
using the full job description for ATS keyword optimization.

Pipeline:
  1. Ingest full job description + company + position
  2. Select optimal Golden LaTeX template archetype
  3. Feed everything to Gemini with AGENTS.md rules + template
  4. Write .tex files + .meta.json to applications/YYYY-MM-DD/
  5. Optionally compile to PDF via Tectonic
"""

import os
import re
import json
import glob
import subprocess
import shutil
from datetime import datetime
from src.core.logger import get_logger
import src.config as config
from src.generators.cv_template import (
    ARCHETYPE_HEADLINES,
    _escape_latex as _escape_latex_text,
    clean_job_title_for_headline,
    deslop_latex_text,
    ensure_ats_tex_guard,
    ensure_cv_headline,
    find_cover_slop_issues,
    inject_contact_links,
    inject_pdf_metadata,
    normalize_cv_dates,
    resolve_cv_headline,
)

logger = get_logger("application_generator")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
TEMPLATES_DIR = os.path.abspath(os.environ.get("KARRIERE_TEMPLATES_DIR", "templates"))
AGENTS_MD_PATH = os.path.abspath("AGENTS.md")
APPLICATIONS_DIR = os.path.abspath("applications")

# Template archetype mapping: keyword clusters → template file
TEMPLATE_ARCHETYPES = {
    "backend_platform": {
        "cv": "cv_template_backend.tex",
        "keywords": [
            "backend", "api", "rest", "graphql", "fastapi", "flask", "microservice",
            "web developer", "python developer", "fullstack", "full-stack", "full stack",
            "django", "sql", "postgresql", "database", "server", "saas", "platform",
            "applied ai", "ml engineer", "data scientist", "nlp", "machine learning",
            "research software", "wissenschaftlich", "forschung"
        ]
    },
    "data_engineering": {
        "cv": "cv_template_data.tex",
        "keywords": [
            "data engineer", "etl", "elt", "pipeline", "kafka", "flink", "pyflink",
            "stream processing", "data platform", "data warehouse", "spark", "airflow",
            "dbt", "snowflake", "data lake", "batch processing", "real-time",
            "datenbank", "daten", "analytics engineer"
        ]
    },
    "cpp_integration": {
        "cv": "cv_template_cpp.tex",
        "keywords": [
            "c++", "c/c++", "embedded", "automotive", "ecu", "can bus", "ros",
            "qt", "cmake", "firmware", "steuerung", "sps", "plc", "rtos",
            "maschinensteuerung", "hardwarenah", "raspberry", "linux system",
            "testsystem", "prüfsystem", "optisch", "messtechnik", "diagnose",
            "diagnostic", "vehicle", "fahrzeug"
        ]
    },
    "devsecops": {
        "cv": "cv_template_devsecops.tex",
        "keywords": [
            "devops", "devsecops", "cloud engineer", "site reliability", "sre",
            "kubernetes", "k8s", "terraform", "ansible", "infrastructure",
            "platform engineer", "ci/cd", "jenkins", "gitlab", "github actions",
            "docker", "container", "aws", "azure", "gcp", "linux admin",
            "system administrator", "netzwerk", "security engineer", "it security",
            "soc analyst", "penetration", "pentest", "firewall", "monitoring",
            "observability", "prometheus", "grafana", "splunk", "siem"
        ]
    }
}


def _slugify(text: str, max_len: int = 35) -> str:
    """Convert text to a filesystem-safe slug, stripped of company/gender noise."""
    if not text:
        return "unknown"
    s = text.lower().strip()
    s = re.sub(r'\s*\(?\s*(?:m/w/d|w/m/d|f/m/d|d/m/w|m/f/d|all genders?|gn)\s*\)?\s*', ' ', s, flags=re.IGNORECASE)
    s = re.sub(r'\b(?:gmbh|ag|se|co\.?\s*kg|inc|corp|ltd)\b', '', s)
    slug = re.sub(r'[^a-z0-9]+', '-', s).strip('-')
    return slug[:max_len].rstrip('-') if slug else "unknown"


from src.generators.language import detect_language as _detect_language


def _select_template_archetype(title: str, description: str) -> str:
    """Select the best CV template archetype based on job content."""
    combined = f"{title} {description}".lower()
    scores = {}
    for archetype, arch_cfg in TEMPLATE_ARCHETYPES.items():
        score = sum(1 for kw in arch_cfg["keywords"] if kw in combined)
        scores[archetype] = score

    # Guard: strictly require C/C++ or embedded anchors for cpp_integration
    if not re.search(r'\b(c\+\+|c/c\+\+|embedded|cmake|qt|can bus|socketcan|ecu)\b', combined):
        scores["cpp_integration"] = 0

    best = max(scores, key=scores.get)
    if scores[best] == 0:
        best = "backend_platform"  # Safe default
    logger.info(f"  Template archetype selected: {best} (scores: {scores})")
    return best


def _load_template(
    filename: str,
    candidate_dict: dict | None = None,
    user_id: int = 1,
    language: str = "de",
    headline: str | None = None,
) -> str:
    """Load a LaTeX template and inject user data.

    Non-admin tenant users (user_id > 1) always load generic templates from
    templates_example/ (unless KARRIERE_TEMPLATES_DIR is explicitly set) so
    the admin's private templates/ never leak into other users' CVs.
    When ``headline`` is given it becomes the target-role headline; otherwise
    the candidate headline or archetype headline is used as before.
    """
    env_templates_dir = os.environ.get("KARRIERE_TEMPLATES_DIR")
    if env_templates_dir:
        template_dir = os.path.abspath(env_templates_dir)
    elif user_id > 1 and os.path.exists("templates_example"):
        template_dir = os.path.abspath("templates_example")
    else:
        template_dir = os.path.abspath(TEMPLATES_DIR)
        if not os.path.exists(template_dir) and os.path.exists("templates_example"):
            template_dir = os.path.abspath("templates_example")
    path = os.path.join(template_dir, filename)
    if not os.path.exists(path):
        fallback_path = os.path.join(os.path.abspath("templates_example"), filename)
        if os.path.exists(fallback_path):
            path = fallback_path
        else:
            raise FileNotFoundError(f"Template not found: {path}")
    with open(path, 'r', encoding='utf-8') as f:
        content = f.read()

    # A private server templates/ directory can drift from the ATS section order.
    # Refuse to generate from an out-of-date private template: fall back to the
    # shipped example and log loudly instead of silently producing a weak CV.
    if (
        filename.startswith("cv_")
        and os.path.basename(template_dir) == "templates"
        and not all(
            marker in content for marker in ("Profil", "Technische Kenntnisse", "Berufserfahrung")
        )
    ):
        fallback_path = os.path.join(os.path.abspath("templates_example"), filename)
        if os.path.exists(fallback_path):
            logger.warning(
                f"  Private template {path} does not match the ATS section order; "
                f"using templates_example/{filename} instead."
            )
            with open(fallback_path, 'r', encoding='utf-8') as f:
                content = f.read()

    p_info = candidate_dict.get("personal_info", {}) if isinstance(candidate_dict, dict) else {}
    if user_id > 1:
        name = str(p_info.get("name") or "")
        phone = str(p_info.get("phone") or "")
        email = str(p_info.get("email") or "")
        loc = str(p_info.get("location") or "")
        linkedin = str(p_info.get("linkedin_url") or "")
        github = str(p_info.get("github_url") or "")
        dob = str(p_info.get("dob") or p_info.get("birthday") or "")
    else:
        name = str(p_info.get("name") or config.PERSONAL_NAME or "")
        phone = str(p_info.get("phone") or config.PERSONAL_PHONE or "")
        email = str(p_info.get("email") or config.PERSONAL_EMAIL or "")
        loc = str(p_info.get("location") or config.PERSONAL_LOCATION or "")
        linkedin = str(p_info.get("linkedin_url") or getattr(config, 'LINKEDIN_URL', '') or "")
        github = str(p_info.get("github_url") or getattr(config, 'GITHUB_URL', '') or "")
        dob = str(p_info.get("dob") or p_info.get("birthday") or getattr(config, "PERSONAL_DOB", "") or "")

    if dob:
        dob_line = f"\\quad|\\quad Born {dob}" if language == "en" else f"\\quad|\\quad Geb. {dob}"
    else:
        dob_line = ""

    # Inject user variables (plain-text fields are LaTeX-escaped first so a
    # name or address containing %, $, \ or braces cannot break or inject TeX)
    content = content.replace('{{USER_NAME}}', _escape_latex_text(name))
    content = content.replace('{{USER_PHONE}}', _escape_latex_text(phone))
    content = content.replace('{{USER_EMAIL}}', _escape_latex_text(email))
    content = content.replace('{{USER_DOB_LINE}}', dob_line)
    content = content.replace('{{USER_DOB}}', _escape_latex_text(dob))

    # Simple logic to split location for LaTeX templates (e.g. Street, Zip City)
    parts = loc.split(',', 1)
    if len(parts) == 2:
        content = content.replace('{{USER_STREET}}', _escape_latex_text(parts[0].strip()))
        content = content.replace('{{USER_ZIP_CITY}}', _escape_latex_text(parts[1].strip()))
    else:
        content = content.replace('{{USER_STREET}}', _escape_latex_text(loc))
        content = content.replace('{{USER_ZIP_CITY}}', '')

    if headline is None:
        headline = str(p_info.get("headline") or ARCHETYPE_HEADLINES.get(filename, "Software Engineer"))
    content = content.replace('{{USER_HEADLINE}}', _escape_latex_text(headline))
    content = inject_contact_links(content, linkedin, github)
    doc_kind = "Cover Letter" if filename.startswith("cl_") else "CV"
    if language == "de":
        doc_kind = "Anschreiben" if filename.startswith("cl_") else "Lebenslauf"
    content = inject_pdf_metadata(content, name, f"{name} - {doc_kind}" if name else doc_kind)
    content = ensure_ats_tex_guard(content)

    # If document language is English, translate template boilerplate sections
    if language == "en":
        content = (
            content.replace(r"\section{Profil}", r"\section{Professional Summary}")
            .replace(r"\section{Berufserfahrung}", r"\section{Work Experience}")
            .replace(r"\section{Ausgewählte Projekte}", r"\section{Selected Projects}")
            .replace(r"\section{Ausbildung}", r"\section{Education}")
            .replace(r"\section{Technische Kenntnisse \& Sprachen}", r"\section{Technical Skills}")
            .replace(r"\section{Technische Kenntnisse}", r"\section{Technical Skills}")
            .replace(r"\section{Zertifizierungen}", r"\section{Certifications}")
            .replace(r"\section{Sprachen}", r"\section{Languages}")
            .replace("Englisch: C1 (Fließend) | Deutsch: B2 (aktiv in Entwicklung)",
                     "English: C1 (Fluent) | German: B2 (Active Development)")
            .replace("heute", "Present")
            .replace("Deutschland", "Germany")
            .replace("Masterarbeit", "Master's Thesis")
            .replace("Vertiefungsfächer", "Key Coursework")
            .replace("Fließend", "Fluent")
            .replace("aktiv in Entwicklung", "Active Development")
            .replace("Muttersprache", "Native")
        )

    # One consistent date format everywhere in CVs: localised short Month Year.
    # Cover letters keep their own letter date (e.g. "Dezember 2026").
    if filename.startswith("cv_"):
        content = normalize_cv_dates(content, language)

    return content


def _load_agents_md() -> str:
    """Load AGENTS.md rules."""
    if not os.path.exists(AGENTS_MD_PATH):
        return ""
    with open(AGENTS_MD_PATH, 'r', encoding='utf-8') as f:
        return f.read()


def _build_generation_prompt(
    company: str,
    position: str,
    description: str,
    cv_template: str,
    cl_template: str,
    language: str,
    agents_rules: str,
    candidate_profile: str,
    user_id: int = 1,
    headline: str | None = None,
) -> str:
    """Build the deep ATS-tailored generation prompt for Gemini."""

    today_str = datetime.now().strftime("%d. %B %Y") if language == "de" else datetime.now().strftime("%d %B %Y")
    if headline is None:
        headline = clean_job_title_for_headline(position)
    headline_instruction = headline or "the template archetype headline"

    if language == "en":
        lang_contract = """=== CRITICAL LANGUAGE CONTRACT (DOCUMENT LANGUAGE: ENGLISH) ===
- The target job posting is in English. BOTH generated LaTeX documents (Tailored CV and Cover Letter) MUST be 100% in English.
- Every section heading in the CV MUST be translated to English:
  * Use `\\section{Professional Summary}` (NEVER `\\section{Profil}`)
  * Use `\\section{Work Experience}` (NEVER `\\section{Berufserfahrung}`)
  * Use `\\section{Selected Projects}` (NEVER `\\section{Ausgewählte Projekte}`)
  * Use `\\section{Education}` (NEVER `\\section{Ausbildung}`)
  * Use `\\section{Technical Skills}` (NEVER `\\section{Technische Kenntnisse}`)
  * Use `\\section{Certifications}` and `\\section{Languages}` as separate sections
- All bullet points, summary descriptions, project descriptions, coursework highlights, degree labels, dates/months, and locations MUST be in fluent English (e.g., 'Germany' instead of 'Deutschland', 'Oct 2025 -- Sep 2026', 'Research Assistant', 'Working Student'). Use one date format everywhere: localised short Month Year, e.g. 'Jan 2020 -- Mar 2023'. Never use 01.2020, 2019-01, January '19 or 01/2019.
- For language proficiencies: use `English: C1 (Fluent) | German: B2 (Active Development)`.
- ABSOLUTELY NO German words, phrases, or German section headers may appear in the English documents."""
    else:
        lang_contract = """=== LANGUAGE CONTRACT (DOCUMENT LANGUAGE: GERMAN) ===
- Both CV and Cover Letter must be written in professional German.
- Keep standard German section headings: Profil, Technische Kenntnisse, Berufserfahrung, Ausgewählte Projekte, Ausbildung, Zertifizierungen, Sprachen.
- For language proficiencies: use `Englisch: C1 (Fließend) | Deutsch: B2 (aktiv in Entwicklung)`.
- Use one date format everywhere: localised short Month Year, e.g. 'Jan 2020 -- Mär 2023'. Never use 01.2020, 2019-01, January '19 or 01/2019."""

    if user_id > 1:
        step2_experience = """  - **Work Experience Depth & Bullets (EXPAND on Page 1 - MANDATORY)**:
    * Include all verified roles from the Candidate Profile on PAGE 1 with substantive bullet points.
    * Provide 2 to 3 substantive bullet points per role, highlighting achievements relevant to the target job.
    * Format each bullet with a bold keyword prefix (e.g. `\\item \\textbf{Skill}: ...`).
    * NEVER insert `\\newpage` or `\\clearpage` inside or between work experiences!
  - **Page Break Contract**: Put `\\clearpage` immediately after the work experience section and directly BEFORE `\\section{Ausgewählte Projekte}` (or `Selected Projects`).
  - **Page 2 Content**:
    * **Project Selection**: Highlight key projects matching the job's domain from the candidate profile (with clickable links). Provide a substantive 2-3 line description per project.
    * **Education & Coursework**: Degrees, institutions, and coursework MUST come strictly from the verified Candidate Profile. Never invent unverified institutions or degrees.
    * **Certifications and Languages**: Separate sections with those exact headings, from the Candidate Profile. Omit Certifications only when the profile has none.
  - **Page Budget**: Ensure the CV fills strictly 2 pages. Page 1 = Header + Headline + Profil + Technical Skills + Work Experience; Page 2 = Projects + Education + Certifications + Languages."""
        extra_rules = """- CV: Strictly 2 pages. Page 1 = Header + Headline + Profil + Technical Skills + Work Experience. Page 2 = Projects + Education + Certifications + Languages.
- EXACTLY ONE \\clearpage in CV, placed immediately before \\section{Ausgewählte Projekte} (or Selected Projects).
- Cover Letter: Strictly 1 page."""
    else:
        step2_experience = """  - **Work Experience Depth & Bullets (EXPAND on Page 1 - MANDATORY)**:
    * Include ALL 5 verified roles on PAGE 1: Hochschule Koblenz, Bosch Werkstudent, Bosch Praktikant, RE DEPOSIT Solutions GmbH, CloudSewa. NEVER omit or push roles onto Page 2!
    * MUST provide 13 to 14 total bullet points across all 5 roles:
      - Hochschule Koblenz: exactly 3 substantive bullets (APIs + ETL/Pipelines + CI/CD/QA).
      - Bosch Werkstudent: exactly 3 substantive bullets (C++ DTC diagnostics + MPCFlix Raspberry Pi + Jenkins/Splunk).
      - Bosch Praktikant: exactly 3 substantive bullets (JIRA REST automation + Python UI + Video test box error analysis).
      - RE DEPOSIT Solutions GmbH: exactly 2 substantive bullets (C++/Qt desktop + GNU toolchain/debugging).
      - CloudSewa: exactly 3 substantive bullets (Linux network/firewall/VPN + ELK/Prometheus/Grafana + OWASP pentesting).
    * Never reduce any role to only 1 bullet point! This ensures Page 1 fills 92-95% naturally without any empty bottom void.
    * Format each bullet with a bold keyword prefix (e.g. `\\item \\textbf{API-Integration \\& Backend}: ...`).
    * NEVER insert `\\newpage` or `\\clearpage` inside or between work experiences!
  - **Page Break Contract**: Put `\\clearpage` immediately after the 5th role (CloudSewa) and directly BEFORE `\\section{Ausgewählte Projekte}` (or `Selected Projects`).
  - **Page 2 Content**:
    * **Project Selection**: Highlight 3 key projects matching the job's domain from the verified profile (with clickable GitHub links and `\\needspace{3\\baselineskip}` before each project). Provide a substantive 2-3 line description per project.
    * **Education & Coursework**: Degrees MUST use their exact certificate names: `M.Sc. Computer and Systems Engineering` (TU Ilmenau) and `B.Tech Computer Science and Engineering` (Lovely Professional University). Never rename a degree to a different degree title. Include Master thesis title: „Metamorphosis -- A seamless mapping of stream processing pipelines between development and execution frameworks" (PyFlink, Apache Flink). Include Vertiefungsfächer / Coursework Highlights: Software Architectures (1,0), CMake Internals (1,0), Advanced Database Systems (2,0), PyFlink Research (2,0), Software Safety (2,0).
    * **Certifications and Languages**: Separate `Zertifizierungen` / `Certifications` and `Sprachen` / `Languages` sections. Include every active certification from the profile; mark expired ones with the expiry year.
  - **Page Budget**: Ensure the CV fills strictly 2 pages (Page 1 = Header + Headline + Profil + Technical Skills + 5 Roles; Page 2 = Projects + Education + Certifications + Languages). Never 1 page, never 3 pages."""
        extra_rules = """- CV: Strictly 2 pages. Page 1 = Header + Headline + Profil + Technical Skills + all 5 jobs. Page 2 = Projects + Education + Certifications + Languages.
- EXACTLY ONE \\clearpage in CV, placed immediately before \\section{Ausgewählte Projekte} (or Selected Projects).
- Degree names MUST match the certificates exactly, in the CV and in form answers. Never substitute a different degree title.
- Cover Letter: Strictly 1 page."""

    return f"""You create accurate, ATS-readable application documents. Candidate facts may only come from the verified profile below; never infer or invent employers, degrees, dates, achievements, skills, language levels, authorization, availability, or relocation preferences.

=== ABSOLUTE RULES (FROM AGENTS.MD - NEVER VIOLATE) ===
{agents_rules}

    === VERIFIED CANDIDATE PROFILE (ONLY SOURCE OF CANDIDATE FACTS) ===
    {candidate_profile}

    === YOUR TASK ===
Generate TWO complete, compilation-ready LaTeX documents for the following job:

Company: {company}
Position: {position}
Document Language: {"German" if language == "de" else "English"}
Today's Date: {today_str}

{lang_contract}

=== FULL JOB DESCRIPTION (READ EVERY WORD - THIS IS YOUR ATS KEYWORD SOURCE) ===
{description}

=== ATS OPTIMIZATION STRATEGY (CRITICAL FOR INTERVIEW CONVERSION) ===

**Step 1 - ATS Keyword Extraction**: Before writing, extract the Top 10-15 hard skill keywords and
the Top 5 soft skill phrases from the job description above. Use roughly 25-35 distinct relevant posting
terms verbatim in the CV, only where the verified candidate profile supports them. Never add a keyword
the candidate cannot back up. Never use white text, hidden text, keyword lists, tables or icons.

**Step 2 - CV Tailoring & Strict 2-Page Layout Architecture**:
  - **Kurzprofil/Summary (REWRITE)**: Write a 2-3 sentence summary that directly addresses the job's #1 requirement
    using only verified facts from the profile. Mirror relevant JD terminology without claiming unverified experience.
  - **Headline (MANDATORY)**: Directly under the candidate name, use exactly this target-role headline: `{headline_instruction}` (plus 2-3 verified core tools only if they fit the same line). This is the target-role headline only: never change past job titles in work history and never add seniority the candidate does not hold. Strip gender markers like (m/w/d). If the posting title was missing or junk, keep the template archetype headline.
  - **Skills Matrix (REORDER, directly after Profil)**: The Technical Skills section goes immediately after the summary, before work experience. Place the employer's requested tools FIRST in each skill category line.
    Example: If JD says "Kubernetes, Docker, Terraform" → list them first under DevOps & Cloud.
  - **Role Lines (LEFT-ALIGNED)**: Each role is one left-aligned line: `\\textbf{{Company}}, City | \\textit{{Job Title}} | Jan 2020 -- Mar 2023`. NEVER use `\\hfill` for dates or locations; right-aligned dates extract out of order in ATS parsers. Same rule for education and project lines.
  - **No Hyphenation**: Keep `\\hyphenpenalty=10000` and `\\raggedright` in the preamble/body. Hyphenated compounds glue together in PDF text extraction and break keyword matching. Also avoid suspended-hyphen compounds such as `Backend- und API-Entwicklung`; write both words out.
{step2_experience}

**Step 3 - Cover Letter Tailoring ("Bridge & Convince" Architecture)**:
  - **Ban list (strictly forbidden openings)**:
    * `"Mit großem Interesse"`, `"mit großem Interesse"`, `"I am writing to express"`, `"Sehr geehrte Damen und Herren, ich bewerbe mich hiermit"`, `"I would like to apply for"`, `"Hiermit bewerbe ich mich"`. If model emits any, regenerate.
  - **Paragraph 1 (The Technical Hook, mandatory)**:
    * Open directly with one concrete product, pipeline, or engineering problem at {company} tied to a verified achievement from the profile. Vary phrasing naturally per job instead of repeating a fixed sentence template. No preamble, no conversational padding, no "liebes Team".
  - **Paragraph 2-3 (Technical Anchor Evidence)**:
    * Connect verified achievements directly to the JD's technical challenges. Focus on 1-2 major accomplishments based on profile. Use only profile-supported details.
  - **Paragraph 4 (Proactive Gap-Bridging - Zero Apologies)**:
    * When secondary/adjacent tools are mentioned in JD (e.g. Azure vs AWS, Celonis vs Nextflow), frame as foundational mastery enabling rapid onboarding (per AGENTS.md Rule 3).
  - **Close**: Concise, confident closing inviting a technical conversation. State availability or relocation readiness only if present in the verified profile.
  - **Anti-Slop Style (MANDATORY in CV & Cover Letter)**:
    * Write plain, specific engineering prose backed by concrete tools and deliverables.
    * Do NOT use LLM clichés: `leverage`, `seamless` (except inside an exact certificate/thesis title), `streamline`, `delve`, `elevate`, `empower`, `harness`, `cutting-edge`, `robust`, `meticulous`, `dynamic`, `comprehensive`, `passionate`, `thrilled`, `proven track record`, `results-driven`, `detail-oriented`, `team player`, `synergy`, `ever-evolving`, `hit the ground running`.
    * German banned slop: `leidenschaftlich`, `nahtlos`, `ganzheitlich`, `dynamisch`, `zukunftsorientiert`, `Synergien`, `stets bestrebt`, `mit Begeisterung`, `überzeugender Leistungsnachweis`.
    * No prose em-dashes (`—`), no ellipsis glyphs (`…`), no invisible Unicode watermarks, no emojis.
  - **Grammar & Verb Agreement**: Subject-verb agreement must be strictly correct. First-person singular verbs in German end in `-e` or stem, NEVER `-en` (`ich verfolge`, `ich arbeite`, `ich entwickle`, `ich bringe` - NEVER `verfolgen ich`, `bringen ich`, `haben ich`).
  - If a required tool is not in the profile, do not imply experience with it; describe adjacent experience only when verified.
  - **MUST fit on exactly 1 page**.

=== CV TEMPLATE (USE THIS EXACT PREAMBLE, HEADER, AND STRUCTURE) ===
{cv_template}

=== COVER LETTER TEMPLATE (USE THIS EXACT PREAMBLE AND LAYOUT) ===
{cl_template}

=== OUTPUT FORMAT ===
Return EXACTLY this JSON structure (no markdown fences, no extra text):
{{
  "cv_tex": "<COMPLETE LaTeX source code for the tailored CV>",
  "cover_tex": "<COMPLETE LaTeX source code for the tailored Cover Letter>",
  "ats_keywords_used": ["keyword1", "keyword2", "..."],
  "template_archetype": "<backend_platform|data_engineering|cpp_integration|devsecops>",
  "tailoring_summary": "<1-2 sentences describing what was specifically tailored>"
}}

CRITICAL LATEX RULES:
- Escape ALL special characters: \\_ for underscore, \\& for ampersand, \\% for percent, \\# for hash, \\$ for dollar
- NEVER use raw Unicode guillemets (» «) - use „..." or \\glqq ...\\grqq for German quotes
- Use \\usepackage{{fontspec}} (NEVER fontenc T1 or inputenc)
- ALL bullet points MUST be inside \\begin{{itemize}}...\\end{{itemize}} environments
- German ß MUST be preserved (never SS)
- Write "Mit freundlichen Grüßen" (NEVER "GrüSSen")
{extra_rules}
"""


def _call_gemini(prompt: str, user_id: int | None = None) -> dict:
    """Call Gemini API and parse JSON response, with automatic AI Router fallback."""
    from src.ai.matcher import get_gemini_client
    from src.ai.router import PREFERRED_GEMINI_MODELS, user_has_active_byok
    import time

    def _strip_fences(s: str) -> str:
        s = s.strip()
        if s.startswith("```"):
            lines = s.split("\n")
            if lines[-1].strip() == "```":
                lines = lines[1:-1]
            elif lines[0].strip().startswith("```"):
                lines = lines[1:]
            s = "\n".join(lines).strip()
        return s

    def _clean_json_for_latex(s: str) -> str:
        s = _strip_fences(s)
        # 1. Any single unescaped \ followed by b,f,r,t + letter (LaTeX command like \textbf, \today)
        s = re.sub(r"(?<!\\)((?:\\\\)*)\\([bfrt])(?=[a-zA-Z])", r"\1\\\\\2", s)
        # 2. Any single unescaped \ not followed by valid json escape char
        s = re.sub(r"(?<!\\)((?:\\\\)*)\\(?![/\"\\bfnrt]|u[0-9a-fA-F]{4})", r"\1\\\\", s)
        return s

    client = None if user_has_active_byok(user_id) else get_gemini_client()
    # Try models in preference order (centralized in router)
    models_to_try = list(PREFERRED_GEMINI_MODELS)

    last_error = None
    if client:
        for model_name in models_to_try:
            for attempt in range(3):
                try:
                    logger.info(f"  Calling Gemini model: {model_name} (attempt {attempt + 1}/3)")
                    response = client.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config={
                            "temperature": 0.3,
                            "max_output_tokens": 16384,
                        }
                    )

                    raw_text = response.text.strip()
                    stripped = _strip_fences(raw_text)

                    # Attempt 1: Direct JSON parsing on stripped text
                    try:
                        result = json.loads(stripped, strict=False)
                        logger.info(f"  ✓ Gemini response parsed directly from {model_name}")
                        return result
                    except json.JSONDecodeError:
                        pass

                    # Attempt 2: Clean LaTeX backslash escapes
                    cleaned = _clean_json_for_latex(stripped)
                    try:
                        result = json.loads(cleaned, strict=False)
                        logger.info(f"  ✓ Gemini response parsed after LaTeX-escape cleaning from {model_name}")
                        return result
                    except json.JSONDecodeError:
                        pass

                    # Attempt 3: Regex extract JSON object
                    json_match = re.search(r'\{[\s\S]*\}', cleaned)
                    if json_match:
                        try:
                            result = json.loads(json_match.group(), strict=False)
                            logger.info(f"  ✓ Extracted JSON from {model_name} response")
                            return result
                        except json.JSONDecodeError:
                            pass

                    raise json.JSONDecodeError("Could not parse JSON even after cleaning", raw_text, 0)

                except Exception as e:
                    err_str = str(e)
                    logger.warning(f"  Model {model_name} (attempt {attempt + 1}) failed: {e}")
                    last_error = e
                    if "503" in err_str or "UNAVAILABLE" in err_str or "429" in err_str:
                        time.sleep(3 * (attempt + 1))
                        continue
                    else:
                        break

    # Fallback to Universal AI Router (OmniRoute / 9Router / Groq / OpenRouter)
    try:
        from src.ai.router import get_ai_router
        logger.info("Attempting application generation via AI Router fallback...")
        router = get_ai_router()
        raw_text = router.generate_content(prompt, user_id=user_id)
        if raw_text:
            stripped = _strip_fences(raw_text)
            try:
                result = json.loads(stripped, strict=False)
                logger.info("✓ Application response parsed directly from AI Router fallback")
                return result
            except json.JSONDecodeError:
                cleaned = _clean_json_for_latex(stripped)
                try:
                    result = json.loads(cleaned, strict=False)
                    logger.info("✓ Application response parsed after LaTeX-escape cleaning from AI Router fallback")
                    return result
                except json.JSONDecodeError:
                    json_match = re.search(r'\{[\s\S]*\}', cleaned)
                    if json_match:
                        result = json.loads(json_match.group(), strict=False)
                        logger.info("✓ Extracted JSON from AI Router response")
                        return result
    except Exception as rexc:
        logger.warning(f"AI Router fallback failed for application generation: {rexc}")
        last_error = f"{last_error} | Router error: {rexc}" if last_error else str(rexc)

    raise RuntimeError(f"All AI models (Gemini and AI Router) failed. Last error: {last_error}")


def _compile_tex_to_pdf(tex_path: str, ats_expectations: dict | None = None) -> str | None:
    """Compile a single .tex file to PDF with AI auto-heal and Telegram alerts, return PDF path or None.

    When ats_expectations is given for a CV, the compiled PDF must pass
    the ATS ship gate in src.generators.ats_validation or compilation
    counts as failed and None is returned.
    """
    from src.generators.compiler import compile_single_tex
    return compile_single_tex(tex_path, clean_tex=False, ats_expectations=ats_expectations)


def generate_application(
    company: str,
    position: str,
    description: str,
    job_url: str = "",
    location: str = "",
    language: str | None = None,
    compile_pdf: bool = True,
    clean_tex: bool = True,
    candidate_profile: dict | str | None = None,
    user_id: int = 1,
) -> dict:
    """
    Generate a fully tailored CV + Cover Letter for a specific job.

    Args:
        company: Company name
        position: Job title
        description: FULL job description text (the more detail, the better ATS match)
        job_url: Original job posting URL
        location: Job location
        language: Force 'de' or 'en', or None for auto-detect
        compile_pdf: Whether to compile .tex → .pdf immediately
        clean_tex: Whether to remove .tex files after successful PDF compilation
        candidate_profile: Optional dict or string profile context (for multi-tenant support)
        user_id: User ID for multi-tenant isolation

    Returns:
        dict with keys: success, cv_path, cover_path, meta_path, ats_keywords, summary, error
    """
    result = {
        "success": False,
        "cv_path": "",
        "cover_path": "",
        "meta_path": "",
        "ats_keywords": [],
        "summary": "",
        "error": "",
        "headline": "",
        "headline_source": "",
        "keyword_coverage": None,
        "warnings": [],
    }

    cand_dict = candidate_profile if isinstance(candidate_profile, dict) else None
    if isinstance(candidate_profile, dict):
        cand_ctx = config.candidate_profile_context(candidate_profile)
    elif isinstance(candidate_profile, str) and candidate_profile.strip():
        cand_ctx = candidate_profile
    else:
        cand_ctx = config.CANDIDATE_PROFILE_CONTEXT

    if not config.CANDIDATE_PROFILE_CONFIGURED and not cand_dict:
        result["error"] = "Configure a complete, factual candidate profile in user_profile.yml before generating applications."
        return result

    try:
        # 1. Detect language
        if not language:
            language = _detect_language(position, description)
        logger.info(f"Generating application: {company} - {position} [lang={language}]")

        # 2. Select template archetype and resolve one target-role headline
        archetype = _select_template_archetype(position, description)
        cv_template_file = TEMPLATE_ARCHETYPES[archetype]["cv"]
        cl_template_file = f"cl_template_{language}.tex"

        cand_personal = cand_dict.get("personal_info", {}) if isinstance(cand_dict, dict) else {}
        fallback_headline = str(
            cand_personal.get("headline")
            or ARCHETYPE_HEADLINES.get(cv_template_file, "Software Engineer")
        )
        headline, headline_source = resolve_cv_headline(position, fallback_headline)

        cv_template = _load_template(
            cv_template_file, cand_dict, user_id=user_id, language=language, headline=headline
        )
        cl_template = _load_template(cl_template_file, cand_dict, user_id=user_id, language=language)
        agents_rules = _load_agents_md()

        # 3. Build prompt and call Gemini
        prompt = _build_generation_prompt(
            company=company,
            position=position,
            description=description,
            cv_template=cv_template,
            cl_template=cl_template,
            language=language,
            agents_rules=agents_rules if user_id <= 1 else "Preserve strict factual accuracy according to the Candidate Profile. Never invent unverified employers, degrees, dates, achievements, or skills.",
            candidate_profile=cand_ctx,
            user_id=user_id,
            headline=headline,
        )

        gemini_result = _call_gemini(prompt, user_id=user_id)

        cv_tex = gemini_result.get("cv_tex", "")
        cover_tex = gemini_result.get("cover_tex", "")
        ats_keywords = gemini_result.get("ats_keywords_used", [])
        tailoring_summary = gemini_result.get("tailoring_summary", "")
        used_archetype = gemini_result.get("template_archetype", archetype)

        if not cv_tex or not cover_tex:
            result["error"] = "Gemini returned empty CV or Cover Letter content"
            return result

        # Deterministic ATS guards on AI output: exact target-role headline,
        # one date format, PDF metadata and the no-hyphenation preamble,
        # regardless of what the model emitted.
        p_info = cand_personal
        cand_name = str(p_info.get("name") or (config.PERSONAL_NAME if user_id <= 1 else "") or "")
        cand_email = str(p_info.get("email") or (config.PERSONAL_EMAIL if user_id <= 1 else "") or "")
        cand_phone = str(p_info.get("phone") or (config.PERSONAL_PHONE if user_id <= 1 else "") or "")
        cand_location = str(p_info.get("location") or (config.PERSONAL_LOCATION if user_id <= 1 else "") or "")
        cv_title = f"{cand_name} - {position}" if cand_name else position
        cv_tex = ensure_cv_headline(cv_tex, headline)
        cv_tex = normalize_cv_dates(cv_tex, language)
        cv_tex = deslop_latex_text(cv_tex)
        cover_tex = deslop_latex_text(cover_tex)
        cover_slop_issues = find_cover_slop_issues(cover_tex)
        if cover_slop_issues:
            logger.warning(f"  ! Cover letter slop/style warning for {company}: {cover_slop_issues}")
        cv_tex = ensure_ats_tex_guard(inject_pdf_metadata(cv_tex, cand_name, cv_title))
        cover_tex = ensure_ats_tex_guard(
            inject_pdf_metadata(cover_tex, cand_name, f"{cand_name} - {company}" if cand_name else company)
        )
        ats_expectations = {
            "name": cand_name,
            "email": cand_email,
            "phone": cand_phone,
            "location": cand_location,
            "headline": headline,
            "language": language,
            "keywords": ats_keywords,
        }
        result["headline"] = headline
        result["headline_source"] = headline_source

        # 4. Write files to applications/ (partitioned by user_id for multi-tenancy)
        today = datetime.now().strftime("%Y-%m-%d")
        if user_id > 1:
            date_dir = os.path.join(APPLICATIONS_DIR, f"user_{user_id}", today)
        else:
            date_dir = os.path.join(APPLICATIONS_DIR, today)
        os.makedirs(date_dir, exist_ok=True)

        comp_slug = _slugify(company, max_len=20)
        pos_slug = _slugify(position, max_len=22)
        base_name = f"{comp_slug}_{pos_slug}"
        # Hard cap: ensure full filename including '_cover.pdf' (10 chars) never exceeds 52 chars (< 64 chars strict portal limit)
        if len(base_name) > 42:
            base_name = base_name[:42].rstrip('-')

        cv_tex_path = os.path.join(date_dir, f"{base_name}_cv.tex")
        cover_tex_path = os.path.join(date_dir, f"{base_name}_cover.tex")
        meta_path = os.path.join(date_dir, f"{base_name}.meta.json")

        with open(cv_tex_path, 'w', encoding='utf-8') as f:
            f.write(cv_tex)
        with open(cover_tex_path, 'w', encoding='utf-8') as f:
            f.write(cover_tex)

        logger.info(f"  ✓ Written: {cv_tex_path}")
        logger.info(f"  ✓ Written: {cover_tex_path}")

        # 5. Write metadata
        meta = {
            "date": today,
            "company": company,
            "position": position,
            "title": position,
            "location": location or "Germany",
            "apply_url": job_url,
            "job_url": job_url,
            "role_type": used_archetype,
            "language": language,
            "status": "generated",
            "cv_file": f"{base_name}_cv.tex",
            "cover_file": f"{base_name}_cover.tex",
            "headline": headline,
            "headline_source": headline_source,
            "ats_keywords": ats_keywords,
            "tailoring_summary": tailoring_summary,
            "keyword_coverage": None,
            "warnings": [f"Cover letter style check: {i}" for i in cover_slop_issues],
            "notes": f"ATS-tailored via Gemini. Archetype: {used_archetype}. Keywords: {', '.join(ats_keywords[:8])}"
        }

        with open(meta_path, 'w', encoding='utf-8') as f:
            json.dump(meta, f, indent=2, ensure_ascii=False)
        logger.info(f"  ✓ Written: {meta_path}")

        result["meta_path"] = meta_path

        # 6. Compile to PDF
        cv_pdf_path = None
        cover_pdf_path = None

        if compile_pdf:
            cv_pdf_path = _compile_tex_to_pdf(cv_tex_path, ats_expectations=ats_expectations)
            cover_pdf_path = _compile_tex_to_pdf(cover_tex_path)

            if cv_pdf_path:
                meta["cv_path"] = os.path.relpath(cv_pdf_path, os.getcwd())
                meta["status"] = "compiled"
                result["cv_path"] = meta["cv_path"]

            if cover_pdf_path:
                meta["cover_path"] = os.path.relpath(cover_pdf_path, os.getcwd())
                result["cover_path"] = meta["cover_path"]

            # Update metadata with PDF paths
            with open(meta_path, 'w', encoding='utf-8') as f:
                json.dump(meta, f, indent=2, ensure_ascii=False)

            # Clean up each .tex source and its LaTeX build artifacts independently
            # once its own PDF exists; keep the .tex of any file whose PDF failed.
            if clean_tex:
                try:
                    _ARTIFACT_SUFFIXES = (
                        '.tex', '.aux', '.log', '.out', '.toc',
                        '.synctex.gz', '.fls', '.fdb_latexmk', '.bbl', '.blg',
                    )
                    cleaned_any = False
                    for tex_file, pdf_file in ((cv_tex_path, cv_pdf_path), (cover_tex_path, cover_pdf_path)):
                        if not (pdf_file and os.path.exists(pdf_file)):
                            continue
                        base = tex_file[:-4]
                        for suffix in _ARTIFACT_SUFFIXES:
                            artifact = base + suffix
                            if os.path.exists(artifact):
                                try:
                                    os.remove(artifact)
                                    cleaned_any = True
                                except Exception:
                                    pass
                    if cleaned_any:
                        logger.info("  ✓ Cleaned up compiled .tex source & build artifacts")
                except Exception as ce:
                    logger.warning(f"  Could not clean build artifacts: {ce}")

        if compile_pdf and not (cv_pdf_path and cover_pdf_path):
            # A CV that failed compilation or the ATS ship gate must not
            # report success; the .tex sources stay for inspection.
            missing = []
            if not cv_pdf_path:
                missing.append("CV (compilation or ATS validation failed)")
            if not cover_pdf_path:
                missing.append("cover letter (compilation failed)")
            result["error"] = "PDF generation failed for: " + ", ".join(missing)
            result["ats_keywords"] = ats_keywords
            result["summary"] = tailoring_summary
            logger.error(f"  ✗ {result['error']}")
            return result

        # 7. Deterministic ATS keyword coverage (warning only, never silent).
        try:
            from src.generators.ats_validation import extract_pdf_text
            from src.generators.keyword_coverage import (
                compute_keyword_coverage,
                latex_to_plain_text,
            )

            if cv_pdf_path:
                cv_text, _ = extract_pdf_text(cv_pdf_path)
            else:
                cv_text = latex_to_plain_text(cv_tex)
            profile_for_coverage = cand_dict if cand_dict else config.load_candidate_profile()
            coverage = compute_keyword_coverage(
                cv_text=cv_text,
                description=description,
                position=position,
                candidate_profile=profile_for_coverage,
            )
        except Exception as cov_err:
            logger.error(f"  ✗ Keyword coverage check failed for {company}: {cov_err}")
            coverage = {
                "target_min": 25,
                "target_max": 35,
                "posting_term_count": 0,
                "matched_count": 0,
                "missing_count": 0,
                "coverage_ratio": 0.0,
                "matched_terms": [],
                "missing_terms": [],
                "suggested_from_profile": [],
                "status": "error",
                "warnings": [f"Keyword coverage check failed: {cov_err}"],
            }
        result["keyword_coverage"] = coverage
        cover_warnings = [f"Cover letter style check: {i}" for i in cover_slop_issues]
        result["warnings"] = list(coverage.get("warnings") or []) + cover_warnings
        meta["keyword_coverage"] = coverage
        meta["warnings"] = result["warnings"]
        with open(meta_path, 'w', encoding='utf-8') as f:
            json.dump(meta, f, indent=2, ensure_ascii=False)
        for warning in result["warnings"]:
            logger.warning(f"  ! ATS keyword coverage: {warning}")

        result["success"] = True
        result["ats_keywords"] = ats_keywords
        result["summary"] = tailoring_summary

        # Auto-sync into CRM tracker (karriere.db)
        try:
            from src.generators.compiler import _sync_crm_csv
            _sync_crm_csv([meta_path])
            logger.info(f"  ✓ Synced {company} to CRM database")
        except Exception as crm_err:
            logger.warning(f"  Could not auto-sync CRM for {company}: {crm_err}")

        logger.info(f"  ✓ Application generation complete for {company}")

    except Exception as e:
        logger.error(f"Application generation failed: {e}")
        result["error"] = str(e)

    return result


_ATS_SPACING_GUARD = (
    "\\hyphenpenalty=10000\n"
    "\\exhyphenpenalty=10000\n"
    "\\sloppy\n"
    "\\emergencystretch=3em\n"
    "\\spaceskip=3.8pt plus 1.2pt minus 0pt\\relax\n"
    "\\xspaceskip=3.8pt plus 1.2pt minus 0pt\\relax\n"
)


def escape_latex_text(text: str) -> str:
    """Escape LaTeX special characters and strip corrupted guillemets per AGENTS.md."""
    if not text:
        return ""
    s = str(text).replace("»", "\"").replace("«", "\"")
    for ch, esc in (("&", r"\&"), ("%", r"\%"), ("$", r"\$"), ("#", r"\#"), ("_", r"\_")):
        s = re.sub(rf"(?<!\\){re.escape(ch)}", lambda _m, e=esc: e, s)
    return s


def render_tailored_tex_from_json(template_tex: str, tailored_json: dict) -> str:
    """Inject escaped JSON fields into a golden LaTeX template with ATS spacing guard."""
    out = template_tex
    if "kurzprofil" in tailored_json:
        out = out.replace("{{KURZPROFIL}}", escape_latex_text(tailored_json.get("kurzprofil") or ""))
    if "bullets" in tailored_json:
        bullets = tailored_json.get("bullets") or []
        bullet_lines = "\n".join(f"  \\item {escape_latex_text(b)}" for b in bullets if str(b).strip())
        out = out.replace("{{BULLETS}}", bullet_lines)
    if "cover_paragraphs" in tailored_json:
        paras = tailored_json.get("cover_paragraphs") or []
        para_text = "\n\n".join(escape_latex_text(p) for p in paras if str(p).strip())
        out = out.replace("{{COVER_PARAGRAPHS}}", para_text)
    if r"\spaceskip=" not in out and r"\begin{document}" in out:
        out = out.replace(r"\begin{document}", _ATS_SPACING_GUARD + r"\begin{document}", 1)
    return out


generate_tailored_application = generate_application
