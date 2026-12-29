"""Other databases: status, choosing one, and that they are only ever read.

"copy" is shopdb seen as if it were a foreign database, so no second server is needed.
"""

import psycopg
import pytest
from langchain_core.messages import AIMessage

from app import agents, databases, demo, executor, llm
from app.audit import set_status
from app.config import get_other_databases, get_settings
from app.db import NotConfigured, connect, using
from tests.helpers import APPROVER, Q1_INDEX, VIEWER, audit_lines, client
from tests.test_dashboard import click, local_api, open_page, sign_in  # noqa: F401


@pytest.fixture
def others(monkeypatch):
    password = get_settings().monitor_password.get_secret_value()

    def add(name, **changes):
        values = {"host": "db", "database": "shopdb", "user": "sp08_monitor",
                  "password": password, "sslmode": "disable"} | changes
        for field, value in values.items():
            monkeypatch.setenv(f"DB_{name.upper()}_{field.upper()}", value)

    monkeypatch.setenv("OTHER_DATABASES", "copy, plain, gone, half")
    add("copy")
    add("plain", database="postgres")  # has no pg_stat_statements and no HypoPG
    add("gone", port="1")              # nothing listens there
    monkeypatch.setenv("DB_HALF_HOST", "db")


def status(name: str) -> dict:
    rows = client.get("/databases", headers=VIEWER).json()
    return next(row for row in rows if row["name"] == name)


def ask(database: str, question: str = "Finding a customer's orders is slow"):
    return client.post("/cases", json={"question": question, "database": database},
                       headers=VIEWER)


# --- status and settings -------------------------------------------------------

def test_each_database_reports_its_own_status(others):
    copy = status("copy")
    assert copy["connected"] and copy["mode"] == "watch" and not copy["can_change"] and not copy["sql_box"]
    assert "the connection is not encrypted" in copy["warnings"]
    plain = status("plain")
    assert plain["connected"] and not plain["query_statistics"] and not plain["index_dry_run"]
    gone = status("gone")
    assert not gone["connected"] and "OperationalError" in gone["problem"]
    half = status("half")
    assert "DB_HALF_PASSWORD" in half["problem"] and not half["connected"]


def test_wrong_settings_name_the_setting_but_never_its_value(monkeypatch):
    monkeypatch.setenv("OTHER_DATABASES", "x,Shop-1,shopdb")
    for field, value in [("HOST", "h"), ("DATABASE", "d"), ("USER", "u"),
                         ("PASSWORD", "hidden-value"), ("SSLMODE", "hidden-mode")]:
        monkeypatch.setenv(f"DB_X_{field}", value)
    found = get_other_databases()
    assert found["x"] == "check these settings in .env: DB_X_SSLMODE"
    assert "cannot be used" in found["shop-1"] and "cannot be used" in found["shopdb"]
    monkeypatch.setenv("DB_X_SSLMODE", "require")
    monkeypatch.setenv("DB_X_READER_USER", "u")  # may see too much for the SQL box
    assert "READER_USER must be a different login" in get_other_databases()["x"]


def test_encryption_with_a_checked_certificate_is_the_default(monkeypatch):
    monkeypatch.setenv("OTHER_DATABASES", "x")
    for field in ["HOST", "DATABASE", "USER", "PASSWORD"]:
        monkeypatch.setenv(f"DB_X_{field}", "v")
    assert get_other_databases()["x"].sslmode == "verify-full"


# --- only read -------------------------------------------------------------------

def test_another_database_cannot_be_written(others):
    with using("copy"):
        for role in ["change", "app"]:
            with pytest.raises(NotConfigured):
                connect(role)
        with connect("monitor", autocommit=True) as conn:
            for sql in ["CREATE TABLE x (a int)", "CREATE TEMP TABLE x AS SELECT 1"]:
                with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
                    conn.execute(sql)
            assert conn.execute("SHOW statement_timeout").fetchone()[0] == "5s"
    with connect("agent") as conn:  # and the app's own records stay where they are
        assert conn.info.dbname == "agentdb_test"


def model_that_proposes_an_index(monkeypatch) -> list:
    """A model that does everything right, so that only the rules can stop it."""
    planned = []

    def step(messages, tools, finish_only, deadline=None):
        calls = [message for message in messages if getattr(message, "tool_call_id", None)]
        index = {"table": "orders", "columns": ["customer_id", "created_at DESC", "id DESC"]}
        if not calls:
            return AIMessage("", tool_calls=[{"name": "get_top_queries", "args": {}, "id": "1"}])
        if len(calls) == 1:
            planned.append(next(row["handle"] for row in
                                agents.call_tool("get_top_queries", database="copy")["data"]
                                if "customer_id = ?" in row["query"]))
            return AIMessage("", tool_calls=[
                {"name": "try_index", "args": {"handle": planned[0]} | index, "id": "2"},
                {"name": "search_runbooks", "args": {"question": "query is slow"}, "id": "3"}])
        return AIMessage("", tool_calls=[{"name": "Diagnosis", "id": "4", "args": {
            "diagnosis": "slow_query", "answer": "It reads the whole table.",
            "evidence": ["the plan"], "runbook_ids": ["RB-001"],
            "query_handle": planned[0]} | index}])

    monkeypatch.setattr(llm, "next_step", step)
    return planned


def test_the_agent_diagnoses_another_database_but_offers_nothing(others, monkeypatch):
    model_that_proposes_an_index(monkeypatch)
    case = ask("copy").json()
    assert case["database"] == "copy" and case["diagnosis"]["diagnosis"] == "slow_query"
    assert case["status"] == "escalated" and case["proposal"] is None
    assert "only reads this database" in str(case["decision"]["reasons"])
    assert "CREATE INDEX CONCURRENTLY" in str(case["decision"]["next_steps"])
    # The query has the text of a test query, but outside the lab it is planned, never run.
    assert case["plan"] and all("rows" not in step for step in case["plan"])
    assert client.post(f"/cases/{case['case_id']}/approve", headers=APPROVER).status_code == 409
    assert not executor.index_exists(Q1_INDEX.name)

    tools = [line for line in audit_lines(case["case_id"]) if line["event"].startswith("tool:")]
    assert tools and all(line["detail"]["database"] == "copy" for line in tools)
    listed = client.get("/cases", params={"database": "copy"}, headers=VIEWER).json()
    assert listed[0]["case_id"] == case["case_id"]
    assert case["case_id"] not in str(client.get("/cases", params={"database": "shopdb"},
                                                 headers=VIEWER).json())


def test_a_missing_extension_is_unavailable_not_an_error(others):
    result = agents.call_tool("get_top_queries", database="plain")
    assert result["status"] == "unavailable" and "pg_stat_statements" in result["reason"]
    assert ask("plain").json()["status"] == "escalated"


def test_a_database_that_cannot_be_used_costs_no_model_call(others):
    before = len([line for line in audit_lines() if line["event"] == "model_call"])
    assert ask("nowhere").status_code == 404
    reply = ask("gone")
    assert reply.status_code == 503 and "gone" in reply.json()["detail"]
    assert len([line for line in audit_lines() if line["event"] == "model_call"]) == before


# --- an approval belongs to one database -------------------------------------------

def test_an_approval_for_one_database_is_refused_on_another():
    case_id = "test-two-databases"
    with connect("agent") as conn:  # left by an earlier run
        conn.execute("UPDATE approvals SET case_id = gen_random_uuid()::text WHERE case_id = %s",
                     (case_id,))
    proposal = {"table": "orders", "columns": list(Q1_INDEX.columns), "test_query": "Q1"}
    set_status(case_id, "awaiting_approval")
    executor.save_answer(case_id, "approved", Q1_INDEX, executor.sql_hash(Q1_INDEX))
    set_status(case_id, "executing")

    assert executor.sql_hash(Q1_INDEX) != executor.sql_hash(Q1_INDEX, "copy")
    assert not executor.claim(case_id, Q1_INDEX, "copy")
    refused = executor.execute(case_id, proposal, executor.sql_hash(Q1_INDEX, "copy"), "copy")
    assert not refused["executed"] and "only reads" in refused["reason"]
    assert executor.claim(case_id, Q1_INDEX)  # the right database still works


# --- the SQL box and the web page ---------------------------------------------------

def test_the_sql_box_needs_its_own_login(others, monkeypatch):
    def post(sql):
        return client.post("/sql", json={"sql": sql, "database": "copy"}, headers=VIEWER)

    assert post("SELECT 1").status_code == 409
    monkeypatch.setenv("DB_COPY_READER_USER", "sp08_reader")
    monkeypatch.setenv("DB_COPY_READER_PASSWORD",
                       get_settings().monitor_password.get_secret_value())
    assert post("SELECT count(*) FROM orders").json()["rows"] == [["1000000"]]
    assert audit_lines()[0]["detail"]["database"] == "copy"
    assert post("DROP TABLE orders").status_code == 403
    assert "5 seconds" in post("SELECT pg_sleep(9)").json()["detail"]


def test_choosing_a_database_on_the_page(others):
    page = click(sign_in("test-approver"), "Investigate")
    assert page.session_state.case_id
    choice = page.sidebar.selectbox[0]
    assert choice.value == "shopdb" and len(choice.options) == 3  # gone and half are missing
    page = choice.set_value("copy").run()
    assert "case_id" not in page.session_state
    assert "gone, half" in " ".join(text.value for text in page.sidebar.caption)

    page = open_page(page, "Demo controls")
    labels = [button.label for button in page.button]
    assert "Reset" not in labels and "Run SQL" not in labels  # it has no reader login
    page = open_page(page, "Databases")
    assert not page.exception and len(page.success) == 3 and len(page.error) == 2


def test_a_broken_connection_never_moves_the_question_to_another_database(others, monkeypatch):
    page = sign_in("test-approver")
    page = page.sidebar.selectbox[0].set_value("copy").run()
    page.text_area[0].input("Finding a customer's orders is slow")
    monkeypatch.setenv("DB_COPY_PORT", "1")
    del page.session_state["databases"]  # the remembered status is too old
    cases_before = client.get("/cases", headers=VIEWER).json()[:1]
    page = click(page, "Investigate")
    assert page.session_state.database == "copy" and "case_id" not in page.session_state
    assert "copy" in page.error[0].value
    assert client.get("/cases", headers=VIEWER).json()[:1] == cases_before


def test_the_watcher_and_demo_stay_on_the_lab(others):
    with using("copy"):
        with pytest.raises(NotConfigured):
            demo.reset()
    assert databases.names()[0] == "shopdb"
