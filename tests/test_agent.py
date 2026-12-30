"""The agent and what was built around it: tools, dry run, follow-up, report, watcher."""

import json

from app import agents, cases, demo, executor, llm, report, watcher
from app.db import connect
from tests.helpers import APPROVER, Q1_INDEX, VIEWER, approve, audit_lines, client, new_case


def run_many(sql: str, times: int = 20) -> None:
    with connect("monitor", autocommit=True) as conn:
        for _ in range(times):
            conn.execute(sql).fetchall()


def top_query(text: str) -> dict:
    rows = agents.call_tool("get_top_queries")["data"]
    return next(row for row in rows if text in row["query"])


def test_the_steps_the_model_chose_are_saved_with_the_case():
    case = new_case()
    chosen = [step["tool"] for step in case["trace"] if step["by"] == "agent"]
    assert {"get_top_queries", "explain_query", "try_index", "search_runbooks"} <= set(chosen)
    logged = [line["event"] for line in audit_lines(case["case_id"])]
    assert "tool:try_index" in logged and "model_call" in logged


def test_the_model_cannot_call_tools_for_ever(monkeypatch):
    real = llm.next_step

    def never_done(messages, tools, finish_only, deadline):
        reply = real(messages, tools, finish_only)
        if not finish_only:
            reply.tool_calls[0].update(name="find_blockers", args={})
        return reply

    monkeypatch.setattr(llm, "next_step", never_done)
    case = new_case()
    assert [s["by"] for s in case["trace"]].count("agent") == agents.MAX_TOOL_CALLS


def test_any_query_can_be_planned_and_tried_without_creating_anything():
    run_many("SELECT count(*) FROM orders WHERE total_amount > 4999")
    handle = top_query("total_amount")["handle"]

    plan = agents.call_tool("explain_query", {"handle": handle})["data"]
    assert plan["measured"] is False and "Actual Rows" not in str(plan)  # not run

    result = agents.call_tool("try_index", {"handle": handle, "table": "orders",
                                            "columns": ["total_amount"]})["data"]
    assert result["index_used"] and result["cheaper_percent"] > 30
    assert not executor.index_exists("qm_idx_orders_total_amount")


def test_a_stored_text_that_is_not_sql_any_more_is_refused():
    run_many("SELECT now() - interval '1 day' FROM customers LIMIT 1")
    handle = top_query("interval")["handle"]
    result = agents.call_tool("explain_query", {"handle": handle})
    assert result["status"] == "rejected" and "cannot be planned" in result["reason"]


def test_try_index_refuses_wrong_names_and_duplicates():
    handle = top_query("customer_id")["handle"]
    for table, columns, reason in [
        ("audit_log", ["event"], "may not be indexed"),
        ("orders", ["nothing"], "has no column"),
        ("orders", ["id) ; DROP TABLE orders"], "not a column name"),
        ("orders", ["id"], "already exists"),
    ]:
        result = agents.call_tool("try_index", {"handle": handle, "table": table,
                                                "columns": columns})
        assert result["status"] == "rejected" and reason in result["reason"], columns


def test_other_slow_queries_are_fixed_and_measured():
    for query_id, question, column in [
        ("Q2", "The page that totals one day's orders is slow", "created_at"),
        ("Q3", "Looking up a customer by name is slow", "name"),
    ]:
        client.post(f"/demo/slow/{query_id}", headers=APPROVER)
        case = new_case(question)
        assert case["proposal"]["columns"] == [column], case["decision"]
        assert case["proposal"]["test_query"] == query_id
        done = approve(case["case_id"]).json()
        assert done["status"] == "completed", done["execution"]


def test_reset_removes_the_agents_indexes():
    approve(new_case()["case_id"])
    assert executor.index_exists(Q1_INDEX.name)
    demo.reset()
    assert not executor.index_exists(Q1_INDEX.name)


def test_a_change_that_does_not_help_is_looked_at_again_once(monkeypatch):
    monkeypatch.setattr(executor, "judge", lambda *numbers: (False, 1.0, "not faster"))
    case_id = new_case()["case_id"]
    done = approve(case_id).json()
    assert done["status"] == "escalated" and done["follow_up"]

    follow_up = client.get(f"/cases/{done['follow_up']}", headers=VIEWER).json()
    assert follow_up["proposal"] is None  # the index exists, so nothing more is offered
    assert follow_up["follow_up"] is None
    listed = client.get("/cases", headers=VIEWER).json()
    assert listed[0]["source"] == "follow-up" and listed[0]["parent_id"] == case_id


def test_the_report_has_the_proof_and_keeps_untrusted_text_in_code_blocks():
    case_id = new_case()["case_id"]
    approve(case_id)
    text = client.get(f"/cases/{case_id}/report", headers=VIEWER).json()["markdown"]
    assert Q1_INDEX.sql in text and "Median after" in text and "approval:approved" in text
    assert report.block("```\n![x](http://evil)").count("```") == 2


def test_the_watcher_opens_one_case_for_a_lock_wait(monkeypatch):
    monkeypatch.setattr(watcher, "LOCK_SECONDS", 0)
    monkeypatch.setattr(watcher, "MAX_PER_HOUR", 10**6)  # earlier test runs count too
    with connect("agent") as conn:  # one case an hour for each login that blocks others
        conn.execute("UPDATE cases SET signal = NULL WHERE signal LIKE 'lock:%%'")
    waiter = demo.lock()["waiter_pid"]

    def opened() -> list[dict]:
        with connect("agent") as conn:
            return conn.execute("SELECT id FROM cases WHERE signal = %s"
                                " AND created_at > now() - interval '1 minute'",
                                ("lock:sp08_app",)).fetchall()

    before = len(opened())
    watcher.check_once({})
    watcher.check_once({})
    assert len(opened()) == before + 1
    case = client.get(f"/cases/{opened()[0][0]}", headers=VIEWER).json()
    assert case["lock_seen"]["rows"][0]["waiter_pid"] == waiter


def test_a_lock_that_ended_is_still_explained_and_changes_nothing(monkeypatch):
    lock = demo.lock()
    seen = agents.lock_seen(agents.call_tool("find_blockers")["data"])
    demo.release()
    case = cases.start_case("A session waited for a lock", facts={"lock_seen": seen})
    view = client.get(f"/cases/{case['case_id']}", headers=VIEWER).json()
    assert view["status"] == "completed" and view["diagnosis"]["diagnosis"] == "lock_wait"
    assert view["blockers"] == [] and view["proposal"] is None
    step = view["decision"]["next_steps"][0]
    assert str(lock["blocker_pid"]) in step and "has ended by itself" in step


def test_locks_now_names_both_sessions_and_writes_no_audit_line():
    def now() -> dict:
        return client.get("/databases/shopdb/locks", headers=VIEWER).json()

    quiet = now()
    assert quiet["status"] == "ok" and quiet["waiting"] == [] and quiet["deadlocks"] >= 0
    lock = demo.lock()
    before = audit_lines()
    row = now()["waiting"][0]
    assert (row["waiter_pid"], row["blocker_pid"]) == (lock["waiter_pid"], lock["blocker_pid"])
    assert "id = ?" in row["waiter_query"] and audit_lines() == before
    demo.release()


def test_the_watcher_notices_a_query_that_became_slow(monkeypatch):
    monkeypatch.setattr(watcher, "SLOW_MS", 1)
    demo.slow("Q2")
    _, seen = watcher.look({})
    demo.slow("Q2")
    found, _ = watcher.look(seen)
    assert any(signal.startswith("slow:") and "one day" in text for signal, text in found)


def test_a_check_that_works_the_second_time_is_not_missing(monkeypatch):
    answers = iter(["error", "ok"])
    monkeypatch.setattr(agents, "call_tool",
                        lambda *args: {"status": next(answers), "reason": "Boom", "data": []})
    facts = {}
    state = {"case_id": "test", "facts": facts}
    agents.use(state, "search_runbooks", {}, by="agent")
    assert facts["missing"] == ["search_runbooks: Boom"]
    agents.use(state, "search_runbooks", {}, by="agent")
    assert facts["missing"] == []


def test_a_long_tool_result_loses_whole_rows_not_its_last_list():
    tables = [{"table": f"t{number}", "columns": "x" * 300} for number in range(40)]
    result = {"status": "ok", "reason": None,
              "data": {"tables": tables, "indexes": [{"index": "broken", "valid": False}]}}
    text = agents.for_model(result)
    shown = json.loads(text)  # still whole JSON
    assert len(text) <= agents.MAX_RESULT_CHARS and shown["rows_left_out"] > 0
    assert shown["data"]["indexes"] == [{"index": "broken", "valid": False}]
    assert len(result["data"]["tables"]) == 40  # the facts keep every row


def test_a_query_with_pg_inside_a_word_is_listed():
    run_many("SELECT id AS jpg_url FROM orders WHERE id = 5")
    assert top_query("jpg_url")
