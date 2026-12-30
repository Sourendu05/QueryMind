import { type FormEvent, useState } from "react";

import { api, messageOf, setKey } from "./api.ts";
import { Button, FIELD, Message } from "./parts.tsx";
import type { Role } from "./types.ts";

/** Nothing else is shown until the API accepts the key. */
export function SignIn({ expired, onDone }: { expired: boolean; onDone: (role: Role) => void }) {
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState(expired ? "You were signed out. Sign in again." : "");

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!typed.trim()) return setProblem("Type your access key.");
    setBusy(true);
    setKey(typed.trim());
    try {
      onDone((await api<{ role: Role }>("GET", "/me")).role);
    } catch (error) {
      setProblem(messageOf(error));
      setBusy(false);
    }
  }

  return (
    <main className="mx-auto max-w-md px-4 pt-[14vh]">
      <div className="rounded-t bg-bar px-6 py-4 text-on-bar">
        <h1 className="text-2xl font-semibold">QueryMind</h1>
      </div>
      <div className="rounded-b border border-t-0 border-line bg-panel p-6">
      <p className="mb-5 text-muted">Finds out why a PostgreSQL database is slow or stuck.</p>
      <form onSubmit={submit}>
        <label htmlFor="key" className="font-medium">Access key</label>
        <input id="key" type="password" autoComplete="off" autoFocus value={typed}
               onChange={(event) => setTyped(event.target.value)} className={`${FIELD} mt-1 mb-3`} />
        <Button main type="submit" busy={busy}>Sign in</Button>
        {problem && <Message tone="bad">{problem}</Message>}
      </form>
      </div>
    </main>
  );
}
