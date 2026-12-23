export function normalizePdfHref(value: unknown): string {
  const raw = String(value ?? "").trim();
  if (!raw) return "#";
  if (/^https?:\/\//i.test(raw) || raw.startsWith("/")) return raw;
  if (/^(applications|data\/documents)\//i.test(raw)) return `/${raw}`;
  return "#";
}

export function isGenSuccessStatus(status: unknown): boolean {
  const s = String(status ?? "").toLowerCase();
  return s === "complete" || s === "completed" || s === "already_exists";
}

export function isGenInProgressStatus(status: unknown): boolean {
  const s = String(status ?? "").toLowerCase();
  return s === "generating" || s === "running" || s === "queued";
}

export function isGenTerminalStatus(status: unknown): boolean {
  const s = String(status ?? "").toLowerCase();
  return isGenSuccessStatus(s) || s === "error" || s === "failed" || s === "not_found";
}

export function flattenGenResult(raw: any): any {
  if (raw && typeof raw === "object" && raw.result && typeof raw.result === "object") {
    return { ...raw, ...raw.result, status: raw.status };
  }
  return raw || {};
}

export interface KeywordCoverageResult {
  status?: string;
  target_min?: number;
  target_max?: number;
  posting_term_count?: number;
  matched_count?: number;
  missing_count?: number;
  coverage_ratio?: number;
  matched_terms?: string[];
  missing_terms?: Array<{ term: string; in_profile?: boolean }>;
  suggested_from_profile?: string[];
  warnings?: string[];
}

/** Visible ATS warnings from a generation result (coverage low/high/error, legacy packages). */
export function collectGenWarnings(raw: any): string[] {
  if (!raw || typeof raw !== "object") return [];
  const source = raw.result && typeof raw.result === "object" ? { ...raw, ...raw.result } : raw;
  const out: string[] = [];
  const push = (value: unknown): void => {
    const text = String(value ?? "").trim();
    if (text && !out.includes(text)) out.push(text);
  };
  if (Array.isArray(source.warnings)) source.warnings.forEach(push);
  const coverage = source.keyword_coverage;
  if (coverage && typeof coverage === "object") {
    if (Array.isArray(coverage.warnings)) coverage.warnings.forEach(push);
    if (out.length === 0 && ["low", "high", "error"].includes(String(coverage.status))) {
      const matched = coverage.matched_count;
      const min = coverage.target_min ?? 25;
      const max = coverage.target_max ?? 35;
      push(
        coverage.status === "error"
          ? "Keyword coverage check failed for this CV."
          : `Keyword coverage status: ${String(coverage.status)} (${matched ?? 0} matched terms, target ${min}-${max}).`
      );
    }
  }
  return out;
}
