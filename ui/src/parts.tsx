// Small pieces used on several pages. Text from the model, the database and the
// runbooks always goes in as a normal React child, which shows it as plain text.

import * as m from "motion/react-m";
import { type ReactNode, useEffect, useRef, useState } from "react";

import { messageOf, serverNow } from "./api.ts";
import type { Row } from "./types.ts";
import { ago, type Tone } from "./words.ts";

const TONES: Record<Tone, string> = {
  good: "border-good text-good",
  wait: "border-wait text-wait",
  bad: "border-bad text-bad",
  neutral: "border-muted text-muted",
};

export function Status({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <span className={`inline-block border-l-4 pl-2 font-medium ${TONES[tone]}`}>{children}</span>;
}

/** A line that says what happened. Screen readers read it out. */
export function Message({ tone, children }: { tone: Tone; children: ReactNode }) {
  return (
    <m.p initial={{ opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }} role={tone === "bad" ? "alert" : "status"}
         className={`my-3 border-l-4 pl-3 break-words ${TONES[tone]}`}>
      {children}
    </m.p>
  );
}

export function Button({ main, busy, children, ...rest }: {
  main?: boolean; busy?: boolean; children: ReactNode;
  onClick?: () => void; type?: "button" | "submit"; disabled?: boolean;
}) {
  const look = main ? "bg-accent text-on-accent border-accent enabled:hover:opacity-90"
    : "bg-panel border-muted enabled:hover:border-accent enabled:hover:bg-soft";
  return (
    <button type="button" {...rest} disabled={busy || rest.disabled}
            className={`min-h-10 rounded border px-4 py-1.5 font-medium disabled:opacity-60 ${look}`}>
      {children}
    </button>
  );
}

/** A button that looks like a link, for small things next to a text. */
export function TextButton({ children, ...rest }: {
  children: ReactNode; onClick: () => void; disabled?: boolean; expanded?: boolean;
}) {
  const { expanded, ...others } = rest;
  return (
    <button type="button" aria-expanded={expanded} {...others}
            className="min-h-8 text-left text-sm text-accent underline disabled:opacity-60">
      {children}
    </button>
  );
}

export const FIELD = "w-full rounded border border-muted bg-panel px-3 py-2";
export const LINK = "font-medium text-accent underline";

/** Runs one request at a time and remembers how it ended. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ tone: Tone; text: string } | null>(null);

  async function run(work: () => Promise<string | void>) {
    if (busy) return;
    setBusy(true);
    setResult(null);
    try {
      const text = await work();
      if (text) setResult({ tone: "good", text });
    } catch (error) {
      setResult({ tone: "bad", text: messageOf(error) });
    }
    setBusy(false);
  }
  const message = result && <Message tone={result.tone}>{result.text}</Message>;
  return { busy, run, message };
}

/** The server's time, again every second while something on the page depends on it. */
export function useNow(running: boolean): number {
  const [now, setNow] = useState(serverNow);
  useEffect(() => {
    if (!running) return;
    const tick = () => setNow(serverNow());
    tick();
    const timer = setInterval(tick, 1000);
    return () => clearInterval(timer);
  }, [running]);
  return now;
}

/** "checked 12 s ago". Counts by itself, so the rest of the page is not drawn again. */
export function Ago({ since }: { since: number }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 5000);
    return () => clearInterval(timer);
  }, [since]);
  return since ? `checked ${ago(now - since)}` : null;
}

/** Grey lines in the place of something that is being read. */
export function Loading({ what, lines = 3 }: { what: string; lines?: number }) {
  return (
    <div role="status" className="my-3">
      <span className="sr-only">Loading {what}...</span>
      {Array.from({ length: lines }, (_, i) => (
        <div key={i} aria-hidden="true" className="loading mb-3 h-4 rounded bg-line" style={{ width: `${90 - i * 15}%` }} />
      ))}
    </div>
  );
}

/** A window in front of the page. The browser keeps the keyboard inside it and closes it with Esc. */
export function Dialog({ label, drawer, onClose, children }: {
  label: string; drawer?: boolean; onClose: () => void; children: ReactNode;
}) {
  const box = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = box.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  const place = drawer ? "drawer m-0 h-dvh max-h-none w-[19rem] max-w-[88vw]" : "m-auto w-[26rem] max-w-[calc(100vw-2rem)] rounded border border-line";
  return (
    <dialog ref={box} aria-label={label} onCancel={(event) => { event.preventDefault(); onClose(); }}
            onClick={(event) => { if (event.target === box.current) onClose(); }}
            className={`bg-panel p-0 ${place}`}>
      <div className="min-h-full p-4 sm:p-5">{children}</div>
    </dialog>
  );
}

/** Asks before something is done. It stays open to say why it did not work. */
export function Confirm({ title, action, onYes, onClose, children }: {
  title: string; action: string; onYes: () => Promise<void>; onClose: () => void; children: ReactNode;
}) {
  const { busy, run, message } = useAction();
  return (
    <Dialog label={title} onClose={onClose}>
      <h2 className="text-lg font-semibold">{title}</h2>
      <div className="mt-2">{children}</div>
      {message}
      <div className="mt-5 flex flex-wrap justify-end gap-3">
        <Button onClick={onClose}>Cancel</Button>
        <Button main busy={busy} onClick={() => run(onYes)}>{action}</Button>
      </div>
    </Dialog>
  );
}

/** A part that stays closed until someone wants to see it. */
export function Details({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="border-t border-line">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
              className="flex w-full items-baseline gap-2 rounded py-3 text-left hover:bg-soft">
        <span aria-hidden="true" className="w-3 font-mono text-accent">{open ? "−" : "+"}</span>
        <span className="font-medium">{title}</span>
        {hint && <span className="text-sm text-muted">{hint}</span>}
      </button>
      {open && (
        <m.div initial={{ opacity: 0, y: -6 }} animate={{ opacity: 1, y: 0 }} className="pb-4 pl-5">
          {children}
        </m.div>
      )}
    </div>
  );
}

/** A panel in the colour of the page. plain: only a heading, for a long list of sections. */
export function Section({ title, note, plain, children }: { title: string; note?: string; plain?: boolean; children: ReactNode }) {
  return (
    <section className={plain ? "mt-8" : "mt-5 rounded border border-line bg-tint p-4 sm:p-5"}>
      <h2 className="text-lg font-semibold">{title}</h2>
      {note && <p className="max-w-prose text-sm text-muted">{note}</p>}
      <div className="mt-2">{children}</div>
    </section>
  );
}

export function Code({ children }: { children: string }) {
  return (
    <pre className="my-1 rounded border border-line bg-page px-3 py-2 font-mono text-sm break-words whitespace-pre-wrap">
      {children}
    </pre>
  );
}

function cell(value: unknown): string {
  if (value === null || value === undefined) return "–";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "number" && !Number.isInteger(value)) return String(Number(value.toFixed(3)));
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

/** Any rows as a table. On a phone a wide one becomes a list: one block for each row.
 *  The roles keep it a table for screen readers there. */
export function Grid({ label, columns, rows }: { label: string; columns: string[]; rows: unknown[][] }) {
  const list = columns.length > 3;
  const names = columns.map((name) => name.replaceAll("_", " "));
  return (
    <div role="region" aria-label={label} tabIndex={0} className="my-2 max-h-96 overflow-auto rounded border border-line bg-panel">
      <table role="table" className={`w-full border-collapse text-left text-sm ${list ? "max-sm:block" : ""}`}>
        <thead className={list ? "max-sm:sr-only" : ""}>
          <tr role="row">
            {names.map((name, i) => (
              <th key={i} role="columnheader" className="sticky top-0 border-b border-line bg-soft px-3 py-1.5 font-medium whitespace-nowrap">
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className={list ? "max-sm:block" : ""}>
          {rows.map((row, i) => (
            <tr key={i} role="row" className={`border-b border-line align-top last:border-0 ${list ? "max-sm:block max-sm:py-2" : ""}`}>
              {row.map((value, j) => (
                <td key={j} role="cell" className={`max-w-md min-w-16 px-3 py-1.5 font-mono text-[13px] break-words ${
                  list ? "max-sm:grid max-sm:max-w-none max-sm:grid-cols-[7.5rem_minmax(0,1fr)] max-sm:gap-2 max-sm:py-0.5" : ""}`}>
                  {list && <span aria-hidden="true" className="font-sans text-muted sm:hidden">{names[j]}</span>}
                  <span>{cell(value)}</span>
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Table({ label, rows }: { label: string; rows: Row[] | null | undefined }) {
  if (!rows?.length) return <p className="text-muted">Nothing to show.</p>;
  const columns = [...new Set(rows.flatMap(Object.keys))];
  return <Grid label={label} columns={columns} rows={rows.map((row) => columns.map((name) => row[name]))} />;
}
