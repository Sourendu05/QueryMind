// The audit log, one line for each event, newest first.

import * as m from "motion/react-m";
import { useEffect, useState } from "react";

import { api, messageOf } from "./api.ts";
import { byDay, databaseOf, eventWords, type Filters, isProblem, KINDS, matches, NO_FILTERS, NOT_RECORDED, who } from "./events.ts";
import { Button, Code, Loading, Message, TextButton } from "./parts.tsx";
import type { AuditLine } from "./types.ts";
import type { News } from "./useNews.ts";
import { count } from "./words.ts";

const STEP = 100;
const MOST = 500; // what the API gives at once

export function Activity({ news }: { news: News }) {
  const [lines, setLines] = useState<AuditLine[] | null>(null);
  const [problem, setProblem] = useState("");
  const [size, setSize] = useState(STEP);
  const [wanted, setWanted] = useState(NO_FILTERS);
  useEffect(() => {
    let current = true;
    api<AuditLine[]>("GET", `/audit?limit=${size}`)
      .then((found) => { if (current) { setLines(found); setProblem(""); } })
      .catch((error) => { if (current) setProblem(messageOf(error)); });
    return () => { current = false; };
  }, [size, news.count]);
  if (!lines) return problem ? <Message tone="bad">{problem}</Message> : <Loading what="the audit log" lines={5} />;

  const shown = lines.filter((line) => matches(line, wanted));
  return (
    <>
      {problem && <Message tone="bad">{problem}</Message>}
      <FilterRow lines={lines} wanted={wanted} onChange={setWanted} />
      <p role="status" className="mt-3 text-sm text-muted">
        {count(shown.length, "line")} of the newest {lines.length}. Filters and search cover only these. Times are in UTC.
      </p>
      {!shown.length && <p className="mt-4">No line matches. <TextButton onClick={() => setWanted(NO_FILTERS)}>Clear the filters</TextButton></p>}
      {byDay(shown).map(([day, found]) => (
        <section key={day} className="mt-5">
          <h2 className="border-b border-line pb-1 font-semibold">{day}</h2>
          <ul>{found.map((line) => <Line key={line.id} line={line} />)}</ul>
        </section>
      ))}
      <div className="mt-4">
        {lines.length === size && size < MOST && <Button onClick={() => setSize(size + STEP)}>Load more</Button>}
        {lines.length === MOST && <p className="text-sm text-muted">Older lines stay in the database. This page shows at most {MOST}.</p>}
      </div>
    </>
  );
}

function FilterRow({ lines, wanted, onChange }: { lines: AuditLine[]; wanted: Filters; onChange: (wanted: Filters) => void }) {
  const set = (name: keyof Filters) => (value: string) => onChange({ ...wanted, [name]: value });
  // A chosen value stays in the menu, also when new lines push its last line out.
  const values = (all: string[], chosen: string) => [...new Set([...all, ...(chosen ? [chosen] : [])])].sort();
  return (
    <div className="mt-4 grid grid-cols-2 gap-3 md:grid-cols-5">
      <Choice label="Type" value={wanted.kind} values={[...KINDS]} onChange={set("kind")} />
      <Choice label="Who" value={wanted.person} values={values(lines.map((line) => who(line.actor)), wanted.person)} onChange={set("person")} />
      <Choice label="In database" value={wanted.database} values={values(lines.map(databaseOf), wanted.database)} onChange={set("database")} />
      <Typed label="Case ID starts with" value={wanted.caseId} onChange={set("caseId")} />
      <Typed label="Search" value={wanted.text} onChange={set("text")} />
    </div>
  );
}

const SMALL = "mt-0.5 min-h-10 w-full rounded border border-muted bg-panel px-2 text-ink";

function Choice({ label, value, values, onChange }: { label: string; value: string; values: string[]; onChange: (value: string) => void }) {
  return (
    <label className="min-w-0 text-sm text-muted">
      {label}
      <select value={value} onChange={(event) => onChange(event.target.value)} className={SMALL}>
        <option value="">All</option>
        {values.map((it) => <option key={it}>{it}</option>)}
      </select>
    </label>
  );
}

function Typed({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  return (
    <label className="min-w-0 text-sm text-muted last:col-span-2 md:last:col-span-1">
      {label}
      <input type="search" value={value} onChange={(event) => onChange(event.target.value)} className={SMALL} />
    </label>
  );
}

function Line({ line }: { line: AuditLine }) {
  const [open, setOpen] = useState(false);
  const short = line.case_id?.slice(0, 8);
  return (
    <m.li initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="border-b border-line py-2">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <span className="font-mono text-[13px] text-muted">{line.at.slice(11, 19)}</span>
        <span className={isProblem(line) ? "text-bad" : ""}><strong className="font-medium">{who(line.actor)}</strong> {eventWords(line)}</span>
        <span className="flex flex-wrap items-baseline gap-x-3 text-sm text-muted sm:ml-auto">
          {databaseOf(line) !== NOT_RECORDED && <span>{databaseOf(line)}</span>}
          {short && (line.case_deleted ? <span>case {short}, deleted</span>
            : <a href={`#/case/${encodeURIComponent(line.case_id!)}`} className="text-accent underline">case {short}</a>)}
          <TextButton expanded={open} onClick={() => setOpen(!open)}>{open ? "Hide detail" : "Detail"}</TextButton>
        </span>
      </div>
      {open && <Code>{`${line.event} by ${line.actor}\n${JSON.stringify(line.detail, null, 2)}`}</Code>}
    </m.li>
  );
}
