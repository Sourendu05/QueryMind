from app.policy import Diagnosis, decide

FACTS = {"query_id": "Q1", "plan": [{"node": "Parallel Seq Scan"}], "index_names": [],
         "blockers": [], "runbooks": [{"doc_id": "RB-001"}]}


def answer(**changes):
    values = {"diagnosis": "slow_query", "evidence": ["seq scan"], "runbook_ids": ["RB-001"],
              "change_id": "CHG1", "risk": "low", "rollback": "drop it", "trade_offs": []}
    return Diagnosis(**(values | changes))


def test_good_slow_query_waits_for_a_human():
    decision = decide(answer(), FACTS)
    assert (decision.status, decision.change_id) == ("awaiting_approval", "CHG1")


def test_bad_answers_escalate_without_a_change():
    for bad_answer, facts in [
        (answer(runbook_ids=[]), FACTS),
        (answer(runbook_ids=["RB-999"]), FACTS),
        (answer(change_id="DROP TABLE orders"), FACTS),
        (answer(diagnosis="unknown"), FACTS),
        (answer(), FACTS | {"missing": ["explain_query: failed"]}),
        (answer(), FACTS | {"blockers": [{"waiter_pid": 1, "blocker_pid": 2}]}),
        (answer(), FACTS | {"index_names": ["idx_orders_customer_created"]}),
    ]:
        decision = decide(bad_answer, facts)
        assert (decision.status, decision.change_id) == ("escalated", None), bad_answer


def test_lock_wait_proposes_nothing():
    facts = FACTS | {"blockers": [{"waiter_pid": 1, "blocker_pid": 2}]}
    decision = decide(answer(diagnosis="lock_wait", change_id=None), facts)
    assert (decision.status, decision.change_id) == ("completed", None)
