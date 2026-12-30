"""The only code that changes a database. It runs one checked fix, once, after approval.

The approval comes from a person, or from a permission a person gave in advance
(app/modes.py). A test query proves the result of an index: it is timed before and after. On
other databases the proof can also be the table's own numbers, or the real run times of the
application's query afterwards.
"""

import hashlib
import math
import time

import psycopg

from app import actions, indexes, modes, testquery
from app.audit import audit
from app.benchmark import BenchmarkResult, run_benchmark
from app.db import LAB, NotConfigured, connect, using
from app.queries import OWN

APPROVAL_MINUTES = 10
MIN_IMPROVEMENT = 0.20  # 20% faster
MIN_REAL_RUNS = 5          # of the query after the fix, before it is judged
MAX_WAIT_HOURS = 24        # for those runs
PERMISSION_LOCK = 8009     # any fixed number: automatic fixes are counted one at a time


class Conflict(Exception):
    """The case cannot be answered (again)."""


# --- the approval ------------------------------------------------------------

def sql_hash(spec: actions.Action, database: str = LAB) -> str:
    """A fingerprint of the database and the SQL. If either changes, it changes."""
    return hashlib.sha256(f"{database}\n{spec.sql}".encode()).hexdigest()


def save_answer(case_id: str, decision: str, spec: actions.Action, proposed_hash: str,
                database: str = LAB, permission_id: str | None = None) -> None:
    """Store approve or reject. A second answer for the same case is refused.

    The time limit counts from the proposal (when the case last changed status), so an
    old proposal cannot be approved later. The case must already exist.
    """
    with connect("agent") as conn:
        # shortcut: one shared approver key, so the approver is only "approver";
        # add user accounts when more than one person approves.
        approver = "permission" if permission_id else "approver"
        row = conn.execute(
            "INSERT INTO approvals (case_id, database, decision, action, target, sql_hash,"
            " approver, permission_id, expires_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s,"
            " (SELECT updated_at FROM cases WHERE id = %s) + make_interval(mins => %s))"
            " ON CONFLICT (case_id) DO NOTHING RETURNING case_id",
            (case_id, database, decision, spec.kind, spec.table, proposed_hash, approver,
             permission_id, case_id, APPROVAL_MINUTES)).fetchone()
    if row is None:
        raise Conflict("this case was already answered")
    audit(case_id, f"approval:{decision}", {"database": database, "sql": spec.sql,
                                            "permission": permission_id}, actor=approver)


def claim(case_id: str, spec: actions.Action, database: str = LAB) -> bool:
    """Use up the approval. True only if every condition holds, and only once.

    It is a single UPDATE, so two requests at the same moment cannot both win. An answer
    given by a permission counts only while that permission is on and under its daily limit.
    """
    with connect("agent") as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (PERMISSION_LOCK,))
        row = conn.execute(
            "UPDATE approvals a SET used_at = now() FROM cases c"
            " WHERE a.case_id = %s AND c.id = a.case_id AND c.status = 'executing'"
            " AND a.decision = 'approved' AND a.used_at IS NULL AND a.expires_at > now()"
            " AND a.action = %s AND a.target = %s AND a.sql_hash = %s"
            " AND a.database = %s AND c.database = a.database"
            " AND (a.permission_id IS NULL OR EXISTS (SELECT FROM modes m"
            "   WHERE m.database = a.database AND m.permission_id = a.permission_id"
            "   AND m.mode = 'auto' AND m.expires_at > now() AND a.action = ANY(m.actions)"
            "   AND m.daily_limit > (SELECT count(*) FROM approvals used"
            "     WHERE used.database = a.database AND used.permission_id IS NOT NULL"
            "     AND used.used_at > now() - interval '24 hours')))"
            " RETURNING a.case_id",
            (case_id, spec.kind, spec.table, sql_hash(spec, database), database)).fetchone()
    return row is not None


# --- running the change -------------------------------------------------------

def index_exists(name: str) -> bool:
    with connect("monitor", autocommit=True) as conn:
        return conn.execute("SELECT to_regclass(%s) IS NOT NULL",
                            (f"public.{name}",)).fetchone()[0]


def _refused(case_id: str, reason: str, failed: bool = False) -> dict:
    """failed: the statement was started and broke, which also ends Auto."""
    audit(case_id, "execution_refused", {"reason": reason}, actor="executor")
    return {"executed": False, "reason": reason, "failed": failed}


def _measure(case_id: str, proposal: dict) -> BenchmarkResult:
    if proposal.get("handle") == OWN:
        return testquery.measure(case_id)
    return run_benchmark(proposal["test_query"])


def execute(case_id: str, proposal: dict, proposed_hash: str, database: str = LAB) -> dict:
    """Measure, check everything again, then run the statement. Never retried."""
    if database != LAB:
        with using(database):
            return _execute_elsewhere(case_id, proposal, proposed_hash, database)
    try:
        spec = actions.action_of(proposal)  # checks the table and column names again
        if proposed_hash != sql_hash(spec, database):
            return _refused(case_id, "the SQL changed since it was proposed")
        before = _measure(case_id, proposal)
        if before.result_hash is None:
            return _refused(case_id, "the results of the test query change by themselves, so "
                                     "nothing could be proved")
        if index_exists(spec.name):
            return _refused(case_id, "the index already exists")
        problem = indexes.database_problem(spec)
        if problem:
            return _refused(case_id, problem)
        busy = actions.too_busy()  # a held lock would make the index wait, then fail
        if busy:
            return _refused(case_id, f"not now: {busy}")
        if not claim(case_id, spec, database):  # the last check before the change
            return _refused(case_id, "no valid, unused, unexpired approval (approve within "
                                     f"{APPROVAL_MINUTES} minutes of the proposal)")
        with connect("change", autocommit=True) as conn:
            conn.execute(spec.sql)
    except (psycopg.Error, RuntimeError, ValueError) as error:
        return _refused(case_id, f"failed: {type(error).__name__}")

    audit(case_id, "executed", {"database": database, "sql": spec.sql}, actor="executor")
    return {"executed": True, "before": before.model_dump(exclude={"timings_ms"})}


def _execute_elsewhere(case_id: str, proposal: dict, proposed_hash: str,
                       database: str) -> dict:
    """The same steps on a database that is not the lab. Runs inside using(database)."""
    if modes.get(database)["mode"] == "watch":  # asked again: it may have been stopped
        return _refused(case_id, "this app only reads this database")
    try:
        action = actions.action_of(proposal, database)
        if proposed_hash != sql_hash(action, database):
            return _refused(case_id, "the SQL changed since it was proposed")
        if action.kind == "create_index" and index_exists(action.name):
            return _refused(case_id, "the index already exists")
        problem = actions.database_problem(action)
        if problem:
            return _refused(case_id, problem)
        busy = actions.too_busy()
        if busy:
            return _refused(case_id, f"not now: {busy}")
        own = proposal.get("handle") == OWN
        if own and testquery.why_not_run():  # asked again: it may have been switched off
            return _refused(case_id, testquery.SWITCHED_OFF)
        before = (_measure(case_id, proposal).model_dump(exclude={"timings_ms"}) if own
                  else numbers(proposal))
        if not claim(case_id, action, database):  # the last check before the change
            return _refused(case_id, "no valid, unused, unexpired approval, or the daily "
                                     "limit of automatic fixes is reached")
    except (psycopg.Error, NotConfigured, ValueError) as error:
        return _refused(case_id, f"could not start: {type(error).__name__}")

    audit(case_id, "executing", {"database": database, "sql": action.sql}, actor="executor")
    try:
        with connect("change", autocommit=True, retries=0) as conn:
            conn.execute(action.sql)
        # Count new runs from here: the ones made while the index was built were still slow.
        start = numbers(proposal) if action.kind == "create_index" and not own else None
    except psycopg.Error as error:
        left = what_remains(proposal, database)
        return _refused(case_id, f"failed: {type(error).__name__}. {left}", failed=True)
    audit(case_id, "executed", {"database": database, "sql": action.sql}, actor="executor")
    return {"executed": True, "before": before, "start": start, "at": time.time()}


def what_remains(proposal: dict, database: str) -> str:
    """What a fix that stopped half way left behind. Never raises."""
    if (proposal.get("action") or "create_index") != "create_index":
        return "No data was changed. Check the table and its indexes."
    try:
        with using(database):
            name = actions.action_of(proposal, database).name
            if not index_exists(name):
                return "The index does not exist."
            return (f"The index {name} exists" + ("" if index_is_valid(name) else
                    " but is broken; rebuild it or remove it") + "; only a human removes it.")
    except (psycopg.Error, NotConfigured, ValueError):
        return "The database could not be asked what is left of the index."


def index_uses(name: str) -> int:
    """How often queries have used this index since it was built."""
    with connect("monitor", autocommit=True) as conn:
        row = conn.execute("SELECT idx_scan FROM pg_stat_user_indexes"
                           " WHERE indexrelid = to_regclass(%s)",
                           (f'public."{name}"',)).fetchone()
    return row[0] if row else 0


def index_is_valid(name: str) -> bool:
    with connect("monitor", autocommit=True) as conn:
        row = conn.execute("SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(%s)",
                           (f'public."{name}"',)).fetchone()
    return bool(row and row[0])


# --- proving the result -------------------------------------------------------

def judge(before_ms: float, after_ms: float, same_results: bool) -> tuple[bool, float, str]:
    """The pass rule. Returns: passed, percent faster, and what was wrong."""
    improvement = (before_ms - after_ms) / max(before_ms, 0.001)
    problem = ""
    if not same_results:
        problem = "results differ"
    elif improvement < MIN_IMPROVEMENT:
        problem = "less than 20% faster"
    # Rounded down: 99.97% must not become "100% faster".
    return not problem, math.floor(improvement * 1000) / 10, problem


def verify(case_id: str, proposal: dict, execution: dict, database: str = LAB) -> dict:
    """Measure again and compare. Nothing is ever rolled back here."""
    kept = "The index is still there; only a human removes it."
    result = dict(execution)
    try:
        with using(database):
            after = _measure(case_id, proposal)
    except (psycopg.Error, NotConfigured, RuntimeError, ValueError) as error:
        result["passed"] = False
        result["reason"] = f"could not measure: {type(error).__name__}. {kept}"
        return result

    before = execution["before"]
    same = before["result_hash"] is not None and before["result_hash"] == after.result_hash
    if not same and database != LAB:
        same = None  # the application keeps writing there, so this proves nothing
    passed, percent, problem = judge(before["median_ms"], after.median_ms, same is not False)

    result["after"] = after.model_dump(exclude={"timings_ms"})
    result["improvement_percent"] = percent
    result["same_results"] = same
    result["passed"] = passed
    result["reason"] = None if passed else f"{problem}. {kept}"
    return result


# --- proof outside the lab -----------------------------------------------------

def numbers(proposal: dict) -> dict:
    """What the fix should improve, as the current database reports it now."""
    kind = proposal.get("action") or "create_index"
    with connect("monitor", autocommit=True) as conn:
        if kind == "create_index":
            calls, total_ms = conn.execute(
                "SELECT coalesce(sum(calls), 0)::bigint, coalesce(sum(total_exec_time), 0)"
                " FROM pg_stat_statements WHERE queryid = %s AND dbid ="
                " (SELECT oid FROM pg_database WHERE datname = current_database())",
                (indexes.query_number(proposal["handle"]),)).fetchone()
            return {"calls": calls, "total_ms": total_ms,
                    "mean_ms": round(total_ms / calls, 3) if calls else None}
        if kind == "reindex":
            return {"index_works": index_is_valid(proposal["index"])}
        dead, changed, analyzed, vacuumed = conn.execute(
            "SELECT n_dead_tup, n_mod_since_analyze, analyze_count, vacuum_count"
            " FROM pg_stat_user_tables WHERE relid = to_regclass(%s)",
            (f'public."{proposal["table"]}"',)).fetchone()
    return {"dead_rows": dead, "changed_since_analyze": changed,
            "analyze_count": analyzed, "vacuum_count": vacuumed}


def verify_maintenance(proposal: dict, execution: dict, database: str) -> dict:
    """Did ANALYZE, VACUUM or REINDEX do what it should? The numbers say so at once."""
    before = execution["before"]
    after, problem = None, "could not measure"
    try:
        with using(database):
            for _ in range(10):  # the statistics can arrive a moment later
                after = numbers(proposal)
                problem = _maintenance_problem(proposal["action"], before, after)
                if not problem:
                    break
                time.sleep(0.5)
    except (psycopg.Error, NotConfigured, TypeError) as error:
        problem = f"could not measure: {type(error).__name__}"
    return execution | {"after": after, "passed": not problem, "reason": problem or None}


def _maintenance_problem(kind: str, before: dict, after: dict) -> str:
    if kind == "reindex":
        return "" if after["index_works"] else "the index is still broken"
    if kind == "analyze":
        ran = after["analyze_count"] > before["analyze_count"]
        return "" if ran else "the statistics were not refreshed"
    if after["vacuum_count"] <= before["vacuum_count"]:
        return "the table was not cleaned"
    if after["dead_rows"] > before["dead_rows"] / 2:
        return "most dead rows are still there; an old open transaction can be the reason"
    return ""


def measure_real_runs(proposal: dict, execution: dict, database: str) -> dict | None:
    """Judge an index by how the application's own query runs now. None: wait longer."""
    before, start = execution["before"], execution["start"]
    with using(database):
        now = numbers(proposal)
        uses = index_uses(actions.action_of(proposal, database).name)
    # Counts only grow, so a lower one means the statistics were reset: all runs are new.
    # shortcut: a reset followed by more runs than before goes unseen; the check below then
    # still refuses a time of 0 or less. Compare stats_since (PostgreSQL 17) to see every reset.
    reset = now["calls"] < start["calls"] or now["total_ms"] < start["total_ms"]
    runs = now["calls"] - (0 if reset else start["calls"])
    if runs < MIN_REAL_RUNS:
        if time.time() - execution["at"] < MAX_WAIT_HOURS * 3600:
            return None
        return execution | {"passed": None, "reason": "the query did not run often enough to "
                            "prove anything. The index is still there."}
    if before["mean_ms"] is None:
        return execution | {"passed": None, "reason": "there is no run time from before the "
                            "index to compare with. The index is still there."}
    mean = round((now["total_ms"] - (0 if reset else start["total_ms"])) / runs, 3)
    if mean <= 0:
        return execution | {"passed": None, "reason": "the statistics were reset while the "
                            "query was measured, so nothing can be proved. The index is still "
                            "there."}
    passed, percent, problem = judge(before["mean_ms"], mean, True)
    if not uses:
        passed, problem = False, "no query uses the new index"
    return execution | {
        "after": {"calls": runs, "mean_ms": mean, "index_uses": uses}, "improvement_percent": percent,
        "passed": passed,
        "reason": None if passed else f"{problem}. The index is still there; only a human "
                                      "removes it."}
