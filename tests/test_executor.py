"""Approval rules and the pass rule. Needs the database; changes nothing in shopdb."""

import uuid

import pytest

from app import executor
from app.audit import set_status
from app.db import connect


def approved_case(proposed_hash=None):
    case_id = f"test-{uuid.uuid4()}"
    set_status(case_id, "awaiting_approval")  # a case is proposed before it is answered
    executor.save_answer(case_id, "approved", "CHG1", proposed_hash or executor.sql_hash("CHG1"))
    set_status(case_id, "executing")
    return case_id


def test_an_approval_is_used_once():
    case_id = approved_case()
    assert executor.claim(case_id, "CHG1")
    assert not executor.claim(case_id, "CHG1")
    with pytest.raises(executor.Conflict):
        executor.save_answer(case_id, "approved", "CHG1", executor.sql_hash("CHG1"))


def test_expired_changed_or_wrong_state_approvals_are_refused():
    expired = approved_case()
    with connect("agent") as conn:
        conn.execute("UPDATE approvals SET expires_at = now() - interval '1 second'"
                     " WHERE case_id = %s", (expired,))
    changed = approved_case(proposed_hash="not-the-real-hash")
    not_executing = approved_case()
    set_status(not_executing, "escalated")
    for case_id in (expired, changed, not_executing):
        assert not executor.claim(case_id, "CHG1"), case_id
    assert not executor.execute(changed, "CHG1", "not-the-real-hash")["executed"]


def test_passing_needs_the_same_results_and_20_percent():
    assert executor.judge(100, 80, True) == (True, 20.0, "")
    assert executor.judge(100, 80.1, True) == (False, 19.9, "less than 20% faster")
    assert executor.judge(100, 120, True)[0] is False
    assert executor.judge(100, 1, False) == (False, 99.0, "results differ")
