"""A whole case with the offline model, and the failure cases around it."""

import pytest

from app import agents, cases, executor
from tests.helpers import Q1_INDEX, QUESTION, new_case


def test_slow_query_case_shows_proof_then_can_be_rejected():
    reply = new_case()
    assert reply["status"] == "awaiting_approval", reply["decision"]
    assert reply["question"] == QUESTION
    assert reply["plan"] and reply["query_stats"]
    case = cases.answer_case(reply["case_id"], "rejected")
    assert case["status"] == "escalated"
    assert not executor.index_exists(Q1_INDEX.name)


def test_a_run_that_fails_ends_escalated(monkeypatch):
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


def test_restart_closes_answered_cases_and_keeps_waiting_ones():
    answered = cases.start_case(QUESTION)["case_id"]
    waiting = cases.start_case(QUESTION)["case_id"]
    # The API died after saving the answer and before running the change.
    executor.save_answer(answered, "approved", Q1_INDEX, executor.sql_hash(Q1_INDEX))
    cases.recover_unfinished_cases()
    assert cases.get_case(answered)["status"] == "escalated"
    assert cases.get_case(waiting)["status"] == "awaiting_approval"
    assert cases.answer_case(waiting, "rejected")["status"] == "escalated"


def test_a_broken_replication_check_is_missing_evidence(monkeypatch):
    monkeypatch.setattr(agents, "call_tool",
                        lambda *args: {"status": "error", "reason": "OperationalError",
                                       "data": None})
    state = {"case_id": "test-broken", "facts": {}, "diagnosis": None}
    facts = agents.optimization(state)["facts"]
    assert "get_replication_status: OperationalError" in facts["missing"]
