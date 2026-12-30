"""wait=false: the API answers at once, and the work goes on in a thread."""

import threading
import time
from datetime import datetime, timedelta

import pytest

from app import agents, cases, executor, running
from tests.helpers import APPROVER, Q1_INDEX, QUESTION, VIEWER, client, new_case


def start(headers=VIEWER) -> dict:
    reply = client.post("/cases?wait=false", json={"question": QUESTION}, headers=headers)
    assert reply.status_code == 200
    return reply.json()


def read(case_id: str) -> dict:
    reply = client.get(f"/cases/{case_id}", headers=VIEWER)
    assert reply.status_code == 200
    return reply.json()


def finished(case_id: str) -> dict:
    """Read the case as the web page does, until nothing works on it."""
    deadline = time.monotonic() + 60
    while (case := read(case_id))["working"]:
        assert time.monotonic() < deadline, "the case never finished"
        time.sleep(0.1)
    return case


def approve(case_id: str):
    return client.post(f"/cases/{case_id}/approve?wait=false", headers=APPROVER)


@pytest.fixture
def gate(monkeypatch):
    """Tools wait until the test opens the gate, so the test can look half way."""
    opened = threading.Event()
    real = agents.call_tool

    def slow_tool(*arguments):
        assert opened.wait(30)
        return real(*arguments)

    monkeypatch.setattr(agents, "call_tool", slow_tool)
    yield opened
    opened.set()


def test_a_new_case_answers_before_the_work_is_done(gate):
    case = start()
    assert case["working"] and case["status"] in ("received", "investigating")
    now = read(case["case_id"])
    assert now["working"] and now["question"] == QUESTION and now["proposal"] is None
    gate.set()
    case = finished(case["case_id"])
    assert case["status"] == "awaiting_approval" and case["proposal"]
    steps = client.get("/audit", params={"case_id": case["case_id"]}, headers=VIEWER).json()
    assert len([s for s in steps if s["event"].startswith("tool:")]) == len(case["trace"])


def test_the_expiry_is_ten_minutes_after_the_proposal():
    case = new_case()
    left = datetime.fromisoformat(case["expires_at"]) - datetime.now().astimezone()
    assert timedelta(minutes=9) < left <= timedelta(minutes=10)
    client.post(f"/cases/{case['case_id']}/reject", headers=APPROVER)
    assert read(case["case_id"])["expires_at"] is None


def test_a_double_click_on_approve_runs_the_change_once():
    case_id = new_case()["case_id"]
    first, second = approve(case_id), approve(case_id)
    assert first.status_code == 200 and first.json()["working"]
    assert second.status_code == 409
    case = finished(case_id)
    assert case["status"] == "completed" and case["execution"]["passed"]
    events = client.get("/audit", params={"case_id": case_id}, headers=VIEWER).json()
    assert [e["event"] for e in events].count("executed") == 1


def test_a_viewer_cannot_approve_in_the_background():
    case_id = new_case()["case_id"]
    reply = client.post(f"/cases/{case_id}/approve?wait=false", headers=VIEWER)
    assert reply.status_code == 403
    assert not executor.index_exists(Q1_INDEX.name)


def test_a_failure_outside_the_workflow_still_closes_the_case(monkeypatch):
    def broken(*arguments):
        raise KeyError("boom")

    monkeypatch.setattr(cases, "run_case", broken)
    case = finished(start()["case_id"])
    assert case["status"] == "escalated"


def test_a_failure_after_the_end_does_not_change_the_result(monkeypatch):
    def broken(*arguments):
        raise KeyError("boom")

    case_id = new_case()["case_id"]
    monkeypatch.setattr(cases, "_after_a_change", broken)
    assert approve(case_id).status_code == 200
    assert finished(case_id)["status"] == "completed"


def test_a_restart_before_the_first_step_leaves_a_case_that_opens():
    case_id = cases.open_case(QUESTION)["case_id"]
    cases.recover_unfinished_cases()
    case = read(case_id)
    assert case["status"] == "escalated" and not case["working"]
    assert client.get(f"/cases/{case_id}/report", headers=VIEWER).status_code == 200


def test_an_answer_that_says_finished_always_has_the_result(monkeypatch):
    """The work ends exactly while the case is being read."""
    opened, real_work, real_read = threading.Event(), cases.carry_out, cases.get_case

    def held_back(*arguments):
        assert opened.wait(30)
        return real_work(*arguments)

    def read_then_finish(case_id):
        case = real_read(case_id)
        opened.set()
        while running.is_working(case_id):
            time.sleep(0.05)
        return case

    case_id = new_case()["case_id"]
    monkeypatch.setattr(cases, "carry_out", held_back)
    assert approve(case_id).status_code == 200
    monkeypatch.setattr(cases, "get_case", read_then_finish)
    case = read(case_id)
    assert case["working"] or case["execution"]["passed"]
    assert finished(case_id)["execution"]["passed"]
