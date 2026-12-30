// The main page: ask a question, follow the case, and open earlier ones.

import { type FormEvent, useEffect, useState } from "react";

import { api } from "./api.ts";
import { CaseList } from "./CaseList.tsx";
import { CaseView } from "./CaseView.tsx";
import { Button, Details, Dialog, FIELD, LINK, Loading, Message, useAction } from "./parts.tsx";
import type { Case, Role } from "./types.ts";
import { useCase } from "./useCase.ts";
import type { News } from "./useNews.ts";
import { LAB } from "./words.ts";

const open = (id: string) => { location.hash = `#/case/${encodeURIComponent(id)}`; };

/** True when there is room for the list next to the case. */
function useWide(): boolean {
  const [query] = useState(() => matchMedia("(min-width: 768px)"));
  const [wide, setWide] = useState(query.matches);
  useEffect(() => {
    const update = () => setWide(query.matches);
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, [query]);
  return wide;
}

export function CasePage({ role, database, caseId, news }: {
  role: Role; database: string; caseId?: string; news: News;
}) {
  const id = caseId && decodeURIComponent(caseId);
  const { found, steps, problem, reload } = useCase(id, news.count);
  const { askNow } = news;
  useEffect(() => askNow(), [found?.status, found?.working, askNow]); // the list must not lag behind the case
  const wide = useWide();
  const [drawer, setDrawer] = useState(false);
  useEffect(() => setDrawer(false), [id]);

  const list = <CaseList role={role} database={database} openId={id} news={news} onOpen={open} />;
  const change = () => { reload(); news.askNow(); };
  return (
    <div className="mt-2 grid gap-x-10 gap-y-4 md:grid-cols-[17rem_minmax(0,1fr)]">
      {wide ? <aside aria-label="Earlier cases" className="min-w-0">{list}</aside> : (
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
          <Button onClick={() => setDrawer(true)}>Earlier cases</Button>
          {id && <a href="#/case" className={LINK}>Ask a new question</a>}
        </div>
      )}
      {!wide && drawer && (
        <Dialog drawer label="Earlier cases" onClose={() => setDrawer(false)}>
          <div className="mb-3 text-right"><Button onClick={() => setDrawer(false)}>Close</Button></div>
          {list}
        </Dialog>
      )}
      <div className="min-w-0">
        {!id && <Ask database={database} onStarted={news.askNow} />}
        {id && problem && <Message tone={found ? "wait" : "bad"}>{problem}</Message>}
        {id && !found && !problem && <Loading what="the case" lines={4} />}
        {found && <CaseView key={found.case_id} it={found} steps={steps} role={role} onChange={change} />}
      </div>
    </div>
  );
}

function Ask({ database, onStarted }: { database: string; onStarted: () => void }) {
  const [question, setQuestion] = useState(database === LAB ? "Finding a customer's orders is slow" : "");
  const [sql, setSql] = useState("");
  const { busy, run, message } = useAction();

  function submit(event: FormEvent) {
    event.preventDefault();
    run(async () => {
      open((await api<Case>("POST", "/cases?wait=false", { question, database, sql: sql.trim() || null })).case_id);
      onStarted();
    });
  }
  return (
    <form onSubmit={submit} className="rounded border border-l-4 border-line border-l-accent bg-panel p-4 sm:p-5">
      <h1 className="text-2xl font-semibold">
        <label htmlFor="question">What is wrong with {database}?</label>
      </h1>
      <p id="hint" className="mb-3 text-muted">
        Say what you were doing, for example: listing one supplier's products is slow.
      </p>
      <textarea id="question" aria-describedby="hint" rows={3} minLength={3} maxLength={500} required value={question}
                onChange={(event) => setQuestion(event.target.value)} className={`${FIELD} mb-3`} />
      <div className="mb-3">
        <Details title="Paste the slow query" hint="optional">
          <label htmlFor="slow-query" className="mb-2 block max-w-prose text-muted">
            One SELECT with its real values. The AI model sees it without the values. It runs read-only, for at most
            5 seconds at a time. Outside {LAB} it only runs if an approver allowed test queries.
          </label>
          <textarea id="slow-query" rows={5} maxLength={5000} spellCheck={false} value={sql}
                    onChange={(event) => setSql(event.target.value)} className={`${FIELD} font-mono text-sm`} />
        </Details>
      </div>
      <Button main type="submit" busy={busy}>{busy ? "Starting..." : "Investigate"}</Button>
      {message}
    </form>
  );
}
