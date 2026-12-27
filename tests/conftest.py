"""Shared setup: tests use their own database and the offline fake model."""

import os

# Set before the app is used, so no test touches the real records or calls Gemini.
os.environ["AGENT_DATABASE"] = "agentdb_test"
os.environ["LLM_PROVIDER"] = "fake"
os.environ["VIEWER_API_KEY"] = "test-viewer"
os.environ["APPROVER_API_KEY"] = "test-approver"

import pytest

from app import main, rag
from app.benchmark import run_benchmark
from app.executor import index_exists
from app.tables import create_tables


@pytest.fixture(scope="session", autouse=True)
def test_database():
    create_tables()
    rag.ingest()


@pytest.fixture(autouse=True)
def fresh_case_limit():
    main._recent_cases.clear()


@pytest.fixture
def slow_query():
    """A case needs the slow query in the statistics and no index yet."""
    if index_exists("CHG1"):
        pytest.skip("the index exists; call POST /demo/reset first")
    run_benchmark("Q1")
