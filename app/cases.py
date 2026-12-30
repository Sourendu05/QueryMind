"""The life of a case: start it, read it, answer it, and close it if it gets stuck."""

import json
import logging
import sys
import threading
import uuid
from contextlib import contextmanager

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from psycopg.rows import dict_row

from app import actions, agents, executor, modes, running, testquery
from app.audit import audit, set_status
from app.db import LAB, NotConfigured, connect
from app.queries import OWN
from app.redact import clean_text, remove_literals
from app.tables import create_tables

# A younger case may still be moving through its steps in another thread.
SETTLE_AFTER_SECONDS = 30

# In every list and total: not the cases of the first versions, which saved no question, and
# not those a person deleted. A deleted case is only hidden, so its audit lines still fit.
LISTED = "question IS NOT NULL AND hidden_at IS NULL"

# Asked when an approved index did not help: investigate once more, with that fact.
FOLLOW_UP = ("An index was created for this problem, but the query did not get fast enough. "
             "Look for another cause. The problem was: ")


@contextmanager
def workflow():
    """The workflow, connected to the database where cases are saved.

    Use it as:  with workflow() as graph: ...
    """
    with connect("agent", autocommit=True) as conn:
        conn.row_factory = dict_row
        conn.prepare_threshold = 0
        yield agents.build(PostgresSaver(conn))


def _config(case_id: str) -> dict:
    # LangGraph calls a saved case a "thread".
    return {"configurable": {"thread_id": case_id}}


def get_case(case_id: str) -> dict:
    """The saved case, or an empty dictionary if there is none."""
    with workflow() as graph:
        saved = graph.get_state(_config(case_id)).values
    return saved or _just_opened(case_id)


def _just_opened(case_id: str) -> dict:
    """A case whose workflow has not saved its first step yet."""
    with connect("agent") as conn:
        cursor = conn.cursor(row_factory=dict_row)
        return cursor.execute("SELECT id AS case_id, database, question, status FROM cases"
                              " WHERE id = %s", (case_id,)).fetchone() or {}


def start_case(question: str, source: str = "person", signal: str | None = None,
               parent_id: str | None = None, database: str = LAB,
               may_act: bool = False, typed_sql: str | None = None,
               facts: dict | None = None) -> dict:
    """Investigate a symptom. Stops at the end, or where a human must answer.

    may_act: a permission given in advance may answer instead of a person. A viewer's
    question never does this, because a viewer may not approve anything.
    facts: what code already saw, for example a lock that may end soon.
    """
    start = open_case(question, source, signal, parent_id, database, typed_sql)
    start["facts"] = facts or {}
    return run_case(start, may_act)


def open_case(question: str, source: str = "person", signal: str | None = None,
              parent_id: str | None = None, database: str = LAB,
              typed_sql: str | None = None) -> dict:
    """Save a new case. Nothing is investigated yet. typed_sql: from testquery.prepare."""
    case_id = str(uuid.uuid4())
    testquery.save(case_id, question, typed_sql)
    question = clean_text(question)
    detail = {"question": question, "source": source, "database": database}
    if typed_sql:
        detail["pasted_query"] = remove_literals(typed_sql)[:500]
    set_status(case_id, "received", detail)
    with connect("agent") as conn:  # for the list of cases; updated_at is left alone
        conn.execute(
            "UPDATE cases SET question = %s, source = %s, signal = %s, parent_id = %s,"
            " database = %s WHERE id = %s",
            (question, source, signal, parent_id, database, case_id))
    return {"case_id": case_id, "database": database, "question": question,
            "status": "received", "facts": {}}


def run_case(start: dict, may_act: bool = False) -> dict:
    """Investigate a case that open_case saved."""
    case_id = start["case_id"]
    with running.working(case_id, can_stop=True), workflow() as graph:
        try:
            graph.invoke(start, _config(case_id))
        except Exception as error:
            _close_stuck_case(graph, case_id, f"the run failed ({type(error).__name__})")
        case = graph.get_state(_config(case_id)).values
        return _answer_by_permission(case) if may_act else case


def in_background(case_id: str, work, *arguments, can_stop: bool = False) -> None:
    """Do the slow part of a case in a thread, so the web page gets its answer at once."""
    def run():
        try:
            work(*arguments)
        except Exception as error:
            logging.warning("case %s: %s", case_id[:8], type(error).__name__)
            _close_unfinished_cases(f"the run failed ({type(error).__name__})", case_id)
        finally:
            running.end(case_id)

    running.begin(case_id, can_stop)  # before the reply, so the page never sees an idle case
    threading.Thread(target=run, daemon=True).start()


EXPIRES_AT = ("CASE WHEN status = 'awaiting_approval'"
              " THEN updated_at + make_interval(mins => %(minutes)s) END")


def live(case_id: str) -> dict:
    """What the saved workflow does not know while a step is still running."""
    # Read before the status, so "finished" is never too early.
    now = {"working": running.is_working(case_id), "stopping": running.is_stopping(case_id)}
    with connect("agent") as conn:
        cursor = conn.cursor(row_factory=dict_row)
        row = cursor.execute(
            f"SELECT status, source, created_at, {EXPIRES_AT} AS expires_at"
            " FROM cases WHERE id = %(id)s",
            {"id": case_id, "minutes": executor.APPROVAL_MINUTES}).fetchone()
    return (row or {}) | now


def _answer_by_permission(case: dict) -> dict:
    """Continue without a person, if the approver allowed this kind of fix in advance."""
    if case.get("status") != "awaiting_approval":
        return case
    proposal = case["decision"]["proposal"]
    if proposal.get("handle") == OWN:  # a person must first see which query proves it
        return case
    kind = proposal["action"]
    permission = modes.permission_for(agents.database_of(case), kind)
    if not permission:
        return case
    return answer_case(case["case_id"], "approved", permission)


def list_cases(limit: int = 20, database: str | None = None) -> list[dict]:
    """The newest cases first, of one database or of all."""
    with connect("agent") as conn:
        cursor = conn.cursor(row_factory=dict_row)
        return cursor.execute(
            "SELECT id AS case_id, database, status, question, source, parent_id, created_at,"
            f" {EXPIRES_AT} AS expires_at,"
            " EXISTS (SELECT FROM approvals a WHERE a.case_id = cases.id"
            "   AND a.permission_id IS NOT NULL) AS automatic,"
            " EXISTS (SELECT FROM audit_log l WHERE l.case_id = cases.id"
            "   AND l.event = 'case:stop_asked') AS stopped,"
            " EXISTS (SELECT FROM approvals a WHERE a.case_id = cases.id"
            "   AND a.decision = 'rejected') AS rejected"
            f" FROM cases WHERE {LISTED}"
            " AND (%(database)s::text IS NULL OR database = %(database)s)"
            " ORDER BY created_at DESC, id LIMIT %(limit)s",
            {"database": database, "limit": limit,
             "minutes": executor.APPROVAL_MINUTES}).fetchall()


def follow_up_of(case_id: str) -> str | None:
    with connect("agent") as conn:
        row = conn.execute("SELECT id FROM cases WHERE parent_id = %s"
                           " AND hidden_at IS NULL LIMIT 1",
                           (case_id,)).fetchone()
    return row[0] if row else None


# --- deleting from the list ---------------------------------------------------------

def is_deleted(case_id: str) -> bool:
    with connect("agent") as conn:
        row = conn.execute("SELECT hidden_at IS NOT NULL FROM cases WHERE id = %s",
                           (case_id,)).fetchone()
    return bool(row and row[0])


def delete_case(case_id: str) -> None:
    """Hide a case. Raises LookupError or Conflict. Nothing is erased.

    The row stays: the watcher counts it, so it does not open the same problem again.
    """
    if is_deleted(case_id) or not (case := get_case(case_id)):
        raise LookupError("unknown case")
    if running.is_working(case_id):
        raise executor.Conflict("the case is still being worked on")
    if live(case_id)["status"] == "awaiting_approval":
        if (case.get("decision") or {}).get("proposal"):
            answer_case(case_id, "rejected")
        else:  # from an older version, which cannot be answered any more
            with workflow() as graph:
                _close_stuck_case(graph, case_id, "deleted by a person")
    with connect("agent") as conn:
        hidden = conn.execute("UPDATE cases SET hidden_at = now() WHERE id = %s"
                              " AND hidden_at IS NULL AND status IN ('completed', 'escalated')"
                              " RETURNING id", (case_id,)).fetchone()
    if not hidden:
        raise executor.Conflict("the case is not finished yet")
    testquery.forget(case_id)  # the values are of no use any more
    audit(case_id, "case:deleted", actor="approver")


def finished_cases(database: str) -> list[str]:
    """Every listed case with nothing left to do. A suggestion too old to approve counts."""
    with connect("agent") as conn:
        rows = conn.execute(
            f"SELECT id FROM cases WHERE {LISTED} AND database = %(database)s"
            " AND (status IN ('completed', 'escalated')"
            f"  OR {EXPIRES_AT} <= now())",
            {"database": database, "minutes": executor.APPROVAL_MINUTES}).fetchall()
    return [row[0] for row in rows]


# --- the answer of a person ------------------------------------------------------------

def answer_case(case_id: str, decision: str, permission_id: str | None = None) -> dict:
    """A human (or a permission) approves or rejects. Raises LookupError or Conflict."""
    save_answer(case_id, decision, permission_id)
    return carry_out(case_id, decision)


def save_answer(case_id: str, decision: str, permission_id: str | None = None) -> None:
    """Store the answer, or raise. Only one answer per case can ever be stored."""
    with workflow() as graph:
        saved = graph.get_state(_config(case_id))
        if not saved.values:
            raise LookupError("unknown case")
        if saved.next != ("approval",):
            raise executor.Conflict("the case is not awaiting approval")
        proposal = (saved.values.get("decision") or {}).get("proposal")
        if not proposal:
            raise executor.Conflict("this case is from an older version; investigate again")

        database = agents.database_of(saved.values)
        executor.save_answer(case_id, decision, actions.action_of(proposal, database),
                             saved.values["sql_hash"], database, permission_id)


def carry_out(case_id: str, decision: str) -> dict:
    """Continue the workflow with an answer that save_answer stored."""
    with running.working(case_id):
        with workflow() as graph:
            try:
                graph.invoke(Command(resume={"decision": decision}), _config(case_id))
            except Exception as error:
                _close_stuck_case(graph, case_id, f"the run failed ({type(error).__name__})")
            case = graph.get_state(_config(case_id)).values
        _after_a_change(case)
    return case


def _after_a_change(case: dict) -> None:
    """A fix that went wrong ends Auto on that database. Then look for another cause."""
    execution = case.get("execution") or {}
    failed = execution.get("failed") or (case["status"] != "verifying"
                                         and execution.get("passed") is False)
    if failed and _was_automatic(case["case_id"]):
        modes.pause_after_failure(agents.database_of(case),
                                  f"the fix of case {case['case_id'][:8]} did not work")
    _rethink_if_it_did_not_help(case)


def _was_automatic(case_id: str) -> bool:
    with connect("agent") as conn:
        return conn.execute("SELECT EXISTS (SELECT FROM approvals WHERE case_id = %s"
                            " AND permission_id IS NOT NULL)", (case_id,)).fetchone()[0]


def settle_measurements() -> int:
    """Finish the cases whose index was built and whose query has run often enough since."""
    with connect("agent") as conn:
        rows = conn.execute("SELECT id, updated_at < now() - make_interval(hours => %s)"
                            " FROM cases WHERE status = 'verifying' AND database <> %s"
                            " AND updated_at < now() - make_interval(secs => %s)",
                            (executor.MAX_WAIT_HOURS, LAB, SETTLE_AFTER_SECONDS)).fetchall()
    finished = 0
    for case_id, too_old in rows:
        if running.is_working(case_id):  # its own test query is being timed right now
            continue
        try:
            finished += _settle(case_id)
        except (psycopg.Error, NotConfigured) as error:  # unreachable now; try again later
            logging.warning("measuring case %s: %s", case_id[:8], type(error).__name__)
            if too_old:  # waiting longer proves nothing; a person looks at it
                with running.working(case_id), workflow() as graph:
                    _close_stuck_case(graph, case_id, "the database could not be reached for "
                                      f"{executor.MAX_WAIT_HOURS} hours to measure the fix")
                finished += 1
    return finished


def _settle(case_id: str) -> int:
    with running.working(case_id), workflow() as graph:
        saved = graph.get_state(_config(case_id))
        if saved.next != ("verify",):
            return 0
        if not saved.interrupts:  # the API stopped between the change and the measurement
            graph.invoke(None, _config(case_id))
        else:
            case = saved.values
            result = executor.measure_real_runs(case["decision"]["proposal"], case["execution"],
                                                agents.database_of(case))
            if result is None:
                return 0
            graph.invoke(Command(resume=result), _config(case_id))
        case = graph.get_state(_config(case_id)).values
    if case["status"] == "verifying":
        return 0
    _after_a_change(case)
    return 1


def _rethink_if_it_did_not_help(case: dict) -> None:
    """The change ran but did not pass: open one follow-up case. It approves nothing."""
    execution = case.get("execution") or {}
    if not execution.get("executed") or execution.get("passed") is not False:
        return
    with connect("agent") as conn:
        row = conn.execute("SELECT parent_id FROM cases WHERE id = %s",
                           (case["case_id"],)).fetchone()
    if row and row[0] is None:  # a follow-up never opens another one
        private = testquery.load(case["case_id"])
        start_case(FOLLOW_UP + private.get("question", case["question"]), source="follow-up",
                   parent_id=case["case_id"], database=agents.database_of(case),
                   typed_sql=private["sql"] if private.get("typed") else None)


def _close_stuck_case(graph, case_id: str, why: str) -> None:
    """Mark an unfinished case escalated and say what happened to the index. Never rerun."""
    case = graph.get_state(_config(case_id)).values
    proposal = (case.get("decision") or {}).get("proposal")
    if not proposal:
        note = "No change was proposed."
    else:
        note = executor.what_remains(proposal, agents.database_of(case))
    reason = f"{why}. {note}"

    if case:
        execution = case.get("execution") or {}
        execution["reason"] = reason
        # as_node="verify" means "this was the last step", so nothing is left to run.
        graph.update_state(_config(case_id),
                           {"status": "escalated", "execution": execution},
                           as_node="verify")
    set_status(case_id, "escalated", {"reason": reason})


def recover_unfinished_cases() -> int:
    """Run when the API starts: close cases that a restart interrupted."""
    return _close_unfinished_cases("the API restarted before the case finished")


def _close_unfinished_cases(why: str, only: str | None = None) -> int:
    """Close every case that stopped half way, or only this one."""
    with connect("agent") as conn:
        rows = conn.execute(
            "SELECT id FROM cases WHERE (%s::text IS NULL OR id = %s) AND (status IN"
            " ('received', 'investigating', 'proposed', 'executing')"
            # Outside the lab a case can wait hours for real runs of its query.
            " OR (status = 'verifying' AND database = %s)"
            # Answered but never continued. Unanswered cases keep waiting.
            " OR (status = 'awaiting_approval' AND id IN (SELECT case_id FROM approvals)))",
            (only, only, LAB)).fetchall()
    with workflow() as graph:
        for (case_id,) in rows:
            _close_stuck_case(graph, case_id, why)
    return len(rows)


def case_view(case: dict) -> dict:
    """What a human sees, including the proof: the steps, the plan and the statistics."""
    facts = case.get("facts", {})
    view = {}
    for key in ("case_id", "status", "question", "diagnosis", "decision", "usage", "execution"):
        view[key] = case.get(key)
    view["database"] = agents.database_of(case)
    for key in ("trace", "blockers", "plan", "execution_ms", "query_stats", "tables",
                "indexes", "connections", "replication", "runbooks", "dry_run", "own_query",
                "assumed", "activity", "memory", "query_cost", "health",
                "lock_seen"):
        view[key] = facts.get(key)
    # The steps name a query by its handle; a person wants to read the query itself.
    view["queries"] = {row["handle"]: row["query"] for row in facts.get("top_queries") or []
                       if "handle" in row}
    if view["own_query"]:
        view["queries"][OWN] = view["own_query"]
    # The exact SQL a human is asked to approve. None when nothing may be approved.
    proposal = (case.get("decision") or {}).get("proposal")
    view["proposal"] = None
    if proposal:
        spec = actions.action_of(proposal, view["database"])
        view["proposal"] = {"action": spec.kind} | proposal | {
                                       "sql": spec.sql, "target": spec.table,
                                       "approval_minutes": executor.APPROVAL_MINUTES}
    view["undo"] = undo(view)
    return view


def undo(view: dict) -> str:
    """What a person can do to take the fix back. The app never does it."""
    proposal = view["proposal"]
    if not proposal:
        return "none"
    if proposal["action"] != "create_index":
        return "Nothing to undo: this fix changes no data."
    name = actions.action_of(proposal, view["database"]).name
    return f"A human runs: DROP INDEX {name};"


def command_line() -> None:
    """Used by `python -m app.agents`."""
    arguments = sys.argv[1:]
    create_tables()
    if len(arguments) == 2 and arguments[0] == "--show":
        case = get_case(arguments[1])
    elif len(arguments) == 3 and arguments[0] == "--database":
        case = start_case(arguments[2], database=arguments[1])
    elif len(arguments) == 1:
        case = start_case(arguments[0])
    else:
        sys.exit('usage: python -m app.agents [--database NAME] "question" | --show CASE_ID')
    print(json.dumps(case_view(case), indent=2, default=str))
