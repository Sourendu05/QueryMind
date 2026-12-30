// Who waits for a lock right now, on the server of the chosen database.

import { useEffect, useState } from "react";

import { api, messageOf } from "./api.ts";
import { Code, Loading, Message, Section, Status } from "./parts.tsx";
import type { Blocker } from "./types.ts";
import { count, number } from "./words.ts";

const EVERY = 10_000; // most locks end within a minute, so look more often than at the rest

interface Locks {
  status: string;
  reason: string | null;
  waiting: Blocker[];
  deadlocks?: number;
  counted_since?: string | null;
}

export function LocksNow({ database }: { database: string }) {
  const [locks, setLocks] = useState<Locks | null>(null);
  const [problem, setProblem] = useState("");
  useEffect(() => {
    let old = false;
    const look = () => {
      if (document.visibilityState !== "visible") return;
      api<Locks>("GET", `/databases/${encodeURIComponent(database)}/locks`).then((found) => {
        if (old) return;
        setLocks(found);
        setProblem("");
      }, (error) => { if (!old) setProblem(messageOf(error)); });
    };
    setLocks(null);
    look();
    const timer = setInterval(look, EVERY);
    return () => { old = true; clearInterval(timer); };
  }, [database]);

  return (
    <Section title={`Locks now on ${database}`} note="A lock lets one session change a row while others wait their turn. Read again every 10 seconds, for the whole server.">
      <div aria-live="polite">
        {problem && <Message tone="bad">{problem}</Message>}
        {!locks && !problem && <Loading what="the locks" lines={2} />}
        {locks && locks.status !== "ok" && <p>Unavailable: {locks.reason}</p>}
        {locks?.status === "ok" && !locks.waiting.length && <Status tone="good">Nobody is waiting for a lock</Status>}
        {locks && locks.waiting.length > 0 && (
          <Status tone="wait">{count(new Set(locks.waiting.map((row) => row.waiter_pid)).size, "session")} waiting for a lock. None is ended automatically</Status>
        )}
      </div>
      {locks?.waiting.map((row) => <Wait key={`${row.waiter_pid} ${row.blocker_pid}`} row={row} />)}
      {locks?.deadlocks !== undefined && (
        <p className="mt-3 max-w-prose text-sm">
          <span className="font-medium">Deadlocks: {number(locks.deadlocks)}</span>{" "}
          {locks.counted_since ? `since ${locks.counted_since.slice(0, 16)}` : "since the database was created"}.{" "}
          <span className="text-muted">
            A lock wait ends when the other session is done. In a deadlock two sessions wait for each other, which would
            never end, so PostgreSQL itself cancels one of them.
          </span>
        </p>
      )}
    </Section>
  );
}

function Wait({ row }: { row: Blocker }) {
  const seconds = (value: unknown) => (typeof value === "number" ? `${Math.round(value)} s` : "an unknown time");
  return (
    <div className="mt-3 border-l-4 border-wait pl-3">
      <p>
        <strong className="font-semibold">Session {row.waiter_pid}</strong> ({String(row.waiter_user)}) has waited{" "}
        {seconds(row.waiting_seconds)} for <strong className="font-semibold">session {row.blocker_pid}</strong>{" "}
        ({String(row.blocker_user)}), whose transaction has been open for {seconds(row.blocker_open_seconds)}.
      </p>
      <p className="mt-1 text-sm text-muted">It wants to run:</p>
      <Code>{String(row.waiter_query)}</Code>
      <p className="mt-1 text-sm text-muted">The other session last ran:</p>
      <Code>{String(row.blocker_query)}</Code>
    </div>
  );
}
