import assert from "node:assert/strict";
import { test } from "node:test";

import type { Case } from "./types.ts";
import { ago, amount, clock, headline, isBusy, shortStatus, statusOf, when } from "./words.ts";

const NOW = Date.parse("2026-01-01T12:00:00Z");
const index = { action: "create_index", table: "orders", columns: ["customer_id"], cost_before: 13910, cost_after: 84 };

function make(parts: object): Case {
  return { status: "escalated", working: false, database: "shopdb", proposal: null, execution: null,
           diagnosis: null, blockers: [], ...parts } as unknown as Case;
}

test("each result gets its own headline", () => {
  const waiting = { status: "awaiting_approval", proposal: index };
  const cases: [object, string][] = [
    [{ status: "investigating", working: true }, "Looking for the cause in shopdb"],
    [{ ...waiting, expires_at: "2026-01-01T12:05:00Z" }, "A query on orders is slow, and an index should help"],
    [{ ...waiting, expires_at: "2026-01-01T11:59:00Z" }, "This suggestion is too old to approve"],
    [{ ...waiting, working: true, expires_at: "2026-01-01T11:59:00Z" }, "Applying the fix and measuring the result"],
    [{ proposal: index, status: "completed", execution: { executed: true, passed: true, improvement_percent: 99.1 } },
      "Fixed: the query is 99.1% faster"],
    [{ proposal: index, execution: { executed: true, passed: false, improvement_percent: 5 } },
      "The fix ran, but it did not solve the problem"],
    [{ proposal: index, execution: { executed: true, passed: null } }, "The fix is in place, but its effect is not proven"],
    [{ proposal: index, status: "verifying", execution: { executed: true, before: {} } },
      "The index is built. Its effect is being measured"],
    [{ proposal: index, execution: { reason: "rejected by approver" } }, "This fix was rejected. Nothing was changed"],
    [{ proposal: index, execution: { executed: false, reason: "the index already exists" } }, "The fix was not run"],
    [{ proposal: index, execution: { executed: false, failed: true } }, "The fix failed"],
    [{ proposal: { action: "vacuum", table: "stock" }, status: "completed",
       execution: { executed: true, passed: true, before: { dead_rows: 4000 }, after: { dead_rows: 0 } } },
      "Fixed: stock went from 4,000 to 0 dead rows"],
    [{ status: "completed", diagnosis: { diagnosis: "lock_wait" }, lock_seen: { rows: [{ waiter_pid: 7, blocker_pid: 5 }] } },
     "Session 7 had to wait for session 5. That lock has ended"],
    [{ status: "completed", diagnosis: { diagnosis: "lock_wait" }, blockers: [{ waiter_pid: 7, blocker_pid: 5 }] },
      "Session 7 is stuck waiting for session 5"],
    [{}, "The agent could not find the cause"],
    [{ decision: { reasons: ["stopped by a person"] } }, "This investigation was stopped. Nothing was changed"],
    [{ decision: { reasons: ["model: OpenAIConnectionError"] } },
      "The AI model gave no usable answer, so there is no diagnosis"],
  ];
  for (const [parts, expected] of cases) assert.equal(headline(make(parts), NOW), expected);
});

test("a better planner cost is never shown as a faster query", () => {
  const text = headline(make({ status: "awaiting_approval", proposal: index, expires_at: "2026-01-01T12:05:00Z" }), NOW);
  assert.doesNotMatch(text, /\d|%/);
});

test("the status says who has the next move", () => {
  assert.deepEqual(statusOf(make({ status: "completed" }), NOW), ["Diagnosed, nothing was changed", "neutral"]);
  assert.equal(statusOf(make({ status: "awaiting_approval", working: true }), NOW)[0], "Working");
  assert.equal(statusOf(make({ status: "investigating", working: true, stopping: true }), NOW)[0], "Stopping...");
  assert.equal(statusOf(make({ decision: { reasons: ["stopped by a person"] } }), NOW)[0], "Stopped");
  assert.equal(isBusy({ status: "verifying", working: false }), false);
});

test("the list of cases tells expired and stopped cases apart", () => {
  const row = (parts: object) => shortStatus({ status: "awaiting_approval", expires_at: null, ...parts } as never, NOW);
  assert.equal(row({ expires_at: "2026-01-01T12:05:00Z" }), "Waiting for approval");
  assert.equal(row({ expires_at: "2026-01-01T11:59:00Z" }), "Expired");
  assert.equal(row({ status: "escalated", stopped: true }), "Stopped");
  assert.equal(row({ status: "escalated", rejected: true }), "Rejected");
  assert.equal(row({ status: "investigating", stopped: true }), "Working");
});

test("times are short, and in UTC", () => {
  assert.equal(when("2026-01-01T09:05:00Z", NOW), "09:05 UTC");
  assert.equal(when("2025-12-28T18:21:59Z", NOW), "28 Dec, 18:21 UTC");
  assert.deepEqual([ago(-5), ago(12_400), ago(59_999), ago(125_000)], ["0 s ago", "10 s ago", "55 s ago", "2 min ago"]);
});

test("the time left never goes below zero", () => {
  assert.deepEqual([clock(485_000), clock(59_100), clock(-5)], ["8:05", "1:00", "0:00"]);
});

test("a health number is shown with its unit, and the headline names the limit", () => {
  const show = (name: string, unit: string, value: number) => amount({ name, unit, value });
  assert.equal(show("storage_free", "bytes", 1.5 * 1024 ** 3), "1.5 GB free");
  assert.equal(show("replica_lag_bytes", "bytes", 0), "0 bytes behind");
  assert.equal(show("read_latency", "ms", 0.123), "0.12 ms");
  assert.equal(show("write_latency", "ms", 0.00213), "0.0021 ms"); // never rounded to 0
  assert.equal(show("connections_percent", "percent", 12), "12%");
});
