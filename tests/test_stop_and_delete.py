"""Stopping an investigation, deleting cases from the list, and what open pages ask."""

import threading
import time

import pytest

from app import agents, cases, demo, executor, llm, running, watcher
from app.audit import set_status
from app.db import connect
from tests.helpers import (APPROVER, Q1_INDEX, QUESTION, VIEWER, approve, audit_lines, client,
                           new_case)


def start(question: str = QUESTION) -> str:
    reply = client.post("/cases?wait=false", json={"question": question}, headers=VIEWER)
    return reply.json()["case_id"]


def read(case_id: str):
    return client.get(f"/cases/{case_id}", headers=VIEWER)


def stop(case_id: str, headers=VIEWER):
    return client.post(f"/cases/{case_id}/stop", headers=headers)


def finished(case_id: str) -> dict:
    deadline = time.monotonic() + 30
    while (case := read(case_id).json())["working"]:
        assert time.monotonic() < deadline, "the case never finished"
        time.sleep(0.05)
    return case


def delete(*case_ids: str, headers=APPROVER, **body):
    return client.post("/cases/delete", json={"case_ids": case_ids} | body, headers=headers)


def listed() -> list[str]:
    rows = client.get("/cases", params={"limit": 500, "database": "shopdb"}, headers=VIEWER)
    return [row["case_id"] for row in rows.json()]


def wait_for(ready) -> None:
    deadline = time.monotonic() + 20
    while not ready():
        assert time.monotonic() < deadline, "it never happened"
        time.sleep(0.02)


@pytest.fixture
def held_model(monkeypatch):
    """The model has been asked, and answers only when the test says so."""
    asked, answer = threading.Event(), threading.Event()
    real = llm.next_step

    def thinking(*arguments):
        asked.set()
        assert answer.wait(30)
        return real(*arguments)

    monkeypatch.setattr(llm, "next_step", thinking)
    yield asked, answer
    answer.set()


# --- stop ---------------------------------------------------------------------------

def test_stop_discards_the_running_model_call_and_keeps_its_cost(held_model):
    asked, answer = held_model
    case_id = start()
    assert asked.wait(20)
    reply = stop(case_id)
    assert reply.status_code == 200 and reply.json()["stopping"]
    assert read(case_id).json()["working"]  # still "Stopping...", nothing is pretended
    answer.set()
    case = finished(case_id)
    assert case["status"] == "escalated" and case["decision"]["reasons"] == [agents.STOPPED]
    assert case["proposal"] is None and case["diagnosis"] is None and not case["stopping"]
    assert case["usage"]["model"] == "fake"
    events = [line["event"] for line in audit_lines(case_id)]
    assert events.count("model_call") == 1 and events.count("case:stop_asked") == 1
    assert not [event for event in events if event.startswith("tool:")]


def test_stop_between_two_tools_runs_no_further_tool(monkeypatch):
    real, called = agents.call_tool, []

    def stop_after_the_first(name, *arguments):
        called.append(name)
        result = real(name, *arguments)
        assert running.ask_to_stop(arguments[1])
        return result

    monkeypatch.setattr(agents, "call_tool", stop_after_the_first)
    case = finished(start())
    assert case["decision"]["reasons"] == [agents.STOPPED] and len(called) == 1


def test_stop_during_the_checks_by_code_offers_nothing(monkeypatch):
    real = agents.call_tool

    def stop_at_a_check(name, *arguments):
        if name == "get_replication_status":  # only the code asks this in the offline run
            running.ask_to_stop(arguments[1])
        return real(name, *arguments)

    monkeypatch.setattr(agents, "call_tool", stop_at_a_check)
    case = finished(start())
    assert case["status"] == "escalated" and case["proposal"] is None
    assert case["diagnosis"] is None and case["decision"]["reasons"] == [agents.STOPPED]


def test_stop_ends_a_wait_for_a_busy_model():
    ended = []

    def wait_long():
        with running.working("waiting", can_stop=True):
            with pytest.raises(running.Stopped):
                running.pause(30)
            ended.append(time.monotonic())

    thread = threading.Thread(target=wait_long)
    began = time.monotonic()
    thread.start()
    wait_for(lambda: running.ask_to_stop("waiting"))
    thread.join(5)
    assert ended and ended[0] - began < 5


def test_what_is_finished_or_waiting_for_a_person_cannot_be_stopped():
    case_id = new_case()["case_id"]
    assert stop(case_id).status_code == 409
    assert read(case_id).json()["status"] == "awaiting_approval"
    assert stop("nowhere").status_code == 404
    assert client.post(f"/cases/{case_id}/stop").status_code == 401


def test_a_running_change_is_never_stopped(monkeypatch):
    inside, go_on, real = threading.Event(), threading.Event(), executor.execute

    def held(*arguments):
        inside.set()
        assert go_on.wait(30)
        return real(*arguments)

    monkeypatch.setattr(executor, "execute", held)
    case_id = new_case()["case_id"]
    client.post(f"/cases/{case_id}/approve?wait=false", headers=APPROVER)
    assert stop(case_id, APPROVER).status_code == 409  # approved, perhaps not started yet
    assert inside.wait(20)
    assert stop(case_id, APPROVER).status_code == 409
    refused = delete(case_id).json()["kept"]
    assert refused and "worked on" in refused[0]["reason"]
    go_on.set()
    assert finished(case_id)["execution"]["passed"]


def test_a_viewer_cannot_stop_what_the_app_opened(held_model):
    asked, answer = held_model
    case = cases.open_case(QUESTION, source="watcher")
    cases.in_background(case["case_id"], cases.run_case, case, can_stop=True)
    assert asked.wait(20)
    assert stop(case["case_id"], VIEWER).status_code == 403
    assert stop(case["case_id"], APPROVER).status_code == 200
    answer.set()
    assert finished(case["case_id"])["status"] == "escalated"


# --- delete ----------------------------------------------------------------------------

def test_a_deleted_case_leaves_the_list_and_the_totals_but_not_the_audit_log():
    case_id = new_case("Customers cannot log in to the application")["case_id"]
    before = client.get("/metrics", headers=VIEWER).json()
    assert delete(case_id, headers=VIEWER).status_code == 403 and case_id in listed()
    assert delete(case_id).json() == {"deleted": [case_id], "kept": []}

    after = client.get("/metrics", headers=VIEWER).json()
    assert case_id not in listed()
    assert after["cases"].get("escalated", 0) == before["cases"]["escalated"] - 1
    assert after["model"] == before["model"]  # the tokens were used
    for path in [f"/cases/{case_id}", f"/cases/{case_id}/report"]:
        reply = client.get(path, headers=VIEWER)
        assert reply.status_code == 404 and "deleted" in reply.json()["detail"]
    lines = audit_lines(case_id)
    assert lines[0]["event"] == "case:deleted" and lines[0]["actor"] == "approver"
    assert len(lines) > 5 and all(line["case_deleted"] for line in lines)
    assert delete(case_id).json()["kept"][0]["reason"] == "unknown case"


def test_deleting_a_waiting_case_rejects_it_first():
    case_id = new_case()["case_id"]
    assert delete(case_id).json()["deleted"] == [case_id]
    events = [line["event"] for line in audit_lines(case_id)]
    assert events.index("approval:rejected") > events.index("case:deleted")  # newest first
    with connect("agent") as conn:
        row = conn.execute("SELECT decision FROM approvals WHERE case_id = %s", (case_id,))
        assert row.fetchone()[0] == "rejected"
    assert approve(case_id).status_code == 409 and not executor.index_exists(Q1_INDEX.name)


def test_a_case_that_is_still_being_measured_is_kept():
    case_id = new_case("Customers cannot log in to the application")["case_id"]
    set_status(case_id, "verifying")
    assert "not finished" in delete(case_id).json()["kept"][0]["reason"]
    set_status(case_id, "escalated")


def test_clearing_takes_finished_and_expired_cases_of_one_database():
    done = new_case("Customers cannot log in to the application")["case_id"]
    old, waiting = new_case()["case_id"], new_case()["case_id"]
    with connect("agent") as conn:
        conn.execute("UPDATE cases SET updated_at = now() - interval '11 minutes'"
                     " WHERE id = %s", (old,))
        conn.execute("UPDATE cases SET database = 'copy' WHERE id = %s", (elsewhere := done,))
    cleared = delete(all_finished_of="shopdb").json()
    assert old in cleared["deleted"] and elsewhere not in cleared["deleted"]
    assert waiting in listed() and old not in listed()
    assert delete(all_finished_of="nowhere").status_code == 404
    with connect("agent") as conn:
        conn.execute("UPDATE cases SET database = 'shopdb' WHERE id = %s", (elsewhere,))


def test_the_watcher_does_not_reopen_a_problem_because_its_case_was_deleted():
    signal = f"slow:{time.monotonic()}"
    with connect("agent") as conn:  # earlier runs of the tests must not reach the hourly limit
        conn.execute("UPDATE cases SET created_at = created_at - interval '2 days'"
                     " WHERE source = 'watcher'")
    assert watcher.may_open(signal)
    case = cases.start_case("Customers cannot log in to the application", source="watcher",
                            signal=signal)
    assert not watcher.may_open(signal)
    assert delete(case["case_id"]).json()["deleted"]
    assert not watcher.may_open(signal)


def test_the_list_says_when_and_grows_on_request():
    for _ in range(2):
        cases.open_case("Customers cannot log in to the application")
    cases.recover_unfinished_cases()
    first = client.get("/cases", params={"limit": 1}, headers=VIEWER).json()
    more = client.get("/cases", params={"limit": 2}, headers=VIEWER).json()
    assert len(first) == 1 and len(more) == 2 and more[0] == first[0]
    assert first[0]["created_at"] and first[0]["database"] == "shopdb"
    assert client.get("/cases", params={"limit": 501}, headers=VIEWER).status_code == 422


# --- what every open page asks ----------------------------------------------------------

def test_changes_moves_on_news_and_never_by_itself():
    def changes(headers=VIEWER) -> dict:
        reply = client.get("/changes", headers=headers)
        assert reply.status_code == 200
        return reply.json()

    assert client.get("/changes").status_code == 401
    before = changes()
    client.get("/demo/state", headers=VIEWER)
    assert changes() == changes(APPROVER) == before  # asking is not news
    case_id = new_case("Customers cannot log in to the application")["case_id"]
    after = changes()
    assert after["audit"] > before["audit"] and after["working"] == []
    delete(case_id)
    assert changes()["audit"] > after["audit"]


def test_changes_names_the_cases_that_are_being_worked_on(held_model):
    asked, answer = held_model
    case_id = start()
    assert asked.wait(20)
    assert client.get("/changes", headers=VIEWER).json()["working"] == [case_id]
    answer.set()
    finished(case_id)
    assert client.get("/changes", headers=VIEWER).json()["working"] == []


def test_the_lock_state_is_right_after_it_ends_by_itself():
    def state() -> dict:
        return client.get("/demo/state", headers=VIEWER).json()

    assert state() == {"locked": False}
    made = client.post("/demo/lock", headers=APPROVER).json()
    now = state()
    assert now["locked"] and now["waiter_pid"] == made["waiter_pid"] and now["releases_at"]
    assert client.get("/changes", headers=VIEWER).json()["locked"]
    demo._blocker.close()  # what PostgreSQL does after 120 seconds
    wait_for(lambda: not state()["locked"])
    assert not client.get("/changes", headers=VIEWER).json()["locked"]


def test_audit_lines_say_which_database_they_belong_to():
    case_id = new_case("Customers cannot log in to the application")["case_id"]
    lines = audit_lines(case_id)
    assert lines and all(line["database"] == "shopdb" for line in lines)
    assert len({line["id"] for line in lines}) == len(lines)
