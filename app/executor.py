"""The only code that changes shopdb. It runs one allow-listed statement, once."""

import hashlib

import psycopg

from app.audit import audit
from app.benchmark import run_benchmark
from app.db import connect
from app.queries import CHANGES, QUERIES

APPROVAL_MINUTES = 10
MIN_IMPROVEMENT = 0.20  # 20% faster


class Conflict(Exception):
    """The case cannot be answered (again)."""


# --- the approval ------------------------------------------------------------

def sql_hash(change_id: str) -> str:
    """A fingerprint of the SQL. If the SQL changes, the fingerprint changes."""
    return hashlib.sha256(CHANGES[change_id].sql.encode()).hexdigest()


def save_answer(case_id: str, decision: str, change_id: str, proposed_hash: str) -> None:
    """Store approve or reject. A second answer for the same case is refused.

    The time limit counts from the proposal (when the case last changed status), so an
    old proposal cannot be approved later. The case must already exist.
    """
    change = CHANGES[change_id]
    with connect("agent") as conn:
        # shortcut: one shared approver key, so the approver is only "approver";
        # add user accounts when more than one person approves.
        row = conn.execute(
            "INSERT INTO approvals (case_id, decision, action, target, sql_hash, approver,"
            " expires_at) VALUES (%s, %s, %s, %s, %s, 'approver',"
            " (SELECT updated_at FROM cases WHERE id = %s) + make_interval(mins => %s))"
            " ON CONFLICT (case_id) DO NOTHING RETURNING case_id",
            (case_id, decision, change.id, change.target, proposed_hash,
             case_id, APPROVAL_MINUTES)).fetchone()
    if row is None:
        raise Conflict("this case was already answered")
    audit(case_id, f"approval:{decision}", {"change_id": change_id}, actor="approver")


def claim(case_id: str, change_id: str) -> bool:
    """Use up the approval. True only if every condition holds, and only once.

    It is a single UPDATE, so two requests at the same moment cannot both win.
    """
    with connect("agent") as conn:
        row = conn.execute(
            "UPDATE approvals a SET used_at = now() FROM cases c"
            " WHERE a.case_id = %s AND c.id = a.case_id AND c.status = 'executing'"
            " AND a.decision = 'approved' AND a.used_at IS NULL AND a.expires_at > now()"
            " AND a.action = %s AND a.target = %s AND a.sql_hash = %s"
            " RETURNING a.case_id",
            (case_id, change_id, CHANGES[change_id].target, sql_hash(change_id))).fetchone()
    return row is not None


# --- running the change -------------------------------------------------------

def index_exists(change_id: str) -> bool:
    name = f"public.{CHANGES[change_id].index_name}"
    with connect("monitor", autocommit=True) as conn:
        return conn.execute("SELECT to_regclass(%s) IS NOT NULL", (name,)).fetchone()[0]


def _query_for(change_id: str) -> str:
    """The ID of the slow query that this change speeds up."""
    for query in QUERIES.values():
        if query.change_id == change_id:
            return query.id
    raise KeyError(change_id)


def _refused(case_id: str, reason: str) -> dict:
    audit(case_id, "execution_refused", {"reason": reason}, actor="executor")
    return {"executed": False, "reason": reason}


def execute(case_id: str, change_id: str, proposed_hash: str) -> dict:
    """Measure, check everything again, then run the statement. Never retried."""
    try:
        if proposed_hash != sql_hash(change_id):
            return _refused(case_id, "the SQL changed since it was proposed")
        before = run_benchmark(_query_for(change_id))
        if index_exists(change_id):
            return _refused(case_id, "the index already exists")
        if not claim(case_id, change_id):  # the last check before the change
            return _refused(case_id, "no valid, unused, unexpired approval (approve within "
                                     f"{APPROVAL_MINUTES} minutes of the proposal)")
        with connect("change", autocommit=True) as conn:
            conn.execute(CHANGES[change_id].sql)
    except (psycopg.Error, RuntimeError) as error:
        return _refused(case_id, f"failed: {type(error).__name__}")

    audit(case_id, "executed", {"change_id": change_id}, actor="executor")
    return {"executed": True, "before": before.model_dump(exclude={"timings_ms"})}


# --- proving the result -------------------------------------------------------

def judge(before_ms: float, after_ms: float, same_results: bool) -> tuple[bool, float, str]:
    """The pass rule. Returns: passed, percent faster, and what was wrong."""
    improvement = (before_ms - after_ms) / before_ms
    problem = ""
    if not same_results:
        problem = "results differ"
    elif improvement < MIN_IMPROVEMENT:
        problem = "less than 20% faster"
    return not problem, round(improvement * 100, 1), problem


def verify(change_id: str, execution: dict) -> dict:
    """Measure again and compare. Nothing is ever rolled back here."""
    kept = "The index is still there; only a human removes it."
    result = dict(execution)
    try:
        after = run_benchmark(_query_for(change_id))
    except (psycopg.Error, RuntimeError) as error:
        result["passed"] = False
        result["reason"] = f"could not measure: {type(error).__name__}. {kept}"
        return result

    before = execution["before"]
    same = before["result_hash"] == after.result_hash
    passed, percent, problem = judge(before["median_ms"], after.median_ms, same)

    result["after"] = after.model_dump(exclude={"timings_ms"})
    result["improvement_percent"] = percent
    result["same_results"] = same
    result["passed"] = passed
    result["reason"] = None if passed else f"{problem}. {kept}"
    return result
