"""Run a SELECT that a person typed. The model never writes SQL and never calls this."""

from app.db import connect

MAX_ROWS = 100


def run_select_typed(sql: str) -> dict:
    """Run as sp08_reader, read-only. The database refuses anything it may not do."""
    with connect("reader") as conn:
        conn.read_only = True
        # A server-side cursor takes exactly one query, and sends rows only when asked.
        with conn.cursor(name="typed") as cursor:
            cursor.execute(sql)
            rows = cursor.fetchmany(MAX_ROWS + 1)
            columns = [column.name for column in cursor.description]
        conn.rollback()
    # Text, so dates and decimals always fit into JSON.
    shown = [[None if value is None else str(value) for value in row] for row in rows[:MAX_ROWS]]
    return {"columns": columns, "rows": shown, "more": len(rows) > MAX_ROWS}
