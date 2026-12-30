"""Shared setup: tests use their own database and the offline fake model."""

import os

# Set before the app is used, so no test touches the real records or calls Gemini.
os.environ["AGENT_DATABASE"] = "agentdb_test"
os.environ["LLM_PROVIDER"] = "fake"
os.environ["VIEWER_API_KEY"] = "test-viewer"
os.environ["APPROVER_API_KEY"] = "test-approver"
os.environ["OTHER_DATABASES"] = ""  # a test that needs another database adds it

import pytest

from app import demo, main, rag
from app.db import connect
from app.tables import create_tables


@pytest.fixture(scope="session", autouse=True)
def test_database():
    # Some tests prove what happens without a standby.
    with connect("monitor", autocommit=True) as conn:
        if conn.execute("SELECT count(*) FROM pg_stat_replication").fetchone()[0]:
            pytest.exit("A standby is connected. Stop it first: "
                        "docker compose --profile standby stop standby", returncode=1)
    create_tables()
    rag.ingest()
    yield
    demo.reset()  # leaves the lab ready for the next demonstration


@pytest.fixture(autouse=True)
def fresh_start():
    """Every test starts with no index, no lock, Q1 in the statistics, no case limit."""
    main._recent_cases.clear()
    main._recent_questions.clear()
    demo.reset()
    yield
    demo.release()
