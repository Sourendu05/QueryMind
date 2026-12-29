# QueryMind architecture

## The picture

```mermaid
flowchart TD
    person([Person: viewer or approver]) -->|API key| ui[Web page, Streamlit]
    ui --> api[API, FastAPI]
    watcher[Watcher, optional] --> agent
    api --> agent
    subgraph workflow [One case, a LangGraph workflow saved after every step]
        agent[investigate: the model chooses tools] --> checks[lock, replication and optimization checks]
        checks --> policy[validation: app/policy.py]
        policy -->|index offered| approval{a human approves}
        approval --> executor[executor: create the index once]
        executor --> verify[measure again]
        verify -->|not better| followup[one follow-up case]
    end
    agent <-->|question and cleaned results| model[[Chat model provider]]
    agent <-->|search text and runbooks| gemini[[Gemini embeddings]]
    agent -->|MCP, read-only| tools[tools: queries, plans, dry run, locks, connections, replication, runbooks]
    checks --> tools
    tools -->|sp08_monitor| shopdb[(shopdb: the lab)]
    tools -->|read-only login| others[(other PostgreSQL databases, local or remote)]
    executor -->|sp08_change| shopdb
    api -->|sp08_agent| agentdb[(agentdb: cases, approvals, audit, runbooks)]
```

## The six roles of the handbook

| Role | Where | Uses the model? |
| --- | --- | --- |
| Monitoring and query | `investigate` in `app/agents.py` | Yes: it chooses the tools |
| Lock | `optimization`, step "lock check" | No |
| Replication | `optimization`, step "replication check" | No |
| Optimization | the model proposes; `try_index` tests it; step "optimization check" repeats the test | Proposal only |
| Validation | `app/policy.py`, then `app/executor.py` measures | No |

## Trust boundaries

| Boundary | What crosses it | Protection |
| --- | --- | --- |
| Browser to API | Questions, approvals | An API key for each role; only the approver can approve |
| App to the model provider and to Gemini (leaves the machine) | The question, tool results, runbook text | Emails, numbers and quoted words are removed from the question; values and comments are removed from query text |
| Model to app | Tool calls and one typed answer | The model is untrusted: it can only call read-only tools and name a table and columns. Code checks the names and writes the SQL |
| Database text to model | Query text, comments, lock sessions | Treated as data; values and comments removed; nothing in it can approve or run a change |
| App to a remote database | SQL, a password | Encrypted, with a checked certificate unless `.env` says otherwise. The login should be read-only; the Databases page warns if it is not |
| App to database | SQL | Five logins with few rights. The admin password never reaches the app |

## More than one database

- `shopdb` is the lab. Any other database is listed in `.env`, and starts in Watch mode.
- A person chooses the database. It is saved with the case, and code sets it around each tool
  call (`using` in `app/db.py`). It is not a tool argument, so the model cannot choose it.
- For another database `connect` sets read-only mode and a 5 second limit itself. A login for
  changes exists only if its owner made one, and only the executor uses it.
- Stored queries there are only planned, never run, even if their text equals a test query.
- An approval and its SQL fingerprint include the database.
- The app's own records always stay in `agentdb`.

## Watch, Ask and Auto

`app/modes.py` keeps what the agent may do on each database. Only the approver sets it, and
the model never sees it. An Auto permission is an approval given in advance: it names the
database, the kinds of fixes, a limit per day and an end date (at most 30 days).

```mermaid
flowchart LR
    look[watcher looks every minute] --> case[agent investigates] --> rules[code checks the rules]
    rules --> mode{mode}
    mode -->|Watch| advice[advice only]
    mode -->|Ask| person[a person approves] --> claim
    mode -->|Auto| permission[the permission answers] --> claim
    claim[one last check: valid, unused, not expired, under the limit] --> fix[run one fix] --> proof[measure]
    proof -->|did not help| off[Auto is switched off] --> person2[a person decides]
```

- Both answers use the same `approvals` table and the same last check in `claim`, so Stop, the
  end date and the daily limit still count at the last moment.
- A viewer's question never starts an automatic fix.
- Before a fix: no session is blocked, connections are free, no transaction is open for more
  than a minute, the table is at most 2 GB. One problem at a time.
- Four statements exist (`app/actions.py`): `CREATE INDEX CONCURRENTLY`, `ANALYZE`,
  `VACUUM (ANALYZE)` and `REINDEX INDEX CONCURRENTLY`. None of them changes a row.

**Proof outside the lab.** Maintenance is checked at once with the database's own numbers. An
index waits, saved, for at least 5 new runs of the application's own query, counted from the
moment the index is ready. It passes when a query uses the index and the average time is at
least 20% lower than the average since the statistics began. After 24 hours without enough
runs, the case says that nothing was proved.

## What can change the lab

One thing: `CREATE INDEX` on `orders` or `customers`, 1 to 3 columns, in `app/executor.py`.
It needs all of these:

1. A dry run with HypoPG that lowers the planner's cost by at least 30%.
2. No index that already starts with the same columns.
3. An approved test query (`app/queries.py`) that can measure it.
4. A human approval, given within 10 minutes, used once, bound to the exact SQL.
5. A table without many dead or changed rows; maintenance comes first.

The agent never drops anything and never ends a session.

## How results are measured

3 warm-up runs, then 15 timed runs; the median is kept, with a hash of the rows. A change
passes only if the rows are the same and the median is at least 20% lower.

## Data and models

- Data: made up by `db/03_seed.sql` with a fixed seed: 50,000 customers, 1,000,000 orders.
- Runbooks: seven short procedures in `runbooks/`, written for this lab.
- Chat model: `cc/claude-haiku-5-5` through an OpenAI-style provider set in `.env`. If its address
  starts with `http://`, the key, question and tool results travel unencrypted, and whoever runs
  the provider can read them. The scores in `docs/evidence` were measured with the earlier chat
  model, `gemini-3.5-flash-lite`.
- Embeddings: `gemini-embedding-2`, 768 numbers.
  Both are set in `.env`.
- Tests use an offline stand-in (`LLM_PROVIDER=fake`), so they cost nothing.

## Evidence

- `docs/evidence/scorecard-before.txt` and `scorecard-after.txt`: the same ten problems
  asked of the old fixed pipeline and of the agent.
- `docs/evidence/test-results.txt`: the automated tests.
- `docs/openapi.json`: the API contract.

## Known limitations

- Only B-tree indexes; in the lab on two tables. No query rewrites.
- Other databases: PostgreSQL only, tables in the `public` schema with small-letter names. The
  30 largest tables are looked at.
- An index login has the owner's rights. The database blocks `DROP` for it, but could not
  stop a `DELETE`; the protection is that the app has no such statement.
- "Faster" outside the lab compares averages of real traffic, so other load can influence it.
- The demo buttons work on `shopdb` only. In the lab `ANALYZE` and `VACUUM` are only advised.
- In the lab, a query the app did not approve can be planned and tried, but an index for it
  is advice only, because nothing can measure it.
- A stored query with a value such as `interval '1 day'` cannot be planned from its text.
- A query is matched to a test query with its values removed. A report on `paid` orders is
  measured with the test query's value, `new`.
- A question made only of general words, such as "something is wrong", gets no index.
  The word list is English and simple.
- The model cannot see disk space, processor or memory. For such complaints it tends to
  answer "not a database problem", and the app says to look at the application or server.
- The model can be wrong. The scorecard shows how often, on a small set of planted problems.
- One shared approver key, so the audit shows "approver", not a person.
- The watcher runs in the single API process. It opens cases but sends no notification.
- On AWS, CloudFront reaches the server over plain HTTP. Keep the data made up.
