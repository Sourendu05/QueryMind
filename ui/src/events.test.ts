import assert from "node:assert/strict";
import { test } from "node:test";

import { byDay, eventWords, isProblem, kindOf, matches, NO_FILTERS } from "./events.ts";
import type { AuditLine } from "./types.ts";

const line = (parts: object) => ({
  id: 1, at: "2026-01-01T00:10:00Z", actor: "mcp", event: "tool:find_blockers", case_id: "3fa91c02-77", case_deleted: false,
  database: "shopdb", detail: { status: "ok" }, ...parts }) as AuditLine;

test("events are in plain words, and an unknown one is shown as it is", () => {
  assert.equal(eventWords(line({})), "checked who is waiting for a lock");
  assert.equal(eventWords(line({ event: "approval:approved" })), "approved a fix");
  assert.equal(eventWords(line({ event: "model_call", detail: { for: "ask-data" } })), "used the AI model to read a question");
  assert.equal(eventWords(line({ event: "something:new" })), "something:new");
  assert.deepEqual(["executed", "tool:x", "ask:query", "mode:auto", "denied:approver_only"].map(kindOf),
    ["Approvals and fixes", "Agent steps", "Questions and SQL", "Settings and access", "Settings and access"]);
  assert.deepEqual([line({}), line({ event: "sql:refused" }), line({ detail: { status: "error" } })].map(isProblem), [false, true, true]);
});

test("every filter must match", () => {
  const wanted = (parts: object) => matches(line({}), { ...NO_FILTERS, ...parts });
  assert.ok(wanted({}));
  assert.ok(wanted({ kind: "Agent steps", person: "Agent", database: "shopdb", caseId: " 3FA91", text: "BLOCKERS" }));
  assert.ok(!wanted({ caseId: "a91" })); // the start of the ID, not the middle
  assert.ok(!wanted({ kind: "Demo" }));
  assert.ok(!matches(line({ database: null }), { ...NO_FILTERS, database: "shopdb" }));
  assert.ok(matches(line({ database: null, event: "demo:lock" }), { ...NO_FILTERS, database: "shopdb" }));
  assert.ok(matches(line({ database: null }), { ...NO_FILTERS, database: "not recorded" }));
});

test("days are UTC days, whatever the computer's own time is", () => {
  const days = byDay([line({}), line({ at: "2025-12-31T23:50:00Z" }), line({ at: "2025-12-31T01:00:00Z" })]);
  assert.deepEqual(days.map(([name, lines]) => [name, lines.length]),
    [["Thursday, 1 January 2026", 1], ["Wednesday, 31 December 2025", 2]]);
});
