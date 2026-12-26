/** Pure helpers for the Scraper view (no DOM, unit-testable). */

export interface ScraperStatus {
  /** null = payload shape not recognised. */
  running: boolean | null;
}

const RUNNING_WORDS = ["running", "started", "in_progress", "active"];
const STOPPED_WORDS = ["idle", "stopped", "finished", "completed", "complete", "done", "not_running", "exited"];

export function parseStatus(payload: unknown): ScraperStatus {
  if (!payload || typeof payload !== "object") return { running: null };
  const record = payload as Record<string, unknown>;

  for (const key of ["running", "is_running", "active"]) {
    if (typeof record[key] === "boolean") return { running: record[key] as boolean };
  }
  if (typeof record.status === "string") {
    const word = record.status.toLowerCase();
    if (RUNNING_WORDS.includes(word)) return { running: true };
    if (STOPPED_WORDS.includes(word)) return { running: false };
  }
  return { running: null };
}

/** /api/scraper-logs returns {success, logs, updated_at}; logs is the tail of the log. */
export function parseLogs(payload: unknown): string {
  if (!payload || typeof payload !== "object") return "";
  const logs = (payload as Record<string, unknown>).logs;
  if (typeof logs === "string") return logs;
  if (Array.isArray(logs)) return logs.map(String).join("\n");
  return "";
}

/** File mtime (ISO string) from a log response, or null when no file exists. */
export function parseLogUpdatedAt(payload: unknown): string | null {
  if (!payload || typeof payload !== "object") return null;
  const raw = (payload as Record<string, unknown>).updated_at;
  return typeof raw === "string" && raw.trim() ? raw : null;
}

export function tailLines(text: string, maxLines = 2000): string {
  const lines = text.split("\n");
  return lines.length <= maxLines ? text : lines.slice(-maxLines).join("\n");
}

export interface PollInput {
  running: boolean | null;
  wasRunning: boolean | null;
  graceTicks: number;
}

/** Fetch logs while running/unknown, once more right after a run ends, and during the post-start grace window. */
export function shouldFetchLogs({ running, wasRunning, graceTicks }: PollInput): boolean {
  return running !== false || wasRunning === true || graceTicks > 0;
}

/** Pull a human message out of an API error body such as {"success":false,"error":"..."}. */
export function extractError(body: string, fallback: string): string {
  try {
    const parsed: unknown = JSON.parse(body);
    if (parsed && typeof parsed === "object") {
      const record = parsed as Record<string, unknown>;
      if (typeof record.error === "string" && record.error) return record.error;
      if (typeof record.message === "string" && record.message) return record.message;
    }
  } catch {
    /* not JSON */
  }
  return fallback;
}

export function messageFrom(payload: unknown, fallback: string): string {
  if (payload && typeof payload === "object") {
    const message = (payload as Record<string, unknown>).message;
    if (typeof message === "string" && message) return message;
  }
  return fallback;
}

export interface LogStats {
  scraped: number;
  approved: number;
  portalCounts: Record<string, number>;
}

export function parseLogStats(text: string): LogStats {
  let scraped = 0;
  let approved = 0;
  const portalCounts: Record<string, number> = {};

  if (!text) return { scraped, approved, portalCounts };

  const lines = text.split("\n");
  for (const line of lines) {
    const portalMatch = line.match(/[✓✔]\s*([\w\.\s]+):\s*Scraped\s*(\d+)/i);
    if (portalMatch) {
      const p = portalMatch[1].trim();
      const c = parseInt(portalMatch[2], 10) || 0;
      portalCounts[p] = c;
      scraped += c;
    }

    const summaryMatch = line.match(/(\d+)\s+approved,\s+(\d+)\s+scraped/i);
    if (summaryMatch) {
      approved = parseInt(summaryMatch[1], 10) || 0;
      scraped = Math.max(scraped, parseInt(summaryMatch[2], 10) || 0);
    }
  }

  return { scraped, approved, portalCounts };
}

export function isGuestPayload(payload: unknown): boolean {
  if (payload && typeof payload === "object") {
    return Boolean((payload as Record<string, unknown>).guest);
  }
  return false;
}

/** One row from GET /api/scraper/sources. */
export interface PortalSource {
  id: string;
  name: string;
  type: string;
  status: string;
  eligible: boolean;
  jobs_count: number;
  last_scraped_at: string | null;
}

/** Parse /api/scraper/sources defensively; unknown shapes become an empty list. */
export function parseSources(payload: unknown): PortalSource[] {
  if (!payload || typeof payload !== "object") return [];
  const raw = (payload as Record<string, unknown>).sources;
  if (!Array.isArray(raw)) return [];

  const out: PortalSource[] = [];
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const record = item as Record<string, unknown>;
    const id = typeof record.id === "string" ? record.id.toLowerCase() : "";
    if (!id) continue;
    const jobsCount = Number(record.jobs_count);
    out.push({
      id,
      name: typeof record.name === "string" ? record.name : id,
      type: typeof record.type === "string" ? record.type : "",
      status: typeof record.status === "string" ? record.status : "",
      eligible: Boolean(record.eligible),
      jobs_count: Number.isFinite(jobsCount) ? jobsCount : 0,
      last_scraped_at: typeof record.last_scraped_at === "string" ? record.last_scraped_at : null,
    });
  }
  return out;
}

/** One row from GET /api/scraper/runs. */
export interface RunRecord {
  id: number;
  portal: string;
  days: number;
  queries: string;
  status: string;
  started_at: string | null;
  completed_at: string | null;
  jobs_scraped: number;
  jobs_matched: number;
  error_message: string;
}

function toFiniteNumber(value: unknown): number {
  const num = Number(value);
  return Number.isFinite(num) ? num : 0;
}

/** Parse run history and normalise legacy aliases (scraped_count / approved_count). */
export function parseRuns(payload: unknown): RunRecord[] {
  if (!payload || typeof payload !== "object") return [];
  const raw = (payload as Record<string, unknown>).runs;
  if (!Array.isArray(raw)) return [];

  const out: RunRecord[] = [];
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const r = item as Record<string, unknown>;
    out.push({
      id: toFiniteNumber(r.id),
      portal: typeof r.portal === "string" ? r.portal : "all",
      days: toFiniteNumber(r.days ?? 1) || 1,
      queries: typeof r.queries === "string" ? r.queries : "",
      status: typeof r.status === "string" ? r.status : "unknown",
      started_at: typeof r.started_at === "string" ? r.started_at : null,
      completed_at: typeof r.completed_at === "string" ? r.completed_at : null,
      jobs_scraped: toFiniteNumber(r.jobs_scraped ?? r.scraped_count),
      jobs_matched: toFiniteNumber(r.jobs_matched ?? r.approved_count),
      error_message: typeof r.error_message === "string" ? r.error_message : "",
    });
  }
  return out;
}

/** Server-reported automation schedule from GET /api/scraper/schedule. */
export interface ServerCron {
  active: boolean;
  system_time_utc: string;
  description: string;
}

export function parseServerCron(payload: unknown): ServerCron | null {
  if (!payload || typeof payload !== "object") return null;
  const raw = (payload as Record<string, unknown>).server_cron;
  if (!raw || typeof raw !== "object") return null;
  const record = raw as Record<string, unknown>;
  return {
    active: Boolean(record.active),
    system_time_utc: typeof record.system_time_utc === "string" ? record.system_time_utc : "",
    description: typeof record.description === "string" ? record.description : "",
  };
}

export type LogLineKind = "" | "info" | "success" | "warn" | "error";

/** Pick a colour class for one log line. Plain lines stay uncoloured. */
export function classifyLogLine(line: string): LogLineKind {
  if (!line) return "";
  if (/\b(error|failed|failure|traceback|exception|fatal)\b/i.test(line)) return "error";
  if (/\b(warn|warning)\b/i.test(line)) return "warn";
  if (/[✓✔]|\b(success|completed|approved|done|finished)\b/i.test(line)) return "success";
  if (/\b(starting|started|launching|scraping|scraped|running|info)\b/i.test(line)) return "info";
  return "";
}

/** Human label for a run status word ("completed" -> "Completed"). */
export function runStatusLabel(status: unknown): string {
  const word = String(status ?? "").trim().toLowerCase();
  if (!word) return "Unknown";
  return word.charAt(0).toUpperCase() + word.slice(1);
}

/** Keep failed-run errors short and readable in Run History cards. */
export function shortRunError(message: unknown): string {
  const raw = String(message ?? "").replace(/\s+/g, " ").trim();
  if (!raw) return "";
  const lower = raw.toLowerCase();
  if (lower.includes("timed out") || lower.includes("interrupted")) {
    return "The run timed out or was interrupted.";
  }
  if (lower.includes("terminated by user")) return "Stopped by you.";
  const exitCode = lower.match(/process exited with code (-?\d+)/);
  if (exitCode) return `The run stopped with an error (exit code ${exitCode[1]}).`;
  const firstLine = raw.split(/\s+(?:Traceback|File ")/)[0].trim();
  return firstLine.length > 160 ? `${firstLine.slice(0, 157).trimEnd()}…` : firstLine;
}
