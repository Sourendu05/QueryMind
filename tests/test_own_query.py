"""The case's own test query: built from the model's form, or pasted by a person."""

import json

import psycopg
import pytest

from app import agents, ask, cases, executor, llm, modes, running, testquery
from app.db import connect, using
from app.redact import freeze_time
from app.executor import judge
from tests.helpers import APPROVER, VIEWER, approve, audit_lines, client
from tests.test_automation import changeable  # noqa: F401
from tests.test_databases import others  # noqa: F401

SLOW = "SELECT id, total_amount FROM orders WHERE total_amount = 123.45 ORDER BY id"


def new(question: str, sql: str | None = None, database: str = "shopdb", key=VIEWER):
    return client.post("/cases", json={"question": question, "database": database, "sql": sql},
                       headers=key)


@pytest.fixture
def case_id():
    """An open case with two hidden values, for calling one tool."""
    start = cases.open_case("Orders of customer 4242 from 'Pune West' take 20 seconds")
    with running.working(start["case_id"]):
        yield start["case_id"]


def build(case_id: str, **form) -> dict:
    return agents.call_tool("make_test_query", {"form": {"table": "orders"} | form}, case_id)


# --- the whole way in the lab ----------------------------------------------------------

def test_a_query_that_was_never_recorded_is_built_measured_and_fixed():
    case = new("Finding orders with a total of 123.45 is slow").json()
    assert case["status"] == "awaiting_approval", case["decision"]
    assert case["proposal"]["handle"] == "own" and case["proposal"]["columns"] == ["total_amount"]
    assert case["execution_ms"] > 0 and "total_amount" in case["own_query"]
    done = approve(case["case_id"]).json()
    assert done["status"] == "completed", done["execution"]
    assert done["execution"]["same_results"] and done["execution"]["improvement_percent"] >= 20
    assert 3 <= done["execution"]["before"]["runs"] <= 15


def test_the_person_sees_which_values_the_test_query_left_out():
    case = new("Orders with a total of 123.45 take 20 seconds").json()
    assert case["assumed"] == ["[value2] of the question is not part of the test query"]
    assert "[value2]" in client.get(f"/cases/{case['case_id']}/report", headers=VIEWER).text


def test_a_query_an_index_cannot_help_gets_an_answer_but_no_index():
    case = new("Counting orders per status in the last 300 days is slow").json()
    assert case["diagnosis"]["query_handle"] == "own" and case["execution_ms"] > 0
    assert case["proposal"] is None and "no index is proposed" in str(case["decision"]["reasons"])


def test_a_pasted_query_is_measured_and_fixed():
    case = new("this is slow", SLOW + "; -- why?").json()  # a vague question is enough here
    assert case["status"] == "awaiting_approval", case["decision"]
    done = approve(case["case_id"]).json()
    assert done["status"] == "completed" and done["execution"]["same_results"]


# --- the values stay private --------------------------------------------------------------

def test_no_value_reaches_the_model_the_log_the_page_or_the_saved_workflow(monkeypatch):
    seen = []
    step = llm._fake_step
    monkeypatch.setattr(llm, "_fake_step", lambda messages, finish: (
        seen.append(str(messages)), step(messages, finish))[1])
    pasted = "SELECT id FROM orders WHERE total_amount = 98765.43 AND status <> 'zebra77' ORDER BY id"
    for question, sql in [("Orders with a total of 98765.43 are slow for 'zebra77'", None),
                          ("Slow for 'zebra77'", pasted)]:
        case = new(question, sql).json()
        case_id = case["case_id"]
        assert case["own_query"], case["trace"]
        approve(case_id)
        report = client.get(f"/cases/{case_id}/report", headers=VIEWER).text
        with connect("agent") as conn:
            saved = str(conn.execute("SELECT c::text, encode(b.blob, 'escape') FROM checkpoints c"
                                     " LEFT JOIN checkpoint_blobs b USING (thread_id)"
                                     " WHERE c.thread_id = %s", (case_id,)).fetchall())
            writes = str(conn.execute("SELECT encode(blob, 'escape') FROM checkpoint_writes"
                                      " WHERE thread_id = %s", (case_id,)).fetchall())
        everywhere = [str(client.get(f"/cases/{case_id}", headers=VIEWER).json()), report,
                      str(audit_lines(case_id)), saved, writes, *seen]
        for text in everywhere:
            assert "98765" not in text and "zebra77" not in text
        assert testquery.load(case_id)["question"] == question
        client.post("/cases/delete", json={"case_ids": [case_id]}, headers=APPROVER)
        assert testquery.load(case_id) == {}


def test_a_refused_form_tells_the_model_no_value(case_id):
    for form in [{"filters": [{"column": "total_amount", "operator": "=", "value": "[value2]"}]},
                 {"filters": [{"column": "created_at", "operator": ">", "value": "[value2]"}]}]:
        result = build(case_id, **form)
        assert result["status"] == "rejected"
        assert "Pune" not in result["reason"] and "4242" not in result["reason"]


# --- what the form may do -------------------------------------------------------------------

def test_the_form_becomes_the_query_an_application_would_send(case_id):
    result = build(case_id, filters=[
        {"column": "orders.customer_id", "operator": "=", "value": "[value1]"}])
    assert result["status"] == "ok" and result["data"]["measured"]
    assert result["data"]["values_not_used"] == ["[value2]", "[value3]"]
    query = testquery.load(case_id)["sql"]
    assert query.endswith('"customer_id" = 4242') and "LIMIT" not in query


def test_code_picks_a_sample_value_and_keeps_it(case_id):
    result = build(case_id, table="customers", filters=[
        {"column": "name", "operator": "=", "value": "[sample]"}])
    assert result["status"] == "ok"
    assert "lower(" not in result["data"]["query"]  # or an index could never help
    assert "Customer " in testquery.load(case_id)["sql"] and "Customer " not in str(result)
    dates = build(case_id, filters=[{"column": "created_at", "operator": "=", "value": "[sample]"}])
    assert dates["status"] == "ok"


def test_wrong_forms_are_refused(case_id):
    for form in [{"table": "pg_shadow"}, {"table": "orders; DROP TABLE orders"},
                 {"columns": ["password"]},
                 {"filters": [{"column": "customer_id", "operator": "=", "value": "[value9]"}]},
                 {"filters": [{"column": "customer_id", "operator": "=", "value": "1 OR true"}]},
                 {"filters": [{"column": "id", "operator": ">", "value": "[sample]"}]}]:
        assert build(case_id, **form)["status"] == "rejected", form
    assert testquery.load(case_id)["sql"] is None
    assert agents.call_tool("explain_query", {"handle": "own"}, case_id)["status"] == "rejected"
    # Without a case there is nothing to test.
    assert agents.call_tool("explain_query", {"handle": "own"})["status"] == "rejected"


def test_the_model_cannot_replace_a_pasted_query():
    start = cases.open_case("slow", typed_sql="SELECT 1")
    with running.working(start["case_id"]):
        assert "pasted" in build(start["case_id"])["reason"]
        testquery.keep(start["case_id"], "SELECT 2")
    assert testquery.load(start["case_id"])["sql"] == "SELECT 1"


def test_a_condition_that_is_not_in_the_question_is_shown():
    start = cases.open_case("New orders are slow")
    with running.working(start["case_id"]):
        result = build(start["case_id"], filters=[
            {"column": "customer_id", "operator": "=", "value": "0"},
            {"column": "status", "operator": "=", "value": "x' OR 'a'='a"}])
    assert result["data"]["assumed"] == ["customer_id = 0", "status = x' OR 'a'='a"]
    # It can only ever be a value, never SQL.
    assert testquery.load(start["case_id"])["sql"].endswith("\"status\" = 'x'' OR ''a''=''a'")


# --- pasted queries ----------------------------------------------------------------------------

def test_a_pasted_query_is_checked_before_a_model_call_is_paid_for():
    before = len(client.get("/cases", params={"limit": 500}, headers=VIEWER).json())
    for wrong, code in [("DROP TABLE orders", 403), ("SELECT 1; DROP TABLE orders", 403),
                        ("DELETE FROM orders", 403), ("SELECT nothing FROM orders", 400),
                        ("SELECT * FROM orders WHERE id = $1", 400),
                        ("WITH x AS (DELETE FROM orders RETURNING id) SELECT * FROM x", 403),
                        ("SELECT * FROM pg_authid", 403)]:
        assert new("this is slow", wrong).status_code == code, wrong
    assert len(client.get("/cases", params={"limit": 500}, headers=VIEWER).json()) == before


def test_queries_that_cannot_prove_anything_are_only_advice():
    for query, why in [(SLOW.replace(" ORDER BY id", " LIMIT 5"), "without sorting"),
                       (SLOW.replace("ORDER BY id", "ORDER BY random()"), "different results"),
                       (SLOW.replace("ORDER BY", "AND created_at < LOCALTIMESTAMP ORDER BY"),
                        "different results"),
                       (SLOW.replace("ORDER BY", "AND pg_sleep(6) IS NOT NULL ORDER BY"),
                        "longer than 5 seconds")]:
        case = new("this is slow", query).json()
        assert case["status"] == "escalated" and case["proposal"] is None
        assert why in str(case["decision"]["reasons"]), case["decision"]


def test_now_is_one_fixed_moment():
    with connect("reader") as conn:
        moment = conn.execute("SELECT now()").fetchone()[0]
    fixed = f"'{moment.isoformat()}'::timestamptz"
    assert freeze_time("SELECT NOW ( ), 'now()', CURRENT_TIMESTAMP -- now()", moment) == (
        f"SELECT {fixed}, 'now()', {fixed}")
    assert freeze_time('SELECT t.now(), "now", now FROM t', moment) == (
        'SELECT t.now(), "now", now FROM t')
    first = testquery.prepare("SELECT count(*) FROM orders WHERE created_at > now() - interval '9 days'")
    assert "now" not in first


def test_a_large_result_stays_in_the_database():
    start = cases.open_case("slow", typed_sql="SELECT * FROM orders WHERE id <= 300000")
    result = testquery.measure(start["case_id"])
    assert result.row_count == 300000 and result.result_hash


def test_a_query_cannot_lift_its_limits():
    start = cases.open_case("slow", typed_sql="SELECT set_config('statement_timeout', '0', false)")
    testquery.measure(start["case_id"])
    with testquery.connection() as conn:
        conn.execute("SELECT set_config('statement_timeout', '0', false)")
        conn.rollback()
        assert conn.execute("SHOW statement_timeout").fetchone()[0] == "5s"
        with pytest.raises(psycopg.Error):
            conn.execute("SELECT 1; SELECT 2", prepare=True)


def test_faster_is_rounded_down():
    assert judge(43.789, 0.014, True) == (True, 99.9, "")
    assert judge(100, 79.99, True)[0] and not judge(100, 80.1, True)[0]


# --- other databases ------------------------------------------------------------------------------

@pytest.fixture
def copy(changeable, monkeypatch):  # noqa: F811
    from app.config import get_settings
    monkeypatch.setenv("DB_COPY_READER_USER", "sp08_reader")
    monkeypatch.setenv("DB_COPY_READER_PASSWORD",
                       get_settings().monitor_password.get_secret_value())
    with connect("agent") as conn:
        conn.execute("UPDATE modes SET test_queries = false")


def allow(allowed: bool, key=APPROVER, name: str = "copy"):
    return client.put(f"/databases/{name}/test-queries", json={"allowed": allowed}, headers=key)


def test_only_the_approver_allows_test_queries_and_a_mode_change_keeps_that(copy):
    assert modes.get("shopdb")["test_queries"] and not modes.get("copy")["test_queries"]
    assert allow(True, VIEWER).status_code == 403
    assert allow(True, name="shopdb").status_code == 409
    assert allow(True, name="plain").status_code == 409  # has no login for reading its data
    assert allow(True).json()["test_queries"]
    assert modes.set_mode("copy", "ask")["test_queries"]
    assert audit_lines()[1]["event"] == "test_queries:on"


def test_switched_off_the_query_is_only_planned(copy):
    modes.set_mode("copy", "ask")
    case = new("this is slow", SLOW, "copy").json()
    assert case["plan"] and case["execution_ms"] is None
    assert case["proposal"] is None and "switched off" in str(case["decision"]["reasons"])
    assert "CREATE INDEX CONCURRENTLY" in str(case["decision"]["next_steps"])


def test_switched_on_the_fix_is_proved_at_once(copy):
    modes.set_mode("copy", "ask")
    allow(True)
    case = new("this is slow", SLOW, "copy").json()
    assert case["status"] == "awaiting_approval", case["decision"]
    done = approve(case["case_id"]).json()  # no waiting for the application's own runs
    assert done["status"] == "completed", done["execution"]
    assert done["execution"]["improvement_percent"] >= 20


def test_auto_leaves_a_fix_proved_by_the_agents_own_query_to_a_person(copy):
    modes.set_mode("copy", "auto", ["create_index"], 3, 1)
    allow(True)
    for question, query in [("this is slow", SLOW), ("Orders with a total of 123.45 are slow", None)]:
        case = new(question, query, "copy", APPROVER).json()
        assert case["proposal"]["handle"] == "own" and case["status"] == "awaiting_approval"
    with using("copy"):
        assert not executor.index_exists("qm_idx_orders_total_amount")


def test_switched_off_after_the_proposal_nothing_runs(copy):
    modes.set_mode("copy", "ask")
    allow(True)
    case = new("this is slow", SLOW, "copy").json()
    allow(False)
    done = approve(case["case_id"]).json()
    assert done["status"] == "escalated" and "switched off" in done["execution"]["reason"]
    with using("copy"):
        assert not executor.index_exists("qm_idx_orders_total_amount")


# --- more to look at -----------------------------------------------------------------------------------

def test_tables_activity_and_memory():
    tables = agents.call_tool("describe_tables")["data"]
    assert set(tables["tables"]) == {"customers", "orders"} and tables["links"]
    one = agents.call_tool("describe_tables", {"tables": ["orders", "nothing"]})["data"]
    assert set(one["tables"]) == {"orders"}
    assert agents.call_tool("describe_tables", {"tables": ["pg_authid"]})["status"] == "rejected"
    activity = agents.call_tool("get_activity")
    assert activity["status"] == "ok" and set(activity["data"]) == {"long_transactions", "waits"}
    memory = agents.call_tool("get_memory_use")
    assert memory["status"] == "ok" and "shared_buffers" in json.dumps(memory["data"])


def test_ask_your_data_still_ignores_capitals_and_limits_rows():
    question = "Orders with status new"
    form = ask.DataQuestion(result="query", table="orders", filters=[
        ask.Filter(column="status", operator="=", value="new")])
    with connect("reader") as conn:
        query, _, _ = ask.Builder(form, ask.read_schema(conn), question, []).build()
        text = query.as_string(conn)
    assert "lower(" in text and text.endswith("LIMIT 101")  # one more than shown
