// The audit log in plain words. The raw line stays one click away on the page.

import type { AuditLine } from "./types.ts";
import { LAB, toolWords } from "./words.ts";

const WHO: Record<string, string> = {
  approver: "Approver", viewer: "Viewer", agents: "Agent", mcp: "Agent", executor: "App", watcher: "Watcher",
  permission: "Auto permission",
};
export const who = (actor: string) => WHO[actor] ?? actor;

const WORDS: Record<string, string> = {
  "status:received": "opened a case",
  "status:investigating": "started looking for the cause",
  "status:proposed": "checked its suggestion against the safety rules",
  "status:awaiting_approval": "asked for approval of a fix",
  "status:executing": "started a fix",
  "status:verifying": "started measuring the result",
  "status:completed": "finished the case",
  "status:escalated": "handed the case to a person",
  "case:deleted": "deleted a case from the list",
  "case:stop_asked": "stopped an investigation",
  "approval:approved": "approved a fix",
  "approval:rejected": "rejected a fix",
  executed: "ran a fix",
  execution_refused: "did not run a fix",
  model_call: "asked the AI model",
  "sql:run": "ran a SELECT",
  "sql:refused": "typed SQL that was refused",
  "ask:query": "asked a question about the data",
  "ask:refused": "asked for a change in the data, which was refused",
  "ask:unclear": "asked a question that was not clear",
  "ask:cannot_answer": "asked a question the data can't answer",
  "ask:failed": "asked a question that failed",
  "change_request:rejected": "asked for a change that is not allowed",
  "change_request:allow_listed": "asked about an allowed change",
  "denied:approver_only": "was refused: only the approver may do that",
  "demo:lock": "locked an order for the demo",
  "demo:release": "released the demo lock",
  "demo:reset": "reset the demo",
  "demo:slow": "made a query slow for the demo",
  "mode:watch": "set a database to Watch",
  "mode:ask": "set a database to Ask",
  "mode:auto": "set a database to Auto",
  "mode:stop_all": "stopped Auto",
  "test_queries:on": "allowed test queries on a database",
  "test_queries:off": "switched off test queries on a database",
};

export function eventWords(line: AuditLine): string {
  if (line.event === "model_call" && line.detail.for === "ask-data") return "used the AI model to read a question";
  if (line.event.startsWith("tool:")) {
    const words = toolWords(line.event.slice(5));
    return words[0].toLowerCase() + words.slice(1);
  }
  return WORDS[line.event] ?? line.event;
}

/** The refusals and errors, which someone who reads the log looks for first. */
export function isProblem(line: AuditLine): boolean {
  return /refused|rejected|denied|failed|escalated/.test(line.event) || line.detail.status === "error";
}

export const KINDS = ["Cases", "Approvals and fixes", "Agent steps", "Questions and SQL", "Demo", "Settings and access"] as const;

export function kindOf(event: string): (typeof KINDS)[number] {
  const start = event.split(":")[0];
  if (["status", "case"].includes(start)) return "Cases";
  if (["approval", "executed", "execution_refused"].includes(start)) return "Approvals and fixes";
  if (["tool", "model_call"].includes(start)) return "Agent steps";
  if (["sql", "ask", "change_request"].includes(start)) return "Questions and SQL";
  return start === "demo" ? "Demo" : "Settings and access";
}

export interface Filters { kind: string; person: string; database: string; caseId: string; text: string }
export const NO_FILTERS: Filters = { kind: "", person: "", database: "", caseId: "", text: "" };
export const NOT_RECORDED = "not recorded";
/** The demo buttons only exist for the lab, so their lines do not name it. */
export const databaseOf = (line: AuditLine) => line.database ?? (line.event.startsWith("demo:") ? LAB : NOT_RECORDED);

export function matches(line: AuditLine, wanted: Filters): boolean {
  const all = `${who(line.actor)} ${eventWords(line)} ${line.event} ${line.case_id ?? ""} ${JSON.stringify(line.detail)}`;
  return (!wanted.kind || kindOf(line.event) === wanted.kind)
    && (!wanted.person || who(line.actor) === wanted.person)
    && (!wanted.database || databaseOf(line) === wanted.database)
    && (line.case_id ?? "").startsWith(wanted.caseId.trim().toLowerCase())
    && all.toLowerCase().includes(wanted.text.trim().toLowerCase());
}

/** Lines of one UTC day together, in the order they came. */
export function byDay(lines: AuditLine[]): [string, AuditLine[]][] {
  const days = new Map<string, AuditLine[]>();
  for (const line of lines) {
    const day = line.at.slice(0, 10);
    days.set(day, [...(days.get(day) ?? []), line]);
  }
  const name = (day: string) => new Date(day).toLocaleDateString("en-GB", {
    weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
  return [...days].map(([day, found]) => [name(day), found]);
}
