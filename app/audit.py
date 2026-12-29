"""Write what happened into the app's database. Times are stored in UTC."""

from psycopg.types.json import Jsonb

from app.db import connect
from app.redact import clean_text, remove_literals

INSERT_AUDIT = ("INSERT INTO audit_log (actor, event, case_id, detail)"
                " VALUES (%s, %s, %s, %s)")


def audit(case_id: str | None, event: str, detail: dict | None = None,
          actor: str = "agents") -> None:
    """Add one line to the audit log."""
    with connect("agent") as conn:
        conn.execute(INSERT_AUDIT, (actor, event, case_id, Jsonb(detail or {})))


def set_status(case_id: str, status: str, detail: dict | None = None) -> None:
    """Save the new status of a case and write it to the audit log."""
    with connect("agent") as conn:
        conn.execute(
            "INSERT INTO cases (id, status) VALUES (%s, %s) ON CONFLICT (id)"
            " DO UPDATE SET status = excluded.status, updated_at = now()",
            (case_id, status))
    audit(case_id, f"status:{status}", detail)


def record_tool(tool: str, arguments: dict, status: str, reason: str | None,
                duration_ms: float, case_id: str | None = None,
                database: str = "shopdb") -> None:
    """Save how long a tool took and whether it worked."""
    # A rejected call is the tool doing its job; only a crash counts as an error.
    ok = status != "error"
    error = None if ok else reason

    safe_arguments = {}
    for name, value in arguments.items():
        if isinstance(value, list):
            value = ", ".join(map(str, value))
        if name == "question":
            safe_arguments[name] = clean_text(str(value))
        else:
            safe_arguments[name] = remove_literals(str(value))

    detail = {"database": database, "args": safe_arguments, "status": status, "error": error,
              "duration_ms": duration_ms}
    with connect("agent") as conn:  # both lines are saved, or neither
        conn.execute(
            "INSERT INTO tool_metrics (tool, duration_ms, ok, error) VALUES (%s, %s, %s, %s)",
            (tool, duration_ms, ok, error))
        conn.execute(INSERT_AUDIT, ("mcp", f"tool:{tool}", case_id, Jsonb(detail)))
