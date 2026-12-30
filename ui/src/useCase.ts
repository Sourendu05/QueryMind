import { useCallback, useEffect, useState } from "react";

import { api, ApiError, messageOf } from "./api.ts";
import type { AuditLine, Case } from "./types.ts";
import { isBusy } from "./words.ts";

const WHILE_WORKING = 1500;
const WHILE_MEASURING = 30_000; // real runs of an application's query can take hours

/** One case and its audit lines, read again and again while something still happens. */
export function useCase(id: string | undefined, news: number) {
  const [found, setFound] = useState<Case | null>(null);
  const [steps, setSteps] = useState<AuditLine[]>([]);
  const [problem, setProblem] = useState("");
  const [round, setRound] = useState(0);
  const reload = useCallback(() => setRound((n) => n + 1), []);

  useEffect(() => {
    setFound(null);
    setSteps([]);
    setProblem("");
  }, [id]);

  useEffect(() => {
    if (!id) return;
    let current = true; // false as soon as another case is opened
    let timer: ReturnType<typeof setTimeout>;

    async function read() {
      const path = encodeURIComponent(id!);
      try {
        const next = await api<Case>("GET", `/cases/${path}`);
        const lines = await api<AuditLine[]>("GET", `/audit?limit=500&case_id=${path}`);
        if (!current) return;
        setFound(next);
        setSteps(lines.reverse()); // the API sends the newest first
        setProblem("");
        if (isBusy(next)) timer = setTimeout(read, WHILE_WORKING);
        else if (next.status === "verifying") timer = setTimeout(read, WHILE_MEASURING);
      } catch (error) {
        if (!current) return;
        const wait = error instanceof ApiError && error.noAnswer;
        if (error instanceof ApiError && error.status === 404) setFound(null); // also: just deleted
        setProblem(wait ? "The connection to the API is lost. Trying again..." : messageOf(error));
        if (wait) timer = setTimeout(read, WHILE_WORKING * 2);
      }
    }
    read();
    return () => { current = false; clearTimeout(timer); };
  }, [id, round, news]);

  return { found, steps, problem, reload };
}
