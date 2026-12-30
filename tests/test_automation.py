"""Fixes outside the lab: ask, auto, the limits, the proof and the stop button.

"copy" is shopdb seen as a foreign database (see test_databases.py), with a change login.
"""

import psycopg
import pytest

from app import actions, cases, executor, modes, watcher
from app.audit import set_status
from app.config import get_settings
from app.db import connect, using
from app.policy import Diagnosis, decide
from app.queries import QUERIES
from tests.helpers import APPROVER, VIEWER, approve, audit_lines, client
from tests.test_databases import ask, model_that_proposes_an_index, others  # noqa: F401

ANALYZE = {"action": "analyze", "table": "customers"}
INDEX = "qm_idx_orders_customer_id_created_at_id"


@pytest.fixture(autouse=True)
def changeable(others, monkeypatch):  # noqa: F811
    monkeypatch.setenv("DB_COPY_CHANGE_USER", "sp08_change")
    monkeypatch.setenv("DB_COPY_CHANGE_PASSWORD",
                       get_settings().change_password.get_secret_value())
    monkeypatch.setattr(cases, "SETTLE_AFTER_SECONDS", 0)
    with connect("agent") as conn:  # what earlier runs left behind
        conn.execute("UPDATE modes SET mode = 'watch', permission_id = NULL, note = NULL")
        conn.execute("UPDATE approvals SET database = 'earlier' WHERE database = 'copy'")
        conn.execute("UPDATE cases SET database = 'earlier', status = 'escalated'"
                     " WHERE database = 'copy' OR status = 'verifying'")


def auto(**changes):
    body = {"mode": "auto", "actions": list(actions.KINDS), "daily_limit": 3, "days": 1}
    reply = client.put("/databases/copy/mode", json=body | changes, headers=APPROVER)
    assert reply.status_code == 200, reply.text
    return reply.json()


def ask_as_approver() -> dict:
    return client.post("/cases", headers=APPROVER, json={
        "question": "Finding a customer's orders is slow", "database": "copy"}).json()


def run_the_query(times: int) -> None:
    with connect("monitor", autocommit=True) as conn:
        for _ in range(times):
            conn.execute(QUERIES["Q1"].sql).fetchall()


def answered(proposal: dict, permission: str | None = None) -> tuple[str, str]:
    """A case whose answer is saved but not used yet."""
    case_id = f"test-{id(proposal)}-{len(audit_lines())}-{permission}"
    set_status(case_id, "awaiting_approval")
    with connect("agent") as conn:
        conn.execute("UPDATE cases SET database = 'copy' WHERE id = %s", (case_id,))
        conn.execute("UPDATE approvals SET case_id = gen_random_uuid()::text"
                     " WHERE case_id = %s", (case_id,))
    action = actions.action_of(proposal, "copy")
    hashed = executor.sql_hash(action, "copy")
    executor.save_answer(case_id, "approved", action, hashed, "copy", permission)
    set_status(case_id, "executing")
    return case_id, hashed


# --- who may switch what on -------------------------------------------------------

def test_a_database_starts_in_watch_and_only_the_approver_changes_that():
    assert modes.get("copy")["mode"] == "watch" and modes.allowed("copy") == []
    body = {"mode": "ask"}
    assert client.put("/databases/copy/mode", json=body, headers=VIEWER).status_code == 403
    assert client.post("/automation/stop", headers=VIEWER).status_code == 403
    assert client.put("/databases/shopdb/mode", json=body, headers=APPROVER).status_code == 409
    assert client.put("/databases/nowhere/mode", json=body, headers=APPROVER).status_code == 404
    plain = client.put("/databases/plain/mode", json=body, headers=APPROVER)
    assert plain.status_code == 409 and "no login" in plain.json()["detail"]
    for wrong in [{"actions": []}, {"actions": ["drop"]}, {"daily_limit": 0},
                  {"daily_limit": 99}, {"days": 0}, {"days": 365}]:
        reply = client.put("/databases/copy/mode", headers=APPROVER, json={
            "mode": "auto", "actions": ["analyze"], "daily_limit": 1, "days": 1} | wrong)
        assert reply.status_code == 409, wrong
    assert modes.get("copy")["mode"] == "watch"


def test_the_lab_only_ever_gets_an_index():
    assert modes.get("shopdb")["mode"] == "ask"
    with pytest.raises(ValueError):
        actions.action_of(ANALYZE)
    with pytest.raises(ValueError):
        modes.set_mode("shopdb", "auto", ["analyze"], 1, 1)


def test_names_are_checked_before_they_reach_sql():
    for proposal in [{"action": "analyze", "table": 'x"; DROP TABLE orders; --'},
                     {"action": "reindex", "table": "orders", "index": "a b"},
                     {"action": "reindex", "table": "orders"},
                     {"action": "drop", "table": "orders"}]:
        with pytest.raises(ValueError):
            actions.action_of(proposal, "copy")


def test_a_new_server_address_starts_in_watch_again(monkeypatch):
    proposal = {"action": "analyze", "table": "customers"}
    permission = auto()["permission_id"]
    monkeypatch.setenv("DB_COPY_READER_PASSWORD", "any")
    modes.allow_test_queries("copy", True)
    case_id, hashed = answered(proposal, permission)
    monkeypatch.setenv("DB_COPY_HOST", "another.example.com")
    now = modes.get("copy")
    assert (now["mode"], now["permission_id"], now["test_queries"]) == ("watch", None, False)
    refused = executor.execute(case_id, proposal, hashed, "copy")
    assert not refused["executed"] and "only reads" in refused["reason"]
    # A choice for the new server does not bring back what the old one had.
    assert modes.allow_test_queries("copy", True)["mode"] == "watch"
    monkeypatch.setenv("DB_COPY_HOST", "db")
    assert modes.get("copy")["mode"] == "watch"


# --- ask --------------------------------------------------------------------------

def test_ask_builds_the_index_and_proves_it_with_real_runs(monkeypatch):
    modes.set_mode("copy", "ask")
    model_that_proposes_an_index(monkeypatch)
    case = ask("copy").json()
    assert case["status"] == "awaiting_approval", case["decision"]
    assert "CONCURRENTLY" in case["proposal"]["sql"] and "DROP INDEX" in case["undo"]
    assert not executor.index_exists(INDEX)

    done = approve(case["case_id"]).json()
    assert done["status"] == "verifying", done["execution"]
    with using("copy"):
        assert executor.index_is_valid(INDEX)
    cases.recover_unfinished_cases()  # a restart of the API does not lose it
    assert cases.settle_measurements() == 0  # no new runs yet, so nothing is claimed
    run_the_query(6)
    assert cases.settle_measurements() == 1
    done = client.get(f"/cases/{case['case_id']}", headers=VIEWER).json()
    assert done["status"] == "completed", done["execution"]
    assert done["execution"]["after"]["calls"] == 6
    assert done["execution"]["improvement_percent"] >= 20
    report = client.get(f"/cases/{case['case_id']}/report", headers=VIEWER).json()["markdown"]
    assert "copy" in report and "mean_ms" in report


def test_an_index_that_no_query_uses_does_not_pass(monkeypatch):
    modes.set_mode("copy", "ask")
    model_that_proposes_an_index(monkeypatch)
    case_id = ask("copy").json()["case_id"]
    real = executor.numbers
    asked = []

    def busy_during_the_build(proposal):  # runs made while the index is being built
        asked.append(1)
        if len(asked) == 2:
            run_the_query(30)
        return real(proposal)

    monkeypatch.setattr(executor, "numbers", busy_during_the_build)
    done = approve(case_id).json()
    assert done["execution"]["start"]["calls"] == done["execution"]["before"]["calls"] + 30
    assert cases.settle_measurements() == 0  # those runs prove nothing
    monkeypatch.setattr(executor, "index_uses", lambda name: 0)
    run_the_query(6)
    assert cases.settle_measurements() == 1
    done = client.get(f"/cases/{case_id}", headers=VIEWER).json()
    assert done["status"] == "escalated" and "no query uses" in done["execution"]["reason"]


def test_maintenance_runs_and_is_measured_at_once():
    modes.set_mode("copy", "ask")
    for proposal in [ANALYZE, {"action": "vacuum", "table": "customers"}]:
        case_id, hashed = answered(proposal)
        result = executor.execute(case_id, proposal, hashed, "copy")
        assert result["executed"], result
        result = executor.verify_maintenance(proposal, result, "copy")
        assert result["passed"], result


def test_a_broken_index_is_rebuilt(monkeypatch):
    modes.set_mode("copy", "ask")
    proposal = {"action": "reindex", "table": "customers", "index": "customers_pkey"}
    with using("copy"):
        assert "not broken" in actions.database_problem(actions.action_of(proposal, "copy"))
    monkeypatch.setattr(actions, "_reindex_problem", lambda action: None)
    case_id, hashed = answered(proposal)
    result = executor.execute(case_id, proposal, hashed, "copy")
    assert result["executed"], result
    assert executor.verify_maintenance(proposal, result, "copy")["passed"]


# --- auto ---------------------------------------------------------------------------

def test_an_index_the_change_login_may_not_build_is_only_advice(monkeypatch):
    modes.set_mode("copy", "ask")
    monkeypatch.setenv("DB_COPY_CHANGE_USER", "sp08_app")  # it does not own the tables
    monkeypatch.setenv("DB_COPY_CHANGE_PASSWORD",
                       get_settings().app_password.get_secret_value())
    model_that_proposes_an_index(monkeypatch)
    case = ask("copy").json()
    assert case["status"] == "escalated" and case["proposal"] is None
    assert "may not run create_index on orders" in case["decision"]["reasons"][0]
    assert "CREATE INDEX" in case["decision"]["next_steps"][0]


def test_auto_fixes_without_asking_and_says_so(monkeypatch):
    auto()
    model_that_proposes_an_index(monkeypatch)
    case = ask_as_approver()
    assert case["status"] == "verifying", case
    lines = {line["event"]: line for line in audit_lines(case["case_id"])}
    assert lines["approval:approved"]["actor"] == "permission"
    listed = client.get("/cases", params={"database": "copy"}, headers=VIEWER).json()
    assert listed[0]["automatic"] is True


def test_a_viewers_question_never_starts_an_automatic_fix(monkeypatch):
    auto()
    model_that_proposes_an_index(monkeypatch)
    assert ask("copy").json()["status"] == "awaiting_approval"
    assert not executor.index_exists(INDEX)


def test_auto_asks_for_a_kind_of_fix_that_is_not_in_the_permission(monkeypatch):
    auto(actions=["analyze"])
    model_that_proposes_an_index(monkeypatch)
    assert ask_as_approver()["status"] == "awaiting_approval"


def test_the_daily_limit_and_the_stop_button_hold_at_the_last_moment():
    permission = auto(daily_limit=1)["permission_id"]
    action = actions.action_of(ANALYZE, "copy")
    first, _ = answered(ANALYZE, permission)
    second, _ = answered(ANALYZE, permission)
    assert executor.claim(first, action, "copy")
    assert not executor.claim(second, action, "copy")  # the limit
    assert modes.permission_for("copy", "analyze") is None  # the next fix waits for a person

    permission = auto(daily_limit=9)["permission_id"]
    third, hashed = answered(ANALYZE, permission)
    assert client.post("/automation/stop", headers=APPROVER).json() == {"stopped": ["copy"]}
    assert not executor.claim(third, action, "copy")
    refused = executor.execute(third, ANALYZE, hashed, "copy")
    assert not refused["executed"] and "only reads" in refused["reason"]


def test_a_permission_ends_by_itself():
    permission = auto()["permission_id"]
    with connect("agent") as conn:
        conn.execute("UPDATE modes SET expires_at = now() - interval '1 second'"
                     " WHERE database = 'copy'")
    assert modes.get("copy")["mode"] == "ask"
    case_id, _ = answered(ANALYZE, permission)
    assert not executor.claim(case_id, actions.action_of(ANALYZE, "copy"), "copy")


def test_a_fix_that_does_not_help_switches_auto_off(monkeypatch):
    auto()
    model_that_proposes_an_index(monkeypatch)
    monkeypatch.setattr(executor, "judge", lambda *numbers: (False, 1.0, "not faster"))
    case = ask_as_approver()
    run_the_query(6)
    assert cases.settle_measurements() == 1
    done = client.get(f"/cases/{case['case_id']}", headers=VIEWER).json()
    assert done["status"] == "escalated" and done["follow_up"]
    now = modes.get("copy")
    assert now["mode"] == "ask" and "did not work" in now["note"]


def test_too_few_real_runs_prove_nothing(monkeypatch):
    none = {"calls": 0, "total_ms": 0, "mean_ms": None}
    execution = {"before": none, "start": none, "at": 0}
    handle = {"handle": "s1", "table": "orders", "columns": ["id"]}
    result = executor.measure_real_runs(handle, execution, "copy")
    assert result["passed"] is None and "often enough" in result["reason"]


def test_a_statistics_reset_never_proves_a_fix(monkeypatch):
    before = {"calls": 100, "total_ms": 5000.0, "mean_ms": 50.0}
    execution = {"before": before, "start": before, "at": 0}
    handle = {"handle": "s1", "table": "orders", "columns": ["id"]}
    monkeypatch.setattr(executor, "index_uses", lambda name: 40)
    # Reset, then 150 runs in 300 ms: all of them are new, and the mean is 2 ms.
    monkeypatch.setattr(executor, "numbers", lambda proposal: {"calls": 150, "total_ms": 300.0})
    result = executor.measure_real_runs(handle, execution, "copy")
    assert result["passed"] and result["after"]["mean_ms"] == 2.0
    # A reset that cannot be seen would give no time at all: that proves nothing.
    monkeypatch.setattr(executor, "numbers", lambda proposal: {"calls": 150, "total_ms": 5000.0})
    result = executor.measure_real_runs(handle, execution, "copy")
    assert result["passed"] is None and "reset" in result["reason"]


def test_a_fix_that_cannot_be_measured_for_a_day_is_closed(monkeypatch):
    auto()
    model_that_proposes_an_index(monkeypatch)
    case_id = ask_as_approver()["case_id"]

    def unreachable(proposal):
        raise psycopg.OperationalError("the server is gone")

    monkeypatch.setattr(executor, "numbers", unreachable)
    assert cases.settle_measurements() == 0  # young: try again later
    with connect("agent") as conn:
        conn.execute("UPDATE cases SET updated_at = now() - interval '25 hours' WHERE id = %s",
                     (case_id,))
    assert cases.settle_measurements() == 1
    done = client.get(f"/cases/{case_id}", headers=VIEWER).json()
    assert done["status"] == "escalated" and "could not be reached" in done["execution"]["reason"]


def test_a_busy_database_is_left_alone(monkeypatch):
    modes.set_mode("copy", "ask")
    monkeypatch.setattr(actions, "MAX_OPEN_SECONDS", -1)
    case_id, hashed = answered(ANALYZE)
    result = executor.execute(case_id, ANALYZE, hashed, "copy")
    assert not result["executed"] and "not now" in result["reason"]


# --- the rules, without a database ------------------------------------------------------

def test_neglected_tables_and_broken_indexes_are_offered_only_where_allowed():
    facts = {"lab": False, "allowed": list(actions.KINDS), "runbooks": [{"doc_id": "RB-006"}],
             "tables": [{"table": "a", "dead_rows": 300, "estimated_rows": 1000},
                        {"table": "b", "changed_since_analyze": 900, "estimated_rows": 1000}],
             "indexes": [{"table": "a", "index": "a_x", "valid": False}]}
    stale = Diagnosis(diagnosis="stale_statistics", answer="x", evidence=["x"],
                      runbook_ids=["RB-006"])
    named = facts | {"question": "Table a has many dead rows"}
    assert decide(stale, named).proposal.table == "a"  # or the one the question is about
    broken = stale.model_copy(update={"diagnosis": "broken_index"})
    assert decide(stale, facts).proposal.model_dump(include={"action", "table"}) == {
        "action": "analyze", "table": "b"}  # the one that needs it most
    assert decide(broken, facts).proposal.index == "a_x"
    for other in [{"allowed": []}, {"lab": True}]:
        for diagnosis in (stale, broken):
            decision = decide(diagnosis, facts | other)
            assert decision.proposal is None and decision.next_steps
    assert decide(broken, facts | {"indexes": []}).status == "escalated"


def test_a_slow_query_on_a_neglected_table_gets_the_maintenance_first():
    facts = {"lab": False, "allowed": list(actions.KINDS), "runbooks": [{"doc_id": "RB-001"}],
             "question": "listing products is slow", "query_stats": [{"query_id": None}],
             "plan": [{"node": "Seq Scan", "relation": "a"}],
             "tables": [{"table": "a", "dead_rows": 500, "estimated_rows": 1000}]}
    slow = Diagnosis(diagnosis="slow_query", answer="x", evidence=["x"], runbook_ids=["RB-001"],
                     query_handle="s1", table="a", columns=["x"])
    assert decide(slow, facts).proposal.action == "vacuum"
    blocked = facts | {"blockers": [{"waiter_pid": 1, "blocker_pid": 2}]}
    assert decide(slow, blocked).proposal is None
    elsewhere = facts | {"tables": [facts["tables"][0] | {"schema": "sales"}]}
    assert decide(slow, elsewhere).proposal is None  # not the table of the same name


# --- the watcher ---------------------------------------------------------------------------

def test_auto_is_watched_without_the_watcher_setting(monkeypatch):
    monkeypatch.setenv("WATCHER", "off")
    assert watcher.watched() == []
    auto()
    assert watcher.watched() == ["copy"]
    monkeypatch.setenv("WATCHER", "on")
    assert "shopdb" in watcher.watched() and "gone" in watcher.watched()
    monkeypatch.setattr(watcher, "watched", lambda: ["gone", "copy"])
    assert watcher.check_all({})["copy"]  # one dead server does not stop the rest


def test_the_watcher_opens_a_case_that_fixes_itself(monkeypatch):
    auto()
    model_that_proposes_an_index(monkeypatch)
    monkeypatch.setattr(watcher, "SLOW_MS", 1)
    seen = watcher.check_once({}, "copy")
    run_the_query(6)
    with monkeypatch.context() as patch:
        patch.setattr(actions, "too_busy", lambda: "sessions are waiting for a lock")
        watcher.check_once(seen, "copy")
        assert not client.get("/cases", params={"database": "copy"}, headers=VIEWER).json()
    watcher.check_once(seen, "copy")
    case = client.get("/cases", params={"database": "copy"}, headers=VIEWER).json()[0]
    assert case["source"] == "watcher" and case["automatic"] and case["status"] == "verifying"
    assert not watcher.may_open("slow:another", "copy")  # one index at a time


def test_what_the_watcher_calls_neglected():
    usage = {"tables": [{"table": "big", "dead_rows": 600, "estimated_rows": 2000},
                        {"table": "tiny", "dead_rows": 50, "estimated_rows": 60}],
             "indexes": [{"table": "big", "index": "i", "valid": False},
                         {"table": "big", "index": "i_ccnew", "valid": False}]}
    assert [signal for signal, _ in watcher._neglected(usage)] == ["broken:i", "neglected:big"]
