"""Plain-Python rules that decide what the model's answer is allowed to do.

The model only interprets evidence. This file checks its answer against the facts that
plain Python collected (the model cannot change them), and then either lets the case
wait for a human, reports it, or escalates.
"""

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
    words = remove_literals(sql).rstrip("; \n").split()
    if any(";" in word for word in words):
        return "only one statement at a time"
    first = words[0].upper() if words else "an empty statement"
    if first not in ("SELECT", "WITH"):
        return f"only SELECT queries are allowed, not {first[:30]}"
    return None


def next_steps(facts: dict) -> list[str]:
    """When adding the index is not the answer: what the evidence says to try next."""
    if CHANGES["CHG1"].index_name not in facts.get("index_names", []):
        return []
    steps = []
    if CHANGES["CHG1"].index_name in facts.get("invalid_indexes", []):
        steps.append("The index is broken (invalid). A person can run: "
                     "REINDEX INDEX CONCURRENTLY idx_orders_customer_created;")
    if seq_scans(facts.get("plan", [])):
        steps.append("The query still reads the whole table. A person can refresh the "
                     "statistics: ANALYZE orders;")
    for table in facts.get("tables", []):
        name = table["table"]
        dead, rows = table.get("dead_rows") or 0, table.get("estimated_rows") or 0
        if rows > 0 and dead > rows * 0.2:
            steps.append(f"{name} has {dead} dead rows. A person can run: VACUUM ANALYZE {name};")
        elif table.get("last_analyzed") is None:
            steps.append(f"No record of when {name} statistics were refreshed. "
                         f"A person can run: ANALYZE {name};")
    usage = facts.get("connections") or {}
    used = sum(row["connections"] for row in usage.get("connections", []))
    if usage.get("max_connections") and used > usage["max_connections"] * 0.8:
        steps.append(f"{used} of {usage['max_connections']} connections are in use. "
                     "Check the application's connection pool.")
    if not seq_scans(facts.get("plan", [])) and facts.get("execution_ms") is not None:
        steps.append(f"The approved query uses an index and took {facts['execution_ms']} ms "
                     "in the database. If users still wait, check the network, the application "
                     "and the server's CPU, memory and disk.")
    return steps
