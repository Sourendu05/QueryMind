// Which databases can be used right now. A check connects to each of them, so it is not made
// more often than needed: when the page is opened or looked at again after 30 seconds, every
// minute on the Databases page, and when someone changed a mode.

import { useCallback, useEffect, useRef, useState } from "react";

import { api, messageOf } from "./api.ts";
import type { Database } from "./types.ts";

const OLD = 30_000;
const EVERY = 60_000;

export function useDatabases(watching: boolean, modesChanged: number, offline: boolean) {
  const [rows, setRows] = useState<Database[] | null>(null);
  const [checkedAt, setCheckedAt] = useState(0);
  const [problem, setProblem] = useState("");
  const [checking, setChecking] = useState(false);
  const last = useRef(0);      // when the newest check was started
  const newest = useRef(0);    // an older answer that arrives late is not used

  const check = useCallback(async () => {
    const mine = ++newest.current;
    last.current = Date.now();
    setChecking(true);
    try {
      const found = await api<Database[]>("GET", "/databases");
      if (mine !== newest.current) return;
      setRows(found);
      setCheckedAt(Date.now());
      setProblem("");
    } catch (error) {
      if (mine === newest.current) setProblem(messageOf(error));
    } finally {
      if (mine === newest.current) setChecking(false);
    }
  }, []);

  useEffect(() => {
    if (!offline) check(); // also as soon as the API is back
  }, [check, modesChanged, offline]);

  useEffect(() => {
    const ifOld = () => {
      if (document.visibilityState === "visible" && Date.now() - last.current > OLD) check();
    };
    if (watching) ifOld();
    const timer = watching ? setInterval(() => {
      if (document.visibilityState === "visible") check();
    }, EVERY) : undefined;
    addEventListener("focus", ifOld);
    document.addEventListener("visibilitychange", ifOld);
    return () => {
      clearInterval(timer);
      removeEventListener("focus", ifOld);
      document.removeEventListener("visibilitychange", ifOld);
    };
  }, [watching, check]);

  return { rows, checkedAt, problem, checking, check };
}
