// How open pages stay the same as each other and as the server. Every few seconds the page
// asks one cheap question: did anything change? Only then does it read its data again.

import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiError } from "./api.ts";

const EVERY = 4000;

interface Changes { audit: number; working: string[]; locked: boolean; modes: string | null }

export interface News {
  /** Goes up when something changed. Use it as a dependency of whatever reads data. */
  count: number;
  /** Goes up when someone changed what the agent may do on a database. */
  modes: number;
  offline: boolean;
  /** Ask now, for example right after a button was pressed. */
  askNow: () => void;
}

export function useNews(): News {
  const [state, setState] = useState({ count: 0, modes: 0, offline: false });
  const ask = useRef(() => {});

  useEffect(() => {
    let current = true;
    let timer: ReturnType<typeof setTimeout>;
    let last: { all: string; modes: string | null } | null = null;
    let asking = false;
    let again = false; // someone wanted news while a question was on its way

    async function askForNews() {
      if (asking) {
        again = true;
        return;
      }
      asking = true;
      clearTimeout(timer);
      try {
        const now = await api<Changes>("GET", "/changes");
        if (!current) return;
        const all = JSON.stringify(now);
        const before = last;
        last = { all, modes: now.modes };
        // The first answer counts too: something may have changed since the page read its data.
        setState((old) => ({
          count: old.count + Number(old.offline || before?.all !== all),
          modes: old.modes + Number(before !== null && before.modes !== now.modes),
          offline: false,
        }));
      } catch (error) {
        if (!current) return;
        if (error instanceof ApiError && error.noAnswer) setState((old) => ({ ...old, offline: true }));
      } finally {
        asking = false;
      }
      if (again) {
        again = false;
        askForNews();
      } else if (document.visibilityState === "visible") {
        timer = setTimeout(askForNews, EVERY);
      }
    }

    const whenSeen = () => { if (document.visibilityState === "visible") askForNews(); };
    ask.current = askForNews;
    askForNews();
    document.addEventListener("visibilitychange", whenSeen);
    addEventListener("focus", whenSeen);
    return () => {
      current = false;
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", whenSeen);
      removeEventListener("focus", whenSeen);
    };
  }, []);

  const askNow = useCallback(() => { ask.current(); }, []); // returns nothing, so an effect can use it
  return { ...state, askNow };
}
