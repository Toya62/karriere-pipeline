"""
src/ai/form_resolver.py - AI-Powered Application Form Field Resolver.

Inspects form fields, semantically classifies their intent, and resolves
grounded values from verified candidate profile facts and target job context.
Strictly adheres to AGENTS.md honesty contract (zero hallucinations).
"""

import os
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional
from pydantic import BaseModel, Field

from src.core import config
from src.core.logger import get_logger

logger = get_logger(__name__)

AGENTS_MD_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "AGENTS.md")


# ── JSON Repair Helpers ──────────────────────────────────────────────────────
# LLMs frequently emit JSON that is structurally valid but lexically broken:
# bare property names, trailing commas, or single-quoted strings. These helpers
# repair that without ever touching the semantic content of the values.


def _repair_json_keys(text: str) -> str:
    """Quote bare property names and strip trailing commas before a closing brace.

    Uses a string-state-aware scanner so quoted values are never touched.
    Example:  {"field_id": "x", value: 1}  →  {"field_id": "x", "value": 1}
    """
    if not text:
        return text

    out: list[str] = []
    i = 0
    n = len(text)
    in_string = False

    while i < n:
        c = text[i]

        if in_string:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_string = False
            i += 1
            continue

        if c == '"':
            in_string = True
            out.append(c)
            i += 1
            continue

        # Candidate bare key: identifier followed (after whitespace) by ':'
        if c.isalpha() or c == "_":
            k = i
            while k < n and (text[k].isalnum() or text[k] in "_-"):
                k += 1
            p = k
            while p < n and text[p] in " \t\r\n":
                p += 1
            if p < n and text[p] == ":" and k > i:
                # Verify preceding non-whitespace char is '{' or ',' (object context)
                q = i - 1
                while q >= 0 and text[q] in " \t\r\n":
                    q -= 1
                if q < 0 or text[q] in "{,":
                    out.append('"')
                    out.append(text[i:k])
                    out.append('"')
                    i = k
                    continue

        out.append(c)
        i += 1

    repaired = "".join(out)
    # Strip trailing commas before } or ]
    repaired = re.sub(r",(\s*[}\]])", r"\1", repaired)
    return repaired


def _repair_truncated_json(raw: str) -> str:
    """Salvage valid resolution items from truncated JSON when output tokens run out."""
    if not raw:
        return raw
    last_brace_idx = raw.rfind("}")
    if last_brace_idx != -1:
        truncated = raw[:last_brace_idx + 1].strip()
        if truncated.endswith(","):
            truncated = truncated[:-1].strip()
        if "resolutions" in truncated or "[" in truncated:
            open_brackets = truncated.count("[") - truncated.count("]")
            if open_brackets > 0:
                truncated += "\n" + ("]" * open_brackets)
            open_braces = truncated.count("{") - truncated.count("}")
            if open_braces > 0:
                truncated += "\n" + ("}" * open_braces)
            return truncated
    return raw


class FormFieldDescriptor(BaseModel):
    field_id: str
    tag: str = "input"
    type: str = "text"
    name: Optional[str] = None
    id: Optional[str] = None
    label: Optional[str] = None
    context: Optional[str] = None
    placeholder: Optional[str] = None
    options: list[str] = Field(default_factory=list)
    required: bool = False
    current_value: Optional[str] = None


class FieldResolution(BaseModel):
    field_id: str
    semantic_intent: str = "custom"
    action: str = "set_value"  # set_value, select_option, click, attach_document, skip
    value: Optional[str] = None
    selected_option_index: Optional[int] = None
    confidence: float = 1.0
    reasoning: Optional[str] = None


class FormResolutionResponse(BaseModel):
    resolutions: list[FieldResolution] = Field(default_factory=list)


def _load_agents_md() -> str:
    """Load AGENTS.md verified profile facts (excluding LaTeX formatting rules)."""
    if os.path.exists(AGENTS_MD_PATH):
        try:
            with open(AGENTS_MD_PATH, "r", encoding="utf-8") as f:
                content = f.read()
                if "## 3. LaTeX Syntax" in content:
                    content = content.split("## 3. LaTeX Syntax")[0]
                return content.strip()
        except Exception as e:
            logger.warning(f"Could not load AGENTS.md: {e}")
    return ""


def _parse_and_sanitize_resolutions(
    raw_text: str,
    fields: list[dict],
    cand_postal: str,
    cand_city: str,
    cand_country: str = "Germany",
) -> dict[str, Any]:
    """Parse raw LLM output into validated, sanitized field resolutions."""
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

    stripped = _strip_fences(raw_text)
    parsed = None
    parse_error = None

    # Strategy 1: Direct JSON parsing on stripped text
    try:
        parsed = json.loads(stripped, strict=False)
    except json.JSONDecodeError as e:
        parse_error = e

    # Strategy 2: Clean LaTeX backslash escapes then parse
    if parsed is None:
        cleaned = _clean_json_for_latex(stripped)
        try:
            parsed = json.loads(cleaned, strict=False)
        except json.JSONDecodeError as e:
            parse_error = e

    # Strategy 3: Regex extract outermost JSON object
    if parsed is None:
        cleaned = _clean_json_for_latex(stripped)
        json_match = re.search(r"\{[\s\S]*\}", cleaned)
        if json_match:
            try:
                parsed = json.loads(json_match.group(), strict=False)
            except json.JSONDecodeError as e:
                parse_error = e

    # Strategy 4: Quote bare property names + strip trailing commas
    if parsed is None:
        repaired = _repair_json_keys(stripped)
        try:
            parsed = json.loads(repaired, strict=False)
        except json.JSONDecodeError as e:
            parse_error = e

    # Strategy 5: Same repair combined with LaTeX backslash cleaning
    if parsed is None:
        repaired = _repair_json_keys(_clean_json_for_latex(stripped))
        try:
            parsed = json.loads(repaired, strict=False)
        except json.JSONDecodeError as e:
            parse_error = e

    # Strategy 6: Guarded single-quote → double-quote fallback
    if parsed is None and "'" in stripped and '"' not in stripped:
        repaired = _repair_json_keys(stripped).replace("'", '"')
        try:
            parsed = json.loads(repaired, strict=False)
        except json.JSONDecodeError as e:
            parse_error = e

    # Strategy 7: Repair truncated JSON (when output tokens cut off mid-stream)
    if parsed is None:
        repaired = _repair_truncated_json(_repair_json_keys(_clean_json_for_latex(stripped)))
        try:
            parsed = json.loads(repaired, strict=False)
        except json.JSONDecodeError as e:
            parse_error = e

    # Strategy 8: Salvage individual resolution objects via regex
    if parsed is None:
        field_blocks = re.findall(r"\{[^{}]*\"field_id\"[^{}]*\}", stripped)
        if field_blocks:
            salvaged = []
            for block in field_blocks:
                try:
                    salvaged.append(json.loads(block, strict=False))
                except Exception:
                    try:
                        salvaged.append(json.loads(_repair_json_keys(block), strict=False))
                    except Exception:
                        pass
            if salvaged:
                parsed = {"resolutions": salvaged}

    if parsed is None:
        raise json.JSONDecodeError(
            "Could not parse JSON even after cleaning", stripped, 0
        ) from parse_error

    # Normalize parsed output structure
    if isinstance(parsed, list):
        parsed = {"resolutions": parsed}
    elif isinstance(parsed, dict) and "resolutions" not in parsed:
        if "field_id" in parsed:
            parsed = {"resolutions": [parsed]}
        else:
            res_list = []
            for k, v in parsed.items():
                if isinstance(v, dict):
                    if "field_id" not in v:
                        v["field_id"] = k
                    res_list.append(v)
            if res_list:
                parsed = {"resolutions": res_list}

    resolutions_dicts = []
    raw_res_list = parsed.get("resolutions", []) if isinstance(parsed, dict) else []
    for r in raw_res_list:
        try:
            val_r = FieldResolution.model_validate(r)
            resolutions_dicts.append(val_r.model_dump())
        except Exception as ve:
            logger.debug(f"Skipping malformed resolution {r}: {ve}")

    if not resolutions_dicts and raw_res_list:
        validated = FormResolutionResponse.model_validate(parsed)
        resolutions_dicts = [r.model_dump() for r in validated.resolutions]

    # Deterministic sanitization layer: enforce zero digits in names, pure postal codes, clean cities
    field_map = {f.get("field_id"): f for f in fields if isinstance(f, dict)}
    for r in resolutions_dicts:
        f_desc = field_map.get(r.get("field_id"), {})
        f_id = str(f_desc.get("id") or "").lower()
        f_name = str(f_desc.get("name") or "").lower()
        f_label = str(f_desc.get("label") or "").lower()
        intent = str(r.get("semantic_intent") or "").lower()
        val = r.get("value")
        combined_ident = f"{f_id} {f_name} {f_label} {intent}"

        if not val or not isinstance(val, str):
            continue

        # 1. Names: strictly no digits
        if any(k in combined_ident for k in ["first_name", "last_name", "firstname", "lastname", "vorname", "nachname", "familienname", "full_name"]) and not any(k in combined_ident for k in ["company", "school", "university", "org"]):
            clean_val = re.sub(r"[0-9]+", "", val).strip()
            if not clean_val:
                r["action"] = "skip"
                r["value"] = None
            else:
                r["value"] = clean_val

        # 2. Postal Code: strictly postal digits, never street address
        elif any(k in combined_ident for k in ["postal", "zip", "plz", "postleitzahl"]):
            if re.search(r"[a-zA-Z]", val) or len(val) > 10:
                m = re.search(r"\b\d{5}\b", val)
                if m:
                    r["value"] = m.group(0)
                elif cand_postal:
                    r["value"] = cand_postal
                else:
                    r["action"] = "skip"
                    r["value"] = None

        # 3. City / Ort: strictly city name, never street address or house number
        elif any(k in combined_ident for k in ["city", "ort", "stadt", "residence"]) and not any(k in combined_ident for k in ["country", "land"]):
            if re.search(r"\b(str|straße|strasse|street|ave|road|weg|\d+)\b", val, re.I):
                if cand_city:
                    r["value"] = cand_city
                else:
                    clean_c = re.sub(r"\b(str|straße|strasse|street|ave|road|weg|\d+)\b.*", "", val, flags=re.I).strip(" ,.-")
                    r["value"] = clean_c if clean_c else None

        # 4. Phone Extension: never full phone number
        elif any(k in combined_ident for k in ["extension", "durchwahl", "ext"]):
            if len(re.sub(r"\D", "", val)) > 5:
                r["action"] = "skip"
                r["value"] = None

        # 5. Country / Land: strictly country name / code, never street address or house number
        elif any(k in combined_ident for k in ["country", "staat", "nation"]) and not any(k in combined_ident for k in ["city", "postal", "zip", "plz", "phone", "dial"]):
            if re.search(r"\b(str|straße|strasse|street|ave|road|weg|\d+)\b", val, re.I):
                if cand_country:
                    r["value"] = cand_country
                else:
                    r["action"] = "skip"
                    r["value"] = None

    return {
        "success": True,
        "resolutions": resolutions_dicts,
        "fields_count": len(fields),
        "resolved_count": len(resolutions_dicts),
        "error": None,
    }


def resolve_form_fields(
    fields: list[dict[str, Any]],
    job_context: Optional[dict[str, Any]] = None,
    candidate_profile: Optional[dict[str, Any] | str] = None,
    candidate_name: Optional[str] = None,
    user_id: Optional[int] = None,
) -> dict[str, Any]:
    """
    Resolve form fields using Gemini grounded in verified candidate profile facts.

    Args:
        fields: List of inspected form field descriptors.
        job_context: Metadata about the job (company, position, description).
        candidate_profile: Custom candidate profile dict or string context.
        candidate_name: Name of candidate (defaults to Toyanath Pandey).
        user_id: Optional user ID for BYOK resolution and quota attribution.

    Returns:
        dict: {
            "success": bool,
            "resolutions": list[dict],
            "fields_count": int,
            "resolved_count": int,
            "error": str | None
        }
    """
    if not fields:
        return {
            "success": True,
            "resolutions": [],
            "fields_count": 0,
            "resolved_count": 0,
            "error": None,
        }

    # Large forms: resolve batches of 15 fields in parallel to cut total wait time.
    if len(fields) > 15:
        chunk_size = 15
        chunks = [fields[i : i + chunk_size] for i in range(0, len(fields), chunk_size)]

        def _resolve_chunk(chunk: list[dict[str, Any]]) -> dict[str, Any]:
            return resolve_form_fields(
                fields=chunk,
                job_context=job_context,
                candidate_profile=candidate_profile,
                candidate_name=candidate_name,
                user_id=user_id,
            )

        with ThreadPoolExecutor(max_workers=min(3, len(chunks))) as pool:
            chunk_results = list(pool.map(_resolve_chunk, chunks))

        all_resolutions = []
        errors = []
        for chunk_res in chunk_results:
            if chunk_res.get("success"):
                all_resolutions.extend(chunk_res.get("resolutions", []))
            elif chunk_res.get("error"):
                errors.append(chunk_res["error"])

        if all_resolutions:
            return {
                "success": True,
                "resolutions": all_resolutions,
                "fields_count": len(fields),
                "resolved_count": len(all_resolutions),
                "error": "; ".join(errors) if errors else None,
            }
        return {
            "success": False,
            "resolutions": [],
            "fields_count": len(fields),
            "resolved_count": 0,
            "error": "; ".join(errors) or "Failed to resolve form fields in chunks",
        }

    job_ctx = job_context or {}
    company = job_ctx.get("company", "")
    position = job_ctx.get("position", "")
    description = job_ctx.get("description", "")

    # Resolve profile context
    if isinstance(candidate_profile, dict):
        cand_ctx = config.candidate_profile_context(candidate_profile)
        name = candidate_name or candidate_profile.get("personal_info", {}).get("name") or "the candidate"
    elif isinstance(candidate_profile, str) and candidate_profile.strip():
        cand_ctx = candidate_profile
        name = candidate_name or "the candidate"
    else:
        cand_ctx = ""
        name = candidate_name or "the candidate"

    is_primary_admin = "toyanath" in name.lower()

    p_dict = candidate_profile if isinstance(candidate_profile, dict) else {}
    p_info = p_dict.get("personal_info", {})
    p_prefs = p_dict.get("job_search_preferences", {})

    # Extract dynamic candidate address facts
    cand_city = p_info.get("city") or ""
    loc = p_info.get("location", "")
    if not cand_city and loc:
        m_city = re.search(r"\b\d{5}\s+([A-Za-zäöüÄÖÜß\s\-]+)", loc)
        if m_city:
            cand_city = m_city.group(1).strip()
        else:
            parts = [p.strip() for p in loc.split(",") if p.strip()]
            if len(parts) > 1 and not re.search(r"\b(str|straße|strasse|street|ave|road|weg)\b", parts[0], re.I):
                cand_city = parts[0]
            elif len(parts) > 1:
                cand_city = parts[-1].replace("Germany", "").replace("Deutschland", "").strip() or parts[0]
            else:
                cand_city = parts[0] if parts else ""

    cand_postal = p_info.get("postal_code") or ""
    if not cand_postal and loc:
        m_pz = re.search(r"\b\d{5}\b", loc)
        if m_pz:
            cand_postal = m_pz.group(0)

    cand_country = p_info.get("country") or ""

    def _tri_bool(value: Any) -> Optional[bool]:
        if value is True or value is False:
            return value
        if isinstance(value, (int, float)):
            return bool(value) if value in (0, 1) else None
        s = str(value or "").strip().lower()
        if s in ("true", "yes", "ja", "1", "y"):
            return True
        if s in ("false", "no", "nein", "0", "n"):
            return False
        return None

    screening = p_dict.get("screening_answers") if isinstance(p_dict.get("screening_answers"), dict) else {}
    citizenship_status = str(screening.get("citizenship_status") or "").strip().lower()
    visa_req = _tri_bool(screening.get("visa_sponsorship_required"))
    clearance_eligible = _tri_bool(screening.get("security_clearance_eligible"))

    if citizenship_status in ("de", "eu"):
        work_auth: Optional[bool] = True
    else:
        work_auth = _tri_bool(p_info.get("work_auth_eu", p_prefs.get("work_auth_eu")))

    if visa_req is True:
        visa_sponsorship_str = "required"
    elif visa_req is False or work_auth is True:
        visa_sponsorship_str = "not required"
    else:
        visa_sponsorship_str = "not provided"

    reloc_raw = str(screening.get("relocation_willingness") or "").strip().lower()
    if reloc_raw == "yes":
        relocation_str = "yes"
    elif reloc_raw == "country_only":
        relocation_str = "yes (within residence country only)"
    elif reloc_raw == "no":
        relocation_str = "no"
    else:
        relocation = _tri_bool(p_info.get("relocation", p_prefs.get("willing_to_relocate")))
        relocation_str = "yes" if relocation is True else ("no" if relocation is False else "not provided")

    salary_val = (
        str(screening.get("expected_salary_eur"))
        if screening.get("expected_salary_eur") not in (None, "")
        else (p_info.get("salary_expectations") or p_prefs.get("expected_salary") or "")
    )
    avail_val = (
        screening.get("available_from")
        or screening.get("notice_period")
        or p_info.get("available_from")
        or p_info.get("notice_period")
        or p_prefs.get("notice_period")
        or ""
    )
    travel_pct = screening.get("travel_readiness_pct")
    if travel_pct not in (None, ""):
        travel_val = f"{travel_pct}%"
    else:
        travel_val = p_info.get("travel_readiness") or p_prefs.get("travel_readiness") or ""

    p_langs = p_dict.get("languages", {})
    if isinstance(p_langs, dict) and p_langs:
        lang_str = ", ".join(f"{k} ({v})" for k, v in p_langs.items())
    else:
        lang_parts = []
        eng_lvl = screening.get("english_level") or p_info.get("english_level")
        ger_lvl = screening.get("german_level") or p_info.get("german_level")
        if eng_lvl:
            lang_parts.append(f"English ({eng_lvl})")
        if ger_lvl:
            lang_parts.append(f"German ({ger_lvl})")
        lang_str = ", ".join(lang_parts)

    cand_gender = p_info.get("gender") or "not provided"
    cand_salutation = p_info.get("salutation") or p_info.get("anrede") or ""
    cand_pronouns = p_info.get("pronouns") or ""
    driver_lic = screening.get("driving_license") or p_info.get("driver_license") or p_info.get("führerschein") or "not provided"
    default_source = screening.get("default_source") or p_info.get("source") or "not provided"
    admin_rules = _load_agents_md() + "\n" if is_primary_admin else ""

    candidate_rules = f"""{admin_rules}- Ground every statement strictly in {name}'s verified profile facts.
- Never invent technologies, credentials, education, years of experience, or language levels.
- If a fact is missing from the profile (salary, availability, notice period, work authorization, relocation, travel readiness, source, license), set action "skip" and value null. Never guess or invent it.
- Expected salary: {salary_val or "not provided"}
- Language proficiency: {lang_str or "not provided"}
- Work authorization for the job location: {"yes" if work_auth is True else ("no" if work_auth is False else "not provided")}
- Visa sponsorship: {visa_sponsorship_str}
- Security clearance eligible: {"yes" if clearance_eligible is True else ("no" if clearance_eligible is False else "not provided")}
- Relocation readiness: {relocation_str}
- Travel readiness: {travel_val or "not provided"}
- Availability / Notice Period: {avail_val or "not provided"}
- Driver's License: {driver_lic} (never claim a license unless explicitly provided)
- Default application source ("How did you hear about us?"): {default_source}
- Gender / Salutation / Pronouns: Gender: {cand_gender}, Salutation: {cand_salutation or "not provided"}, Pronouns: {cand_pronouns or "not provided"}"""

    prompt = f"""You are an autonomous form-filling AI for job application forms.
Analyze each form field descriptor and determine what action and grounded value to fill.

=== ABSOLUTE TRUTH RULES (NEVER VIOLATE) ===
{candidate_rules}
- First Name, Last Name, Full Name: MUST contain ONLY letters, hyphens, and spaces. NEVER include digits or numbers (0-9).
- Postal Code (Postleitzahl / PLZ / ZIP): use only the candidate postal code from the profile{f' ("{cand_postal}")' if cand_postal else ''}. If missing, action "skip". NEVER output street, city, or full address.
- City / Ort: use only the candidate city from the profile{f' ("{cand_city}")' if cand_city else ''}. If missing, action "skip". NEVER output a street address or numbers.
- Country / Land / Staat: use only the candidate residence country from the profile{f' ("{cand_country}")' if cand_country else ''}. If missing, action "skip". If options are present, select the matching country option.
- Street / Address Line 1: use only the candidate street and house number from the profile. NEVER duplicate it into postal code or city.
- Phone Extension (Durchwahl / Ext): action: "skip", value: null (unless the profile explicitly has an extension). NEVER put the phone number in an extension field.
- Voluntary Demographics / EEO / Equal Opportunity: for voluntary questions (gender, race, ethnicity, veteran status, disability), unless the profile explicitly gives a verified value, use "Decline to state", "Prefer not to say", or action "skip". NEVER assume demographic values.
- Radio buttons (type: "radio") and Checkboxes (type: "checkbox"):
  * Only choose an option when the candidate profile explicitly proves it (for example work authorization or relocation when the profile says yes). Otherwise action: "skip", value: null.
  * For a radio group, return action "click" and value equal to the exact option text.
- Dropdowns & Comboboxes (tag: "select", role: "combobox", or fields with non-empty "options" list):
  * When options are provided, pick the exact matching string from options: action "select_option", value "<exact option text>", selected_option_index: <index>.
  * For Gender / Diversity / EEO: if unstated, choose "Prefer not to say" / "Decline to state" if available, else skip. If stated, match the profile.
  * For "How did you hear about us?" / Source: action "skip" unless the profile states a source. Do NOT assume a job board.
  * For Highest Education, Years of Experience, Work Authorization, Visa Sponsorship: use only verified profile facts. If missing, action "skip".
- Screening questions (Availability, Notice period, Salary, Willingness to travel, Relocation, Non-compete, Relatives at the company, Former employee, Criminal record): fill only from the verified facts above. If the fact is missing, action "skip". NEVER guess answers such as "No".
- If a field is open-ended ("Why this role?"): provide a concise 2-3 sentence professional answer grounded in the verified profile and tailored to {company or "the company"} and {position or "the role"}.
- Skipping unknown or optional internal fields is correct. Accuracy matters more than coverage.

=== VERIFIED CANDIDATE PROFILE ===
{cand_ctx}

=== JOB APPLICATION CONTEXT ===
Company: {company or "Target Employer"}
Position: {position or "Software Engineer"}
Description Excerpt:
{description[:3000]}

=== FORM FIELDS TO RESOLVE ===
{json.dumps(fields, indent=2, ensure_ascii=False)}

=== RESPONSE FORMAT ===
Output STRICTLY valid JSON conforming to this schema:
{{
  "resolutions": [
    {{
      "field_id": "string (matching input field_id)",
      "semantic_intent": "string (e.g. first_name, last_name, email, phone, location, salary, work_auth, german_level, screening_question, cv_upload, cover_upload, skip)",
      "action": "set_value | select_option | click | attach_document | skip",
      "value": "string value to set or option text to match (null if skip)",
      "selected_option_index": integer or null (if select_option or radio click, zero-based index of matched option),
      "confidence": float between 0.0 and 1.0,
      "reasoning": "brief explanation"
    }}
  ]
}}
"""

    from src.ai.matcher import get_gemini_client
    from src.ai.router import get_ai_router, PREFERRED_GEMINI_MODELS, user_has_active_byok

    # If user has configured their own active BYOK key, route exclusively through AIRouter.
    # Otherwise, use the server Gemini client first, then fall back to AIRouter.
    if user_has_active_byok(user_id):
        client = None
    else:
        try:
            client = get_gemini_client(timeout_ms=12000)
        except TypeError as te:
            if "timeout_ms" in str(te):
                client = get_gemini_client()
            else:
                raise
    models_to_try = list(PREFERRED_GEMINI_MODELS)

    last_error = ""
    if client:
        # Try one fast Gemini model directly. The AI Router fallback handles other models below.
        model_name = models_to_try[0]
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config={
                    "temperature": 0.2,
                    "max_output_tokens": 2048,
                    "response_mime_type": "application/json",
                },
            )
            raw_text = (response.text or "").strip()
            result = _parse_and_sanitize_resolutions(raw_text, fields, cand_postal, cand_city, cand_country)
            if result.get("success"):
                return result
        except Exception as e:
            last_error = str(e)
            logger.warning(f"Model {model_name} failed for form field resolution: {e}")

    # Fallback to Universal AI Router (Gemini rotation / Groq / OpenRouter / etc.)
    try:
        logger.info("Attempting form field resolution via AI Router fallback...")
        router = get_ai_router()
        raw_text = router.generate_content(prompt, user_id=user_id, task_type="matching", max_tokens=2048, fast=True)
        if raw_text:
            result = _parse_and_sanitize_resolutions(raw_text, fields, cand_postal, cand_city, cand_country)
            if result.get("success"):
                logger.info("✓ Successfully resolved form fields via AI Router fallback")
                return result
    except Exception as rexc:
        logger.warning(f"AI Router fallback failed for form field resolution: {rexc}")
        last_error = f"{last_error} | Router error: {rexc}" if last_error else str(rexc)

    return {
        "success": False,
        "resolutions": [],
        "fields_count": len(fields),
        "resolved_count": 0,
        "error": f"Failed to resolve form fields: {last_error}",
    }
