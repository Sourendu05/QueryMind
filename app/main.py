"""The web API. Every endpoint except /health needs the X-API-Key header.

There are two keys: a viewer may look and create cases; an approver may also approve,
reject and use the demo buttons.
"""

import logging
import secrets
import threading
import time
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Security
from fastapi.security import APIKeyHeader
from psycopg.rows import dict_row
from pydantic import BaseModel, BeforeValidator, Field

from app import (agents, ask, cases, console, databases, demo, executor, indexes, mcp_server, modes,
                 report, running, testquery, watcher)
from app.audit import audit
from app.config import get_settings
from app.db import LAB, NotConfigured, connect, explain_failure, using
from app.health import deadlocks
from app.health import read as read_health
from app.policy import judged, refuse_typed_sql
from app.queries import QUERIES
from app.redact import clean_text, remove_literals
from app.tables import create_tables

MAX_NEW_CASES_PER_MINUTE = 10  # each new case is a paid model call
MAX_QUESTIONS_PER_MINUTE = 10  # so is each question about the data
STARTUP_WAIT_SECONDS = 60
# Errors that mean the database did not allow what a person typed.
REFUSED_BY_DATABASE = (psycopg.errors.InsufficientPrivilege,
                       psycopg.errors.ReadOnlySqlTransaction,
                       psycopg.errors.FeatureNotSupported)


def prepare_database() -> None:
    """Create the tables and close interrupted cases.

    After a server restart the database may still be starting, so this keeps trying.
    """
    deadline = time.monotonic() + STARTUP_WAIT_SECONDS
    while True:
        try:
            create_tables()
            cases.recover_unfinished_cases()
            return
        except psycopg.Error as error:
            if time.monotonic() >= deadline:
                # Keep /health up: on a new server setup.sh runs after the API starts.
                logging.warning("database not ready (%s). Run setup.sh, then restart "
                                "the api.", type(error).__name__)
                return
            time.sleep(3)


@asynccontextmanager
async def startup(app: FastAPI):
    """The code before `yield` runs once, when the API starts."""
    prepare_database()
    watcher.start()
    yield


app = FastAPI(title="QueryMind", lifespan=startup)

# This gives the "Authorize" button on the /docs page.
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


# --- who is calling ----------------------------------------------------------

def _matches(given: str | None, expected: str) -> bool:
    # An empty key never matches. compare_digest does not leak how much was right.
    if not given or not expected:
        return False
    return secrets.compare_digest(given.encode(), expected.encode())


def any_user(key: str | None = Security(api_key_header)) -> str:
    """Return "approver" or "viewer", or refuse with 401."""
    settings = get_settings()
    if _matches(key, settings.approver_api_key.get_secret_value()):
        return "approver"
    if _matches(key, settings.viewer_api_key.get_secret_value()):
        return "viewer"
    raise HTTPException(401, "missing or wrong API key")


def approver_only(role: str = Depends(any_user)) -> str:
    if role != "approver":
        audit(None, "denied:approver_only", actor=role)
        raise HTTPException(403, "only the approver can do this")
    return role


# --- what callers send -------------------------------------------------------

def _storable(value):
    """Replace what the database cannot store: NUL and half of a character pair.

    Replaced, not removed, so an altered statement never matches the allowed one.
    """
    if not isinstance(value, str):
        return value  # the normal type check reports it
    return value.encode("utf-8", "replace").decode("utf-8").replace("\0", "?")


# Text from a caller, cleaned before anything checks, stores or runs it.
Text = Annotated[str, BeforeValidator(_storable)]


class NewCase(BaseModel):
    question: Text = Field(min_length=3, max_length=500)
    database: Text = LAB
    # The slow query itself, if the person has it. The model sees it without its values.
    sql: Text | None = Field(None, min_length=1, max_length=5000)


class DeleteCases(BaseModel):
    """Either some cases, or every finished case of one database."""
    case_ids: list[Text] = Field(default=[], max_length=500)
    all_finished_of: Text | None = None


class ChangeRequest(BaseModel):
    sql: Text = Field(min_length=1, max_length=5000)


class Mode(BaseModel):
    """What the agent may do on one database. The last three are for auto only."""
    mode: Literal["watch", "ask", "auto"]
    actions: list[str] = []
    daily_limit: int | None = None
    days: int | None = None


class TestQueries(BaseModel):
    """May a case run its own read-only test query on this database?"""
    allowed: bool


class TypedSql(ChangeRequest):
    database: Text = LAB


class DataQuestion(BaseModel):
    question: Text = Field(min_length=3, max_length=500)
    database: Text = LAB


def _known_database(name: str) -> str:
    if name not in databases.names():
        raise HTTPException(404, "unknown database")
    return name


def _reachable_database(name: str) -> str:
    """Refuse before a paid model call is made for a database nobody can reach."""
    if _known_database(name) != LAB:
        state = databases.check(name)
        if not state["connected"]:
            raise HTTPException(503, f"cannot use {name}: {state['problem']}")
    return name


# --- cases -------------------------------------------------------------------
# Endpoints are plain "def": the MCP client inside the workflow needs that.

_recent_cases: list[float] = []
_recent_questions: list[float] = []
_recent_lock = threading.Lock()


def _count(recent: list[float], most: int, what: str) -> None:
    """Refuse with 429 when there were too many of these in the last minute."""
    # shortcut: counted in this one process; share it if the API ever runs as several.
    with _recent_lock:
        now = time.monotonic()
        recent[:] = [t for t in recent if now - t < 60]
        if len(recent) >= most:
            raise HTTPException(429, f"too many {what}; wait a minute")
        recent.append(now)


def count_new_case() -> None:
    _count(_recent_cases, MAX_NEW_CASES_PER_MINUTE, "new cases")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/me")
def me(role: str = Depends(any_user)) -> dict[str, str]:
    """Which role this key has. The web page signs in with this."""
    return {"role": role}


def _view(case_id: str) -> dict:
    # live comes first: if the work ends meanwhile, the page reads the case once more. The
    # other way round, "finished" could arrive without the result.
    live = cases.live(case_id)
    view = cases.case_view(_known_case(case_id))
    view["follow_up"] = cases.follow_up_of(case_id)
    return view | live


def _known_case(case_id: str) -> dict:
    case = cases.get_case(case_id)
    if not case:
        raise HTTPException(404, "unknown case")
    if cases.is_deleted(case_id):
        raise HTTPException(404, "this case was deleted; the audit log still has its lines")
    return case


def _refuse_unsafe(typed: str, database: str, role: str) -> dict:
    """Answer 403 and audit it if typed SQL breaks the policy. Returns the audit note."""
    note = {"database": database, "sql": remove_literals(typed)[:500]}
    reason = refuse_typed_sql(typed)
    if reason:
        audit(None, "sql:refused", note, actor=role)
        raise HTTPException(403, f"refused by the safety policy: {reason}")
    return note


def _checked_query(typed: str, database: str, role: str) -> str:
    """Refuse a pasted query that is wrong or not a SELECT before a model call is paid for."""
    note = _refuse_unsafe(typed, database, role)
    try:
        with using(database):
            return testquery.prepare(typed)
    except psycopg.errors.UndefinedParameter:
        raise HTTPException(400, "paste the query with real values instead of $1, $2; the AI "
                                 "model never sees them")
    except psycopg.Error as error:
        audit(None, "sql:refused", note | {"code": error.sqlstate}, actor=role)
        raise _sql_error(error)


@app.post("/cases")
def create_case(body: NewCase, wait: bool = True, role: str = Depends(any_user)) -> dict:
    """wait=false answers at once; read the case until "working" is false."""
    database = _reachable_database(body.database)
    typed_sql = _checked_query(body.sql, database, role) if body.sql else None
    count_new_case()
    if not wait:
        start = cases.open_case(body.question, database=database, typed_sql=typed_sql)
        cases.in_background(start["case_id"], cases.run_case, start, role == "approver",
                            can_stop=True)
        return _view(start["case_id"])
    case = cases.start_case(body.question, database=database, may_act=role == "approver",
                            typed_sql=typed_sql)
    return _view(case["case_id"])


@app.get("/cases", dependencies=[Depends(any_user)])
def list_cases(database: str | None = None,
               limit: int = Query(20, ge=1, le=500)) -> list[dict]:
    """The newest cases, including those the watcher opened."""
    return cases.list_cases(limit, database)


@app.post("/cases/delete", dependencies=[Depends(approver_only)])
def delete_cases(body: DeleteCases) -> dict:
    """Take cases off the list. Approvals and audit lines are kept."""
    chosen = body.case_ids
    if body.all_finished_of:
        chosen = cases.finished_cases(_known_database(body.all_finished_of))
    deleted, kept = [], []
    for case_id in chosen:
        try:
            cases.delete_case(case_id)
            deleted.append(case_id)
        except (LookupError, executor.Conflict) as error:
            kept.append({"case_id": case_id, "reason": str(error)})
    return {"deleted": deleted, "kept": kept}


@app.get("/cases/{case_id}", dependencies=[Depends(any_user)])
def read_case(case_id: str) -> dict:
    return _view(case_id)


@app.get("/cases/{case_id}/report", dependencies=[Depends(any_user)])
def case_report(case_id: str) -> dict:
    return {"markdown": report.build(_known_case(case_id))}


def _answer(case_id: str, decision: str, wait: bool = True) -> dict:
    try:
        cases.save_answer(case_id, decision)  # always before the reply: refused at once
    except LookupError as error:
        raise HTTPException(404, str(error))
    except executor.Conflict as error:
        raise HTTPException(409, str(error))
    if not wait:
        cases.in_background(case_id, cases.carry_out, case_id, decision)
        return _view(case_id)
    cases.carry_out(case_id, decision)
    return _view(case_id)


@app.post("/cases/{case_id}/approve", dependencies=[Depends(approver_only)])
def approve(case_id: str, wait: bool = True) -> dict:
    """wait=false answers at once; read the case until "working" is false."""
    return _answer(case_id, "approved", wait)


@app.post("/cases/{case_id}/reject", dependencies=[Depends(approver_only)])
def reject(case_id: str) -> dict:
    return _answer(case_id, "rejected")


@app.post("/cases/{case_id}/stop")
def stop_case(case_id: str, role: str = Depends(any_user)) -> dict:
    """End an investigation. A change that is running is never interrupted."""
    _known_case(case_id)
    # A viewer may look and ask, so may also stop a question; not the watcher's own work.
    if role != "approver" and cases.live(case_id).get("source") != "person":
        audit(case_id, "denied:approver_only", actor=role)
        raise HTTPException(403, "only the approver can stop a case the app opened")
    if not running.ask_to_stop(case_id):
        raise HTTPException(409, "the investigation is already over, so it cannot be stopped")
    audit(case_id, "case:stop_asked", actor=role)
    return _view(case_id)


@app.post("/changes/request")
def request_change(body: ChangeRequest, role: str = Depends(any_user)) -> dict:
    """Nothing is ever executed here. Changes run only through an approved case."""
    for query in QUERIES.values():
        if not query.known_index:
            continue
        if body.sql == indexes.make_spec(query.table, list(query.known_index)).sql:
            audit(None, "change_request:allow_listed", {"test_query": query.id}, actor=role)
            return {"test_query": query.id, "executed": False,
                    "note": "create a case and have it approved"}
    audit(None, "change_request:rejected",
          {"sql": remove_literals(body.sql)[:500]}, actor=role)
    raise HTTPException(403, "this statement is not allow-listed; nothing was run")


def _sql_error(error: psycopg.Error) -> HTTPException:
    """Explain a database error to the person who typed the query."""
    if isinstance(error, psycopg.errors.QueryCanceled):
        return HTTPException(400, "stopped after 5 seconds")
    # Without an error code, an OperationalError means we never got a connection.
    if isinstance(error, psycopg.OperationalError) and error.sqlstate is None:
        return HTTPException(503, "the box is busy or cannot reach the database; "
                                  "try again")
    # Errors raised while reading a value have no database message, only their own text.
    message = error.diag.message_primary or str(error)
    if isinstance(error, REFUSED_BY_DATABASE):
        return HTTPException(403, f"refused by the database: {message}")
    return HTTPException(400, f"the database could not run it: {message}")


@app.post("/sql")
def run_typed_sql(body: TypedSql, role: str = Depends(any_user)) -> dict:
    """Show the result of a SELECT a person typed. Everything else is refused."""
    database = _known_database(body.database)
    note = _refuse_unsafe(body.sql, database, role)
    try:
        with using(database):
            result = console.run_select_typed(body.sql)
    except NotConfigured as problem:
        raise HTTPException(409, str(problem))
    except psycopg.Error as error:
        audit(None, "sql:refused", note | {"code": error.sqlstate}, actor=role)
        raise _sql_error(error)
    audit(None, "sql:run", note | {"rows": len(result["rows"]),
                                   "database_ms": result["database_ms"]}, actor=role)
    return result


@app.post("/ask-data")
def ask_data(body: DataQuestion, role: str = Depends(any_user)) -> dict:
    """Answer a question in plain words. The model fills in a form; code builds the SELECT."""
    database = _known_database(body.database)
    note = {"database": database, "question": clean_text(body.question)}
    reason = ask.refuse_write(body.question)
    if reason:
        audit(None, "ask:refused", note | {"reason": reason}, actor=role)
        return {"status": "refused", "reason": reason}
    _count(_recent_questions, MAX_QUESTIONS_PER_MINUTE, "questions")

    def note_usage(used: dict) -> None:
        audit(None, "model_call", used | {"database": database, "for": "ask-data"}, actor=role)

    try:
        with using(database):
            result = ask.answer(body.question, note_usage)
    except NotConfigured as problem:
        raise HTTPException(409, str(problem))
    except psycopg.Error as error:
        audit(None, "ask:failed", note | {"code": error.sqlstate}, actor=role)
        raise _sql_error(error)
    except Exception as error:  # the model: only the kind of error, it can hold details
        audit(None, "ask:failed", note | {"error": type(error).__name__}, actor=role)
        raise HTTPException(503, "the AI model did not answer; try again in a minute, or type "
                                 "a SELECT")
    times = {name: result[name] for name in ("ai_ms", "database_ms") if name in result}
    if "reason" in result:
        times["reason"] = clean_text(result["reason"])  # it can repeat a value of the question
    if result["status"] == "query":
        times |= {"sql": remove_literals(result["sql"]), "rows": len(result["rows"])}
    audit(None, f"ask:{result['status']}", note | times, actor=role)
    return result


# --- audit and metrics -------------------------------------------------------

@app.get("/audit", dependencies=[Depends(any_user)])
def read_audit(case_id: str | None = None, limit: int = Query(100, ge=1, le=500)) -> list[dict]:
    """The newest audit lines first, for one case or for all."""
    with connect("agent") as conn:
        cursor = conn.cursor(row_factory=dict_row)
        return cursor.execute(
            "SELECT a.id, a.at, a.actor, a.event, a.case_id, a.detail,"
            " coalesce(a.detail->>'database', c.database) AS database,"
            " c.hidden_at IS NOT NULL AS case_deleted"
            " FROM audit_log a LEFT JOIN cases c ON c.id = a.case_id"
            " WHERE %(case)s::text IS NULL OR a.case_id = %(case)s"
            " ORDER BY a.id DESC LIMIT %(limit)s",
            {"case": case_id, "limit": limit}).fetchall()


@app.get("/changes", dependencies=[Depends(any_user)])
def changes() -> dict:
    """Asked every few seconds by each open page, which reads again when this differs.

    The lock ends by itself, and a result is saved just after its audit line. So both of
    those are here too. Writes nothing, or every page would keep all others busy.
    """
    working = running.all_cases()  # before the audit log: a case that ends now is seen next time
    with connect("agent") as conn:
        latest, mode = conn.execute("SELECT (SELECT max(id) FROM audit_log),"
                                    " (SELECT max(changed_at) FROM modes)").fetchone()
    return {"audit": latest or 0, "working": working, "locked": demo.is_locked(),
            "modes": mode}  # apart from the rest: only this makes a page check the databases


@app.get("/metrics", dependencies=[Depends(any_user)])
def metrics() -> dict:
    """Totals: cases by status, tool calls, and model usage."""
    with connect("agent") as conn:
        cursor = conn.cursor(row_factory=dict_row)
        case_rows = cursor.execute(
            f"SELECT status, count(*) AS n FROM cases WHERE {cases.LISTED}"
            " GROUP BY status").fetchall()
        tools = cursor.execute(
            "SELECT tool, count(*) AS calls, count(*) FILTER (WHERE NOT ok) AS errors,"
            " round(avg(duration_ms)::numeric, 2)::float AS avg_ms"
            " FROM tool_metrics GROUP BY tool ORDER BY tool").fetchall()
        model = cursor.execute(
            "SELECT count(*) AS calls,"
            " coalesce(sum((detail->>'input_tokens')::int), 0) AS input_tokens,"
            " coalesce(sum((detail->>'output_tokens')::int), 0) AS output_tokens,"
            " coalesce(sum((detail->>'cost_usd')::float), 0) AS estimated_cost_usd,"
            " count(*) FILTER (WHERE detail->>'cost_usd' IS NULL) AS unpriced"
            " FROM audit_log WHERE event = 'model_call'").fetchone()

    # One call without a price means the total is unknown, not smaller.
    if model.pop("unpriced"):
        model["estimated_cost_usd"] = None
    else:
        model["estimated_cost_usd"] = round(model["estimated_cost_usd"], 6)

    return {"cases": {row["status"]: row["n"] for row in case_rows},
            "tools": tools,
            "model": model}


@app.get("/databases", dependencies=[Depends(any_user)])
def list_databases() -> list[dict]:
    """Every database and whether it can be used now.

    Writes nothing, so it still answers when a database is down.
    """
    rows = databases.check_all()
    for row in rows:
        try:
            row |= modes.get(row["name"])
        except psycopg.Error:  # the app's own records cannot be read, so nothing may change
            row |= {"mode": "watch", "test_queries": False, "note": "the mode could not be read"}
    return rows


@app.get("/databases/{name}/health", dependencies=[Depends(any_user)])
def database_health(name: str) -> list[dict]:
    """The health numbers now. Read directly, not as a tool, so this writes no audit lines."""
    with using(_known_database(name)):
        return judged(read_health())


@app.get("/databases/{name}/locks", dependencies=[Depends(any_user)])
def database_locks(name: str) -> dict:
    """Who waits for a lock now, on the whole server. This writes no audit lines either."""
    try:
        with using(_known_database(name)):
            with connect("monitor", autocommit=True, retries=0) as conn:
                counted = deadlocks(conn)
            found = mcp_server.find_blockers()
    except NotConfigured as problem:
        return {"status": "unavailable", "reason": str(problem), "waiting": []}
    except psycopg.Error as error:
        return {"status": "unavailable", "reason": explain_failure(error), "waiting": []}
    return {"status": found.status, "reason": found.reason, "waiting": found.data or []} | counted


@app.put("/databases/{name}/mode", dependencies=[Depends(approver_only)])
def set_mode(name: str, body: Mode) -> dict:
    """Watch, ask or auto. Auto is a permission given in advance, with limits."""
    _known_database(name)
    try:
        return modes.set_mode(name, body.mode, body.actions, body.daily_limit, body.days)
    except ValueError as problem:
        raise HTTPException(409, str(problem))


@app.put("/databases/{name}/test-queries", dependencies=[Depends(approver_only)])
def set_test_queries(name: str, body: TestQueries) -> dict:
    """Off by default outside the lab, because a test query is extra work for the database."""
    _known_database(name)
    try:
        return modes.allow_test_queries(name, body.allowed)
    except ValueError as problem:
        raise HTTPException(409, str(problem))


@app.post("/automation/stop", dependencies=[Depends(approver_only)])
def stop_automation() -> dict:
    """End every Auto permission at once."""
    return {"stopped": modes.stop_all()}


@app.get("/databases/logins", dependencies=[Depends(any_user)])
def list_logins() -> list[dict]:
    """The app's own logins for the lab, for finding out which one is broken."""
    return databases.check_logins()


@app.get("/database", dependencies=[Depends(any_user)])
def database_now(database: str = LAB) -> dict:
    """Top queries and index usage right now, through the same read-only tools."""
    _known_database(database)
    return {"top_queries": agents.call_tool("get_top_queries", database=database),
            "index_usage": agents.call_tool("get_index_usage", database=database)}


# --- demo buttons (for humans, never tools) ----------------------------------

def _demo_button(name: str, action) -> dict:
    """Run a demo action and write it to the audit log."""
    try:
        result = action()
    except demo.DemoBusy as error:
        raise HTTPException(409, str(error))
    audit(None, f"demo:{name}", result, actor="approver")
    return result


@app.post("/demo/lock", dependencies=[Depends(approver_only)])
def demo_lock() -> dict:
    return _demo_button("lock", demo.lock)


@app.get("/demo/state", dependencies=[Depends(any_user)])
def demo_state() -> dict:
    """Is the lock demo running now? Writes nothing."""
    return demo.state()


@app.post("/demo/release", dependencies=[Depends(approver_only)])
def demo_release() -> dict:
    return _demo_button("release", demo.release)


@app.post("/demo/reset", dependencies=[Depends(approver_only)])
def demo_reset() -> dict:
    return _demo_button("reset", demo.reset)


@app.post("/demo/slow/{query_id}", dependencies=[Depends(approver_only)])
def demo_slow(query_id: str) -> dict:
    """Run one approved test query many times, so there is something to investigate."""
    if query_id not in QUERIES:
        raise HTTPException(404, "unknown test query")
    return _demo_button("slow", lambda: demo.slow(query_id))


@app.get("/demo/queries", dependencies=[Depends(any_user)])
def demo_queries() -> list[dict]:
    return [{"query_id": query.id, "title": query.title} for query in QUERIES.values()]
