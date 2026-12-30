"""Plain-Python rules that decide what the model's answer is allowed to do.

The agent investigates and answers. This file checks the answer against facts that the
code collected again on its own (the model cannot change them), and then either lets the
case wait for a human, reports it, or escalates.
"""

import re
from typing import Literal

from pydantic import BaseModel, Field

from app import indexes
from app.queries import OWN, QUERIES
from app.redact import remove_literals

MIN_CHEAPER = 30  # a dry run must lower the planner's cost by at least this percent
# "resource pressure" needs one of these two.
BUSY_CONNECTIONS = 0.7  # this share of the limit in use
OLD_TRANSACTION_SECONDS = 300
# Words that do not say what is slow. A question made only of these gets no index.
VAGUE_WORDS = set("""
a an the is are was be been it its this that there here my our your we you they and or of in
on to for with at from so very too really just some something anything everything nothing
thing things wrong bad broken weird strange problem problems issue issues error errors slow
slowly slower slowness fast long time takes take taking forever hang hangs stuck not no does
do doing work working works get gets getting got has have been today now again since please
help fix check going happening app application system database db server site website page
screen query queries data performance seems feels all can cannot
""".split())


class Diagnosis(BaseModel):
    """Call this when you have enough evidence. It ends the investigation."""
    diagnosis: Literal["slow_query", "lock_wait", "resource_pressure", "stale_statistics",
                       "broken_index", "not_a_database_problem", "unknown"]
    answer: str = Field(description="One or two plain sentences that answer the question.")
    evidence: list[str] = Field(description="Facts from the tool results behind the answer.")
    runbook_ids: list[str] = Field(default_factory=list,
                                   description="doc_id of each runbook you used.")
    query_handle: str | None = Field(
        None, description='slow_query only: the handle of the query the user means, or "own".')
    table: str | None = Field(None, description="Only to propose a new index: its table.")
    columns: list[str] = Field(
        default_factory=list,
        description='Only to propose a new index: its columns in order, such as "a", "b DESC".')
    risk: Literal["low", "medium", "high"] = "low"
    trade_offs: list[str] = Field(default_factory=list)


class Proposal(BaseModel):
    """What a human is asked to approve. The SQL is built from this, never typed."""
    action: Literal["create_index", "analyze", "vacuum", "reindex"] = "create_index"
    table: str
    columns: list[str] = []        # create_index only
    index: str | None = None       # reindex only
    why: str = ""
    # What measures the effect of an index: an approved test query of the lab, the case's
    # own test query (handle "own"), or the application's query with this handle.
    test_query: str | None = None
    handle: str | None = None
    cost_before: float | None = None
    cost_after: float | None = None


class Decision(BaseModel):
    status: Literal["awaiting_approval", "completed", "escalated"]
    reasons: list[str] = []
    proposal: Proposal | None = None  # set only when a human may approve it
    next_steps: list[str] = []        # what a human can try; nothing here is run


def seq_scans(plan_steps: list[dict]) -> list[dict]:
    """The plan steps that read a whole table."""
    return [step for step in plan_steps if "Seq Scan" in step["node"]]


def decide(answer: Diagnosis, facts: dict) -> Decision:
    """facts["lab"] is False on every other database, and facts["allowed"] then lists the
    fixes that may be offered there (app/modes.py).
    """
    problems = _check_evidence(answer, facts)
    if facts.get("blockers") and answer.diagnosis != "lock_wait":
        problems.append("sessions are blocked, which contradicts the diagnosis")

    # A table alone can also just say which table the answer is about.
    proposes_index = bool(answer.columns)
    found_first = list(problems)
    advice = []
    proposal = None
    status = "completed"

    if answer.diagnosis == "lock_wait":
        problems += _check_lock_wait(answer, facts)
        advice = _lock_advice(facts.get("blockers") or [])
    elif answer.diagnosis == "slow_query":
        if not facts.get("query_stats"):
            problems.append("the query it names is not in the statistics, and the case has no "
                            "test query")
        elif not proposes_index:
            problems.append("no index is proposed; a person should look at the query")
        else:
            proposal, problem, advice = _check_index(answer, facts)
            if problem:
                problems.append(problem)
            status = "awaiting_approval"
        # Dead rows and old statistics make a query slow too, and make a dry run unreliable.
        fix = _maintenance(facts, _tables_of(answer, facts))
        if fix and facts.get("query_stats"):
            proposal, status = fix, "awaiting_approval"
            problems = found_first
    elif answer.diagnosis == "resource_pressure":
        usage = facts.get("connections") or {}
        limit = usage.get("max_connections")
        busy = limit and usage.get("in_use", 0) >= limit * BUSY_CONNECTIONS
        if not busy and not _transaction_advice(facts):
            problems.append("the facts do not show pressure on the server")
    elif answer.diagnosis == "stale_statistics":
        if not _table_advice(facts.get("tables", [])):
            problems.append("no table has many dead or changed rows")
        proposal = _maintenance(facts, _named(facts.get("tables", []), facts))
        status = "awaiting_approval" if proposal else "completed"
    elif answer.diagnosis == "broken_index":
        broken = _named([index for index in facts.get("indexes", [])
                         if not index.get("valid", True)], facts)
        if not broken:
            problems.append("no index is broken")
        elif not facts.get("lab", True) and "reindex" in facts.get("allowed", []):
            proposal = Proposal(action="reindex", table=broken[0]["table"],
                                index=broken[0]["index"], why="the index is broken, so no "
                                "query can use it, but every write still updates it")
            status = "awaiting_approval"
    elif answer.diagnosis == "not_a_database_problem":
        problems.append("the database does not explain this; look at the application or "
                        "the server (disk, CPU, memory)")
    else:
        problems.append("diagnosis is unknown")

    if proposes_index and answer.diagnosis not in ("slow_query", "lock_wait"):
        problems.append("a change was proposed without a slow query")

    if problems:
        status, proposal = "escalated", None
    decision = Decision(status=status, reasons=problems, proposal=proposal, next_steps=advice)
    if status != "awaiting_approval" and not facts.get("blockers"):
        decision.next_steps += next_steps(facts)
    return decision


def _check_evidence(answer: Diagnosis, facts: dict) -> list[str]:
    problems = []
    cited = set(answer.runbook_ids)
    retrieved = {runbook["doc_id"] for runbook in facts.get("runbooks", [])}
    # "This is not our problem" and "I do not know" change nothing and need no runbook.
    if answer.diagnosis not in ("not_a_database_problem", "unknown"):
        if not cited:
            problems.append("no runbook citation")
        if cited - retrieved:
            problems.append("cites a runbook that was not retrieved")
    if not answer.evidence:
        problems.append("no evidence given")
    for name in facts.get("missing", []):
        problems.append(f"missing evidence: {name}")
    return problems


def _check_lock_wait(answer: Diagnosis, facts: dict) -> list[str]:
    problems = []
    if not facts.get("blockers"):
        problems.append("lock wait claimed but nobody is blocked")
    if answer.table or answer.columns:
        problems.append("a change was proposed for a lock wait")
    return problems


def _lock_advice(blockers: list[dict]) -> list[str]:
    steps = []
    for blocked in blockers:
        open_for = blocked.get("blocker_open_seconds")
        age = f", whose transaction has been open {open_for:.0f}s," if open_for else ""
        steps.append(f"Ask whoever runs session {blocked['blocker_pid']}{age} to commit or "
                     "roll back. Only a person may decide to end a session.")
    return steps


def says_what_is_slow(question: str) -> bool:
    words = re.findall(r"[a-z0-9]+", question.lower())
    return any(len(word) > 1 and word not in VAGUE_WORDS for word in words)


def _check_index(answer: Diagnosis, facts: dict) -> tuple[Proposal | None, str, list[str]]:
    """Returns: the proposal, what is wrong with it, and advice for a person."""
    own = answer.query_handle == OWN
    # Checked by code, so the model cannot argue its way past it.
    if not facts.get("typed") and not says_what_is_slow(facts.get("question", "")):
        return (None, "the question does not say what is slow; describe what you were doing",
                [])
    try:
        spec = indexes.make_spec(answer.table, answer.columns,
                                 any_table=not facts.get("lab", True))
    except ValueError as problem:
        return None, str(problem), []
    # Fix a neglected table first: its statistics make the dry run unreliable.
    target = [table for table in facts.get("tables", []) if table["table"] == spec.table]
    if _table_advice(target):
        return None, "the table has many dead or changed rows; fix that first", []
    if facts.get("dry_run_problem"):
        return None, facts["dry_run_problem"], []
    dry_run = facts.get("dry_run")
    if not dry_run:
        return None, "the index was not tested", []
    if not dry_run["index_used"] or dry_run["cheaper_percent"] < MIN_CHEAPER:
        return None, "the dry run does not make the query clearly cheaper", []

    advice = [f"A person can test and run: {spec.sql};"]
    if not facts.get("lab", True):
        if "create_index" not in facts.get("allowed", []):
            return (None, "this app only reads this database, so it offers nothing to approve",
                    advice)
        if own and facts.get("cannot_prove"):
            return None, facts["cannot_prove"], advice
        return Proposal(table=spec.table, columns=list(spec.columns),
                        handle=answer.query_handle, why="the dry run makes the query clearly "
                        "cheaper", cost_before=dry_run["cost_before"],
                        cost_after=dry_run["cost_after"]), "", []
    if own:
        if facts.get("cannot_prove"):
            return None, facts["cannot_prove"], advice
        return Proposal(table=spec.table, columns=list(spec.columns), handle=OWN,
                        why="the dry run makes the query clearly cheaper",
                        cost_before=dry_run["cost_before"], cost_after=dry_run["cost_after"]), "", []
    query = QUERIES.get(facts["query_stats"][0]["query_id"])
    if query is None or query.table != spec.table:
        return None, "no approved test query can measure this index", advice
    proposal = Proposal(table=spec.table, columns=list(spec.columns), test_query=query.id,
                        cost_before=dry_run["cost_before"], cost_after=dry_run["cost_after"])
    return proposal, "", []


def in_public(rows: list[dict]) -> list[dict]:
    """The fixes only work in the public schema; another schema can have the same names."""
    return [row for row in rows if row.get("schema", "public") == "public"]


def _named(rows: list[dict], facts: dict) -> list[dict]:
    """The rows about a table that the question names, or all rows if it names none."""
    rows = in_public(rows)
    words = set(re.findall(r"[a-z0-9_]+", facts.get("question", "").lower()))
    return [row for row in rows if row["table"] in words] or rows


def _tables_of(answer: Diagnosis, facts: dict) -> list[dict]:
    """The tables that the slow query reads."""
    read = {step.get("relation") for step in facts.get("plan") or []} | {answer.table}
    return [table for table in in_public(facts.get("tables", [])) if table["table"] in read]


def _maintenance(facts: dict, tables: list[dict]) -> Proposal | None:
    """VACUUM or ANALYZE for the table that needs it most. Never in the lab."""
    if facts.get("lab", True):
        return None
    needs = []
    for table in tables:
        need = maintenance_need(table)
        if need and need[1] in facts.get("allowed", []):
            needs.append((*need, table["table"]))
    if not needs:
        return None
    _, kind, why, name = max(needs)
    return Proposal(action=kind, table=name, why=f"{name} has {why}")


def maintenance_need(table: dict) -> tuple[float, str, str] | None:
    """How badly a table needs care (a share of its rows), which kind, and why."""
    rows = table.get("estimated_rows") or 0
    dead = table.get("dead_rows") or 0
    changed = table.get("changed_since_analyze") or 0
    if rows > 0 and dead > rows * 0.2:
        return dead / rows, "vacuum", f"{dead} dead rows"
    if rows > 0 and changed > rows * 0.2:
        return (changed / rows, "analyze",
                f"{changed} rows changed since its statistics were refreshed")
    return None


def refuse_typed_sql(sql: str) -> str | None:
    """Why this SQL text may not be sent to the database, or None if it may."""
    text = remove_literals(sql).rstrip("; \n")
    if ";" in text:
        return "only one statement at a time"
    # The first word's letters, after any spaces or "(": "SELECT*FROM" starts with SELECT.
    first_word = re.match(r"[\s(]*([A-Za-z]*)", text)[1].upper()
    if first_word not in ("SELECT", "WITH"):
        found = first_word[:30] or "an empty statement"
        return f"only SELECT queries are allowed, not {found}"
    return None


# --- advice when nothing is offered for approval ------------------------------

def next_steps(facts: dict) -> list[str]:
    """What the evidence says a person could try. Nothing here is run by the app."""
    steps = [f"An index is broken (invalid). A person can run: REINDEX INDEX CONCURRENTLY "
             f"{index['index']};"
             for index in facts.get("indexes", []) if not index.get("valid", True)]
    steps += _table_advice(facts.get("tables", []))
    steps += _connection_advice(facts.get("connections") or {})
    steps += _transaction_advice(facts)
    plan = facts.get("plan")
    if plan and not seq_scans(plan) and facts.get("execution_ms") is not None:
        steps.append(f"The query uses an index and took {facts['execution_ms']} ms "
                     "in the database. If users still wait, check the network, the application "
                     "and the server's CPU, memory and disk.")
    return steps


def _table_advice(tables: list[dict]) -> list[str]:
    steps = []
    for table in tables:
        need = maintenance_need(table)
        if need:
            name = table["table"]
            command = "VACUUM ANALYZE" if need[1] == "vacuum" else "ANALYZE"
            steps.append(f"{name} has {need[2]}. A person can run: {command} {name};")
    return steps


def _transaction_advice(facts: dict) -> list[str]:
    return [f"Session {row['pid']} has had a transaction open for {row['open_seconds']:.0f}s. Ask "
            "whoever runs it to commit or roll back. Only a person may decide to end a session."
            for row in (facts.get("activity") or {}).get("long_transactions", [])
            if row["open_seconds"] >= OLD_TRANSACTION_SECONDS]


def _connection_advice(usage: dict) -> list[str]:
    used = usage.get("in_use", 0)
    maximum = usage.get("max_connections")
    if maximum and used > maximum * BUSY_CONNECTIONS:
        return [f"{used} of {maximum} connections are in use. A person should check the "
                "application's connection pool."]
    return []
