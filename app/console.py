"""Run a SELECT that a person typed. The model never writes SQL and never calls this."""

import time

import psycopg

from app.db import connect

MAX_ROWS = 100
MAX_CHARS = 1_000_000  # of shown text, so large rows cannot fill the memory
MAX_SECONDS = 5


def run_select_typed(sql: str) -> dict:
    """Run as sp08_reader, read-only. The database refuses anything it may not do."""
    rows = []
    size = 0
    more = False
    with connect("reader") as conn:
        conn.read_only = True
        # A server-side cursor takes exactly one query, and sends rows only when asked.
        with conn.cursor(name="typed") as cursor:
            cursor.execute(sql)
            columns = [column.name for column in cursor.description]
            deadline = time.monotonic() + MAX_SECONDS
            row = cursor.fetchone()  # one row at a time, so we can stop early
            while row is not None:
                # The database's 5s limit counts each fetch alone; this counts them all.
                if time.monotonic() > deadline:
                    raise psycopg.errors.QueryCanceled()
                # Text, so dates and decimals always fit into JSON.
                shown = [None if value is None else str(value) for value in row]
                size += sum(len(text) for text in shown if text is not None)
                # shortcut: one value of hundreds of MB still reaches memory before this
                # check; docker-compose.yml limits the api container's memory.
                if len(rows) == MAX_ROWS or size > MAX_CHARS:
                    more = True
                    break
                rows.append(shown)
                row = cursor.fetchone()
        conn.rollback()
    return {"columns": columns, "rows": rows, "more": more}
