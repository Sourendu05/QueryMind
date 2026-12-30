"""What several test files share: the API client, the two keys and a sample case."""

import time

from fastapi.testclient import TestClient

from app import indexes
from app.main import app
from app.queries import QUERIES

client = TestClient(app)
VIEWER = {"X-API-Key": "test-viewer"}
APPROVER = {"X-API-Key": "test-approver"}
QUESTION = "Finding a customer's orders is slow"
# The index that fixes the usual slow query.
Q1_INDEX = indexes.make_spec("orders", list(QUERIES["Q1"].known_index))


def new_case(question: str = QUESTION) -> dict:
    return client.post("/cases", json={"question": question}, headers=VIEWER).json()


def start(question: str = QUESTION) -> dict:
    """Open a case as the web page does: the answer comes before the work is done."""
    reply = client.post("/cases?wait=false", json={"question": question}, headers=VIEWER)
    assert reply.status_code == 200
    return reply.json()


def read(case_id: str) -> dict:
    reply = client.get(f"/cases/{case_id}", headers=VIEWER)
    assert reply.status_code == 200
    return reply.json()


def finished(case_id: str) -> dict:
    """Read the case until nothing works on it."""
    deadline = time.monotonic() + 60
    while (case := read(case_id))["working"]:
        assert time.monotonic() < deadline, "the case never finished"
        time.sleep(0.05)
    return case


def approve(case_id: str):
    return client.post(f"/cases/{case_id}/approve", headers=APPROVER)


def audit_lines(case_id: str | None = None) -> list[dict]:
    """The newest audit lines first, for one case or for all."""
    params = {"limit": 500}
    if case_id:
        params["case_id"] = case_id
    return client.get("/audit", params=params, headers=VIEWER).json()
