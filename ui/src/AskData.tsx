// One box for questions about the data. A SELECT runs as it was typed. Anything else goes to
// the AI model, which only fills in a form; the API checks it and builds the SELECT.

import * as m from "motion/react-m";
import { type FormEvent, useState } from "react";

import { api, ApiError, messageOf } from "./api.ts";
import { Button, Code, FIELD, Grid, Message, Section, TextButton } from "./parts.tsx";
import { capital, count, LAB, number } from "./words.ts";

interface Answer {
  status?: "query" | "refused" | "unclear" | "cannot_answer"; // only for a question
  reason?: string;
  understood?: string;
  sql?: string;
  columns: string[];
  rows: unknown[][];
  more: boolean;
  database_ms: number;
  ai_ms?: number;
}

const EXAMPLES = ["How many orders per status in the last 30 days?", "Top 5 cities by total order amount",
                  "SELECT * FROM orders LIMIT 5", "DROP TABLE orders"];
const isSelect = (text: string) => /^[\s(]*(select|with)\b/i.test(text);

export function AskData({ database, onAsked }: { database: string; onAsked: () => void }) {
  const [text, setText] = useState(database === LAB ? EXAMPLES[0] : "");
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [problem, setProblem] = useState("");
  const [maybeQuestion, setMaybeQuestion] = useState(false);

  async function ask(asQuestion: boolean) {
    if (busy) return;
    setBusy(true);
    setAnswer(null);
    setProblem("");
    setMaybeQuestion(false);
    try {
      setAnswer(asQuestion ? await api<Answer>("POST", "/ask-data", { question: text, database })
        : await api<Answer>("POST", "/sql", { sql: text, database }));
    } catch (error) {
      setProblem(messageOf(error));
      // "With which city do most customers live?" starts like SQL but is not.
      setMaybeQuestion(!asQuestion && error instanceof ApiError && error.status === 400 && text.length <= 500);
    }
    setBusy(false);
    onAsked();
  }
  const typed = isSelect(text);
  const submit = (event: FormEvent) => { event.preventDefault(); ask(!typed); };

  return (
    <Section title="Ask your data" note="A question in plain English, or a SELECT. This box only reads: it can't change anything.">
      <form onSubmit={submit}>
        <label htmlFor="ask" className="text-sm text-muted">Question or SELECT for {database}</label>
        <textarea id="ask" rows={3} required minLength={3} maxLength={typed ? 5000 : 500} spellCheck={!typed} value={text}
                  onChange={(event) => setText(event.target.value)}
                  className={`${FIELD} mb-1 ${typed ? "font-mono text-sm" : ""}`} />
        <p className="mb-3 max-w-prose text-sm text-muted">
          {typed ? "This runs as you typed it, without the AI model."
            : "The AI model sees your question and the names of tables and columns, never the rows. Numbers, emails "
              + "and text in quotes are hidden from it. Names without quotes are not."}
        </p>
        <Button main type="submit" busy={busy}>{busy ? "Working..." : typed ? "Run SELECT" : "Ask"}</Button>
      </form>
      {problem && <Message tone="bad">{problem}</Message>}
      {maybeQuestion && <TextButton onClick={() => ask(true)}>Ask this as a question</TextButton>}
      {answer && <Shown answer={answer} />}
      {database === LAB && (
        <div className="mt-4">
          <span className="text-sm text-muted">Examples to try</span>
          <ul>
            {EXAMPLES.map((example) => (
              <li key={example}><TextButton onClick={() => setText(example)}>{example}</TextButton></li>
            ))}
          </ul>
        </div>
      )}
    </Section>
  );
}

const NO: Record<string, string> = { refused: "Refused", unclear: "Not clear", cannot_answer: "Can't be answered" };

function Shown({ answer }: { answer: Answer }) {
  const aiTime = answer.ai_ms !== undefined && `AI model ${number(answer.ai_ms)} ms`;
  if (answer.status && answer.status !== "query")
    return (
      <>
        <Message tone={answer.status === "refused" ? "bad" : "wait"}>
          {NO[answer.status]}: {answer.reason?.replace(/\.$/, "")}. Nothing was run.
        </Message>
        {aiTime && <p className="text-sm text-muted">{aiTime}</p>}
      </>
    );
  const facts = [count(answer.rows.length, "row") + (answer.more ? ", the rest is not shown" : ""),
                 `Database ${number(answer.database_ms)} ms`, aiTime].filter(Boolean);
  return (
    <m.div initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} className="mt-4">
      {answer.understood && <p className="max-w-prose break-words"><strong className="font-medium">Understood as:</strong> {capital(answer.understood)}</p>}
      {answer.sql && <><p className="mt-2 text-sm text-muted">SQL that ran</p><Code>{answer.sql}</Code></>}
      <p role="status" className="mt-2 text-sm text-muted">{facts.join(" · ")}</p>
      {answer.rows.length > 0 && <Grid label="Result" columns={answer.columns} rows={answer.rows} />}
    </m.div>
  );
}
