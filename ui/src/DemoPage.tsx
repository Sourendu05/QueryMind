// Buttons that make something go wrong in the lab, and a box to ask about the data.

import { type ReactNode, useEffect, useState } from "react";

import { api, messageOf } from "./api.ts";
import { AskData } from "./AskData.tsx";
import { Button, LINK, Message, Section, Status, useAction, useNow } from "./parts.tsx";
import type { Role } from "./types.ts";
import type { News } from "./useNews.ts";
import { capital, LAB } from "./words.ts";

export function DemoPage({ role, database, hasSqlBox, news }: {
  role: Role; database: string; hasSqlBox: boolean; news: News;
}) {
  return (
    <>
      <h1 className="mt-2 text-2xl font-semibold">Demo</h1>
      {database !== LAB && <p className="mt-2">The demo buttons only work on {LAB}. Other databases have none.</p>}
      {database === LAB && <DemoButtons role={role} news={news} />}
      {hasSqlBox ? <AskData database={database} onAsked={news.askNow} />
        : <p className="mt-6">{database} has no login for questions about its data.</p>}
    </>
  );
}

function DemoButtons({ role, news }: { role: Role; news: News }) {
  const approver = role === "approver";
  return (
    <>
      {!approver && <p className="mt-2">Only the approver key can use the demo buttons.</p>}
      <Section title="Lock wait" note="One session locks an order and a second one waits. It releases itself after 120 seconds.">
        <Lock approver={approver} news={news} />
      </Section>
      {approver && (
        <>
          <Section title="Make a query slow" note="Runs one test query many times. Then ask about it on the Case page.">
            <SlowQuery onDone={news.askNow} />
          </Section>
          <Section title="Start again" note="Removes the agent's indexes, ends the lock and runs the usual slow query again.">
            <ResetButton onDone={news.askNow} />
          </Section>
        </>
      )}
    </>
  );
}

const Buttons = ({ children }: { children: ReactNode }) => <div className="flex flex-wrap items-end gap-3">{children}</div>;

interface LockState { locked: boolean; blocker_pid?: number; waiter_pid?: number; releases_at?: string }

function Lock({ approver, news }: { approver: boolean; news: News }) {
  const [state, setState] = useState<LockState | null>(null);
  const { busy, run, message } = useAction();
  const now = useNow(Boolean(state?.locked));
  // Not from the buttons: the lock can also end by itself, or in another window.
  useEffect(() => {
    let current = true;
    api<LockState>("GET", "/demo/state").then((found) => { if (current) setState(found); })
      .catch(() => {}); // the line at the top already says that the API does not answer
    return () => { current = false; };
  }, [news.count]);

  const press = (path: string, words: (done: { released?: boolean }) => string | void) => run(async () => {
    const done = await api<{ released?: boolean }>("POST", path);
    setState(await api<LockState>("GET", "/demo/state"));
    news.askNow();
    return words(done);
  });
  const left = state?.releases_at ? Math.max(0, Math.ceil((Date.parse(state.releases_at) - now) / 1000)) : 0;
  return (
    <>
      <div className="my-3" aria-live="polite">
        {!state ? <Status tone="neutral">Checking...</Status>
          : !state.locked ? <Status tone="neutral">Nothing is locked</Status> : (
            <>
              <Status tone="wait">Locked: session {state.waiter_pid} waits for session {state.blocker_pid}</Status>
              <p className="mt-1 text-sm text-muted">
                It ends by itself in <span aria-live="off" className="font-mono">{left}</span> seconds.{" "}
                <a href="#/case" className={LINK}>Ask why an update hangs</a>
              </p>
            </>
          )}
      </div>
      {approver && (
        <Buttons>
          <Button busy={busy} disabled={state?.locked} onClick={() => press("/demo/lock", () => {})}>Lock</Button>
          <Button busy={busy} disabled={state?.locked === false}
                  onClick={() => press("/demo/release", (done) => (done.released ? "Released." : "Nothing was locked."))}>
            Release
          </Button>
        </Buttons>
      )}
      {message}
    </>
  );
}

function SlowQuery({ onDone }: { onDone: () => void }) {
  const [queries, setQueries] = useState<{ query_id: string; title: string }[]>([]);
  const [chosen, setChosen] = useState("Q1");
  const [problem, setProblem] = useState("");
  const { busy, run, message } = useAction();
  useEffect(() => {
    api<typeof queries>("GET", "/demo/queries").then(setQueries).catch((error) => setProblem(messageOf(error)));
  }, []);
  const start = () => run(async () => {
    const done = await api<{ title: string; median_ms: number }>("POST", `/demo/slow/${chosen}`);
    onDone();
    return `Done: ${done.title} takes ${done.median_ms} ms.`;
  });
  return (
    <>
      <Buttons>
        <label className="min-w-0">
          <span className="block text-sm text-muted">Test query</span>
          <select value={chosen} onChange={(event) => setChosen(event.target.value)}
                  className="min-h-10 max-w-full rounded border border-muted bg-panel px-2">
            {queries.map((query) => <option key={query.query_id} value={query.query_id}>{capital(query.title)}</option>)}
          </select>
        </label>
        <Button busy={busy} disabled={!queries.length} onClick={start}>{busy ? "Running..." : "Run it"}</Button>
      </Buttons>
      {problem && <Message tone="bad">{problem}</Message>}
      {message}
    </>
  );
}

function ResetButton({ onDone }: { onDone: () => void }) {
  const { busy, run, message } = useAction();
  const reset = () => run(async () => {
    const done = await api<{ q1_median_ms: number }>("POST", "/demo/reset");
    onDone();
    return `Reset done. The slow query takes ${done.q1_median_ms} ms.`;
  });
  return <><Button busy={busy} onClick={reset}>{busy ? "Resetting..." : "Reset"}</Button>{message}</>;
}
