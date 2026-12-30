from app.policy import Diagnosis, decide

DRY_RUN = {"index_used": True, "cheaper_percent": 99.0, "cost_before": 100.0,
           "cost_after": 1.0}
FACTS = {"question": "Finding a customer's orders is slow", "query_stats": [{"query_id": "Q1"}], "plan": [{"node": "Parallel Seq Scan"}],
         "blockers": [], "runbooks": [{"doc_id": "RB-001"}], "dry_run": DRY_RUN}


def answer(**changes):
    values = {"diagnosis": "slow_query", "answer": "x", "evidence": ["seq scan"],
              "runbook_ids": ["RB-001"], "table": "orders", "columns": ["customer_id"]}
    return Diagnosis(**(values | changes))


def no_change(**changes):
    return answer(table=None, columns=[], **changes)


def test_good_slow_query_waits_for_a_human():
    decision = decide(answer(), FACTS)
    assert decision.status == "awaiting_approval"
    assert decision.proposal.columns == ["customer_id"] and decision.proposal.test_query == "Q1"


def test_bad_answers_escalate_without_a_change():
    for bad_answer, facts in [
        (answer(runbook_ids=[]), FACTS),
        (answer(runbook_ids=["RB-999"]), FACTS),
        (answer(columns=["id); DROP TABLE orders"]), FACTS),
        (answer(table="audit_log"), FACTS),
        (answer(columns=["a", "b", "c", "d"]), FACTS),
        (answer(diagnosis="unknown"), FACTS),
        (no_change(), FACTS),
        (answer(), FACTS | {"query_stats": []}),
        (answer(), FACTS | {"missing": ["explain_query: failed"]}),
        (answer(), FACTS | {"blockers": [{"waiter_pid": 1, "blocker_pid": 2}]}),
        (answer(), FACTS | {"dry_run_problem": "an index with these columns already exists"}),
        (answer(), FACTS | {"dry_run": None}),
        (answer(), FACTS | {"dry_run": DRY_RUN | {"index_used": False}}),
        (answer(), FACTS | {"dry_run": DRY_RUN | {"cheaper_percent": 10.0}}),
    ]:
        decision = decide(bad_answer, facts)
        assert (decision.status, decision.proposal) == ("escalated", None), bad_answer


def test_no_index_is_offered_for_a_table_that_needs_maintenance_first():
    dead = {"tables": [{"table": "orders", "dead_rows": 500, "estimated_rows": 1000}]}
    decision = decide(answer(), FACTS | dead)
    assert decision.status == "escalated" and decision.proposal is None
    assert any("VACUUM ANALYZE orders" in step for step in decision.next_steps)
    other = {"tables": [{"table": "customers", "dead_rows": 500, "estimated_rows": 1000}]}
    assert decide(answer(), FACTS | other).status == "awaiting_approval"


def test_an_index_no_test_query_can_measure_is_only_advice():
    decision = decide(answer(), FACTS | {"query_stats": [{"query_id": None}]})
    assert decision.status == "escalated" and decision.proposal is None
    assert any("CREATE INDEX" in step for step in decision.next_steps)


def test_lock_wait_proposes_nothing_and_says_what_a_person_can_do():
    facts = FACTS | {"blockers": [{"waiter_pid": 1, "blocker_pid": 2,
                                   "blocker_open_seconds": 40}]}
    decision = decide(no_change(diagnosis="lock_wait"), facts)
    assert (decision.status, decision.proposal) == ("completed", None)
    assert "session 2" in decision.next_steps[0] and "40s" in decision.next_steps[0]


def test_pressure_and_old_statistics_need_facts_that_show_them():
    pressure = no_change(diagnosis="resource_pressure")
    busy = {"connections": {"in_use": 85, "max_connections": 100}}
    quiet = {"connections": {"in_use": 5, "max_connections": 100}}
    assert decide(pressure, FACTS | busy).status == "completed"
    assert decide(pressure, FACTS | quiet).status == "escalated"

    stale = no_change(diagnosis="stale_statistics")
    dead = {"tables": [{"table": "orders", "dead_rows": 500, "estimated_rows": 1000}]}
    changed = {"tables": [{"table": "orders", "changed_since_analyze": 500,
                           "estimated_rows": 1000}]}
    assert "VACUUM ANALYZE orders" in decide(stale, FACTS | dead).next_steps[0]
    assert "ANALYZE orders" in decide(stale, FACTS | changed).next_steps[0]
    assert decide(stale, FACTS).status == "escalated"


def test_not_a_database_problem_needs_no_runbook_and_changes_nothing():
    decision = decide(no_change(diagnosis="not_a_database_problem", runbook_ids=[]), FACTS)
    assert decision.status == "escalated" and decision.proposal is None
    assert "no runbook citation" not in decision.reasons


def test_a_measured_disk_is_not_blamed():
    answer = no_change(diagnosis="not_a_database_problem", runbook_ids=[])
    measured = [{"name": "storage_free", "status": "ok", "value": 9e11, "high": False}]
    assert "(CPU, memory)" in decide(answer, FACTS | {"health": measured}).reasons[0]
    assert "(disk, CPU, memory)" in decide(answer, FACTS).reasons[0]


def test_a_vague_question_gets_no_index():
    for question in ["Something is wrong", "The app is slow", "It takes forever, please help"]:
        decision = decide(answer(), FACTS | {"question": question})
        assert (decision.status, decision.proposal) == ("escalated", None), question
    for question in ["The daily sales screen takes forever",
                     "Looking up a customer by name takes too long",
                     "The query for one day's totals is slow (query handle s1f2)"]:
        assert decide(answer(), FACTS | {"question": question}).proposal, question


def test_an_old_transaction_is_proof_of_pressure():
    old = {"activity": {"long_transactions": [{"pid": 7, "open_seconds": 400.0}]}}
    pressure = no_change(diagnosis="resource_pressure")
    assert decide(pressure, FACTS).status == "escalated"
    decision = decide(pressure, FACTS | old)
    assert decision.status == "completed" and "Session 7" in str(decision.next_steps)
    young = {"activity": {"long_transactions": [{"pid": 7, "open_seconds": 90.0}]}}
    assert decide(pressure, FACTS | young).status == "escalated"


def test_only_the_session_at_the_front_of_a_queue_is_named():
    queue = [{"waiter_pid": 7, "blocker_pid": 8}, {"waiter_pid": 8, "blocker_pid": 9},
             {"waiter_pid": 6, "blocker_pid": 9}]
    steps = decide(no_change(diagnosis="lock_wait"), FACTS | {"blockers": queue}).next_steps
    assert len(steps) == 1 and "session 9" in steps[0]
