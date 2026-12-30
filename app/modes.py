"""What the agent may do on each database: watch, ask, or auto.

watch   find problems and advise. Every database except the lab starts here.
ask     prepare a fix and wait for a person.
auto    run the fix without asking, under a permission an approver gave in advance.
        It names the database, the kinds of fixes, a daily limit and an end date.

The lab (shopdb) is always "ask", and only for an index. The model never sees or sets
any of this.

Apart from the mode, an approver can allow test queries (app/testquery.py) on a database.
Both count only for the server they were given for: a new address in .env starts in watch.
"""

import uuid

from psycopg.rows import dict_row

from app.actions import KINDS
from app.audit import audit
from app.config import OtherDatabase, get_other_databases
from app.db import LAB, connect

MAX_PER_DAY = 10
MAX_DAYS = 30


def can_change(database: str) -> bool:
    """Is there a login for making changes?"""
    other = get_other_databases().get(database)
    return database == LAB or bool(getattr(other, "change_user", ""))


def has_reader(database: str) -> bool:
    """Is there a login for questions about the data? It also runs test queries."""
    other = get_other_databases().get(database)
    return database == LAB or bool(getattr(other, "reader_user", ""))


def _address(database: str) -> str:
    other = get_other_databases().get(database)
    if not isinstance(other, OtherDatabase):  # its settings are wrong or missing
        return ""
    return f"{other.host}:{other.port}/{other.database}"


def _forget_other_server(conn, database: str) -> None:
    """What was allowed on an earlier server must not come back with the next choice."""
    conn.execute("DELETE FROM modes WHERE database = %s AND address IS DISTINCT FROM %s",
                 (database, _address(database)))


def get(database: str) -> dict:
    """The mode now. A permission that has ended counts as "ask"."""
    if database == LAB:
        return {"mode": "ask", "actions": ["create_index"], "daily_limit": None,
                "expires_at": None, "permission_id": None, "note": None, "used_today": 0,
                "test_queries": True}
    with connect("agent") as conn:
        cursor = conn.cursor(row_factory=dict_row)
        row = cursor.execute(
            "SELECT mode, actions, daily_limit, expires_at, permission_id, note, test_queries,"
            " mode = 'auto' AND expires_at <= now() AS ended,"
            " (SELECT count(*) FROM approvals a WHERE a.database = modes.database"
            "   AND a.permission_id IS NOT NULL"
            "   AND a.used_at > now() - interval '24 hours') AS used_today"
            " FROM modes WHERE database = %s AND address = %s",
            (database, _address(database))).fetchone()
    if row is None:
        return {"mode": "watch", "actions": [], "daily_limit": None, "expires_at": None,
                "permission_id": None, "note": None, "used_today": 0, "test_queries": False}
    if not has_reader(database):  # the login was removed from .env
        row["test_queries"] = False
    if row.pop("ended"):
        row |= {"mode": "ask", "permission_id": None, "note": "the Auto permission has ended"}
    if not can_change(database):  # the login was removed from .env
        row |= {"mode": "watch", "permission_id": None}
    return row


def allowed(database: str) -> list[str]:
    """The fixes that may be offered on this database."""
    if database == LAB:
        return ["create_index"]
    return [] if get(database)["mode"] == "watch" else list(KINDS)


def permission_for(database: str, kind: str) -> str | None:
    """The permission that covers this fix without asking, if there is one."""
    now = get(database)
    if now["mode"] != "auto" or kind not in now["actions"]:
        return None
    # At the limit the fix waits for a person. The executor checks this again.
    return now["permission_id"] if now["used_today"] < now["daily_limit"] else None


def set_mode(database: str, mode: str, actions: list[str] | None = None,
             daily_limit: int | None = None, days: int | None = None,
             note: str | None = None, actor: str = "approver") -> dict:
    """Raises ValueError with the reason when this is not possible."""
    if database == LAB:
        raise ValueError("the lab always asks")
    if mode != "watch" and not can_change(database):
        raise ValueError("this database has no login for making changes; see the README")
    permission = None
    if mode == "auto":
        if not actions or set(actions) - set(KINDS):
            raise ValueError("choose at least one kind of fix")
        if not 1 <= (daily_limit or 0) <= MAX_PER_DAY:
            raise ValueError(f"the daily limit must be 1 to {MAX_PER_DAY}")
        if not 1 <= (days or 0) <= MAX_DAYS:
            raise ValueError(f"the permission can last 1 to {MAX_DAYS} days")
        permission = str(uuid.uuid4())
    else:
        actions, daily_limit, days = [], None, None
    with connect("agent") as conn:
        _forget_other_server(conn, database)
        conn.execute(
            "INSERT INTO modes (database, address, mode, actions, daily_limit, expires_at,"
            " permission_id, note) VALUES (%(database)s, %(address)s, %(mode)s, %(actions)s,"
            " %(limit)s, now() + make_interval(days => %(days)s), %(permission)s, %(note)s)"
            " ON CONFLICT (database) DO UPDATE SET mode = excluded.mode,"
            " actions = excluded.actions, daily_limit = excluded.daily_limit,"
            " expires_at = excluded.expires_at, permission_id = excluded.permission_id,"
            " note = excluded.note, changed_at = now()",
            {"database": database, "address": _address(database), "mode": mode,
             "actions": actions, "limit": daily_limit, "days": days,
             "permission": permission, "note": note})
    audit(None, f"mode:{mode}", {"database": database, "actions": actions,
                                 "daily_limit": daily_limit, "days": days,
                                 "permission": permission, "note": note}, actor=actor)
    return get(database)


def allow_test_queries(database: str, allowed: bool) -> dict:
    """May a case run its own read-only test query here? Raises ValueError with the reason."""
    if database == LAB:
        raise ValueError("the lab always allows test queries")
    if allowed and not has_reader(database):
        raise ValueError("this database has no login for reading its data; see the README")
    with connect("agent") as conn:
        _forget_other_server(conn, database)
        conn.execute(
            "INSERT INTO modes (database, address, mode, test_queries)"
            " VALUES (%s, %s, 'watch', %s)"
            " ON CONFLICT (database) DO UPDATE SET test_queries = excluded.test_queries,"
            " changed_at = now()", (database, _address(database), allowed))
    audit(None, f"test_queries:{'on' if allowed else 'off'}", {"database": database},
          actor="approver")
    return get(database)


def automatic_databases() -> list[str]:
    return [name for name in get_other_databases() if get(name)["mode"] == "auto"]


def stop_all() -> list[str]:
    """End every Auto permission now. A statement already running is not interrupted."""
    with connect("agent") as conn:
        rows = conn.execute(
            "UPDATE modes SET mode = 'watch', permission_id = NULL, changed_at = now(),"
            " note = 'stopped by a person' WHERE mode = 'auto' RETURNING database").fetchall()
    stopped = sorted(row[0] for row in rows)
    audit(None, "mode:stop_all", {"databases": stopped}, actor="approver")
    return stopped


def pause_after_failure(database: str, why: str) -> None:
    """A fix went wrong: from now on a person decides."""
    if get(database)["mode"] == "auto":
        set_mode(database, "ask", note=f"Auto was switched off: {why}", actor="executor")
