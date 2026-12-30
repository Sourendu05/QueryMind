"""Approval rules, the pass rule and the index checks. Each test starts from a reset lab."""

import uuid

import pytest

from app import demo, executor, indexes
from app.audit import set_status
from app.db import connect
from tests.helpers import Q1_INDEX

HASH = executor.sql_hash(Q1_INDEX)
PROPOSAL = {"table": Q1_INDEX.table, "columns": list(Q1_INDEX.columns), "test_query": "Q1"}


def approved_case(proposed_hash=HASH):
    case_id = f"test-{uuid.uuid4()}"
    set_status(case_id, "awaiting_approval")  # a case is proposed before it is answered
    executor.save_answer(case_id, "approved", Q1_INDEX, proposed_hash)
    set_status(case_id, "executing")
    return case_id


def test_an_approval_is_used_once():
    case_id = approved_case()
    assert executor.claim(case_id, Q1_INDEX)
    assert not executor.claim(case_id, Q1_INDEX)
    with pytest.raises(executor.Conflict):
        executor.save_answer(case_id, "approved", Q1_INDEX, HASH)


def test_expired_changed_or_wrong_state_approvals_are_refused():
    expired = approved_case()
    with connect("agent") as conn:
        conn.execute("UPDATE approvals SET expires_at = now() - interval '1 second'"
                     " WHERE case_id = %s", (expired,))
    changed = approved_case(proposed_hash="not-the-real-hash")
    not_executing = approved_case()
    set_status(not_executing, "escalated")
    for case_id in (expired, changed, not_executing):
        assert not executor.claim(case_id, Q1_INDEX), case_id
    assert not executor.execute(changed, PROPOSAL, "not-the-real-hash")["executed"]


def test_passing_needs_the_same_results_and_20_percent():
    assert executor.judge(100, 80, True) == (True, 20.0, "")
    assert executor.judge(100, 80.1, True) == (False, 19.9, "less than 20% faster")
    assert executor.judge(100, 120, True)[0] is False
    assert executor.judge(100, 1, False) == (False, 99.0, "results differ")


def test_a_held_lock_stops_a_lab_fix_before_its_approval_is_used():
    demo.lock()
    case_id = approved_case()
    result = executor.execute(case_id, PROPOSAL, HASH)
    assert not result["executed"] and "waiting for a lock" in result["reason"]
    assert executor.claim(case_id, Q1_INDEX)  # still unused


def test_only_a_plain_index_counts_as_already_there():
    with connect("change", autocommit=True) as conn:  # demo_reset removes both again
        conn.execute("CREATE INDEX qm_idx_test_partial ON orders (customer_id)"
                     " WHERE status = 'new'")
        conn.execute("CREATE INDEX qm_idx_test_include ON orders (status) INCLUDE (customer_id)")
    assert indexes.database_problem(indexes.make_spec("orders", ["customer_id"])) is None
    assert indexes.database_problem(indexes.make_spec("orders", ["status", "customer_id"])) is None
    assert "already exists" in indexes.database_problem(indexes.make_spec("orders", ["status"]))
