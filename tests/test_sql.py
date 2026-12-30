"""The SQL box: reading works, everything else is refused. Changes nothing."""

import time

import psycopg
import pytest

from app.console import run_select_typed
from app.db import connect
from tests.helpers import VIEWER, client


def post(sql):
    return client.post("/sql", json={"sql": sql}, headers=VIEWER)


def test_selects_show_rows_and_are_capped():
    for sql in ["SELECT name FROM customers WHERE name LIKE '%r 1%' LIMIT 2;",
                "WITH a AS (SELECT 1 AS x) SELECT x, x FROM a",
                "SELECT*FROM customers LIMIT 1", "SELECT(1)", "(SELECT 1)"]:
        assert post(sql).status_code == 200, sql
    body = post("SELECT * FROM orders").json()
    assert len(body["rows"]) == 100 and body["more"]


def test_large_results_are_cut_off_by_size():
    body = post("SELECT repeat('x', 400000) FROM generate_series(1, 50)").json()
    assert len(body["rows"]) == 2 and body["more"]
    body = post("SELECT repeat('x', 30000000)").json()
    assert body["rows"] == [] and body["more"]


def test_dangerous_sql_is_refused():
    for sql in ["DROP TABLE orders", "DELETE FROM orders", "UPDATE orders SET status = 'x'",
                "/* x */ DROP TABLE orders", "SELECT 1; DROP TABLE orders",
                "(DELETE FROM orders)",
                "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d",
                "SELECT demo_reset()"]:
        assert post(sql).status_code == 403, sql
    assert post("SELECT * INTO copy FROM orders").status_code == 400


def test_slow_queries_are_stopped():
    # One slow statement, then many rows that are each quick enough on their own.
    for sql in ["SELECT pg_sleep(10)", "SELECT pg_sleep(0.7) FROM generate_series(1, 50)"]:
        reply = post(sql)
        assert reply.status_code == 400 and "5 seconds" in reply.json()["detail"], sql


def test_a_value_that_cannot_be_read_is_not_called_a_network_problem():
    reply = post("SELECT 'infinity'::timestamp")
    assert reply.status_code == 400
    assert reply.json()["detail"].startswith("the database could not run it")


def test_a_fourth_query_at_once_is_told_the_box_is_busy():
    held = [connect("reader") for _ in range(3)]  # the login allows three
    try:
        reply = post("SELECT 1")
    finally:
        for conn in held:
            conn.close()
    assert reply.status_code == 503 and "busy" in reply.json()["detail"]


def test_the_database_refuses_even_without_the_python_check():
    for sql in ["DROP TABLE orders", "SELECT 1; COMMIT; DROP TABLE orders"]:
        with pytest.raises(psycopg.Error):
            run_select_typed(sql)


def test_other_sessions_and_the_time_limit_are_out_of_reach():
    for sql in ["SELECT pg_terminate_backend(1)", 'SELECT "pg_cancel_backend"(1)',
                "SELECT pg_catalog.set_config('statement_timeout', '0', false)",
                'SELECT U&"\\0073et_config"(1)',
                # Quotes that could hide the name from a careless check.
                r"SELECT 'a\' || set_config('statement_timeout', '0', false) || 'b'",
                "SELECT $x$a$x$ || set_config('statement_timeout', '0', false) || $x$b$x$",
                # These run the SQL inside their text.
                "SELECT query_to_xml('SELECT pg_cancel_backend(1)', true, true, '')",
                'SELECT pg_catalog."query_to_xml_and_xmlschema"(\'SELECT 1\', true, true, \'\')',
                "SELECT cursor_to_xml('typed', 1, true, true, '')",
                "SELECT * FROM ts_stat('SELECT pg_cancel_backend(1)')",
                "SELECT ts_rewrite('a'::tsquery, 'SELECT 1')"]:
        assert post(sql).status_code == 403, sql
        pasted = client.post("/cases", headers=VIEWER,
                             json={"question": "this query is slow", "sql": sql})
        assert pasted.status_code == 403, sql
    # Only the name itself, and never inside a value.
    assert post("SELECT 'ts_stat' AS my_set_configuration").status_code == 200


def test_a_query_that_lifts_the_databases_limit_is_still_stopped():
    began = time.monotonic()
    with pytest.raises(psycopg.errors.QueryCanceled):  # past the check, on purpose
        run_select_typed("SELECT set_config('statement_timeout', '0', false),"
                         " pg_sleep(CASE WHEN g = 11 THEN 9 ELSE 0 END)"
                         " FROM generate_series(1, 30) g")
    assert time.monotonic() - began < 8


def test_exactly_100_rows_are_not_called_more():
    body = post("SELECT * FROM generate_series(1, 100)").json()
    assert len(body["rows"]) == 100 and not body["more"]
