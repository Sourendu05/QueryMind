// The proof behind an answer, with one short line to explain each technical term.

import { HealthList } from "./Health.tsx";
import { Code, Details, Section, Table } from "./parts.tsx";
import type { Case, QueryCost } from "./types.ts";
import { number, when } from "./words.ts";

export function Evidence({ it }: { it: Case }) {
  const cited = it.runbooks?.filter((book) => it.diagnosis?.runbook_ids.includes(book.doc_id)) ?? [];
  return (
    <div className="[&>section:first-child]:mt-0">
      <Section plain title="What the agent based its answer on">
        {it.diagnosis?.evidence.length
          ? <ul className="max-w-prose list-disc pl-5">{it.diagnosis.evidence.map((text) => <li key={text} className="break-words">{text}</li>)}</ul>
          : <p className="text-muted">The agent gave no evidence.</p>}
      </Section>
      <Section plain title="Agent steps" note="Every tool used, in order. Steps marked agent were chosen by the AI model; the others are checks by code.">
        <Table label="Agent steps" rows={it.trace} />
      </Section>
      {it.own_query && (
        <Section plain title="This case's own test query" note="Used because the slow query was pasted, or was not recorded. Every value is shown as a question mark.">
          <Code>{it.own_query}</Code>
          {it.assumed?.map((text) => <p key={text} className="text-sm break-words">{text}</p>)}
        </Section>
      )}
      <Section plain title="Execution plan" note="How the database ran the query, step by step. A Seq Scan reads the whole table.">
        <Table label="Execution plan" rows={it.plan} />
      </Section>
      {it.query_cost && <Cost it={it.query_cost} />}
      <Section plain title="Query statistics" note="How often the query ran and how long it took. Its values are replaced by a question mark.">
        <Table label="Query statistics" rows={it.query_stats} />
      </Section>
      <Section plain title="Blockers" note="Sessions that wait for a lock, and the sessions that hold it. None is ended automatically.">
        <Table label="Blockers" rows={it.blockers} />
        {!it.blockers?.length && it.lock_seen && (
          <>
            <p className="text-sm">Seen at {when(it.lock_seen.at, Date.now())}, before the lock ended:</p>
            <Table label="Lock seen before" rows={it.lock_seen.rows} />
          </>
        )}
      </Section>
      <Section plain title="Tables and indexes" note="An index is a sorted list that lets the database find rows without reading the whole table.">
        <Table label="Tables" rows={it.tables} />
        <Table label="Indexes" rows={it.indexes} />
      </Section>
      {it.health && (
        <Section plain title="Health numbers" note="Measured during this investigation. The limits are checked by code, not by the AI model.">
          <HealthList history={[it.health]} />
        </Section>
      )}
      {it.activity && (
        <Section plain title="Activity" note="A transaction that stays open keeps its locks and stops the clean-up of dead rows.">
          <Table label="Old transactions" rows={it.activity.long_transactions} />
          <Table label="Waits" rows={it.activity.waits} />
        </Section>
      )}
      {it.memory && (
        <Section plain title="Memory" note="Settings, and totals counted since the date shown. They do not prove a problem right now.">
          <Table label="Memory" rows={[it.memory]} />
        </Section>
      )}
      <Section plain title="Replication" note="A standby is a live copy of the database. bytes behind is what it has not applied yet.">
        <Replication it={it} />
      </Section>
      <Section plain title="Runbooks" note="The written procedures the answer refers to.">
        {!cited.length && <p className="text-muted">None were cited.</p>}
        {cited.map((book) => (
          <Details key={book.doc_id} title={`${book.doc_id}, version ${book.version}`}>
            <p className="max-w-prose break-words whitespace-pre-wrap">{book.text}</p>
          </Details>
        ))}
      </Section>
    </div>
  );
}

/** What the query costs. A query that was only planned, not run, has no real numbers. */
function Cost({ it }: { it: QueryCost }) {
  const ran = it.real_ms !== null && it.real_ms !== undefined;
  const rows: [string, string, string][] = [
    ["Planner cost", number(it.planner_cost), "The planner's own estimate, used to compare plans. It has no unit: it is not money and not time."],
    ["Real time", ran ? `${number(it.real_ms)} ms` : "Not run", ran ? "Measured in this run." : "Only planned, so there are no real numbers."],
    ["Rows", ran ? `${number(it.expected_rows)} expected, ${number(it.real_rows)} real` : `${number(it.expected_rows)} expected`,
      "A big difference means that the table statistics may be old."],
  ];
  if (ran) rows.push(["Blocks read", `${number(it.blocks_from_disk)} from disk, ${number(it.blocks_from_memory)} from memory`,
    "One block is 8 KB. Memory is much faster than disk."]);
  return (
    <Section plain title="Query cost" note="What it takes to answer this query once.">
      <dl className="border-t border-line">
        {rows.map(([name, value, help]) => (
          <div key={name} className="grid gap-x-5 border-b border-line py-2 sm:grid-cols-[8rem_16rem_minmax(0,1fr)]">
            <dt className="font-medium">{name}</dt>
            <dd>{value}</dd>
            <dd className="text-sm text-muted">{help}</dd>
          </div>
        ))}
      </dl>
    </Section>
  );
}

function Replication({ it }: { it: Case }) {
  const found = it.replication;
  if (!found) return <p className="text-muted">Not checked in this case.</p>;
  if (found.status !== "ok") return <p className="first-letter:uppercase">{found.status}: {found.reason}</p>;
  return (
    <>
      <Table label="Replication" rows={found.data} />
      <p className="text-sm text-muted">The seconds are empty when there has been nothing new to measure.</p>
    </>
  );
}
