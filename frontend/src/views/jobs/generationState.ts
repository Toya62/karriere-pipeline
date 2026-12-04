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
