// Earlier cases of one database: open one, show more, or take some off the list.

import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { useEffect, useState } from "react";

import { api, messageOf, serverNow } from "./api.ts";
import { Button, Confirm, FIELD, LINK, Loading, Message, TextButton } from "./parts.tsx";
import type { CaseInList, Role } from "./types.ts";
import type { News } from "./useNews.ts";
import { capital, count, shortStatus, when } from "./words.ts";

const STEP = 20;
const MOST = 500; // what the API gives at once
interface Deleted { deleted: string[]; kept: { case_id: string; reason: string }[] }

export function CaseList({ role, database, openId, news, onOpen }: {
  role: Role; database: string; openId?: string; news: News; onOpen: (id: string) => void;
}) {
  const [rows, setRows] = useState<CaseInList[] | null>(null);
  const [problem, setProblem] = useState("");
  const [size, setSize] = useState(STEP);
  const [selected, setSelected] = useState<string[] | null>(null); // null: not choosing
  const [asking, setAsking] = useState<"selected" | "finished" | null>(null);
  const [done, setDone] = useState<Deleted | null>(null);

  useEffect(() => {
    let current = true;
    // One more than shown, to know whether there is more.
    api<CaseInList[]>("GET", `/cases?limit=${Math.min(size + 1, MOST)}&database=${encodeURIComponent(database)}`)
      .then((list) => { if (current) { setRows(list); setProblem(""); } })
      .catch((error) => { if (current) setProblem(messageOf(error)); });
    return () => { current = false; };
  }, [database, size, news.count]);

  const shown = rows?.slice(0, size) ?? [];
  // Another page may have deleted a chosen one meanwhile.
  const chosen = selected?.filter((id) => shown.some((row) => row.case_id === id)) ?? [];
  const now = serverNow();

  function toggle(id: string) {
    setSelected(chosen.includes(id) ? chosen.filter((other) => other !== id) : [...chosen, id]);
  }
  async function remove() {
    const body = asking === "finished" ? { all_finished_of: database } : { case_ids: chosen };
    const result = await api<Deleted>("POST", "/cases/delete", body);
    setRows((before) => before?.filter((row) => !result.deleted.includes(row.case_id)) ?? null);
    setDone(result);
    setSelected(null);
    setAsking(null);
    news.askNow();
    if (openId && result.deleted.includes(openId)) location.hash = "#/case";
  }

  return (
    <>
      {openId && <p className="mb-4 max-md:hidden"><a href="#/case" className={LINK}>Ask a new question</a></p>}
      <div className="flex items-baseline justify-between gap-3 border-b border-line pb-1">
        <h2 className="font-semibold">Earlier cases</h2>
        {role === "approver" && shown.length > 0 && (
          <TextButton onClick={() => { setSelected(selected ? null : []); setDone(null); }}>
            {selected ? "Cancel" : "Select"}
          </TextButton>
        )}
      </div>
      {problem && <Message tone="bad">{problem}</Message>}
      {done && <Outcome done={done} />}
      {!rows && !problem && <Loading what="earlier cases" />}
      {rows?.length === 0 && <p className="py-2 text-muted">None yet for {database}.</p>}

      <ul className="max-h-[30rem] overflow-x-hidden overflow-y-auto">
        <AnimatePresence initial={false}>
          {shown.map((row) => (
            <m.li key={row.case_id} initial={{ opacity: 0, x: -12 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: -12 }}
                  className="flex items-start border-b border-line">
              {selected && (
                <input type="checkbox" checked={chosen.includes(row.case_id)} onChange={() => toggle(row.case_id)}
                       aria-label={`Select case ${row.case_id.slice(0, 8)}`} className="mt-3 ml-2 size-4 shrink-0 accent-accent" />
              )}
              <OneCase row={row} now={now} isOpen={row.case_id === openId} />
            </m.li>
          ))}
        </AnimatePresence>
      </ul>

      <div className="mt-2 flex flex-wrap gap-x-5">
        {rows && rows.length > size && <TextButton onClick={() => setSize(size + STEP)}>Show more</TextButton>}
        {selected && (
          <>
            <TextButton disabled={!chosen.length} onClick={() => setAsking("selected")}>Delete selected ({chosen.length})</TextButton>
            <TextButton onClick={() => setAsking("finished")}>Clear all finished</TextButton>
          </>
        )}
      </div>
      <OpenById onOpen={onOpen} />

      {asking && (
        <Confirm title={asking === "finished" ? `Clear all finished cases of ${database}?` : `Delete ${count(chosen.length, "case")}?`}
                 action={asking === "finished" ? "Clear finished" : "Delete"} onYes={remove} onClose={() => setAsking(null)}>
          {asking === "finished" && (
            <p>This takes every finished case of {database} off the list, also those not shown here, and expired suggestions.</p>
          )}
          <DeleteNote />
        </Confirm>
      )}
    </>
  );
}

export function DeleteNote() {
  return (
    <p className="mt-2 text-muted">
      A deleted case can't be opened again. Its lines in the audit log, its approvals and its costs are kept. A
      suggestion that waits for approval is rejected first.
    </p>
  );
}

function Outcome({ done }: { done: Deleted }) {
  const reasons = [...new Set(done.kept.map((it) => it.reason))];
  return (
    <Message tone={done.kept.length ? "wait" : "good"}>
      {count(done.deleted.length, "case")} deleted.
      {done.kept.length > 0 && ` ${count(done.kept.length, "case")} kept: ${reasons.join("; ")}.`}
    </Message>
  );
}

function OneCase({ row, now, isOpen }: { row: CaseInList; now: number; isOpen: boolean }) {
  return (
    <a href={`#/case/${encodeURIComponent(row.case_id)}`} aria-current={isOpen ? "true" : undefined}
       className="block min-w-0 flex-1 border-l-4 border-transparent py-2 pr-1 pl-2 hover:bg-soft aria-[current]:border-accent aria-[current]:bg-soft">
      <span className="line-clamp-2 break-words">{capital(row.question)}</span>
      <span className="block text-sm text-muted">
        {shortStatus(row, now)}
        {row.source !== "person" && `, opened by ${row.source}`}
        {row.automatic && ", fixed by Auto"}
      </span>
      <span className="block text-[13px] text-muted">
        {when(row.created_at, now)} · {row.database} · <span className="font-mono">{row.case_id.slice(0, 8)}</span>
      </span>
    </a>
  );
}

function OpenById({ onOpen }: { onOpen: (id: string) => void }) {
  const [typed, setTyped] = useState("");
  return (
    <form className="mt-4" onSubmit={(event) => { event.preventDefault(); if (typed.trim()) onOpen(typed.trim()); }}>
      <label htmlFor="case-id" className="text-sm text-muted">Open by full case ID</label>
      <div className="mt-1 flex gap-2">
        <input id="case-id" value={typed} onChange={(event) => setTyped(event.target.value)} className={`${FIELD} min-w-0`} />
        <Button type="submit">Open</Button>
      </div>
    </form>
  );
}
