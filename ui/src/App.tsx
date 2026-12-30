// Sign in, the menu, and which database the next question is about.

import * as m from "motion/react-m";
import { Component, lazy, type ReactNode, Suspense, useEffect, useState } from "react";

import { api, setKey, whenSignedOut } from "./api.ts";
import { CasePage } from "./CasePage.tsx";
import { DemoPage } from "./DemoPage.tsx";
import { Button, Loading, Message, useAction } from "./parts.tsx";
import { SignIn } from "./SignIn.tsx";
import { chooseTheme, isDark } from "./theme.ts";
import type { Database, Role } from "./types.ts";
import { useDatabases } from "./useDatabases.ts";
import { useNews } from "./useNews.ts";
import { ago, LAB } from "./words.ts";

// Loaded only when someone opens them.
const AuditPage = lazy(() => import("./AuditPage.tsx"));
const DatabasesPage = lazy(() => import("./DatabasesPage.tsx"));

const PAGES = { case: "Case", databases: "Databases", demo: "Demo", audit: "Audit" };

/** The part of the address after "#/", so the Back button and links work. */
function useAddress(): string[] {
  const read = () => location.hash.replace(/^#\//, "").split("/");
  const [address, setAddress] = useState(read);
  useEffect(() => {
    const update = () => setAddress(read());
    addEventListener("hashchange", update);
    return () => removeEventListener("hashchange", update);
  }, []);
  return address;
}

export function App() {
  const [role, setRole] = useState<Role | null>(null);
  const [expired, setExpired] = useState(false);

  useEffect(() => whenSignedOut(() => {
    setKey("");
    setRole((before) => {
      if (before) setExpired(true);
      return null;
    });
  }), []);

  function signOut() {
    setKey("");
    setExpired(false);
    setRole(null);
  }

  if (!role) return <SignIn expired={expired} onDone={setRole} />;
  return <SignedIn role={role} onSignOut={signOut} />;
}

function SignedIn({ role, onSignOut }: { role: Role; onSignOut: () => void }) {
  const [page, detail] = useAddress();
  const shown = page in PAGES ? page : "case";
  const [database, setDatabase] = useState(LAB);
  const news = useNews();
  const databases = useDatabases(shown === "databases", news.modes, news.offline);
  const stop = useAction();

  function choose(name: string) {
    setDatabase(name);
    if (shown === "case" && detail) location.hash = "#/case"; // the open case belongs to one database
  }
  const stopAuto = () => stop.run(async () => {
    const done = await api<{ stopped: string[] }>("POST", "/automation/stop");
    await databases.check();
    return `Auto stopped on: ${done.stopped.join(", ") || "no database, it was already off"}.`;
  });

  const auto = databases.rows?.some((it) => it.mode === "auto");
  return (
    <>
      <Header role={role} shown={shown} onSignOut={onSignOut}>
        <DatabaseMenu databases={databases.rows} chosen={database} onChoose={choose} />
        {shown !== "databases" && ( // that page says it itself
          <span className="hidden text-sm whitespace-nowrap text-bar-muted lg:inline"><Ago since={databases.checkedAt} /></span>
        )}
      </Header>
      <main className="mx-auto max-w-6xl px-4 pt-4 pb-16">
        {news.offline && (
          <Message tone="bad">
            The API is not answering, so this page may be out of date. Trying again every few seconds.
          </Message>
        )}
        {databases.problem && !news.offline && <Message tone="bad">The databases could not be checked. {databases.problem}</Message>}
        {auto && (
          <div className="flex flex-wrap items-center gap-x-4">
            <Message tone="wait">Auto is on. The agent fixes problems without asking.</Message>
            {role === "approver" && <Button busy={stop.busy} onClick={stopAuto}>Stop Auto now</Button>}
          </div>
        )}
        {stop.message}
        {database !== LAB && (
          <p className="text-sm text-muted">
            Your questions, and the table names, column names and cleaned query text of {database}, are sent to the AI
            model. Use only data you are allowed to share.
          </p>
        )}
        <PageProblem key={`${shown} ${database}`}>
          <Suspense fallback={<Loading what="the page" />}>
            <m.div initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }}>
              {shown === "case" && <CasePage role={role} database={database} caseId={detail} news={news} />}
              {shown === "databases" && <DatabasesPage role={role} databases={databases} news={news} />}
              {shown === "demo" && (
                <DemoPage role={role} database={database} news={news}
                          hasSqlBox={databases.rows?.find((it) => it.name === database)?.sql_box ?? database === LAB} />
              )}
              {shown === "audit" && <AuditPage database={database} view={detail} news={news} />}
            </m.div>
          </Suspense>
        </PageProblem>
      </main>
    </>
  );
}

/** One row, also on a phone: there the pages, theme and sign out are behind the Menu button. */
function Header({ role, shown, onSignOut, children }: {
  role: Role; shown: string; onSignOut: () => void; children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const plain = "min-h-10 text-left text-sm text-bar-muted underline hover:text-on-bar md:min-h-8";
  return (
    <header className="bg-bar text-on-bar">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-5 px-4 py-2">
        <strong className="text-lg font-semibold">QueryMind</strong>
        <div className="flex min-w-0 flex-1 items-center justify-end gap-3 md:order-2">{children}</div>
        <button type="button" aria-expanded={open} aria-controls="menu" onClick={() => setOpen(!open)}
                className="min-h-10 rounded border border-bar-muted px-3 text-sm md:hidden">
          Menu
        </button>
        <div id="menu" className={`${open ? "flex" : "hidden"} w-full flex-col pt-2 md:order-1 md:flex md:w-auto md:pt-0`}>
          <nav aria-label="Pages" className="flex flex-col md:flex-row md:gap-x-4">
            {Object.entries(PAGES).map(([name, title]) => (
              <a key={name} href={`#/${name}`} aria-current={shown === name ? "page" : undefined} onClick={() => setOpen(false)}
                 className="border-l-2 border-transparent py-2 pl-3 text-bar-muted hover:text-on-bar aria-[current]:border-on-bar aria-[current]:text-on-bar md:border-b-2 md:border-l-0 md:py-1.5 md:pl-0">
                {title}
              </a>
            ))}
          </nav>
        </div>
        <div className={`${open ? "flex" : "hidden"} w-full gap-x-6 md:order-3 md:flex md:w-auto md:gap-x-4`}>
          <ThemeButton look={plain} />
          <button type="button" onClick={onSignOut} className={plain}>Sign out ({role})</button>
        </div>
      </div>
    </header>
  );
}

function DatabaseMenu({ databases, chosen, onChoose }: {
  databases: Database[] | null; chosen: string; onChoose: (name: string) => void;
}) {
  // The chosen database stays chosen when its connection breaks. Falling back to another
  // one would send the next question to the wrong database.
  const label = (it: Database) => `${it.name} (${it.connected ? it.mode : "not connected"})`;
  return (
    <>
      <label htmlFor="database" className="sr-only">Database</label>
      <select id="database" value={chosen} onChange={(event) => onChoose(event.target.value)}
              className="min-h-10 max-w-full min-w-0 rounded border border-bar-muted bg-bar px-2 text-sm md:min-h-8 [&>option]:bg-panel [&>option]:text-ink">
        {!databases && <option>{chosen}</option>}
        {databases?.map((it) => (
          <option key={it.name} value={it.name} disabled={!it.connected && it.name !== chosen}>{label(it)}</option>
        ))}
      </select>
    </>
  );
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

function ThemeButton({ look }: { look: string }) {
  const [dark, setDark] = useState(isDark);
  function change() {
    chooseTheme(dark ? "light" : "dark");
    setDark(!dark);
  }
  return <button type="button" onClick={change} className={look}>{dark ? "Light theme" : "Dark theme"}</button>;
}

/** Without this, one mistake in a page, or a page file that is gone after an update, blanks everything. */
class PageProblem extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    if (!this.state.failed) return this.props.children;
    return <Message tone="bad">This page could not be shown. Refresh the browser and sign in again.</Message>;
  }
}
