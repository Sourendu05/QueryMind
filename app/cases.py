"""The life of a case: start it, read it, answer it, and close it if it gets stuck."""

import json
import logging
import sys
import uuid
from contextlib import contextmanager

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from psycopg.rows import dict_row

from app import actions, agents, executor, modes
from app.audit import set_status
from app.db import LAB, NotConfigured, connect
from app.redact import clean_text
from app.tables import create_tables

# A younger case may still be moving through its steps in another thread.
SETTLE_AFTER_SECONDS = 30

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
        return graph.get_state(_config(case_id)).values


def start_case(question: str, source: str = "person", signal: str | None = None,
               parent_id: str | None = None, database: str = LAB,
               may_act: bool = False) -> dict:
    """Investigate a symptom. Stops at the end, or where a human must answer.

    may_act: a permission given in advance may answer instead of a person. A viewer's
    question never does this, because a viewer may not approve anything.
    """
    case_id = str(uuid.uuid4())
    question = clean_text(question)
    set_status(case_id, "received", {"question": question, "source": source,
                                      "database": database})
    with connect("agent") as conn:  # for the list of cases; updated_at is left alone
        conn.execute(
            "UPDATE cases SET question = %s, source = %s, signal = %s, parent_id = %s,"
            " database = %s WHERE id = %s",
            (question, source, signal, parent_id, database, case_id))
    start = {"case_id": case_id, "database": database, "question": question,
             "status": "received", "facts": {}}
    with workflow() as graph:
        try:
            graph.invoke(start, _config(case_id))
        except Exception as error:
            _close_stuck_case(graph, case_id, f"the run failed ({type(error).__name__})")
        case = graph.get_state(_config(case_id)).values
    return _answer_by_permission(case) if may_act else case


def _answer_by_permission(case: dict) -> dict:
    """Continue without a person, if the approver allowed this kind of fix in advance."""
    if case.get("status") != "awaiting_approval":
        return case
    kind = case["decision"]["proposal"]["action"]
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
            " EXISTS (SELECT FROM approvals a WHERE a.case_id = cases.id"
            "   AND a.permission_id IS NOT NULL) AS automatic"
            " FROM cases WHERE question IS NOT NULL"
            " AND (%(database)s::text IS NULL OR database = %(database)s)"
            " ORDER BY created_at DESC LIMIT %(limit)s",
            {"database": database, "limit": limit}).fetchall()


def follow_up_of(case_id: str) -> str | None:
    with connect("agent") as conn:
        row = conn.execute("SELECT id FROM cases WHERE parent_id = %s LIMIT 1",
                           (case_id,)).fetchone()
    return row[0] if row else None


def answer_case(case_id: str, decision: str, permission_id: str | None = None) -> dict:
    """A human (or a permission) approves or rejects. Raises LookupError or Conflict."""
    with workflow() as graph:
        saved = graph.get_state(_config(case_id))
        if not saved.values:
            raise LookupError("unknown case")
        if saved.next != ("approval",):
            raise executor.Conflict("the case is not awaiting approval")
        proposal = (saved.values.get("decision") or {}).get("proposal")
        if not proposal:
            raise executor.Conflict("this case is from an older version; investigate again")

        # Saved first: only one answer per case can ever be stored.
        database = agents.database_of(saved.values)
        executor.save_answer(case_id, decision, actions.action_of(proposal, database),
                             saved.values["sql_hash"], database, permission_id)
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
        rows = conn.execute("SELECT id FROM cases WHERE status = 'verifying'"
                            " AND database <> %s"
                            " AND updated_at < now() - make_interval(secs => %s)",
                            (LAB, SETTLE_AFTER_SECONDS)).fetchall()
    finished = 0
    for (case_id,) in rows:
        try:
            finished += _settle(case_id)
        except (psycopg.Error, NotConfigured) as error:  # unreachable now; try again later
            logging.warning("measuring case %s: %s", case_id[:8], type(error).__name__)
    return finished


def _settle(case_id: str) -> int:
    with workflow() as graph:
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
        start_case(FOLLOW_UP + case["question"], source="follow-up",
                   parent_id=case["case_id"], database=agents.database_of(case))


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
    with connect("agent") as conn:
        rows = conn.execute(
            "SELECT id FROM cases WHERE status IN"
            " ('received', 'investigating', 'proposed', 'executing')"
            # Outside the lab a case can wait hours for real runs of its query.
            " OR (status = 'verifying' AND database = %s)"
            # Answered but never continued. Unanswered cases keep waiting.
            " OR (status = 'awaiting_approval' AND id IN (SELECT case_id FROM approvals))",
            (LAB,)).fetchall()
    with workflow() as graph:
        for (case_id,) in rows:
            _close_stuck_case(graph, case_id, "the API restarted before the case finished")
    return len(rows)


def case_view(case: dict) -> dict:
    """What a human sees, including the proof: the steps, the plan and the statistics."""
    facts = case.get("facts", {})
    view = {}
    for key in ("case_id", "status", "question", "diagnosis", "decision", "usage", "execution"):
        view[key] = case.get(key)
    view["database"] = agents.database_of(case)
    for key in ("trace", "blockers", "plan", "execution_ms", "query_stats", "tables",
                "indexes", "connections", "replication", "runbooks", "dry_run"):
        view[key] = facts.get(key)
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
