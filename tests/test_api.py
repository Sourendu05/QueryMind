"""Access rules, limits and startup of the web API."""

import uuid

import psycopg
import pytest

from app import cases, demo, main
from app.audit import audit
from app.config import get_settings
from app.db import connect
from tests.helpers import Q1_INDEX, VIEWER, audit_lines, client


def test_only_the_right_key_gets_in():
    assert client.get("/audit").status_code == 401
    assert client.get("/audit", headers={"X-API-Key": "nope"}).status_code == 401
    assert client.get("/audit", headers=VIEWER).status_code == 200
    for path in ["/cases/x/approve", "/cases/x/reject", "/demo/reset", "/demo/lock"]:
        assert client.post(path, headers=VIEWER).status_code == 403, path


def test_me_and_database():
    assert client.get("/me", headers=VIEWER).json() == {"role": "viewer"}
    assert client.get("/me").status_code == 401
    facts = client.get("/database", headers=VIEWER).json()
    assert facts["index_usage"]["status"] == "ok"
    assert facts["top_queries"]["status"] == "ok"


def test_status_of_the_lab_and_its_logins(monkeypatch):
    lab = client.get("/databases", headers=VIEWER).json()[0]
    assert lab["name"] == "shopdb" and lab["connected"] and lab["connections_used"] > 0
    assert lab["query_statistics"] and lab["index_dry_run"] and lab["mode"] == "ask"
    logins = client.get("/databases/logins", headers=VIEWER).json()
    assert len(logins) == 5 and all(row["connected"] for row in logins)
    monkeypatch.setenv("DB_PORT", "1")  # nothing listens there
    lab = client.get("/databases", headers=VIEWER).json()[0]
    assert not lab["connected"] and "OperationalError" in lab["problem"]
    logins = client.get("/databases/logins", headers=VIEWER).json()
    assert logins[0]["error"] == "OperationalError"


@pytest.mark.parametrize("bad", ["\\u0000", "\\ud800"])  # NUL, and half a character pair
def test_text_the_database_cannot_store_is_still_handled(bad):
    def post(path, body):  # sent as raw JSON: Python cannot encode the half pair itself
        headers = VIEWER | {"Content-Type": "application/json"}
        return client.post(path, content=body.replace("BAD", bad), headers=headers)

    allowed = Q1_INDEX.sql
    reply = client.post("/changes/request", json={"sql": allowed}, headers=VIEWER)
    assert reply.status_code == 200 and reply.json()["executed"] is False
    for path, sql, event in [("/changes/request", "DROP TABLE orders", "change_request:rejected"),
                             ("/changes/request", allowed, "change_request:rejected"),
                             ("/sql", "DROP TABLE orders", "sql:refused")]:
        reply = post(path, '{"sql": "' + sql + 'BAD"}')
        assert reply.status_code == 403, (path, sql)
        assert audit_lines()[0]["event"] == event
    assert post("/cases", '{"question": "slow BAD query"}').status_code == 200


def test_too_many_new_cases_are_refused(monkeypatch):
    saved = cases.open_case("slow")  # a real case, without the investigation
    monkeypatch.setattr(cases, "start_case", lambda question, **options: saved)
    codes = [client.post("/cases", json={"question": "slow"}, headers=VIEWER).status_code
             for _ in range(11)]
    assert codes == [200] * 10 + [429]


def test_an_unpriced_model_call_makes_the_cost_unknown():
    audit(f"test-{uuid.uuid4()}", "model_call",
          {"input_tokens": 1, "output_tokens": 1, "cost_usd": None})
    model = client.get("/metrics", headers=VIEWER).json()["model"]
    assert model["estimated_cost_usd"] is None


def test_startup_waits_for_a_database_that_is_still_starting(monkeypatch):
    tries = []

    def starting_database():
        tries.append(1)
        if len(tries) < 3:
            raise psycopg.OperationalError("still starting")

    monkeypatch.setattr(main, "create_tables", starting_database)
    monkeypatch.setattr(cases, "recover_unfinished_cases", lambda: 0)
    monkeypatch.setattr(main.time, "sleep", lambda seconds: None)
    main.prepare_database()
    assert len(tries) == 3


def test_lock_demo_gives_up_when_the_row_is_already_locked():
    with connect("app") as other:
        other.execute(demo.SQL)
        with pytest.raises(demo.DemoBusy):
            demo.lock()
        other.rollback()
    assert demo.release() == {"released": False}


def test_an_empty_setting_uses_the_default(monkeypatch):
    monkeypatch.setenv("WATCHER", "")
    assert get_settings().watcher is False
