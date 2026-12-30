// One case. The answer comes first; the proof is one click away.

import * as m from "motion/react-m";
import { useState } from "react";

import { api, ApiError } from "./api.ts";
import { DeleteNote } from "./CaseList.tsx";
import { Evidence } from "./Evidence.tsx";
import { Offer } from "./Offer.tsx";
import { Button, Confirm, Details, LINK, Status, useAction, useNow } from "./parts.tsx";
import { Result } from "./Result.tsx";
import { Timeline } from "./Timeline.tsx";
import type { AuditLine, Case, Role } from "./types.ts";
import { capital, headline, isBusy, isExpired, KINDS, modelFailed, statusOf, wasStopped } from "./words.ts";

export function CaseView({ it, steps, role, onChange }: {
  it: Case; steps: AuditLine[]; role: Role; onChange: () => void;
}) {
  const now = useNow(it.status === "awaiting_approval");
  const [status, tone] = statusOf(it, now);
  const title = headline(it, now);
  const finished = !isBusy(it);
  return (
    <article>
      <p className="text-sm break-words text-muted">Asked about {it.database}: {it.question}</p>
      <div aria-live="polite">
        <m.h2 key={title} initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }}
              className="mt-1 mb-2 text-2xl leading-snug font-semibold text-balance">
          {title}
        </m.h2>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <Status tone={tone}>{status}</Status>
          {finished && it.diagnosis && <Kind of={it.diagnosis.diagnosis} />}
        </div>
      </div>
      <Stop it={it} role={role} onChange={onChange} />
      {it.diagnosis?.answer && <p className="mt-4 max-w-prose break-words whitespace-pre-line">{it.diagnosis.answer}</p>}

      <Result it={it} />
      {it.proposal && it.status === "awaiting_approval" && (
        <Offer it={it} role={role} now={now} expired={isExpired(it, now)} onChange={onChange} />
      )}
      {finished && <WhatNow it={it} steps={steps} />}

      <Timeline it={it} steps={steps} live={!finished} />
      {finished && (
        <div className="mt-6 border-b border-line">
          <Details title="Show evidence" hint="plan, statistics, blockers, replication, runbooks">
            <Evidence it={it} />
          </Details>
          {it.proposal && it.status !== "awaiting_approval" && (
            <Details title="Show the suggested fix" hint="SQL, risk, how to undo">
              <Offer it={it} role={role} now={now} expired={false} onChange={onChange} />
            </Details>
          )}
          <Details title="Case ID and report"><Report id={it.case_id} /></Details>
        </div>
      )}
      {finished && role === "approver" && <DeleteCase id={it.case_id} onChange={onChange} />}
    </article>
  );
}

/** What kind of problem it is. Each kind has its own colour, and always its name too. */
function Kind({ of }: { of: string }) {
  const [name, hue] = KINDS[of] ?? KINDS.unknown;
  return (
    <span data-hue={hue} className="inline-flex items-center gap-2 rounded border border-hue bg-tint px-2 py-0.5 text-sm font-medium text-hue">
      <span aria-hidden="true" className="h-2.5 w-2.5 rounded-[2px] bg-hue" />
      <span className="sr-only">Kind of problem: </span>
      {name}
    </span>
  );
}

/** Only while the agent is looking. A fix that runs is never stopped halfway. */
function Stop({ it, role, onChange }: { it: Case; role: Role; onChange: () => void }) {
  const { busy, run, message } = useAction();
  const looking = it.working && ["received", "investigating"].includes(it.status);
  const allowed = role === "approver" || it.source === "person";
  const stop = () => run(async () => {
    try {
      await api("POST", `/cases/${encodeURIComponent(it.case_id)}/stop`);
    } finally {
      onChange();
    }
  });
  return (
    <>
      {looking && allowed && !it.stopping && <div className="mt-3"><Button busy={busy} onClick={stop}>Stop</Button></div>}
      {message}
    </>
  );
}

function DeleteCase({ id, onChange }: { id: string; onChange: () => void }) {
  const [asking, setAsking] = useState(false);
  async function remove() {
    const done = await api<{ kept: { reason: string }[] }>("POST", "/cases/delete", { case_ids: [id] });
    if (done.kept.length) throw new ApiError(409, `Not deleted: ${done.kept[0].reason}.`);
    location.hash = "#/case";
    onChange();
  }
  return (
    <div className="mt-4">
      <Button onClick={() => setAsking(true)}>Delete this case</Button>
      {asking && (
        <Confirm title="Delete this case?" action="Delete" onYes={remove} onClose={() => setAsking(false)}><DeleteNote /></Confirm>
      )}
    </div>
  );
}

/** Why it ended this way, and what a person can do. Nothing here runs by itself. */
function WhatNow({ it, steps }: { it: Case; steps: AuditLine[] }) {
  const last = steps.findLast((line) => line.event === "status:escalated");
  const reasons = [...(it.decision?.reasons ?? [])];
  const reason = it.execution?.reason ?? (it.status === "escalated" && !reasons.length ? last?.detail.reason : null);
  if (typeof reason === "string") reasons.push(reason);
  const tryAgain = "Nothing was changed. Ask again in a few minutes. If it keeps failing, "
    + "check the internet connection and the LLM settings in .env.";
  if (wasStopped(it)) return null; // the headline says it all
  const [first, ...others] = modelFailed(it) ? [tryAgain] : it.decision?.next_steps ?? [];
  const existing = reasons.some((text) => text.includes("already exists"));
  if (!reasons.length && !first && !it.follow_up) return null;
  return (
    <section className="mt-6 max-w-prose">
      {first && (
        <>
          <h2 className="font-semibold">What to do next</h2>
          <p className="break-words">{first}</p>
          {others.length > 0 && (
            <ul className="mt-2 list-disc pl-5">{others.map((text) => <li key={text} className="break-words">{text}</li>)}</ul>
          )}
        </>
      )}
      {reasons.length > 0 && (
        <>
          <h2 className="mt-4 font-semibold">Why nothing more was done</h2>
          <ul className="list-disc pl-5">{reasons.map((text) => <li key={text} className="break-words">{capital(text)}</li>)}</ul>
        </>
      )}
      {existing && <p className="mt-2">To run the story again, press Reset on the <a href="#/demo" className={LINK}>Demo page</a>.</p>}
      {it.follow_up && (
        <p className="mt-2">
          The change did not help enough, so the agent looked again:{" "}
          <a href={`#/case/${it.follow_up}`} className={LINK}>open the new case</a>.
        </p>
      )}
    </section>
  );
}

function Report({ id }: { id: string }) {
  const { busy, run, message } = useAction();
  function download() {
    run(async () => {
      const { markdown } = await api<{ markdown: string }>("GET", `/cases/${encodeURIComponent(id)}/report`);
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([markdown], { type: "text/markdown" }));
      link.download = `incident-${id.slice(0, 8)}.md`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    });
  }
  return (
    <>
      <p className="mb-3 font-mono text-sm break-all">{id}</p>
      <Button busy={busy} onClick={download}>Download the incident report</Button>
      {message}
    </>
  );
}
