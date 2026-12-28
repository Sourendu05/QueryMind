"""Plain-Python rules that decide what the model's answer is allowed to do.

The model only interprets evidence. This file checks its answer against the facts that
plain Python collected (the model cannot change them), and then either lets the case
wait for a human, reports it, or escalates.
"""

import re
from typing import Literal

from pydantic import BaseModel

from app.queries import CHANGES, QUERIES
from app.redact import remove_literals


class Diagnosis(BaseModel):
    """What the model must return."""
    diagnosis: Literal["slow_query", "lock_wait", "unknown"]
    evidence: list[str]
    runbook_ids: list[str]
    change_id: str | None = None
    risk: Literal["low", "medium", "high"]
    rollback: str
    trade_offs: list[str]


class Decision(BaseModel):
    status: Literal["awaiting_approval", "completed", "escalated"]
    reasons: list[str] = []
    change_id: str | None = None  # set only when a human may approve it
    next_steps: list[str] = []    # what a human can try; nothing here is run


def seq_scans(plan_steps: list[dict]) -> list[dict]:
    """The plan steps that read a whole table."""
    return [step for step in plan_steps if "Seq Scan" in step["node"]]


def decide(answer: Diagnosis, facts: dict) -> Decision:
    problems = _check_evidence(answer, facts)

    if facts.get("blockers") or answer.diagnosis == "lock_wait":
        # A lock wait is reported to a human. Nothing is changed or ended.
        problems += _check_lock_wait(answer, facts)
        success = Decision(status="completed")
    elif answer.diagnosis == "slow_query":
        problems += _check_slow_query(answer, facts)
        success = Decision(status="awaiting_approval", change_id=answer.change_id)
    else:
        problems.append("diagnosis is unknown")
        success = Decision(status="escalated")

    if problems:
        success = Decision(status="escalated", reasons=problems)
    if success.status != "awaiting_approval" and not facts.get("blockers"):
        success.next_steps = next_steps(facts)
    return success


def _check_evidence(answer: Diagnosis, facts: dict) -> list[str]:
    problems = []
    cited = set(answer.runbook_ids)
    retrieved = {runbook["doc_id"] for runbook in facts.get("runbooks", [])}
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
    if answer.diagnosis != "lock_wait":
        problems.append("sessions are blocked, which contradicts the diagnosis")
    if answer.change_id:
        problems.append("a change was proposed for a lock wait")
    return problems


def _check_slow_query(answer: Diagnosis, facts: dict) -> list[str]:
    problems = []
    query = QUERIES.get(facts.get("query_id"))
    if query is None:
        problems.append("no approved slow query was found")
    elif answer.change_id != query.change_id:
        problems.append("change ID is not the approved one for this query")
    elif CHANGES[query.change_id].index_name in facts.get("index_names", []):
        problems.append("the index already exists")
    if not seq_scans(facts.get("plan", [])):
        problems.append("the plan has no sequential scan")
    return problems


def refuse_typed_sql(sql: str) -> str | None:
    """Why typed SQL may not be sent to the database, or None if it may."""
    text = remove_literals(sql).rstrip("; \n")
    if ";" in text:
        return "only one statement at a time"
    # The first word's letters, after any spaces or "(": "SELECT*FROM" starts with SELECT.
    first_word = re.match(r"[\s(]*([A-Za-z]*)", text)[1].upper()
    if first_word not in ("SELECT", "WITH"):
        found = first_word[:30] or "an empty statement"
        return f"only SELECT queries are allowed, not {found}"
    return None


# --- advice when the index is not the answer ---------------------------------

def next_steps(facts: dict) -> list[str]:
    """When adding the index is not the answer: what the evidence says to try next."""
    index = CHANGES["CHG1"].index_name
    if index not in facts.get("index_names", []):
        return []
    reads_whole_table = bool(seq_scans(facts.get("plan", [])))

    steps = []
    if index in facts.get("invalid_indexes", []):
        steps.append("The index is broken (invalid). A person can run: "
                     f"REINDEX INDEX CONCURRENTLY {index};")
    if reads_whole_table:
        steps.append("The query still reads the whole table. A person can refresh the "
                     "statistics: ANALYZE orders;")
    steps += _table_advice(facts.get("tables", []))
    steps += _connection_advice(facts.get("connections") or {})
    if not reads_whole_table and facts.get("execution_ms") is not None:
        steps.append(f"The approved query uses an index and took {facts['execution_ms']} ms "
                     "in the database. If users still wait, check the network, the application "
                     "and the server's CPU, memory and disk.")
    return steps


def _table_advice(tables: list[dict]) -> list[str]:
    steps = []
    for table in tables:
        name = table["table"]
        dead = table.get("dead_rows") or 0
        rows = table.get("estimated_rows") or 0
        if rows > 0 and dead > rows * 0.2:
            steps.append(f"{name} has {dead} dead rows. A person can run: VACUUM ANALYZE {name};")
        elif table.get("last_analyzed") is None:
            steps.append(f"No record of when {name} statistics were refreshed. "
                         f"A person can run: ANALYZE {name};")
    return steps


def _connection_advice(usage: dict) -> list[str]:
    used = sum(row["connections"] for row in usage.get("connections", []))
    maximum = usage.get("max_connections")
    if maximum and used > maximum * 0.8:
        return [f"{used} of {maximum} connections are in use. "
                "Check the application's connection pool."]
    return []
