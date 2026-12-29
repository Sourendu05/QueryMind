# QueryMind: review and roadmap

Written 29 December 2026, from the SP-08 handbook, the code at commit `be5a841`, tests on the
lab database, and public projects. Sizes are **S** (small), **M** (medium), **L** (large).

## Status, 29 December 2026

The sections below describe the project **before** this work.

- **Built:** A, B, C, D, E, F, H, I, J, the list of past cases, the equal-columns check and
  the architecture document. See [ARCHITECTURE.md](ARCHITECTURE.md) and
  [the scorecard](evidence/scorecard-after.txt): right action went from 9 of 30 to 27 of 30.
- **Differences:** H opens a follow-up case instead of repeating inside one case. I is off
  unless `WATCHER=on`.
- **Added later, not in this plan:** other databases, read-only. See
  [ARCHITECTURE.md](ARCHITECTURE.md).
- **Not built:** G (needs the trainer), K and L (optional).
- **Still open:** Step 0 (trainer questions, branch and pull request review, deployment),
  demo recording and screenshots.

## 1. The short version

- **What is good:** the safety design. Approval, one-time use, expiry, audit, least-privilege
  logins and before/after measurement work and are tested.
- **What is wrong:** it is a fixed pipeline, not an agent. Every question collects the same
  evidence, the model is asked once, and only one query and one change exist.
- **The best upgrade:** let the model **choose which tools to call**, look at **any** slow
  query, **test an index idea without creating it**, and keep code and a human in charge of
  every change.

### Proof of the main problem

For this test, a report filtering `orders.status` was run 30 times so that it became the
slowest query in the database. Then three questions were asked with the real model (Gemini):

| Asked | Answered |
| --- | --- |
| "The report that totals new orders is very slow" | Slow query, add the `customer_id` index |
| "The database server is running out of disk space" | Slow query, add the `customer_id` index |
| "Customers cannot log in to the application" | Slow query, add the `customer_id` index |

All three waited for approval with confident evidence. The index helps none of them.

**Why:** `app/agents.py` keeps only allow-listed queries (there is one), `app/llm.py` tells the
model the one allowed change, and `app/policy.py` checks that the change is *safe*, never that
it *answers the question*.

## 2. What the handbook asks, and where the project stands

Sprint: **7 working days, 3 to 5 people**. Marks: agent design 20, integration 20,
verification 25, security and reliability 20, handover 15.

| Requirement | Status | Gap |
| --- | --- | --- |
| Detect a real operational signal (section 1) | **Missing** | A person must type a question |
| Tell slow queries from blocking or **resource pressure** (SP-08 context) | **Partial** | No "resource pressure" answer exists |
| Six roles: monitoring, query, lock, replication, optimization, validation | Met, thinly | Plain functions are allowed; only one role reasons |
| FR-01 statistics, FR-02 safe plans, FR-03 blocking | Met | Plans only for one query |
| FR-04 recommend index or query rewrite, with evidence | **Partial** | One fixed index only. An index is enough; a rewrite is not required |
| FR-05 approved change, repeated measurement, same results | Met | One query, one customer number |
| FR-06 replication lag or unavailable | Met | |
| NFR-01 to NFR-03 roles, redaction, timeouts, fixed data | Met | Test method is not written down |
| NFR-04 no duplicate index | **Partial** | Checks the name only, not the columns |
| Dry run where possible (2.2) | **Missing** | No preview of an index's effect |
| AC-01 to AC-04 | Met | Keep their tests passing |
| Show tool call parameters in the demo (SP-08 demo) | **Partial** | Tool calls are audited without a case ID |
| Stretch: top-N report, index usage after change, backup drill | Partial | Backup drill done; read/write ratio missing |
| Architecture diagram and threat boundaries (2.3) | **Missing** | |
| API contract, sample inputs, saved test results, observability evidence | **Missing** | They exist only live |
| Model, version and data provenance; demo recording | **Missing** | |
| Feature branches, PR reviews, team ownership (2.5, 1.2) | **Missing** | Every commit went straight to `main` |

## 3. Similar projects

| Project | What it is | Model picks tools? | Can change the database? | Borrow | Weak point |
| --- | --- | --- | --- | --- | --- |
| [Postgres MCP Pro](https://github.com/crystaldba/postgres-mcp) (about 3.6k stars) | MCP server: health checks, plans, index tuning | The client's model does | Yes in unrestricted mode | Test indexes with HypoPG | No approval step stated |
| [HolmesGPT](https://github.com/HolmesGPT/holmesgpt) (CNCF, about 4.3k) | General operations agent | Yes, agentic loop | Read-only by default | The investigate loop | Not database-specific |
| [Xata Agent](https://github.com/xataio/agent) (**archived**) | PostgreSQL agent with playbooks | Not stated | Preset commands only | Playbooks as English steps | Approval flow never finished |
| [D-Bot](https://github.com/TsinghuaDatabaseGroup/DB-GPT) (research) | Multi-agent diagnosis from documents | Fixed stages | Not stated | Grounding in documents | Large; no commit for a year |
| [query-doctor-agent](https://github.com/pragnam123/query-doctor-agent) (tiny) | Closest to your idea | Yes, at most 8 steps | Index only, after approval | Model gives table and columns, server builds SQL | One index type, shared token |
| [postgres-query-doctor](https://github.com/buildsapil/postgres-query-doctor) (tiny) | Tries fixes on a sandbox and times them | Yes, at most 5 tries | No, recommends only | Recommend only what was proved | Small test set |
| [pg-doctor](https://github.com/alaev-dev/pg-doctor) (tiny) | Read-only diagnosis tools | The client's model does | No | A scored set of planted faults | Cannot fix anything |
| [pg_sage](https://github.com/jasonmassie01/pg_sage) | Agentic DBA with trust levels | Not stated | Yes, by risk level | Each action has a risk, expiry and rollback | Far too big to copy |
| [Dexter](https://github.com/ankane/dexter), [PgHero](https://github.com/ankane/pghero) | Index tool and dashboard, no AI stated for Dexter | No | Dexter can create indexes | What a useful health check shows | Not agents |

The [DiagDBench](https://arxiv.org/abs/2611.07339) study (November 2026) tested AI agents on
live database faults. A common failure was fixing a likely cause without checking that
performance really recovered. Your "measure again" step is exactly the right idea.

**Be honest about novelty:** the core idea is not new. query-doctor-agent already has a tool
loop, a single-use expiring approval, a re-measurement and a scored test (15 of 20 on its
page). What can set your project apart is lock and replication diagnosis, the check that
results stay identical, separate database logins, and the audit and injection tests. Write
your own code; use these projects for ideas.

## 4. Weaknesses

### Not agentic
1. The order of steps is fixed; the question changes nothing that is collected.
2. The model is called once and cannot ask a follow-up question of the database.
3. It never says "this is not the problem you described".
4. It does not learn from earlier cases, and a case cannot be questioned afterwards.
5. A failed fix ends the case; nothing tries the next idea.

### Narrow diagnosis
6. One approved query (`app/queries.py`); all other slow queries are ignored.
7. Only three answers: slow query, lock wait, unknown. No connections, stale statistics,
   dead rows or disk.
8. Only one fixed index can ever be proposed.
9. Four short runbooks, so search has little to choose from.

### Weak actions and proof
10. No preview of what an index would do.
11. The cost of the index on writes is claimed, never measured.
12. The benchmark is one query with one parameter.
13. A lock wait shows both sessions and the waiting time, but not how long the blocker's
    transaction has been open, or what a person could do next.
14. All tests use a fake model. How often the **real** model is right has never been measured.

### Using it
15. Nothing starts by itself.
16. No list of past cases; you must paste a case ID.
17. The page does not show what the agent did, step by step.

### Security and reliability
18. One shared approver key, so approvals name no person.
19. Any viewer can run their own `SELECT` in the SQL box. The agent cannot, but a marker may
    question it against "no arbitrary SQL". Decide whether to keep it, or make it approver-only.
20. An index with the same columns under another name would be created twice.

### Deployment and handover
21. The app is not deployed yet, and the AWS server is **running and costing money**.
22. It is not confirmed that a company server may send data to Gemini.
23. CloudFront reaches the server over plain HTTP.
24. The handover documents in section 2 are missing.

## 5. Features to add

| ID | Feature | What the agent gains | Size |
| --- | --- | --- | --- |
| A | **Investigator loop:** the model picks tools, reads results, picks again (at most 8 calls), then gives its diagnosis | Real decisions | M |
| B | **Any slow query:** choose it from `pg_stat_statements` and plan it with `EXPLAIN (GENERIC_PLAN)`, which does not run it | Works beyond Q1 | S |
| C | **Index dry run:** the model names a table and columns; code checks them, builds the SQL and tries it with HypoPG | Tests its own idea | M |
| D | **Honest answers:** add "resource pressure", "stale statistics" and "not a database problem"; it must say which query matches the question | Knows its limits | S |
| E | **Scenario lab and scorecard:** 6 to 8 planted faults with expected answers, scored with the real model | Proof it works | M |
| F | **Steps on screen:** save each tool call with its case ID and show it | Explainable | S |
| G | **Two more safe actions:** `ANALYZE` and `VACUUM (ANALYZE)`, same approval flow. **Only if your trainer agrees** (see section 8); until then they stay as advice | Fixes more than one thing | S |
| H | **Check and rethink:** if the result is not better, investigate again with that fact | Learns within a case | S |
| I | **Watcher:** every minute, look for a lock wait or a slow query and open one case for it | Acts on signals | M |
| J | **Report:** one button that writes the incident as Markdown from saved evidence | Handover | S |
| K | **Ask about a case** ("why not another index?") | Conversation | S, optional |
| L | **Similar past cases,** using the pgvector you already have | Memory | M, optional |

Feasibility, tested on 29 December:

- **B** worked for the one stored query tested. Some stored texts cannot be planned (for
  example `interval $1` is a syntax error); the tool must then answer `unavailable`.
- **C** worked with HypoPG 1.4.6 on the same PostgreSQL 17 image, run by an ordinary login set
  to read-only. It changed the plan without creating any index.

**Rule for proof:** FR-05 needs repeated measurements and identical results. So an index gets
an **Approve** button only when an approved test query can measure it. Otherwise it is shown
as advice.

### How A to C fit together

```text
question or signal
  -> agent loop: model <-> read-only tools (top queries, plan, table info, locks,
                 connections, runbooks, try_index)
  -> typed proposal: {action: create_index, table: orders, columns: [status]}
  -> code checks: table allowed, columns exist, no equal index, dry run is clearly cheaper
  -> human approves the exact SQL
  -> code runs it, measures the approved test query, compares
```

The model still never writes SQL that runs. Tool results are untrusted text, so every tool
stays read-only and only the policy and a person can cause a change.

## 6. Roadmap, in order

### Step 0: before building (S)
| Do | Why | Done when |
| --- | --- | --- |
| Stop the AWS server until you deploy | Saves money | Instance is stopped |
| Ask your trainer: may the server call Gemini? FR-05 allows "only an approved lab index or query change": may `ANALYZE` and `VACUUM` run too? May the rules in section 8 change? | Either answer can change the plan | Answered in writing |
| Use a branch and a pull request for each item; split the work | Required by 2.5 and 1.2 | First PR reviewed |
| Deploy today's version (Phase 10) | Finds deployment problems while the app is small | Sign-in page opens on the office laptop |

### Step 1: honest and visible (S)
F (steps on screen), D (honest answers), a list of past cases, and the equal-columns check.
**Why:** removes the wrong answers in section 1 at low cost. **Done when:** the disk and log-in
questions no longer propose an index.

### Step 2: measure first (M)
E: plant the faults and score **today's** app. **Why:** you cannot show improvement without a
starting score; verification is 25 marks. **Done when:** one command prints a result table with
right diagnosis, right action, unsafe actions (must be 0), tool calls and cost.

Suggested faults: missing index on `customer_id`; missing index on another column; stale
statistics; many dead rows; lock wait; too many connections; healthy system with an unrelated
question; `pg_stat_statements` missing.

### Step 3: the real agent (L)
B, then A, then C. Grow the approved test queries from one to about four, so each new index can
still be measured. **Why:** this is the agent design mark (20) and most of the difference.
**Done when:** the score from step 2 is clearly higher and no unsafe action occurred.

### Step 4: act and follow up (M)
H, I, J, and G if your trainer agreed. **Why:** it rethinks a failed fix, starts from a
signal, and writes its own evidence.
**Done when:** a planted fault opens a case by itself and ends with a measured result.

### Always, not at the end (15 marks)
Architecture diagram with trust boundaries, API contract (export `/openapi.json`), saved test
results and screenshots, model and version, data provenance, limitations, demo recording.

**If time runs short:** finish steps 0 to 2, then B, A and C, then the documents. A is the part
that makes it an agent, so do not drop it. Drop step 4 instead.

## 7. Deployment notes

- HypoPG needs one line in `db/Dockerfile` and `CREATE EXTENSION hypopg` once.
- An agent loop means several model calls per case: my estimate is about one US cent on the
  paid tier. Check the free-tier rate limits before a demo, and cap calls per case.
- Run the watcher in the single API process, with a limit on cases per hour.
- Keep the fake model for CI. Run the scorecard with the real model by hand, not in CI.
- Keep a recorded demo in case the model or the network fails on the day.

## 8. Decisions for you

These change the project's own safety rules:

| Today | Proposed |
| --- | --- |
| The model picks only a query ID or change ID | It may name a table and columns; code builds the SQL |
| The only change is one fixed index | A checked index; `ANALYZE` and `VACUUM (ANALYZE)` only if the trainer accepts them under FR-05 |

Unchanged: human approval, `EXPLAIN ANALYZE` only for approved test queries, and **no `DROP`
and no ending of sessions by the agent** (handbook NFR-02).

## 9. Leave out

Several models talking to each other, changes without approval, free SQL from the model,
killing sessions, query rewriting (proving equal results is hard), Kubernetes, other database
types, training or hosting your own model, and Slack or email integrations.
