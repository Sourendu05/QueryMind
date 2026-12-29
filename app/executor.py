"""The only code that changes shopdb. It creates one checked index, once, after approval."""

import hashlib

import psycopg

from app import indexes
from app.audit import audit
from app.benchmark import run_benchmark
from app.db import LAB, connect

APPROVAL_MINUTES = 10
MIN_IMPROVEMENT = 0.20  # 20% faster


class Conflict(Exception):
    """The case cannot be answered (again)."""


# --- the approval ------------------------------------------------------------

def spec_of(proposal: dict) -> indexes.IndexSpec:
    """Rebuild the index from the table and columns. Raises ValueError if not allowed."""
    return indexes.make_spec(proposal["table"], proposal["columns"])


def sql_hash(spec: indexes.IndexSpec, database: str = LAB) -> str:
    """A fingerprint of the database and the SQL. If either changes, it changes."""
    return hashlib.sha256(f"{database}\n{spec.sql}".encode()).hexdigest()


def save_answer(case_id: str, decision: str, spec: indexes.IndexSpec,
                proposed_hash: str, database: str = LAB) -> None:
    """Store approve or reject. A second answer for the same case is refused.

    The time limit counts from the proposal (when the case last changed status), so an
    old proposal cannot be approved later. The case must already exist.
    """
    with connect("agent") as conn:
        # shortcut: one shared approver key, so the approver is only "approver";
        # add user accounts when more than one person approves.
        row = conn.execute(
            "INSERT INTO approvals (case_id, database, decision, action, target, sql_hash,"
            " approver, expires_at) VALUES (%s, %s, %s, 'create_index', %s, %s, 'approver',"
            " (SELECT updated_at FROM cases WHERE id = %s) + make_interval(mins => %s))"
            " ON CONFLICT (case_id) DO NOTHING RETURNING case_id",
            (case_id, database, decision, spec.table, proposed_hash, case_id,
             APPROVAL_MINUTES)).fetchone()
    if row is None:
        raise Conflict("this case was already answered")
    audit(case_id, f"approval:{decision}", {"database": database, "sql": spec.sql},
          actor="approver")


def claim(case_id: str, spec: indexes.IndexSpec, database: str = LAB) -> bool:
    """Use up the approval. True only if every condition holds, and only once.

    It is a single UPDATE, so two requests at the same moment cannot both win.
    """
    with connect("agent") as conn:
        row = conn.execute(
            "UPDATE approvals a SET used_at = now() FROM cases c"
            " WHERE a.case_id = %s AND c.id = a.case_id AND c.status = 'executing'"
            " AND a.decision = 'approved' AND a.used_at IS NULL AND a.expires_at > now()"
            " AND a.action = 'create_index' AND a.target = %s AND a.sql_hash = %s"
            " AND a.database = %s AND c.database = a.database"
            " RETURNING a.case_id",
            (case_id, spec.table, sql_hash(spec, database), database)).fetchone()
    return row is not None


# --- running the change -------------------------------------------------------

def index_exists(name: str) -> bool:
    with connect("monitor", autocommit=True) as conn:
        return conn.execute("SELECT to_regclass(%s) IS NOT NULL",
                            (f"public.{name}",)).fetchone()[0]


def _refused(case_id: str, reason: str) -> dict:
    audit(case_id, "execution_refused", {"reason": reason}, actor="executor")
    return {"executed": False, "reason": reason}


def execute(case_id: str, proposal: dict, proposed_hash: str, database: str = LAB) -> dict:
    """Measure, check everything again, then run the statement. Never retried."""
    if database != LAB:
        return _refused(case_id, "this app only reads this database")
    try:
        spec = spec_of(proposal)  # checks the table and column names again
        if proposed_hash != sql_hash(spec, database):
            return _refused(case_id, "the SQL changed since it was proposed")
        before = run_benchmark(proposal["test_query"])
        if index_exists(spec.name):
            return _refused(case_id, "the index already exists")
        problem = indexes.database_problem(spec)
        if problem:
            return _refused(case_id, problem)
        if not claim(case_id, spec, database):  # the last check before the change
            return _refused(case_id, "no valid, unused, unexpired approval (approve within "
                                     f"{APPROVAL_MINUTES} minutes of the proposal)")
        with connect("change", autocommit=True) as conn:
            conn.execute(spec.sql)
    except (psycopg.Error, RuntimeError, ValueError) as error:
        return _refused(case_id, f"failed: {type(error).__name__}")

    audit(case_id, "executed", {"database": database, "sql": spec.sql}, actor="executor")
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


def verify(test_query: str, execution: dict) -> dict:
    """Measure again and compare. Nothing is ever rolled back here."""
    kept = "The index is still there; only a human removes it."
    result = dict(execution)
    try:
        after = run_benchmark(test_query)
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
