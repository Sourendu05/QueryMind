"""Access rules and limits of the web API."""

import uuid

import pytest
from fastapi.testclient import TestClient

from app import cases, demo
from app.audit import audit
from app.db import connect
from app.main import app

client = TestClient(app)
VIEWER = {"X-API-Key": "test-viewer"}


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


def test_database_health_checks_every_login(monkeypatch):
    body = client.get("/database/health", headers=VIEWER).json()
    assert body["healthy"] and len(body["logins"]) == 5 and body["connections"]["used"] > 0
    monkeypatch.setenv("DB_PORT", "1")  # nothing listens there
    body = client.get("/database/health", headers=VIEWER).json()
    assert not body["healthy"] and body["logins"][0]["error"] == "OperationalError"


def test_too_many_new_cases_are_refused(monkeypatch):
    monkeypatch.setattr(cases, "start_case", lambda question: {})
    codes = [client.post("/cases", json={"question": "slow"}, headers=VIEWER).status_code
             for _ in range(11)]
    assert codes == [200] * 10 + [429]


def test_an_unpriced_model_call_makes_the_cost_unknown():
    audit(f"test-{uuid.uuid4()}", "model_call",
          {"input_tokens": 1, "output_tokens": 1, "cost_usd": None})
    model = client.get("/metrics", headers=VIEWER).json()["model"]
    assert model["estimated_cost_usd"] is None


def test_lock_demo_gives_up_when_the_row_is_already_locked():
    with connect("app") as other:
        other.execute(demo.SQL)
        with pytest.raises(demo.DemoBusy):
            demo.lock()
        other.rollback()
    assert demo.release() == {"released": False}
