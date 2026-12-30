"""Run a SELECT that a person typed, or that app/ask.py built. The model never writes SQL."""

import threading
import time

import psycopg

from app.db import connect

MAX_ROWS = 100
MAX_CHARS = 1_000_000  # of shown text, so large rows cannot fill the memory
MAX_SECONDS = 5
BATCH = 10  # rows fetched per trip to the database


def run_select_typed(sql, parameters: list | None = None) -> dict:
    """Run as sp08_reader, read-only. The database refuses anything it may not do."""
    rows = []
    size = 0
    more = False
    with connect("reader") as conn:
        conn.read_only = True
        start = time.perf_counter()
        deadline = time.monotonic() + MAX_SECONDS
        # The database's 5s limit counts each fetch alone, and a query could lift it for the
        # next one. This one counts them all and is out of the query's reach.
        timer = threading.Timer(MAX_SECONDS, conn.cancel_safe)
        timer.start()
        try:
            # A server-side cursor takes exactly one query, and sends rows only when asked.
            with conn.cursor(name="typed") as cursor:
                cursor.execute(sql, parameters)
                columns = [column.name for column in cursor.description]
                # A few rows per trip: a distant server takes one network delay for each trip,
                # and few rows at a time let us stop early.
                batch = cursor.fetchmany(BATCH)
                while batch and not more:
                    if time.monotonic() > deadline:  # the timer ended between two fetches
                        raise psycopg.errors.QueryCanceled()
                    for row in batch:
                        # Text, so dates and decimals always fit into JSON.
                        shown = [None if value is None else str(value) for value in row]
                        size += sum(len(text) for text in shown if text is not None)
                        # shortcut: a batch of huge values still reaches memory before this
                        # check; docker-compose.yml limits the api container's memory.
                        if len(rows) == MAX_ROWS or size > MAX_CHARS:
                            more = True
                            break
                        rows.append(shown)
                    else:
                        batch = cursor.fetchmany(BATCH)
        finally:
            timer.cancel()
        database_ms = round((time.perf_counter() - start) * 1000, 1)
        conn.rollback()
    return {"columns": columns, "rows": rows, "more": more, "database_ms": database_ms}
