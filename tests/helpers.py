"""What several test files share: the API client, the two keys and a sample case."""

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


def approve(case_id: str):
    return client.post(f"/cases/{case_id}/approve", headers=APPROVER)


def audit_lines(case_id: str | None = None) -> list[dict]:
    """The newest audit lines first, for one case or for all."""
    params = {"limit": 500}
    if case_id:
        params["case_id"] = case_id
    return client.get("/audit", params=params, headers=VIEWER).json()
