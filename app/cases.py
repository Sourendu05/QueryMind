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
from app.db import connect
from app.queries import CHANGES
from app.redact import clean_text
from app.tables import create_tables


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


def start_case(question: str) -> dict:
    """Investigate a symptom. Stops at the end, or where a human must answer."""
    case_id = str(uuid.uuid4())
    question = clean_text(question)
    set_status(case_id, "received", {"question": question})
    start = {"case_id": case_id, "question": question, "status": "received", "facts": {}}
    with workflow() as graph:
        try:
            graph.invoke(start, _config(case_id))
        except Exception as error:
            _close_stuck_case(graph, case_id, f"the run failed ({type(error).__name__})")
        return graph.get_state(_config(case_id)).values


def answer_case(case_id: str, decision: str) -> dict:
    """A human approves or rejects. Raises LookupError or executor.Conflict."""
    with workflow() as graph:
        saved = graph.get_state(_config(case_id))
        if not saved.values:
            raise LookupError("unknown case")
        if saved.next != ("approval",):
            raise executor.Conflict("the case is not awaiting approval")

        # Saved first: only one answer per case can ever be stored.
        executor.save_answer(case_id, decision, saved.values["decision"]["change_id"],
                             saved.values["sql_hash"])
        try:
            graph.invoke(Command(resume={"decision": decision}), _config(case_id))
        except Exception as error:
            _close_stuck_case(graph, case_id, f"the run failed ({type(error).__name__})")
        return graph.get_state(_config(case_id)).values


def _close_stuck_case(graph, case_id: str, why: str) -> None:
    """Mark an unfinished case escalated and say what happened to the index. Never rerun."""
    case = graph.get_state(_config(case_id)).values
    change_id = (case.get("decision") or {}).get("change_id")
    if not change_id:
        note = "No change was proposed."
    elif executor.index_exists(change_id):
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
    """What a human sees, including the proof: the plan and the statistics."""
    facts = case.get("facts", {})
    view = {}
    for key in ("case_id", "status", "question", "diagnosis", "decision", "usage", "execution"):
        view[key] = case.get(key)
    for key in ("blockers", "plan", "execution_ms", "query_stats", "tables", "indexes",
                "replication", "runbooks"):
        view[key] = facts.get(key)
    # The exact SQL a human is asked to approve. None when nothing may be approved.
    change_id = (case.get("decision") or {}).get("change_id")
    view["proposal"] = None
    if change_id:
        change = CHANGES[change_id]
        view["proposal"] = {"sql": change.sql, "target": change.target,
                            "approval_minutes": executor.APPROVAL_MINUTES}
    return view


def command_line() -> None:
    """Used by `python -m app.agents`."""
    arguments = sys.argv[1:]
    create_tables()
    if len(arguments) == 2 and arguments[0] == "--show":
        case = get_case(arguments[1])
    elif len(arguments) == 1:
        case = start_case(arguments[0])
    else:
        sys.exit('usage: python -m app.agents "question" | --show CASE_ID')
    print(json.dumps(case_view(case), indent=2))
