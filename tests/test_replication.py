"""Replication status with a standby. Without one is tested in test_acceptance.py."""

from app import agents, mcp_server


def test_a_caught_up_standby_keeps_its_empty_lag_empty(monkeypatch):
    # PostgreSQL gives no seconds when there is nothing new to apply. None must stay None.
    row = {"application_name": "standby", "state": "streaming", "sync_state": "async",
           "replay_lag_seconds": None, "bytes_behind": 0}
    monkeypatch.setattr(mcp_server, "run_select", lambda sql: [row])
    result = agents.call_tool("get_replication_status")
    assert result["status"] == "ok" and result["data"] == [row]
