"""The SQL box: reading works, everything else is refused. Changes nothing."""

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.console import run_select_typed
from app.main import app

client = TestClient(app)


def post(sql):
    return client.post("/sql", json={"sql": sql}, headers={"X-API-Key": "test-viewer"})


def test_selects_show_rows_and_are_capped():
    for sql in ["SELECT name FROM customers WHERE name LIKE '%r 1%' LIMIT 2;",
                "WITH a AS (SELECT 1 AS x) SELECT x, x FROM a"]:
        assert post(sql).status_code == 200, sql
    body = post("SELECT * FROM orders").json()
    assert len(body["rows"]) == 100 and body["more"]


def test_dangerous_sql_is_refused():
    for sql in ["DROP TABLE orders", "DELETE FROM orders", "UPDATE orders SET status = 'x'",
                "/* x */ DROP TABLE orders", "SELECT 1; DROP TABLE orders",
                "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d",
                "SELECT demo_reset()"]:
        assert post(sql).status_code == 403, sql
    assert post("SELECT * INTO copy FROM orders").status_code == 400
    assert "5 seconds" in post("SELECT pg_sleep(10)").json()["detail"]


def test_the_database_refuses_even_without_the_python_check():
    for sql in ["DROP TABLE orders", "SELECT 1; COMMIT; DROP TABLE orders"]:
        with pytest.raises(psycopg.Error):
            run_select_typed(sql)
