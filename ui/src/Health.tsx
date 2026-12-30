// The health numbers of one database: a value or the reason why there is none, a small
// chart, and where the number comes from. Which value is too high is decided by the API.

import { useEffect, useState } from "react";

import { api, messageOf } from "./api.ts";
import { Loading, Message, Status } from "./parts.tsx";
import type { Reading } from "./types.ts";
import { amount, capital } from "./words.ts";

/** One line on the page can show two readings of the same thing. The first one is charted. */
const LINES: { label: string; names: string[]; hue: string; help: string }[] = [
  { label: "Connections in use", names: ["connections_percent", "connections_in_use", "connections_maximum"],
    hue: "text-blue", help: "When all are used, nobody else can connect." },
  { label: "Time to connect", names: ["connect_time"], hue: "text-teal",
    help: "Connection lag: how long it takes to open one new connection." },
  { label: "Read latency", names: ["read_latency"], hue: "text-violet",
    help: "Average time of one read, as PostgreSQL sees it. A tiny value means that the server's memory answered." },
  { label: "Write latency", names: ["write_latency"], hue: "text-pink",
    help: "Average time of one write to disk, as PostgreSQL sees it." },
  { label: "Disk read latency", names: ["disk_read_latency"], hue: "text-violet",
    help: "The same, measured by Amazon at the disk itself." },
  { label: "Disk write latency", names: ["disk_write_latency"], hue: "text-pink",
    help: "The same, measured by Amazon at the disk itself." },
  { label: "Free storage", names: ["storage_free_percent", "storage_free"], hue: "text-indigo",
    help: "A database stops when its disk is full." },
  { label: "Standby lag", names: ["replica_lag_seconds", "replica_lag_bytes"], hue: "text-steel",
    help: "How far the live copy is behind its primary." },
  { label: "Replica lag", names: ["cloudwatch_lag"], hue: "text-steel", help: "The same, measured by Amazon." },
];
const POINTS = 60; // an hour, at one a minute

/** Measured when the page opens, and again each time the databases are checked. */
export function LiveHealth({ database, checkedAt }: { database: string; checkedAt: number }) {
  const [history, setHistory] = useState<Reading[][]>([]);
  const [problem, setProblem] = useState("");
  useEffect(() => {
    let old = false;
    api<Reading[]>("GET", `/databases/${encodeURIComponent(database)}/health`).then((rows) => {
      if (old) return;
      setHistory((before) => [...before, rows].slice(-POINTS));
      setProblem("");
    }, (error) => { if (!old) setProblem(messageOf(error)); });
    return () => { old = true; };
  }, [database, checkedAt]);

  return (
    <section aria-label={`Health of ${database}`} className="mt-4">
      <h3 className="font-semibold">Health</h3>
      <p className="text-sm text-muted">Measured every minute. The lines start when you open this page; the mark on a bar is the limit.</p>
      {problem && <Message tone="bad">{problem}</Message>}
      {!history.length && !problem && <Loading what="the health numbers" lines={4} />}
      {history.length > 0 && <HealthList history={history} hide="Free storage" />}
    </section>
  );
}

/** history: one list of readings for each time they were measured, the newest last. */
export function HealthList({ history, hide }: { history: Reading[][]; hide?: string }) {
  const newest = history[history.length - 1];
  return (
    <ul className="mt-2 border-t border-line">
      {LINES.filter((line) => line.label !== hide).map((line) => {
        const found = line.names.map((name) => newest.find((it) => it.name === name)).filter((it) => it !== undefined);
        if (!found.length) return null;
        const measured = found.filter((it) => it.status === "ok");
        const reasons = [...new Set(found.map((it) => it.reason).filter(Boolean))];
        const past = found.find((it) => it.high);
        return (
          <li key={line.label} className="grid gap-x-5 gap-y-1 border-b border-line py-2.5 sm:grid-cols-[17rem_9rem_minmax(0,1fr)]">
            <div>
              <span className="flex items-baseline gap-2 font-medium">
                <span aria-hidden="true" className={`inline-block h-3 w-3 shrink-0 self-center rounded-[2px] bg-current ${line.hue}`} />
                {line.label}
              </span>
              <span className="text-sm text-muted">{line.help}</span>
            </div>
            <div className={line.hue}>
              {found[0].unit === "percent" ? <Bar it={found[0]} label={line.label} />
                : <Line points={history.map((rows) => rows.find((it) => it.name === found[0].name))} label={line.label} />}
            </div>
            <div className="min-w-0 break-words">
              <span className="font-medium">{measured.length ? measured.map(amount).join(", ") : "Unavailable"}</span>{" "}
              {past && <Status tone="bad">Past the limit of {amount({ ...past, value: past.limit })}</Status>}
              {reasons.map((text) => <p key={text} className="text-sm">{capital(text!)}</p>)}
              <p className="text-sm text-muted">{found[0].source}, {found[0].measured_at.slice(11, 19)} UTC</p>
            </div>
          </li>
        );
      })}
    </ul>
  );
}

const WIDTH = 140;
const HEIGHT = 28;

/** A share of 100 percent, with a mark at the limit. */
function Bar({ it, label }: { it: Reading; label: string }) {
  if (it.value === null) return null;
  const at = (percent: number) => (WIDTH * Math.min(100, Math.max(0, percent))) / 100;
  return (
    <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} className="h-7 w-36" role="img" aria-label={`${label}: ${amount(it)}`}>
      <title>{`${label}: ${amount(it)}`}</title>
      <rect y="9" width={WIDTH} height="10" rx="4" fill="var(--line)" />
      <rect y="9" width={Math.max(2, at(it.value))} height="10" rx="4" fill="currentColor" />
      {it.limit !== null && <line x1={at(it.limit)} x2={at(it.limit)} y1="5" y2="23" stroke="var(--ink)" strokeWidth="1.5" />}
    </svg>
  );
}

/** The values since the page was opened. A time without a value leaves a gap. */
function Line({ points, label }: { points: (Reading | undefined)[]; label: string }) {
  const values = points.map((it) => it?.value ?? null);
  const known = values.filter((value) => value !== null);
  if (!known.length) return null;
  const top = Math.max(...known) || 1;
  const x = (i: number) => (values.length === 1 ? 6 : 6 + (i * (WIDTH - 12)) / (values.length - 1));
  const y = (value: number) => HEIGHT - 5 - (value / top) * (HEIGHT - 10);
  let path = "";
  values.forEach((value, i) => {
    if (value !== null) path += `${i > 0 && values[i - 1] !== null ? "L" : "M"}${x(i).toFixed(1)} ${y(value).toFixed(1)}`;
  });
  return (
    <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} className="h-7 w-36" role="img"
         aria-label={`${label}: ${known.length} measured, highest ${amount({ ...points.find((it) => it)!, value: top })}`}>
      <line x1="0" x2={WIDTH} y1={HEIGHT - 5} y2={HEIGHT - 5} stroke="var(--line)" />
      <path d={path} fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
      {values.map((value, i) => value !== null && (
        <g key={i}>
          <circle cx={x(i)} cy={y(value)} r={i === values.length - 1 ? 3.5 : 1.5} fill="currentColor" />
          <rect x={x(i) - 3} width="6" height={HEIGHT} fill="transparent">
            <title>{`${points[i]!.measured_at.slice(11, 19)} UTC: ${amount(points[i]!)}`}</title>
          </rect>
        </g>
      ))}
    </svg>
  );
}
