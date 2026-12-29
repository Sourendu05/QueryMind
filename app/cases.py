"""The life of a case: start it, read it, answer it, and close it if it gets stuck."""

import json
import sys
import uuid
from contextlib import contextmanager

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from psycopg.rows import dict_row

from app import agents, executor
from app.audit import set_status
from app.db import LAB, connect
from app.redact import clean_text
from app.tables import create_tables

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
               parent_id: str | None = None, database: str = LAB) -> dict:
    """Investigate a symptom. Stops at the end, or where a human must answer."""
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
        return graph.get_state(_config(case_id)).values


def list_cases(limit: int = 20, database: str | None = None) -> list[dict]:
    """The newest cases first, of one database or of all."""
    with connect("agent") as conn:
        cursor = conn.cursor(row_factory=dict_row)
        return cursor.execute(
            "SELECT id AS case_id, database, status, question, source, parent_id, created_at"
            " FROM cases WHERE question IS NOT NULL"
            " AND (%(database)s::text IS NULL OR database = %(database)s)"
            " ORDER BY created_at DESC LIMIT %(limit)s",
            {"database": database, "limit": limit}).fetchall()


def follow_up_of(case_id: str) -> str | None:
    with connect("agent") as conn:
        row = conn.execute("SELECT id FROM cases WHERE parent_id = %s LIMIT 1",
                           (case_id,)).fetchone()
    return row[0] if row else None


def answer_case(case_id: str, decision: str) -> dict:
    """A human approves or rejects. Raises LookupError or executor.Conflict."""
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
        executor.save_answer(case_id, decision, executor.spec_of(proposal),
                             saved.values["sql_hash"], agents.database_of(saved.values))
        try:
            graph.invoke(Command(resume={"decision": decision}), _config(case_id))
        except Exception as error:
            _close_stuck_case(graph, case_id, f"the run failed ({type(error).__name__})")
        case = graph.get_state(_config(case_id)).values

    _rethink_if_it_did_not_help(case)
    return case


def _rethink_if_it_did_not_help(case: dict) -> None:
    """The change ran but did not pass: open one follow-up case. It approves nothing."""
    execution = case.get("execution") or {}
    if not execution.get("executed") or execution.get("passed"):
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
    elif executor.index_exists(executor.spec_of(proposal).name):
        note = "The index exists; only a human removes it."
    else:
        note = "The index does not exist."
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
            " ('received', 'investigating', 'proposed', 'executing', 'verifying')"
            # Answered but never continued. Unanswered cases keep waiting.
            " OR (status = 'awaiting_approval' AND id IN (SELECT case_id FROM approvals))"
        ).fetchall()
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
        spec = executor.spec_of(proposal)
        view["proposal"] = proposal | {"sql": spec.sql, "target": spec.table,
                                       "approval_minutes": executor.APPROVAL_MINUTES}
    return view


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
