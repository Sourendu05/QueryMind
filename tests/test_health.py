"""Health numbers: measured or "unavailable", never guessed; and the limits that judge them."""

import pytest
from psycopg import OperationalError

from app import agents, health, watcher
from app.config import get_settings
from app.db import explain_failure, using
from app.policy import LIMITS, MIN_OPERATIONS, Diagnosis, decide, is_high
from tests.helpers import VIEWER, audit_lines, client
from tests.test_databases import others  # noqa: F401

EVERYWHERE = [name for name in health.UNITS if not name.startswith(("disk_", "cloudwatch_"))]
START = {"timing": "on", "reset": "monday", "reads": 100, "read_ms": 50.0,
         "writes": 10, "write_ms": 5.0}


@pytest.fixture(autouse=True)
def no_old_samples(monkeypatch):
    monkeypatch.setattr(health, "FIRST_SAMPLE_SECONDS", 0)
    health._samples.clear()
    health._results.clear()


def numbers(database: str = "shopdb") -> dict[str, dict]:
    reply = client.get(f"/databases/{database}/health", headers=VIEWER)
    assert reply.status_code == 200, reply.text
    return {row["name"]: row for row in reply.json()}


# --- every number is there, and reading them leaves no trace -----------------------------

def test_the_lab_shows_every_number_and_writes_no_audit_line():
    before = audit_lines()
    found = numbers()
    assert list(found) == EVERYWHERE
    for name in ("connections_in_use", "connections_percent", "connect_time", "storage_free"):
        assert found[name]["status"] == "ok" and found[name]["value"] > 0, found[name]
    for row in found.values():
        assert row["source"] and row["measured_at"]
        assert (row["value"] is None) == (row["status"] == "unavailable") == (
            row["value"] is None and bool(row["reason"]))
    assert "no standby" in found["replica_lag_seconds"]["reason"]
    assert audit_lines() == before
    assert client.get("/databases/shopdb/health").status_code == 401
    assert client.get("/databases/nowhere/health", headers=VIEWER).status_code == 404


def test_a_database_that_does_not_answer_has_reasons_not_zeros(others):  # noqa: F811
    for name, why in [("gone", "no answer"), ("half", "DB_HALF_PASSWORD")]:
        found = numbers(name)
        assert list(found) == EVERYWHERE
        assert found["connect_time"]["value"] is None and why in found["connect_time"]["reason"]
        assert found["read_latency"]["status"] == "unavailable"


def test_storage_is_unavailable_outside_our_docker_setup(others, monkeypatch):  # noqa: F811
    monkeypatch.setenv("DB_COPY_HOST", "db.example.com")
    with using("copy"):
        found = health.storage()
    assert [row.status for row in found] == ["unavailable"] * 2 and found[0].value is None


# --- latency -------------------------------------------------------------------------------

def test_latency_is_the_difference_between_two_samples():
    read, write = health.between(START, START | {"reads": 300, "read_ms": 150.0})
    assert (read.value, read.operations) == (0.5, 200)
    assert write.status == "unavailable" and "nothing to measure" in write.reason
    assert "average since the statistics began is 0.5 ms over 10 writes" in write.reason
    assert write.value is None


def test_a_statistics_reset_gives_no_latency():
    for after in [{"reads": 5, "read_ms": 1.0},                       # smaller totals
                  {"reads": 900, "read_ms": 900.0, "reset": "tuesday"}]:  # larger, but new
        read, _ = health.between(START, START | after)
        assert read.value is None and "reset" in read.reason


def test_two_reads_of_the_page_do_not_use_up_the_sample(monkeypatch):
    totals = iter([START, START | {"reads": 300, "read_ms": 150.0}])
    monkeypatch.setattr(health, "_one", lambda conn, sql: next(totals))

    class Connection:
        class info:
            server_version = 170000

    first = health.latency(Connection)
    assert first[0].value == 0.5 and health.latency(Connection) == first  # no third sample


def test_latency_needs_a_new_server_and_its_timing_setting(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(health, "IO_VERSION", 990000)
        assert "PostgreSQL 16" in numbers()["read_latency"]["reason"]
    monkeypatch.setattr(health, "IO_TOTALS", health.IO_TOTALS.replace(
        "current_setting('track_io_timing')", "'off'"))
    found = numbers()["write_latency"]
    assert found["value"] is None and "track_io_timing is off" in found["reason"]


# --- standby lag -----------------------------------------------------------------------------

def test_an_idle_standby_is_not_behind():
    # The primary did nothing for an hour. That is not an hour of lag.
    idle = {"receiving": True, "bytes_waiting": 0, "last_change_age": 3600.0}
    assert [row.value for row in health.lag_on_standby(idle)] == [0, 0]
    behind = health.lag_on_standby(idle | {"bytes_waiting": 5000, "last_change_age": 12.0})
    assert [row.value for row in behind] == [12.0, 5000]


def test_a_standby_that_receives_nothing_never_reports_zero():
    for row in [{"receiving": False, "bytes_waiting": 0, "last_change_age": 3600.0},
                {"receiving": True, "bytes_waiting": None, "last_change_age": None}]:
        assert [r.status for r in health.lag_on_standby(row)] == ["unavailable"] * 2


def test_the_primary_reports_the_standby_that_is_furthest_behind():
    rows = [{"replay_lag_seconds": 1.5, "bytes_behind": 10},
            {"replay_lag_seconds": None, "bytes_behind": 700}]
    assert [row.value for row in health.lag_on_primary(rows)] == [1.5, 700]
    seconds, behind = health.lag_on_primary([rows[1] | {"bytes_behind": 0}])
    assert seconds.value is None and behind.value == 0


# --- the limits, and what follows from them ----------------------------------------------------

def reading(name: str, value: float, **more) -> dict:
    return {"name": name, "status": "ok", "value": value, **more}


@pytest.mark.parametrize("name", LIMITS)
def test_every_limit_just_below_and_just_above(name):
    kind, limit = LIMITS[name]
    good, bad = (limit * 1.01, limit * 0.99) if kind == "min" else (limit * 0.99, limit * 1.01)
    assert not is_high(reading(name, good)) and is_high(reading(name, bad))
    assert is_high(reading(name, limit))
    assert not is_high(reading(name, bad) | {"status": "unavailable"})

    pressure = Diagnosis(diagnosis="resource_pressure", answer="x", evidence=["x"],
                         runbook_ids=["RB-009"])
    facts = {"runbooks": [{"doc_id": "RB-009"}], "question": "the server is slow"}
    fine = decide(pressure, facts | {"health": [reading(name, good)]})
    assert fine.status == "escalated"
    decision = decide(pressure, facts | {"health": [reading(name, bad)]})
    assert decision.status == "completed" and decision.proposal is None
    assert len(decision.next_steps) == 1 and "A person should" in decision.next_steps[0]
    # Not even when the model asks for a change.
    index = pressure.model_copy(update={"table": "orders", "columns": ["id"]})
    assert decide(index, facts | {"health": [reading(name, bad)]}).proposal is None


def test_one_slow_read_is_not_a_slow_disk():
    slow = reading("read_latency", 500, operations=MIN_OPERATIONS - 1)
    assert not is_high(slow) and is_high(slow | {"operations": MIN_OPERATIONS})


def test_the_watcher_opens_a_case_when_storage_runs_out(monkeypatch):
    class Disk:
        free, total = 1024**3, 100 * 1024**3

    monkeypatch.setattr(health.shutil, "disk_usage", lambda path: Disk)
    with watcher.connect("agent") as conn:  # left by an earlier run
        conn.execute("UPDATE cases SET signal = NULL WHERE signal LIKE 'health:%%'")
    watcher.check_once({})
    watcher.check_once({})
    found = [row for row in client.get("/cases", headers=VIEWER).json()
             if row["question"] == watcher.HEALTH["storage_free"]]
    recent = client.get(f"/cases/{found[0]['case_id']}", headers=VIEWER).json()
    assert recent["status"] == "completed" and recent["proposal"] is None
    assert any("1.0 GB" in step for step in recent["decision"]["next_steps"])
    assert any(row["name"] == "storage_free" and row["high"] for row in recent["health"])
    with watcher.connect("agent") as conn:
        assert conn.execute("SELECT count(*) FROM cases WHERE signal = %s",
                            (f"health:{watcher.HEALTH['storage_free']}",)).fetchone()[0] == 1  # free bytes and free percent are one problem


def test_a_case_shows_what_its_query_costs():
    result = agents.call_tool("get_top_queries")["data"]
    handle = next(row["handle"] for row in result if row["query_id"] == "Q1")
    cost = agents.cost_of(agents.call_tool("explain_query", {"handle": handle})["data"]["plan"])
    assert cost["planner_cost"] > 0 and cost["real_ms"] > 0 and cost["real_rows"] <= 20
    assert cost["blocks_from_disk"] + cost["blocks_from_memory"] > 0


# --- why a connection failed ----------------------------------------------------------------------

def test_a_failed_connection_is_explained_without_its_details(others, monkeypatch):  # noqa: F811
    from tests.test_databases import status

    monkeypatch.setenv("DB_COPY_PASSWORD", "wrong-password")
    monkeypatch.setenv("DB_PLAIN_HOST", "no-such-host")
    found = {name: status(name)["problem"] for name in ("copy", "plain", "gone")}
    assert "wrong login name or password" in found["copy"]
    assert "address was not found" in found["plain"] and "no answer" in found["gone"]
    assert "sp08_monitor" not in str(found) and "no-such-host" not in str(found)
    monkeypatch.setenv("DB_COPY_PASSWORD", get_settings().monitor_password.get_secret_value())
    monkeypatch.setenv("DB_COPY_SSLMODE", "verify-full")
    assert "certificate" in status("copy")["problem"]
    monkeypatch.setenv("DB_COPY_SSLMODE", "disable")
    monkeypatch.setenv("DB_COPY_DATABASE", "nowhere")
    assert "no database with this name" in status("copy")["problem"]
    assert explain_failure(OperationalError("hidden detail")) == (
        "cannot connect (OperationalError)")
