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

from app import (agents, cases, console, databases, demo, executor, indexes, modes, report,
                 watcher)
from app.audit import audit
from app.config import get_settings
from app.db import LAB, NotConfigured, connect, using
from app.policy import refuse_typed_sql
from app.queries import QUERIES
from app.redact import remove_literals
from app.tables import create_tables

MAX_NEW_CASES_PER_MINUTE = 10  # each new case is a paid model call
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


class ChangeRequest(BaseModel):
    sql: Text = Field(min_length=1, max_length=5000)


class Mode(BaseModel):
    """What the agent may do on one database. The last three are for auto only."""
    mode: Literal["watch", "ask", "auto"]
    actions: list[str] = []
    daily_limit: int | None = None
    days: int | None = None


class TypedSql(ChangeRequest):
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
_recent_cases_lock = threading.Lock()


def count_new_case() -> None:
    """Refuse with 429 when too many cases were created in the last minute."""
    # shortcut: counted in this one process; share it if the API ever runs as several.
    with _recent_cases_lock:
        now = time.monotonic()
        _recent_cases[:] = [t for t in _recent_cases if now - t < 60]
        if len(_recent_cases) >= MAX_NEW_CASES_PER_MINUTE:
            raise HTTPException(429, "too many new cases; wait a minute")
        _recent_cases.append(now)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/me")
def me(role: str = Depends(any_user)) -> dict[str, str]:
    """Which role this key has. The web page signs in with this."""
    return {"role": role}


def _view(case: dict) -> dict:
    view = cases.case_view(case)
    view["follow_up"] = cases.follow_up_of(view["case_id"])
    return view


def _known_case(case_id: str) -> dict:
    case = cases.get_case(case_id)
    if not case:
        raise HTTPException(404, "unknown case")
    return case


@app.post("/cases")
def create_case(body: NewCase, role: str = Depends(any_user)) -> dict:
    database = _reachable_database(body.database)
    count_new_case()
    return _view(cases.start_case(body.question, database=database,
                                  may_act=role == "approver"))


@app.get("/cases", dependencies=[Depends(any_user)])
def list_cases(database: str | None = None) -> list[dict]:
    """The newest cases, including those the watcher opened."""
    return cases.list_cases(database=database)


@app.get("/cases/{case_id}", dependencies=[Depends(any_user)])
def read_case(case_id: str) -> dict:
    return _view(_known_case(case_id))


@app.get("/cases/{case_id}/report", dependencies=[Depends(any_user)])
def case_report(case_id: str) -> dict:
    return {"markdown": report.build(_known_case(case_id))}


def _answer(case_id: str, decision: str) -> dict:
    try:
        case = cases.answer_case(case_id, decision)
    except LookupError as error:
        raise HTTPException(404, str(error))
    except executor.Conflict as error:
        raise HTTPException(409, str(error))
    return _view(case)


@app.post("/cases/{case_id}/approve", dependencies=[Depends(approver_only)])
def approve(case_id: str) -> dict:
    return _answer(case_id, "approved")


@app.post("/cases/{case_id}/reject", dependencies=[Depends(approver_only)])
def reject(case_id: str) -> dict:
    return _answer(case_id, "rejected")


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
        return HTTPException(503, "the SQL box is busy or cannot reach the database; "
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
    note = {"database": database, "sql": remove_literals(body.sql)[:500]}
    reason = refuse_typed_sql(body.sql)
    if reason:
        audit(None, "sql:refused", note, actor=role)
        raise HTTPException(403, f"refused by the safety policy: {reason}")
    try:
        with using(database):
            result = console.run_select_typed(body.sql)
    except NotConfigured as problem:
        raise HTTPException(409, str(problem))
    except psycopg.Error as error:
        audit(None, "sql:refused", note | {"code": error.sqlstate}, actor=role)
        raise _sql_error(error)
    audit(None, "sql:run", note | {"rows": len(result["rows"])}, actor=role)
    return result


# --- audit and metrics -------------------------------------------------------

@app.get("/audit", dependencies=[Depends(any_user)])
def read_audit(case_id: str | None = None, limit: int = Query(100, ge=1, le=500)) -> list[dict]:
    """The newest audit lines first, for one case or for all."""
    with connect("agent") as conn:
        cursor = conn.cursor(row_factory=dict_row)
        return cursor.execute(
            "SELECT at, actor, event, case_id, detail FROM audit_log"
            " WHERE %(case)s::text IS NULL OR case_id = %(case)s"
            " ORDER BY id DESC LIMIT %(limit)s",
            {"case": case_id, "limit": limit}).fetchall()


@app.get("/metrics", dependencies=[Depends(any_user)])
def metrics() -> dict:
    """Totals: cases by status, tool calls, and model usage."""
    with connect("agent") as conn:
        cursor = conn.cursor(row_factory=dict_row)
        case_rows = cursor.execute(
            "SELECT status, count(*) AS n FROM cases GROUP BY status").fetchall()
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
            row |= {"mode": "watch", "note": "the mode could not be read"}
    return rows


@app.put("/databases/{name}/mode", dependencies=[Depends(approver_only)])
def set_mode(name: str, body: Mode) -> dict:
    """Watch, ask or auto. Auto is a permission given in advance, with limits."""
    _known_database(name)
    try:
        return modes.set_mode(name, body.mode, body.actions, body.daily_limit, body.days)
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
