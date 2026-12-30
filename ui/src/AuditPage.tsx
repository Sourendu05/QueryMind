// What the app did, how long it took and what it cost.

import * as m from "motion/react-m";
import { type ReactNode, useEffect, useState } from "react";

import { Activity } from "./Activity.tsx";
import { api, messageOf } from "./api.ts";
import { Button, Loading, Message, Section, Table, useAction } from "./parts.tsx";
import type { Row } from "./types.ts";
import type { News } from "./useNews.ts";
import { count, number, toolWords } from "./words.ts";

const VIEWS = { overview: "Overview", activity: "Activity", now: "Database now" };

export default function AuditPage({ database, view, news }: { database: string; view?: string; news: News }) {
  const shown = view && view in VIEWS ? view : "overview";
  return (
    <>
      <h1 className="mt-2 text-2xl font-semibold">Audit and metrics</h1>
      <nav aria-label="Audit views" className="mt-3 flex gap-x-5 border-b border-line">
        {Object.entries(VIEWS).map(([name, title]) => (
          <a key={name} href={`#/audit/${name}`} aria-current={shown === name ? "page" : undefined}
             className="-mb-px border-b-2 border-transparent py-2 text-muted hover:text-ink aria-[current]:border-accent aria-[current]:font-medium aria-[current]:text-accent">
            {title}
          </a>
        ))}
      </nav>
      <m.div key={shown} initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }}>
        {shown === "overview" && <Overview news={news} />}
        {shown === "activity" && <Activity news={news} />}
        {shown === "now" && <DatabaseNow database={database} />}
      </m.div>
    </>
  );
}

interface Tool { tool: string; calls: number; errors: number; avg_ms: number }
interface Metrics {
  cases: Record<string, number>;
  tools: Tool[];
  model: { calls: number; input_tokens: number; output_tokens: number; estimated_cost_usd: number | null };
}

function Overview({ news }: { news: News }) {
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [problem, setProblem] = useState("");
  useEffect(() => {
    let current = true;
    api<Metrics>("GET", "/metrics").then((found) => { if (current) { setMetrics(found); setProblem(""); } })
      .catch((error) => { if (current) setProblem(messageOf(error)); });
    return () => { current = false; };
  }, [news.count]);
  if (!metrics) return problem ? <Message tone="bad">{problem}</Message> : <Loading what="the totals" lines={4} />;

  const { calls, input_tokens, output_tokens, estimated_cost_usd: cost } = metrics.model;
  const facts = [["AI model calls", number(calls)], ["Input tokens", number(input_tokens)],
                 ["Output tokens", number(output_tokens)], ["Estimated cost", cost === null ? "unknown" : `$${cost}`]];
  const cases = Object.entries(metrics.cases).sort((a, b) => b[1] - a[1]);
  const tools = [...metrics.tools].sort((a, b) => b.calls - a.calls);
  return (
    <>
      {problem && <Message tone="bad">{problem}</Message>}
      <dl className="mt-5 flex flex-wrap gap-x-10 gap-y-3">
        {facts.map(([name, value]) => (
          <div key={name} className="border-l-4 border-accent pl-3">
            <dt className="text-sm text-muted">{name}</dt><dd className="font-mono text-lg">{value}</dd>
          </div>
        ))}
      </dl>
      <p className="mt-2 text-sm text-muted">
        The agent's calls and the questions about the data, also those of deleted cases. The runbook search is not counted.
      </p>
      <Section title="Cases by status" note="Cases in the list. Deleted ones are left out.">
        {!cases.length && <p className="text-muted">No cases yet.</p>}
        <ul className="max-w-2xl">
          {cases.map(([status, many]) => (
            <Bar key={status} name={STATUSES[status] ?? status} many={many} most={cases[0][1]} look={LOOKS[status] ?? "bg-muted"} />
          ))}
        </ul>
      </Section>
      <Section title="Tool calls, time and errors" note="A tool is one read-only question the agent can ask the database.">
        {!tools.length && <p className="text-muted">No tool was used yet.</p>}
        <ul className="max-w-2xl">
          {tools.map((it) => (
            <Bar key={it.tool} name={toolWords(it.tool)} many={it.calls} most={tools[0].calls} look="bg-agent"
                 note={<>
                   <span className="font-mono">{it.tool}</span>, {it.avg_ms} ms on average,{" "}
                   <span className={it.errors ? "font-medium text-bad" : ""}>{count(it.errors, "error")}</span>
                 </>} />
          ))}
        </ul>
      </Section>
    </>
  );
}

const STATUSES: Record<string, string> = {
  completed: "Completed", escalated: "Handed to a person", awaiting_approval: "Waiting for approval", verifying: "Measuring",
  executing: "Applying a fix", investigating: "Investigating", received: "Received", proposed: "Checking a suggestion",
};
const LOOKS: Record<string, string> = { completed: "bg-good", escalated: "bg-bad", awaiting_approval: "bg-wait", verifying: "bg-wait" };

function Bar({ name, many, most, look, note }: { name: string; many: number; most: number; look: string; note?: ReactNode }) {
  return (
    <li className="py-1.5">
      <div className="flex justify-between gap-4"><span>{name}</span><span className="font-mono">{number(many)}</span></div>
      <div aria-hidden="true" className="h-2 bg-soft">
        <m.div initial={{ scaleX: 0 }} animate={{ scaleX: 1 }} transition={{ duration: 0.4, ease: "easeOut" }}
               className={`h-full origin-left ${look}`} style={{ width: `${(many / most) * 100}%` }} />
      </div>
      {note && <p className="text-sm text-muted">{note}</p>}
    </li>
  );
}

interface Answer<T> { status: string; reason: string | null; data: T }
interface Now { top_queries: Answer<Row[]>; index_usage: Answer<{ tables: Row[]; indexes: Row[] }> }

/** A button, because reading these also runs tools and adds audit lines. */
function DatabaseNow({ database }: { database: string }) {
  const [now, setNow] = useState<Now | null>(null);
  const { busy, run, message } = useAction();
  const load = () => run(async () => setNow(await api<Now>("GET", `/database?database=${encodeURIComponent(database)}`)));
  return (
    <Section title={`${database} right now`} note="Read only when you press the button, because each read adds lines to the audit log.">
      <Button busy={busy} onClick={load}>{busy ? "Loading..." : "Load top queries and index usage"}</Button>
      {message}
      {now && (
        <>
          <h3 className="mt-4 font-medium">Top queries</h3>
          {now.top_queries.status === "ok" ? <Table label="Top queries" rows={now.top_queries.data} />
            : <Message tone="wait">Unavailable: {now.top_queries.reason}</Message>}
          <h3 className="mt-4 font-medium">Tables and indexes</h3>
          {now.index_usage.status === "ok" ? (
            <>
              <Table label="Tables" rows={now.index_usage.data.tables} />
              <Table label="Indexes" rows={now.index_usage.data.indexes} />
            </>
          ) : <Message tone="wait">Unavailable: {now.index_usage.reason}</Message>}
        </>
      )}
    </Section>
  );
}
