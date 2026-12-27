"""A whole case with the offline model, and the failure cases around it."""

import pytest
from fastapi.testclient import TestClient

from app import agents, cases, executor
from app.main import app

client = TestClient(app)
VIEWER = {"X-API-Key": "test-viewer"}
QUESTION = "Finding a customer's orders is slow"


def test_slow_query_case_shows_proof_then_can_be_rejected(slow_query):
    reply = client.post("/cases", json={"question": QUESTION}, headers=VIEWER).json()
    assert reply["status"] == "awaiting_approval", reply["decision"]
    assert reply["question"] == QUESTION
    assert reply["plan"] and reply["query_stats"]
    case = cases.answer_case(reply["case_id"], "rejected")
    assert case["status"] == "escalated"
    assert not executor.index_exists("CHG1")


def test_a_run_that_fails_ends_escalated(slow_query, monkeypatch):
    case_id = cases.start_case(QUESTION)["case_id"]

    def broken(*args):
        raise KeyError("boom")

    monkeypatch.setattr(executor, "execute", broken)
    case = cases.answer_case(case_id, "approved")
    assert case["status"] == "escalated"
    assert "does not exist" in case["execution"]["reason"]
    with pytest.raises(executor.Conflict):
        cases.answer_case(case_id, "approved")


def test_an_investigation_that_fails_ends_escalated(monkeypatch):
    def broken(*args):
        raise KeyError("boom")

    monkeypatch.setattr(agents, "call_tool", broken)
    case = cases.start_case(QUESTION)
    assert case["status"] == "escalated"
    assert "No change was proposed" in case["execution"]["reason"]
    with pytest.raises(executor.Conflict):
        cases.answer_case(case["case_id"], "approved")


def test_restart_closes_answered_cases_and_keeps_waiting_ones(slow_query):
    answered = cases.start_case(QUESTION)["case_id"]
    waiting = cases.start_case(QUESTION)["case_id"]
    # The API died after saving the answer and before running the change.
    executor.save_answer(answered, "approved", "CHG1", executor.sql_hash("CHG1"))
    cases.recover_unfinished_cases()
    assert cases.get_case(answered)["status"] == "escalated"
    assert cases.get_case(waiting)["status"] == "awaiting_approval"
    assert cases.answer_case(waiting, "rejected")["status"] == "escalated"


def test_a_broken_replication_check_is_missing_evidence(monkeypatch):
    monkeypatch.setattr(agents, "call_tool",
                        lambda name: {"status": "error", "reason": "OperationalError"})
    facts = agents.replication({"facts": {}})["facts"]
    assert facts["missing"] == ["get_replication_status: OperationalError"]
