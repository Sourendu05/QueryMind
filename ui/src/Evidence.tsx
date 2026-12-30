// The proof behind an answer, with one short line to explain each technical term.

import { Code, Details, Section, Table } from "./parts.tsx";
import type { Case } from "./types.ts";

export function Evidence({ it }: { it: Case }) {
  const cited = it.runbooks?.filter((book) => it.diagnosis?.runbook_ids.includes(book.doc_id)) ?? [];
  return (
    <div className="[&>section:first-child]:mt-0">
      <Section title="What the agent based its answer on">
        {it.diagnosis?.evidence.length
          ? <ul className="max-w-prose list-disc pl-5">{it.diagnosis.evidence.map((text) => <li key={text} className="break-words">{text}</li>)}</ul>
          : <p className="text-muted">The agent gave no evidence.</p>}
      </Section>
      <Section title="Agent steps" note="Every tool used, in order. Steps marked agent were chosen by the AI model; the others are checks by code.">
        <Table label="Agent steps" rows={it.trace} />
      </Section>
      {it.own_query && (
        <Section title="This case's own test query" note="Used because the slow query was pasted, or was not recorded. Every value is shown as a question mark.">
          <Code>{it.own_query}</Code>
          {it.assumed?.map((text) => <p key={text} className="text-sm break-words">{text}</p>)}
        </Section>
      )}
      <Section title="Execution plan" note="How the database ran the query, step by step. A Seq Scan reads the whole table.">
        <Table label="Execution plan" rows={it.plan} />
        {it.execution_ms !== null && it.execution_ms !== undefined && <p className="text-sm text-muted">This run took {it.execution_ms} ms.</p>}
      </Section>
      <Section title="Query statistics" note="How often the query ran and how long it took. Its values are replaced by a question mark.">
        <Table label="Query statistics" rows={it.query_stats} />
      </Section>
      <Section title="Blockers" note="Sessions that wait for a lock, and the sessions that hold it. None is ended automatically.">
        <Table label="Blockers" rows={it.blockers} />
      </Section>
      <Section title="Tables and indexes" note="An index is a sorted list that lets the database find rows without reading the whole table.">
        <Table label="Tables" rows={it.tables} />
        <Table label="Indexes" rows={it.indexes} />
      </Section>
      {it.activity && (
        <Section title="Activity" note="A transaction that stays open keeps its locks and stops the clean-up of dead rows.">
          <Table label="Old transactions" rows={it.activity.long_transactions} />
          <Table label="Waits" rows={it.activity.waits} />
        </Section>
      )}
      {it.memory && (
        <Section title="Memory" note="Settings, and totals counted since the date shown. They do not prove a problem right now.">
          <Table label="Memory" rows={[it.memory]} />
        </Section>
      )}
      <Section title="Replication" note="A standby is a live copy of the database. bytes behind is what it has not applied yet.">
        <Replication it={it} />
      </Section>
      <Section title="Runbooks" note="The written procedures the answer refers to.">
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
