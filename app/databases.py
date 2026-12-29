"""The databases the agent can look at, and whether each one can be used right now."""

import time
from concurrent.futures import ThreadPoolExecutor, wait

import psycopg
from psycopg.rows import dict_row

from app.config import get_other_databases
from app.db import LAB, LOGINS, NotConfigured, connect, using

MIN_VERSION = 140000   # PostgreSQL 14: older versions lack what the tools ask for
PLAN_VERSION = 160000  # PostgreSQL 16: planning a stored query without its values
CONNECT_SECONDS = 3
GIVE_UP_SECONDS = 10   # for the whole list, so one dead server cannot freeze the page

# Everything is asked in one go, because a remote database can be far away.
DETAILS = """
SELECT current_setting('server_version_num')::int AS version_number,
       current_setting('server_version') AS version,
       pg_is_in_recovery() AS standby,
       (SELECT count(*) FROM pg_stat_activity
         WHERE backend_type = 'client backend') AS connections_used,
       current_setting('max_connections')::int AS connections_maximum,
       coalesce((SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()), false) AS encrypted,
       pg_has_role(current_user, 'pg_read_all_stats', 'USAGE') AS sees_everyone,
       (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) AS superuser,
       EXISTS (SELECT FROM pg_class
                WHERE relkind IN ('r', 'p')
                  AND relnamespace NOT IN ('pg_catalog'::regnamespace,
                                           'information_schema'::regnamespace)
                  AND has_table_privilege(oid, 'INSERT, UPDATE, DELETE, TRUNCATE')) AS can_write,
       EXISTS (SELECT FROM pg_extension WHERE extname = 'hypopg') AS index_dry_run
"""


def names() -> list[str]:
    return [LAB, *get_other_databases()]


def _statistics_work(conn) -> bool:
    """Installed is not enough: the server must also have loaded it."""
    try:
        conn.execute("SELECT 1 FROM pg_stat_statements LIMIT 1")
        return True
    except psycopg.Error:
        return False


def _warnings(row: dict) -> list[str]:
    found = []
    if not row["query_statistics"]:
        found.append("pg_stat_statements is not available, so slow queries cannot be found")
    if not row["index_dry_run"]:
        found.append("HypoPG is not installed, so index ideas cannot be tested")
    if row["version_number"] < PLAN_VERSION:
        found.append("PostgreSQL 16 or newer is needed to show plans of stored queries")
    if not row["sees_everyone"]:
        found.append("the login cannot see other users' sessions; grant it pg_monitor")
    if row["name"] != LAB and (row["superuser"] or row["can_write"]):
        found.append("the login has more rights than it needs; use a read-only login")
    if row["name"] != LAB and not row["encrypted"]:
        found.append("the connection is not encrypted")
    return found


def check(name: str) -> dict:
    """Connect once and describe the database. Never raises."""
    other = None if name == LAB else get_other_databases().get(name)
    row = {"name": name, "access": "lab" if name == LAB else "read-only",
           "connected": False, "ms": None, "problem": None, "warnings": [],
           "sql_box": name == LAB or bool(getattr(other, "reader_user", ""))}
    start = time.perf_counter()
    try:
        with using(name), connect("monitor", autocommit=True, retries=0,
                                  timeout=CONNECT_SECONDS) as conn:
            row["ms"] = round((time.perf_counter() - start) * 1000, 1)
            cursor = conn.cursor(row_factory=dict_row)
            row |= cursor.execute(DETAILS).fetchone()
            row["query_statistics"] = _statistics_work(conn)
        row["warnings"] = _warnings(row)
        if row["version_number"] < MIN_VERSION:
            row["problem"] = "PostgreSQL 14 or newer is needed"
        else:
            row["connected"] = True
    except NotConfigured as problem:
        row["problem"] = str(problem)
    except psycopg.Error as error:
        # Only the kind of error: the message can name hosts and users.
        row["problem"] = f"cannot connect ({type(error).__name__})"
    return row


def check_all() -> list[dict]:
    """Every database at the same time, the lab first."""
    listed = names()
    pool = ThreadPoolExecutor(max_workers=len(listed))
    checks = [pool.submit(check, name) for name in listed]
    wait(checks, timeout=GIVE_UP_SECONDS)
    pool.shutdown(wait=False)
    return [done.result() if done.done() else
            {"name": name, "access": "lab" if name == LAB else "read-only", "connected": False,
             "ms": None, "problem": "no answer in time", "warnings": [], "sql_box": False}
            for name, done in zip(listed, checks)]


def check_logins() -> list[dict]:
    """The app's own five logins for the lab: does each one connect, and how fast?"""
    rows = []
    for role in LOGINS:
        start = time.perf_counter()
        problem = None
        try:
            with connect(role, retries=0) as conn:
                conn.execute("SELECT 1")
        except psycopg.Error as error:
            problem = type(error).__name__
        rows.append({"login": f"sp08_{role}", "connected": problem is None,
                     "ms": round((time.perf_counter() - start) * 1000, 1), "error": problem})
    return rows
