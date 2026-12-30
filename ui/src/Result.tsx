// Before and after, drawn to true scale.

import * as m from "motion/react-m";

import { Table } from "./parts.tsx";
import type { Case } from "./types.ts";

export function Result({ it }: { it: Case }) {
  const run = it.execution;
  if (it.status === "verifying" && !it.working)
    return <p className="mt-4 max-w-prose">The proof comes from the application's own query. At least 5 new runs are needed, so look again later.</p>;
  if (!run?.before || !run.after) return null;

  const { before, after } = run;
  const unit = "median_ms" in before ? "median_ms" : "mean_ms" in before ? "mean_ms" : null;
  if (!unit)
    return (
      <section className="mt-6">
        <h2 className="font-semibold">Before and after</h2>
        <Table label="Before and after" rows={[{ when: "before", ...before }, { when: "after", ...after }]} />
      </section>
    );

  const times = [Number(before[unit]), Number(after[unit])];
  const longest = Math.max(...times);
  return (
    <section className="mt-6 max-w-2xl">
      <h2 className="font-semibold">{unit === "median_ms" ? "Time of the test query" : "Average time of the application's query"}</h2>
      <Bar name="Before" ms={times[0]} longest={longest} look="bg-accent" />
      <Bar name="After" ms={times[1]} longest={longest} look={run.passed ? "bg-good" : "bg-wait"} />
      <p className="mt-2 text-sm text-muted">
        {unit === "median_ms"
          ? `Middle value of ${before.runs ?? 15} runs before and ${after.runs ?? 15} after. ${sameResults(run.same_results)}`
          : `Measured on ${after.calls} real runs since the index was ready. "Before" is the average since the
             database's statistics began. Results are not compared: the query belongs to the application, so this
             app does not run it.`}
      </p>
    </section>
  );
}

function sameResults(same: boolean | null | undefined): string {
  if (same === null) return "Results were not compared, because the data changed in the meantime.";
  return `Same results as before: ${same ? "yes" : "no"}.`;
}

/** No smallest width: a bar too short to see is the honest picture, and the number says it. */
function Bar({ name, ms, longest, look }: { name: string; ms: number; longest: number; look: string }) {
  return (
    <div className="mt-2 grid grid-cols-[3.5rem_minmax(0,1fr)_5.5rem] items-center gap-3">
      <span className="text-muted">{name}</span>
      <span className="h-6 border-l border-muted">
        <m.span initial={{ scaleX: 0 }} animate={{ scaleX: 1 }} transition={{ duration: 0.5, ease: "easeOut" }}
                className={`block h-full origin-left ${look}`} style={{ width: `${(ms / longest) * 100}%` }} />
      </span>
      <span className="text-right font-mono">{ms} ms</span>
    </div>
  );
}
