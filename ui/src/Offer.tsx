// The suggested fix: exactly what would run, what it costs, and the two buttons.

import type { ReactNode } from "react";

import { api } from "./api.ts";
import { Button, Code, LINK, Message, useAction } from "./parts.tsx";
import type { Case, Role } from "./types.ts";
import { capital, clock, fixTitle, number } from "./words.ts";

export function Offer({ it, role, now, expired, onChange }: {
  it: Case; role: Role; now: number; expired: boolean; onChange: () => void;
}) {
  const fix = it.proposal!;
  const open = it.status === "awaiting_approval";
  // Never more than the full time: the two clocks can differ by a second.
  const left = it.expires_at ? Math.min(Date.parse(it.expires_at) - now, fix.approval_minutes * 60_000) : 0;
  return (
    <section className={open ? "mt-6 rounded border border-l-4 border-line border-l-accent bg-panel p-4 sm:p-5" : ""}>
      <h2 className="font-semibold break-words">{open && "Suggested fix: "}{fixTitle(it)}</h2>
      {fix.why && <p className="text-muted">Because {fix.why}.</p>}
      <h3 className="mt-3 text-sm text-muted">Exact SQL that would run</h3>
      <Code>{fix.sql}</Code>
      {fix.handle === "own" && it.own_query && (
        <>
          <h3 className="mt-3 text-sm text-muted">Test query that measures the effect. Is this the query you mean?</h3>
          <Code>{it.own_query}</Code>
          {it.assumed?.map((text) => <p key={text} className="border-l-4 border-wait pl-2 text-sm break-words">{text}</p>)}
        </>
      )}
      <dl className="mt-3 grid gap-x-4 sm:gap-y-2 sm:grid-cols-[8rem_minmax(0,1fr)] [&_dd]:mb-2 sm:[&_dd]:mb-1 [&_dt]:text-muted">
        <Fact name="Risk"><span className="capitalize">{it.diagnosis?.risk}</span></Fact>
        <Fact name="How to undo"><span className="break-words">{it.undo}</span></Fact>
        <Fact name="Trade-offs">{capital(it.diagnosis?.trade_offs.join("; ") || "none given")}</Fact>
        {fix.cost_before !== null && fix.cost_after !== null && (
          <Fact name="Test without creating it">
            The database estimates a cost of {number(Math.round(fix.cost_before))} now and{" "}
            {number(Math.round(fix.cost_after))} with the index. This is an estimate, not a time.
          </Fact>
        )}
        <Fact name="Proof afterwards">{capital(proof(it))}</Fact>
        {open && !it.working && (
          <Fact name="Time left">
            {expired ? "none" : <span className="font-mono">{clock(left)}</span>} of {fix.approval_minutes} minutes.
            An approval is used once.
          </Fact>
        )}
      </dl>
      {open && !it.working && (expired
        ? <p className="mt-4">Conditions may have changed. <a href="#/case" className={LINK}>Investigate again</a> to get a fresh suggestion.</p>
        : <Answer id={it.case_id} role={role} onChange={onChange} />)}
    </section>
  );
}

function Fact({ name, children }: { name: string; children: ReactNode }) {
  return <><dt>{name}</dt><dd>{children}</dd></>;
}

function proof(it: Case): string {
  const fix = it.proposal!;
  if (fix.action !== "create_index") return "the database's own numbers, right after the fix";
  if (fix.handle === "own") return "this case's own test query, timed before and after";
  if (fix.test_query) return `test query ${fix.test_query}, timed before and after`;
  return "the next real runs of the application's own query, for up to 24 hours";
}

function Answer({ id, role, onChange }: { id: string; role: Role; onChange: () => void }) {
  const { busy, run, message } = useAction();
  if (role !== "approver") return <Message tone="neutral">Only the approver key can approve or reject.</Message>;

  const send = (path: string) => run(async () => {
    try {
      await api("POST", `/cases/${encodeURIComponent(id)}/${path}`);
    } finally {
      onChange(); // also after an error: someone else may have answered
    }
  });
  return (
    <>
      <div className="mt-4 flex flex-wrap gap-3">
        <Button main busy={busy} onClick={() => send("approve?wait=false")}>Approve and measure</Button>
        <Button busy={busy} onClick={() => send("reject")}>Reject</Button>
      </div>
      {message}
    </>
  );
}
