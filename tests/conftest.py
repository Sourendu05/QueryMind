"""Shared setup: tests use their own database and the offline fake model."""

import os

# Set before the app is used, so no test touches the real records or calls Gemini.
os.environ["AGENT_DATABASE"] = "agentdb_test"
os.environ["LLM_PROVIDER"] = "fake"
os.environ["VIEWER_API_KEY"] = "test-viewer"
os.environ["APPROVER_API_KEY"] = "test-approver"

import pytest

from app import demo, main, rag
from app.tables import create_tables


@pytest.fixture(scope="session", autouse=True)
def test_database():
    create_tables()
    rag.ingest()


@pytest.fixture(autouse=True)
def fresh_case_limit():
    main._recent_cases.clear()


@pytest.fixture(autouse=True)
def fresh_database():
    """Every test starts with no index, no lock, and Q1 in the statistics."""
    demo.reset()
    yield
    demo.release()


@pytest.fixture(scope="session", autouse=True)
def reset_when_done():
    yield
    demo.reset()  # leaves the lab ready for the next demonstration
