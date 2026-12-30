// Every database: can it be used, and what may the agent do there?

import { useState } from "react";

import { api } from "./api.ts";
import { Ago } from "./App.tsx";
import { LiveHealth } from "./Health.tsx";
import { LocksNow } from "./Locks.tsx";
import { Button, Details, Loading, Status, Table, useAction } from "./parts.tsx";
import type { Database, ModeName, Role, Row } from "./types.ts";
import type { useDatabases } from "./useDatabases.ts";
import type { News } from "./useNews.ts";
import { capital, LAB } from "./words.ts";

const MODES: Record<ModeName, string> = {
  watch: "Watch: find problems and advise",
  ask: "Ask: prepare a fix and wait for my approval",
  auto: "Auto: fix without asking, within limits",
};
const FIXES: Record<string, string> = {
  create_index: "Create a missing index",
  analyze: "Refresh old statistics",
  vacuum: "Clean up dead rows",
  reindex: "Rebuild a broken index",
};

export default function DatabasesPage({ role, chosen, databases, news }: {
  role: Role; chosen: string; databases: ReturnType<typeof useDatabases>; news: News;
}) {
  const { rows, checkedAt, checking, check, problem } = databases;
  const reload = async () => { news.askNow(); await check(); };
  return (
    <>
      <div className="flex flex-wrap items-center gap-3">
        <p className="mr-auto text-sm text-muted">Checked again every minute while this page is open.</p>
        <span className="text-sm text-muted"><Ago since={checkedAt} /></span>
        <Button busy={checking} onClick={check}>{checking ? "Checking..." : "Check again"}</Button>
      </div>
      <LocksNow database={chosen} />
      {!rows && !problem && <Loading what="the databases" lines={5} />}
      {rows?.map((it) => <OneDatabase key={it.name} it={it} role={role} onReload={reload} checkedAt={checkedAt} />)}
      <p className="my-4 text-sm text-muted">To add a PostgreSQL database, list it in .env. The README shows how.</p>
      <div className="border-b border-line"><Logins /></div>
    </>
  );
}

function OneDatabase({ it, role, onReload, checkedAt }: {
  it: Database; role: Role; onReload: () => Promise<void>; checkedAt: number;
}) {
  const abilities: [string, boolean | undefined][] = [
    ["Encrypted", it.encrypted], ["Finds slow queries", it.query_statistics], ["Tests index ideas", it.index_dry_run],
    ["Ask your data", it.sql_box], ["Can be changed", it.can_change],
  ];
  return (
    <section className={`mt-5 rounded border border-l-4 border-line bg-panel ${it.connected ? "border-l-good" : "border-l-bad"}`}>
      <div className="flex flex-wrap items-baseline gap-x-4 bg-tint px-4 py-2">
        <h2 className="text-lg font-semibold">{it.name}</h2>
        <Status tone={it.connected ? "good" : "bad"}>{it.connected ? "Connected" : "Not connected"}</Status>
      </div>
      <div className="px-4 pt-2 pb-4">
      {!it.connected ? <p>{capital(it.problem ?? "no reason was given")}</p> : (
        <>
          <p className="text-muted">
            PostgreSQL {it.version?.split(" ")[0]}, {it.standby ? "standby copy" : "primary"}
          </p>
          <ul className="mt-2 flex flex-wrap gap-x-6">
            {abilities.map(([name, yes]) => (
              <li key={name}><span className="text-muted">{name}:</span> {yes ? "yes" : "no"}</li>
            ))}
          </ul>
          {it.warnings.map((text) => <p key={text} className="mt-1 border-l-4 border-wait pl-2">{capital(text)}</p>)}
          <Mode it={it} role={role} onReload={onReload} />
          <TestQueries it={it} role={role} onReload={onReload} />
          <LiveHealth database={it.name} checkedAt={checkedAt} />
        </>
      )}
      </div>
    </section>
  );
}

function Mode({ it, role, onReload }: { it: Database; role: Role; onReload: () => Promise<void> }) {
  return (
    <div className="mt-3">
      <p aria-live="polite"><span className="text-muted">What the agent may do:</span> {MODES[it.mode]}</p>
      {it.mode === "auto" && (
        <p>
          Allowed: {it.actions?.map((kind) => FIXES[kind]).join(", ")}. At most {it.daily_limit} a day ({it.used_today}{" "}
          used in the last 24 hours), until {it.expires_at?.slice(0, 16).replace("T", " ")} UTC.
        </p>
      )}
      {it.note && <p>Note: {it.note}</p>}
      {it.name === LAB && <p className="text-sm text-muted">The lab always asks, and only creates indexes.</p>}
      {it.name !== LAB && !it.can_change && (
        <p className="text-sm text-muted">
          There is no login for making changes, so the agent can only watch. The README shows how to add one.
        </p>
      )}
      {it.name !== LAB && it.can_change && role === "approver" && (
        // The key closes the form when the mode has changed, by saving or by Stop Auto now.
        <div key={`${it.mode} ${it.expires_at}`} className="mt-3">
          <Details title="Change this"><ChangeMode it={it} onReload={onReload} /></Details>
        </div>
      )}
    </div>
  );
}

/** May a case run its own read-only SELECT here, to find and prove a fix? */
function TestQueries({ it, role, onReload }: { it: Database; role: Role; onReload: () => Promise<void> }) {
  const { busy, run, message } = useAction();
  const change = () => run(async () => {
    await api("PUT", `/databases/${encodeURIComponent(it.name)}/test-queries`, { allowed: !it.test_queries });
    await onReload();
  });
  return (
    <div className="mt-3">
      <p aria-live="polite">
        <span className="text-muted">Test queries:</span>{" "}
        {it.test_queries ? "allowed. A case may run its own SELECT, read-only, for at most 5 seconds at a time"
          : "off. A case can plan its own SELECT but not run it, so it cannot prove a fix with it"}
      </p>
      {it.name !== LAB && !it.sql_box && (
        <p className="text-sm text-muted">There is no login for reading the data. The README shows how to add one.</p>
      )}
      {it.name !== LAB && it.sql_box && role === "approver" && (
        <div className="mt-2">
          <Button busy={busy} onClick={change}>{it.test_queries ? "Switch off test queries" : "Allow test queries"}</Button>
          {!it.test_queries && <p className="mt-1 text-sm text-muted">This adds some work to the database: about 40 short runs for each fix.</p>}
        </div>
      )}
      {message}
    </div>
  );
}

function ChangeMode({ it, onReload }: { it: Database; onReload: () => Promise<void> }) {
  const [mode, setMode] = useState(it.mode);
  const [actions, setActions] = useState(Object.keys(FIXES));
  const [limit, setLimit] = useState(3);
  const [days, setDays] = useState(7);
  const { busy, run, message } = useAction();

  function toggle(kind: string) {
    setActions(actions.includes(kind) ? actions.filter((other) => other !== kind) : [...actions, kind]);
  }
  function save() {
    run(async () => {
      const limits = mode === "auto" ? { actions, daily_limit: limit, days } : {};
      await api("PUT", `/databases/${encodeURIComponent(it.name)}/mode`, { mode, ...limits });
      await onReload();
    });
  }
  return (
    <>
      <fieldset>
        <legend className="sr-only">Mode of {it.name}</legend>
        {(Object.keys(MODES) as ModeName[]).map((name) => (
          <label key={name} className="flex min-h-8 items-center gap-2">
            <input type="radio" name={`mode-${it.name}`} checked={mode === name} onChange={() => setMode(name)}
                   className="accent-accent" />
            {MODES[name]}
          </label>
        ))}
      </fieldset>
      {mode === "auto" && (
        <div className="mt-3 max-w-prose">
          <p>
            You approve these fixes in advance. Every one is still checked, measured and written to the audit log.
            The agent never deletes anything.
          </p>
          <fieldset className="mt-2">
            <legend className="text-muted">Fixes it may run</legend>
            {Object.entries(FIXES).map(([kind, words]) => (
              <label key={kind} className="flex min-h-8 items-center gap-2">
                <input type="checkbox" checked={actions.includes(kind)} onChange={() => toggle(kind)} className="accent-accent" />
                {words}
              </label>
            ))}
          </fieldset>
          <NumberField label="At most this many a day" value={limit} most={10} onChange={setLimit} />
          <NumberField label="For how many days" value={days} most={30} onChange={setDays} />
        </div>
      )}
      <div className="mt-3"><Button main busy={busy} onClick={save}>Save</Button></div>
      {message}
    </>
  );
}

function NumberField({ label, value, most, onChange }: {
  label: string; value: number; most: number; onChange: (value: number) => void;
}) {
  return (
    <label className="mt-2 flex items-center gap-3">
      <span className="text-muted">{label}</span>
      <input type="number" min={1} max={most} value={value} onChange={(event) => onChange(Math.trunc(event.target.valueAsNumber) || 1)}
             className="w-20 border border-muted bg-panel px-2 py-1" />
    </label>
  );
}

function Logins() {
  const [rows, setRows] = useState<Row[] | null>(null);
  const { busy, run, message } = useAction();
  return (
    <Details title={`This app's own logins for ${LAB}`}>
      <p className="mb-3 max-w-prose">The app uses a different login, with few rights, for each kind of work.</p>
      <Button busy={busy} onClick={() => run(async () => setRows(await api<Row[]>("GET", "/databases/logins")))}>
        Check the logins
      </Button>
      {message}
      {rows && <Table label="Logins" rows={rows} />}
    </Details>
  );
}
