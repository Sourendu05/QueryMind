# QueryMind architecture

![QueryMind architecture on AWS](images/architecture.png)

The picture shows the system as deployed. The rest of this page explains how the application works inside.

## The picture

```mermaid
flowchart TD
    person([Person: viewer or approver]) -->|API key| ui[Web page: React, served by nginx]
    ui -->|/api| api[API, FastAPI]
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
    agent -->|MCP, read-only| tools[tools: queries, plans, dry run, locks, connections, replication, health, activity, memory, tables, runbooks]
    tools -->|sp08_reader: the case's own test query| shopdb
    checks --> tools
    tools -->|sp08_monitor| shopdb[(shopdb: the lab)]
    tools -->|read-only login| others[(other PostgreSQL databases, local or remote)]
    executor -->|sp08_change| shopdb
    tools -->|optional key| cloudwatch[[Amazon CloudWatch, RDS only]]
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
| Question about the data to the model | The question and the names of tables and columns | Numbers, quoted words and emails become `[value1]`, `[value2]`. No row is ever sent. The model returns a form, never SQL |
| Model to app | Tool calls and one typed answer | The model is untrusted: it can only call read-only tools and name a table and columns. Code checks the names and writes the SQL |
| A case's own test query | The real question and query, with values | Kept only in the table `case_private`; the model, the audit log, the page and the saved workflow get `?` or `[value1]`. Erased when the case is deleted |
| Database text to model | Query text, comments, lock sessions | Treated as data; values and comments removed; nothing in it can approve or run a change |
| App to a remote database | SQL, a password | Encrypted, with a checked certificate unless `.env` says otherwise. The login should be read-only; the Databases page warns if it is not |
| App to CloudWatch (optional) | The name of an RDS server | A separate key that may only read metrics. The app never uses the rights of the server it runs on |
| Administrator's password for a new database | `db/connect.sh` | Typed by a person, never saved or printed. New passwords are sent only as SCRAM hashes, so the server's log and statistics never hold them |
| App to database | SQL | Five logins with few rights. The admin password never reaches the app |

## More than one database

- `shopdb` is the lab. Any other database is listed in `.env`, and starts in Watch mode.
- A person chooses the database. It is saved with the case, and code sets it around each tool
  call (`using` in `app/db.py`). It is not a tool argument, so the model cannot choose it.
- For another database `connect` sets read-only mode and a 5 second limit itself. A login for
  changes exists only if its owner made one, and only the executor uses it.
- Stored queries there are only planned, never run, even if their text equals a test query. A
  case's own test query runs only if an approver allowed that for the database.
- An approval and its SQL fingerprint include the database.
- The app's own records always stay in `agentdb`.

## Health numbers

`app/health.py` measures them for the tool `get_health` and for `GET /databases/{name}/health`. The
page's own refresh writes no audit line. Each number has a value, unit, source, time and status; one
that can't be measured is "unavailable" with a reason.

- **Latency** comes from `pg_stat_io`. It holds running totals, so two samples are subtracted. After a
  statistics reset, or without any reads or writes in between, there is nothing to measure.
- **Lag** is measured on the primary and on the standby itself. The time since the last replayed
  transaction also grows when the primary is idle, so the standby reports 0 only if it is still
  receiving and has applied everything it received.
- **Storage** can't be seen with SQL. In Docker the app reads its own disk, which is the same one.
- **Limits** are in one place, `LIMITS` in `app/policy.py`. Code decides what is too high, not the
  model. Such a case gives advice and never a change.

## Real locks

`find_blockers` sees any lock wait on the server. The watcher looks for one every 15 seconds and opens at
most one case an hour for each login that blocks. The case keeps the lock as it was when it was seen,
because it has often ended before the model answers. The profile `traffic` (`app/traffic.py`) makes such
locks the way an application does, on `warehouse` (Amazon RDS) only, with its own limited login.

## Watch, Ask and Auto

`app/modes.py` keeps what the agent may do on each database. Only the approver sets it, and
the model never sees it. It is saved with the server's address: another address in `.env` starts in
Watch. An Auto permission is an approval given in advance: it names the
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
- A fix proved only by the case's own test query is never automatic: a person first checks that the
  query is the right one.
- Before a fix: no session is blocked, connections are free, no transaction is open for more
  than a minute, the table is at most 2 GB. One problem at a time.
- Four statements exist (`app/actions.py`): `CREATE INDEX CONCURRENTLY`, `ANALYZE`,
  `VACUUM (ANALYZE)` and `REINDEX INDEX CONCURRENTLY`. None of them changes a row.

**Proof outside the lab.** Maintenance is checked at once with the database's own numbers. An
index waits, saved, for at least 5 new runs of the application's own query, counted from the
moment the index is ready. It passes when a query uses the index and the average time is at
least 20% lower than the average since the statistics began. After 24 hours without enough
runs, the case says that nothing was proved. If the case has its own test query, that is timed at
once instead.

## What can change the lab

One thing: `CREATE INDEX` on `orders` or `customers`, 1 to 3 columns, in `app/executor.py`.
It needs all of these:

1. A dry run with HypoPG that lowers the planner's cost by at least 30%.
2. No index that already starts with the same columns.
3. A test query that can measure it: an approved one (`app/queries.py`) or the case's own.
4. A human approval, given within 10 minutes, used once, bound to the exact SQL.
5. A table without many dead or changed rows; maintenance comes first.

The agent never drops anything and never ends a session.

## How results are measured

3 warm-up runs, then 15 timed runs; the median is kept, with a hash of the rows. A change
passes only if the rows are the same and the median is at least 20% lower.

A case's own test query is timed by the database itself: one warm-up, then up to 15 runs, fewer (at
least 3) if they take more than 20 seconds. The database adds up a hash of the rows, so a large result
never leaves it and the order of the rows does not matter.

## The case's own test query

```mermaid
flowchart LR
    q[question] --> stats{recorded in the statistics?}
    stats -->|yes| known[plan it]
    stats -->|no| form[model fills in a form] --> build[code checks names, builds the SELECT]
    pasted[pasted by a person] --> only[only one SELECT, the database checks it]
    build --> run[read-only login, 5 seconds: real plan and time]
    only --> run
    run --> index[test indexes without creating them] --> approve[a person approves] --> again[time it again]
```

`app/testquery.py` holds all of it. The model never writes SQL here either: it names tables, columns and
conditions. Its conditions may go beyond the question ("out of stock" is `stock = 0`), but each one is
shown above Approve, and so is each value of the question that the query leaves out. `now()` becomes
one fixed moment, so "the last 30 days" means the same rows before and after. In the lab the results must be identical; elsewhere the application may have written in
the meantime, and the case then says that they were not compared.

## Data and models

- Data: made up by `db/03_seed.sql` with a fixed seed: 50,000 customers, 1,000,000 orders.
- Runbooks: nine short procedures in `runbooks/`, written for this lab.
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
- `docs/evidence/test-results.txt`: the automated tests, counted per file.
- `docs/evidence/screens`: every page in light and dark, with the offline test model. The
  `warehouse` in them is a stand-in on the same computer, not Amazon RDS.
- `docs/openapi.json`: the API contract.

## Why the page does not wait

An investigation can take longer than CloudFront waits for an answer. So the page asks with
`wait=false`: the API saves the case (or the approval), answers at once and works on in a
thread. The page then reads the case and its audit lines every 1.5 seconds and shows each tool
call as it is recorded. Without `wait=false` the API answers when the work is done, as before.

- **Double click:** the approval is stored before the answer, so a second one is refused.
- **Failure or restart:** the case is closed as `escalated`, with a note about the index.
- **One API process:** which cases are being worked on is known only to that process.

## Stopping and deleting

- **Stop** (`app/running.py`) sets a flag. The agent looks at it before each model turn, before
  each tool call and while it waits for a busy model. The last look happens under the same lock as
  the decision to offer a fix, so a stopped case can never go on to one. After that the API
  answers 409. No database session is ever ended.
- **Delete** hides a case (`cases.hidden_at`). Audit lines, approvals and costs stay. The watcher
  still knows the problem, so it does not open the same case again. A case that is being worked on
  or measured is refused, and a waiting suggestion is rejected first.

## Open pages that stay the same

`GET /changes` returns the newest audit line, the cases being worked on, whether the demo lock is
held and when a mode last changed. It writes nothing. Each visible page asks every 4 seconds and
reads its data again only when the answer differs. The lock and the working cases are in it
because neither has an audit line at the moment it ends.

## Ask your data

```mermaid
flowchart LR
    question[question] --> write{asks for a change?}
    write -->|yes| refused[refused, no model call]
    write -->|no| hide[hide values] --> model[model fills in a form]
    model --> check[code checks tables, columns, links and values] --> build[code builds the SELECT]
    build --> run[read-only login: 5 seconds, 100 rows] --> show[Understood as, SQL, rows, times]
```

`app/ask.py` offers the model only what the read-only login may read, without system tables and
extension views. A filter value must be a hidden value or a word of the question, otherwise the
answer is "not clear". So the model cannot quietly add a condition of its own.

## Known limitations

- While any session waits for a lock, a case on that server is about the lock and offers no other fix.
- Only B-tree indexes; in the lab on two tables. No query rewrites.
- Other databases: PostgreSQL only, tables in the `public` schema with small-letter names. The
  30 largest tables are looked at.
- An index login has the owner's rights. The database blocks `DROP` for it, but could not
  stop a `DELETE`; the protection is that the app has no such statement.
- Outside the lab only tables up to 2 GB are changed.
- "Faster" outside the lab compares averages of real traffic, so other load can influence it, and the
  results are not compared: the app does not run that query.
- A test query that takes some rows without sorting them gets advice only.
- The demo buttons work on `shopdb` only. In the lab `ANALYZE` and `VACUUM` are only advised.
- In the lab, a recorded query that is not an approved test query can be planned and tried. An index for
  it can only be approved after the agent describes it as the case's own test query.
- A case's own test query must finish in 5 seconds, and the form knows two linked tables at most. A
  person can paste anything more complex.
- With `[sample]` code takes the first value it finds, which can be rarer or more common than the usual one.
- Memory figures are totals since a date, so they are shown but never count as proof.
- A stored query with a value such as `interval '1 day'` cannot be planned from its text.
- A query is matched to a test query with its values removed. A report on `paid` orders is
  measured with the test query's value, `new`.
- A question made only of general words, such as "something is wrong", gets no index.
  The word list is English and simple.
- The model cannot see the processor or the server's memory. For such complaints the app says to look at
  the application or server.
- Free storage is known only for the databases in Docker and, with a key, for Amazon RDS.
- PostgreSQL's latency includes reads answered by the server's own memory, so it can look better than the
  disk is. CloudWatch measures the disk itself.
- The limits for health numbers are general ones, not tuned for one server.
- The model can be wrong. The scorecard shows how often, on a small set of planted problems.
- "Ask your data" cannot total per day or month, join more than two tables, or find rows that are
  missing. Words such as "yesterday" are refused. The model can still misread a question.
- What limits the page and the API (keys, calls per minute, rows shown) is in the README.
- A name typed without quotes, in a case or a question, reaches the model.
- The watcher runs in the single API process. It opens cases but sends no notification.
- On AWS, CloudFront reaches the server over plain HTTP. Keep the data made up.
