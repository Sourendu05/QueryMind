// Every real tool call of a case, as the audit log recorded it. Nothing is made up:
// a step appears only when the tool has answered.

import * as m from "motion/react-m";

import type { AuditLine, Case } from "./types.ts";
import { toolWords } from "./words.ts";

const EVENTS: Record<string, string> = {
  "case:stop_asked": "A person pressed Stop",
  "approval:approved": "Approved",
  "approval:rejected": "Rejected",
  executing: "Started the fix",
  executed: "Ran the fix",
  execution_refused: "Did not run the fix",
};

export function Timeline({ it, steps, live }: { it: Case; steps: AuditLine[]; live: boolean }) {
  const shown = steps.filter((line) => line.event.startsWith("tool:") || line.event in EVENTS);
  if (!shown.length && !live) return null;
  let toolNumber = 0;
  return (
    <section className="mt-8">
      <h2 className="font-semibold">What the agent did</h2>
      {it.trace && (
        <p className="flex flex-wrap gap-x-5 text-sm text-muted">
          <span><Square look="border-agent bg-agent" /> chosen by the AI model</span>
          <span><Square look="border-check bg-check" /> checked by code</span>
        </p>
      )}
      <ol className="mt-2 ml-1 border-l-2 border-line">
        {shown.map((line) => {
          // The audit log and the trace list the same tool calls in the same order.
          const by = line.event.startsWith("tool:") ? it.trace?.[toolNumber++]?.by : undefined;
          return <Step key={line.id} line={line} by={by} queries={it.queries ?? {}} />;
        })}
        {live && (
          <li className="relative py-1.5 pl-5 text-muted">
            <Dot look="loading border-accent bg-page" />
            {it.stopping ? "Finishing the current step, then stopping..."
              : shown.length ? "Working on the next step..." : "Waiting for the first step..."}
          </li>
        )}
      </ol>
    </section>
  );
}

function Step({ line, by, queries }: { line: AuditLine; by?: string; queries: Record<string, string> }) {
  const tool = line.event.startsWith("tool:") ? line.event.slice(5) : null;
  const { status, error, duration_ms: ms, args } = line.detail as {
    status?: string; error?: string; duration_ms?: number; args?: Record<string, string>;
  };
  const failed = status === "error" || line.event === "execution_refused";
  const automatic = line.actor === "permission" ? ", by the Auto permission" : "";
  const byCode = by !== undefined && by !== "agent";
  const dot = failed ? "border-bad bg-bad" : !tool ? "border-accent bg-accent"
    : byCode ? "border-check bg-check" : by ? "border-agent bg-agent" : "border-muted bg-muted";
  return (
    <m.li initial={{ opacity: 0, x: -8 }} animate={{ opacity: 1, x: 0 }} className="relative py-1.5 pl-5">
      <Dot look={dot} />
      <div className="flex flex-wrap items-baseline gap-x-3">
        <span>{tool ? toolWords(tool) : EVENTS[line.event] + automatic}</span>
        {tool && <span className="font-mono text-[13px] text-muted">{tool}</span>}
        {status && status !== "ok" && <span className={failed ? "text-bad" : "text-muted"}>{error ?? status}</span>}
        {ms !== undefined && <span className="ml-auto font-mono text-[13px] text-muted">{Math.round(ms)} ms</span>}
      </div>
      <Inputs args={args ?? {}} queries={queries} />
      {byCode && <span className="sr-only">Checked by code</span>}
    </m.li>
  );
}

/** What the tool was asked. A query is named by a handle, so its text is shown instead. */
function Inputs({ args, queries }: { args: Record<string, string>; queries: Record<string, string> }) {
  const { handle, table, columns, ...others } = args;
  const words = [table && `${table} (${columns})`, ...Object.values(others)].filter(Boolean).join(", ");
  return (
    <>
      {words && <p className="text-sm break-words text-muted">{words}</p>}
      {handle && (queries[handle]
        ? <p className="line-clamp-2 font-mono text-[13px] break-words text-muted" title={queries[handle]}>{queries[handle]}</p>
        : <p className="text-sm text-muted">one of the queries it found</p>)}
    </>
  );
}

function Dot({ look }: { look: string }) {
  return <span aria-hidden="true" className={`absolute top-3 -left-[6px] size-2.5 border-2 ${look}`} />;
}

function Square({ look }: { look: string }) {
  return <span aria-hidden="true" className={`mr-1 inline-block size-2.5 border-2 ${look}`} />;
}
