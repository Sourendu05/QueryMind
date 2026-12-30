// The plain-language words of a case, made by code from what was saved.
// No model call, and no number that was not measured.

import type { Case, CaseInList, Reading } from "./types.ts";

export const LAB = "shopdb";

export type Tone = "good" | "wait" | "bad" | "neutral";

/** Statuses in which the agent, not a person, has the next move. */
const UNFINISHED = ["received", "investigating", "proposed", "executing"];

export function isBusy(it: { status: string; working?: boolean }): boolean {
  return Boolean(it.working) || UNFINISHED.includes(it.status);
}

export function isExpired(it: Case, now: number): boolean {
  return it.status === "awaiting_approval" && !it.working && Boolean(it.expires_at)
    && Date.parse(it.expires_at!) <= now;
}

export function wasStopped(it: Case): boolean {
  return (it.decision?.reasons ?? []).includes("stopped by a person");
}

function wasRejected(it: Case): boolean {
  return it.execution?.reason === "rejected by approver";
}

/** The short status next to the headline. */
export function statusOf(it: Case, now: number): [string, Tone] {
  const run = it.execution;
  if (it.status === "completed" && !run) return ["Diagnosed, nothing was changed", "neutral"];
  if (it.status === "completed") return ["Completed", "good"];
  if (it.stopping && it.working) return ["Stopping...", "wait"];
  if (wasStopped(it)) return ["Stopped", "neutral"];
  if (wasRejected(it)) return ["Rejected", "neutral"];
  if (it.status === "escalated") return ["A person needs to look", "bad"];
  if (it.status === "verifying" && !it.working) return ["Measuring real runs", "wait"];
  if (isBusy(it)) return ["Working", "neutral"];
  if (isExpired(it, now)) return ["Expired", "neutral"];
  return ["Waiting for approval", "wait"];
}

/** The same in the list of cases, which knows less. */
export function shortStatus(row: CaseInList, now: number): string {
  if (row.stopped && row.status === "escalated") return "Stopped";
  if (row.rejected && row.status === "escalated") return "Rejected";
  if (row.expires_at && Date.parse(row.expires_at) <= now) return "Expired";
  const words: Record<string, string> = {
    awaiting_approval: "Waiting for approval",
    verifying: "Measuring",
    completed: "Completed",
    escalated: "A person needs to look",
  };
  return words[row.status] ?? "Working";
}

export function headline(it: Case, now: number): string {
  const run = it.execution;
  if (wasStopped(it)) return "This investigation was stopped. Nothing was changed";
  if (run?.passed) return fixedHeadline(it);
  if (run?.executed && run.passed === false) return "The fix ran, but it did not solve the problem";
  if (run?.executed && run.passed === null) return "The fix is in place, but its effect is not proven";
  if (it.status === "verifying" && !it.working) return "The index is built. Its effect is being measured";
  if (isBusy(it))
    return it.proposal ? "Applying the fix and measuring the result" : `Looking for the cause in ${it.database}`;
  if (wasRejected(it)) return "This fix was rejected. Nothing was changed";
  if (run?.failed) return "The fix failed";
  if (run) return "The fix was not run";
  if (isExpired(it, now)) return "This suggestion is too old to approve";
  return problemHeadline(it);
}

function fixedHeadline(it: Case): string {
  const { before, after, improvement_percent: percent } = it.execution!;
  if (percent !== undefined) return `Fixed: the query is ${percent}% faster`;
  const table = it.proposal?.table;
  if (it.proposal?.action === "vacuum")
    return `Fixed: ${table} went from ${number(before?.dead_rows)} to ${number(after?.dead_rows)} dead rows`;
  if (it.proposal?.action === "analyze") return `Fixed: the statistics of ${table} are up to date`;
  if (it.proposal?.action === "reindex") return `Fixed: the index ${it.proposal.index} works again`;
  return "Fixed";
}

/** The model was unreachable, too busy, or its answer could not be used. */
export function modelFailed(it: Case): boolean {
  return !it.proposal && (it.decision?.reasons ?? []).some((text) => text.startsWith("model: "));
}

function problemHeadline(it: Case): string {
  if (modelFailed(it)) return "The AI model gave no usable answer, so there is no diagnosis";
  const fix = it.proposal;
  if (fix?.action === "create_index") return `A query on ${fix.table} is slow, and an index should help`;
  if (fix?.action === "vacuum") return `The table ${fix.table} is full of dead rows`;
  if (fix?.action === "analyze") return `The statistics of ${fix.table} are out of date`;
  if (fix?.action === "reindex") return `The index ${fix.index} is broken`;

  const blocked = it.blockers?.[0];
  const before = it.lock_seen?.rows[0];
  switch (it.diagnosis?.diagnosis) {
    case "lock_wait":
      return blocked
        ? `Session ${blocked.waiter_pid} is stuck waiting for session ${blocked.blocker_pid}`
        : before ? `Session ${before.waiter_pid} had to wait for session ${before.blocker_pid}. That lock has ended`
          : "A lock was suspected, but nobody is waiting";
    case "slow_query":
      return "A query is slow, but there is no safe fix to offer";
    case "resource_pressure": {
      const past = it.health?.find((reading) => reading.high);
      return past ? LIMIT_WORDS[past.name] ?? "The server is under pressure" : "The server may be under pressure";
    }
    case "stale_statistics":
      return "A table may have dead rows or old statistics";
    case "broken_index":
      return "An index may be broken";
    case "not_a_database_problem":
      return "The database does not explain this problem";
    default:
      return "The agent could not find the cause";
  }
}

const LIMIT_WORDS: Record<string, string> = {
  connections_percent: "Almost all connections of the server are in use",
  connect_time: "Opening a connection takes too long",
  read_latency: "Reading from the disk is slow",
  write_latency: "Writing to the disk is slow",
  storage_free: "The disk is almost full",
  storage_free_percent: "The disk is almost full",
  disk_read_latency: "Reading from the disk is slow",
  disk_write_latency: "Writing to the disk is slow",
  cloudwatch_lag: "The standby copy is far behind",
  replica_lag_seconds: "The standby copy is far behind",
  replica_lag_bytes: "The standby copy is far behind",
};

/** Every kind of diagnosis: its name and its colour. */
export const KINDS: Record<string, [string, string]> = {
  slow_query: ["Slow query", "violet"],
  lock_wait: ["Lock wait", "pink"],
  resource_pressure: ["Server under pressure", "indigo"],
  stale_statistics: ["Old statistics or dead rows", "teal"],
  broken_index: ["Broken index", "blue"],
  not_a_database_problem: ["Not a database problem", "steel"],
  unknown: ["Cause not found", "steel"],
};

/** A health number with its unit, "937.6 GB free". */
export function amount(it: Pick<Reading, "name" | "unit" | "value">): string {
  const value = it.value ?? 0;
  const short = (some: number) => some.toLocaleString("en-US",
    some < 0.1 ? { maximumSignificantDigits: 2 } : { maximumFractionDigits: some < 10 ? 2 : 1 });
  const after = it.name.startsWith("storage") ? " free" : it.name === "replica_lag_bytes" ? " behind"
    : it.name === "connections_in_use" ? " in use" : it.name === "connections_maximum" ? " allowed" : "";
  if (it.unit === "bytes") {
    const step = value >= 1024 ** 3 ? 3 : value >= 1024 ** 2 ? 2 : value >= 1024 ? 1 : 0;
    return `${short(value / 1024 ** step)} ${["bytes", "KB", "MB", "GB"][step]}${after}`;
  }
  if (it.unit === "percent") return `${short(value)}%`;
  if (it.unit === "connections") return `${short(value)}${after}`;
  return `${short(value)} ${it.unit === "seconds" ? "s" : it.unit}${after}`;
}

/** The fix in a few words. */
export function fixTitle(it: Case): string {
  const fix = it.proposal!;
  if (fix.action === "create_index") return `Add an index on ${fix.table} (${fix.columns.join(", ")})`;
  if (fix.action === "vacuum") return `Clean up the dead rows of ${fix.table}`;
  if (fix.action === "analyze") return `Refresh the statistics of ${fix.table}`;
  return `Rebuild the index ${fix.index}`;
}

const TOOLS: Record<string, string> = {
  get_top_queries: "Looked for the slowest queries",
  explain_query: "Read how the database runs the query",
  try_index: "Tested an index without creating it",
  make_test_query: "Built a test query from the question",
  describe_tables: "Read which tables and columns exist",
  get_activity: "Looked at old transactions and what sessions wait for",
  get_memory_use: "Read the memory settings",
  get_connections: "Counted the connections",
  get_health: "Measured storage, latency, lag and connections",
  find_blockers: "Checked who is waiting for a lock",
  get_index_usage: "Read the tables and their indexes",
  get_replication_status: "Checked the standby copy",
  search_runbooks: "Searched the written procedures",
};

export function toolWords(tool: string): string {
  return TOOLS[tool] ?? "Used a tool";
}

export function number(value: unknown): string {
  return typeof value === "number" ? value.toLocaleString("en-US") : "unknown";
}

/** "1 row", "2 rows". */
export function count(many: number, one: string): string {
  return `${number(many)} ${one}${many === 1 ? "" : "s"}`;
}

export function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** How long ago, in steps: a number that changes every second only distracts. */
export function ago(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 5000) * 5);
  return seconds < 60 ? `${seconds} s ago` : `${Math.floor(seconds / 60)} min ago`;
}

/** "18:21 UTC" today, "28 Dec, 18:21 UTC" before. The audit log uses UTC too. */
export function when(iso: string, now: number): string {
  const time = iso.slice(11, 16) + " UTC";
  if (iso.slice(0, 10) === new Date(now).toISOString().slice(0, 10)) return time;
  const day = new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
  return `${day}, ${time}`;
}

/** Milliseconds left as minutes and seconds, "8:05". */
export function clock(ms: number): string {
  const seconds = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}
