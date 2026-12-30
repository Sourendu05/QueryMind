"""The part that works without being asked. One background thread does two things:

- it finishes cases that wait for proof: did the application's query really get faster?
- it looks for trouble and opens a case. On a database in Auto mode the case may also run
  its fix, under the permission an approver gave (app/modes.py).

A database is looked at when it is in Auto mode, or when WATCHER=on (then all of them).
Every case is a paid model call, so there is a limit per hour.
"""

import logging
import threading
import time

import psycopg

from app import actions, agents, cases, databases, mcp_server, modes
from app.config import get_settings
from app.db import LAB, NotConfigured, connect, using
from app.policy import in_public, maintenance_need
from app.queries import QUERIES

TICK_SECONDS = 15
INTERVAL_SECONDS = 60
LOCK_SECONDS = 20   # a lock wait this long is worth a case
SLOW_MS = 15        # average time of the runs since the last look
MIN_NEW_CALLS = 5
MIN_ROWS = 1000     # a smaller table is not worth a model call
MAX_PER_HOUR = 6    # cases the watcher may open, for each database
# The question for each health number that is past its limit (app/policy.py).
HEALTH = {
    "connections_percent": "Almost all connections of the database server are in use",
    "connect_time": "Opening a new connection to the database takes very long",
    "read_latency": "The database reads from its storage very slowly",
    "write_latency": "The database writes to its storage very slowly",
    "storage_free": "The database server is running out of disk storage",
    "storage_free_percent": "The database server is running out of disk storage",
    "disk_read_latency": "The database reads from its storage very slowly",
    "disk_write_latency": "The database writes to its storage very slowly",
    "cloudwatch_lag": "The standby copy is far behind the database",
    "replica_lag_seconds": "The standby copy is far behind the database",
    "replica_lag_bytes": "The standby copy is far behind the database",
}


def look(previous: dict, database: str = LAB) -> tuple[list[tuple[str, str]], dict]:
    """Returns (signal, question) pairs, and the statistics to compare with next time.

    The tools are called directly, so looking adds nothing to the audit log.
    """
    found = []
    with using(database):
        top = mcp_server.get_top_queries()
        usage = mcp_server.get_index_usage() if database != LAB else None
        numbers = mcp_server.get_health()

    found += [(f"health:{HEALTH[reading['name']]}", HEALTH[reading["name"]])
              for reading in numbers.data or [] if reading["high"]]
    if usage and usage.data:
        found += _neglected(usage.data)

    now = {}
    for row in top.data or []:
        now[row["handle"]] = (row["calls"], row["total_ms"])
        if row["handle"] not in previous:
            continue
        calls = row["calls"] - previous[row["handle"]][0]
        total_ms = row["total_ms"] - previous[row["handle"]][1]
        if calls >= MIN_NEW_CALLS and total_ms / calls >= SLOW_MS:
            query = QUERIES.get(row["query_id"])
            title = query.title if query else "a frequently run query"
            found.append((f"slow:{row['handle']}",
                          f"The query for {title} is slow (query handle {row['handle']})"))
    return found, now


def _neglected(usage: dict) -> list[tuple[str, str]]:
    """Broken indexes, and tables with many dead rows or old statistics."""
    found = [(f"broken:{index['index']}", f"Table {index['table']} has a broken index")
             for index in in_public(usage["indexes"])
             if not index["valid"] and not index["index"].endswith(("_ccnew", "_ccold"))]
    for table in in_public(usage["tables"]):
        if (table["estimated_rows"] or 0) >= MIN_ROWS and maintenance_need(table):
            found.append((f"neglected:{table['table']}",
                          f"Table {table['table']} has many dead rows or old statistics"))
    return found


def may_open(signal: str, database: str = LAB) -> bool:
    """One case per signal per hour, or per day if the last one was not solved.

    Also a limit on all of them, and no new index while another one is being measured.
    """
    with connect("agent") as conn:
        same, total, measuring = conn.execute(
            "SELECT count(*) FILTER (WHERE signal = %(signal)s AND"
            "   (created_at > now() - interval '1 hour'"
            # Every lock is a new event, so an old one that was not explained does not count.
            "    OR (status <> 'completed' AND signal NOT LIKE 'lock:%%'))),"
            " count(*) FILTER (WHERE created_at > now() - interval '1 hour'),"
            " count(*) FILTER (WHERE status = 'verifying')"
            " FROM cases WHERE source = 'watcher' AND database = %(database)s"
            " AND created_at > now() - interval '1 day'",
            {"signal": signal, "database": database}).fetchone()
    if signal.startswith("slow:") and measuring:
        return False
    return same == 0 and total < MAX_PER_HOUR


def check_locks(database: str = LAB) -> bool:
    """Open a case for a session that waits too long. One small query, so it can run often:
    most locks end by themselves within a minute."""
    with using(database):
        rows = mcp_server.find_blockers().data or []
    rows = [row for row in rows if (row["waiting_seconds"] or 0) >= LOCK_SECONDS]
    if not rows:
        return False
    # shortcut: one case an hour for each login that blocks others, whatever table it locks;
    # add the table to the signal when one login locks several.
    signal = f"lock:{rows[0]['blocker_user']}"
    if not may_open(signal, database):
        return False
    cases.start_case("A database session has been waiting for a lock and has not finished",
                     source="watcher", signal=signal, database=database,
                     facts={"lock_seen": agents.lock_seen(rows)})
    return True


def check_once(previous: dict, database: str = LAB) -> dict:
    found, now = look(previous, database)
    if check_locks(database):
        return now  # one case at a time
    if database != LAB:
        with using(database):
            busy = actions.too_busy()
        if busy:  # nothing could be fixed now, so only open cases that never offer a fix
            found = [(signal, question) for signal, question in found
                     if signal.startswith("health:")]
    for signal, question in found:
        if may_open(signal, database):
            cases.start_case(question, source="watcher", signal=signal, database=database,
                             may_act=True)
            break  # one at a time: a fix can change what else there is to find
    return now


def watched() -> list[str]:
    return databases.names() if get_settings().watcher else modes.automatic_databases()


def check_all(previous: dict[str, dict]) -> dict[str, dict]:
    """Look at every watched database. One that cannot be reached does not stop the rest."""
    now = {}
    for database in watched():
        try:
            now[database] = check_once(previous.get(database, {}), database)
        except (psycopg.Error, NotConfigured) as error:
            logging.warning("watcher: %s: %s", database, type(error).__name__)
    return now


def check_all_locks(reachable: dict) -> None:
    """Between two looks. A database that did not answer last time has to wait for the next."""
    for database in set(watched()) & set(reachable):
        try:
            check_locks(database)
        except (psycopg.Error, NotConfigured) as error:
            logging.warning("watcher: %s: %s", database, type(error).__name__)


def _run_forever() -> None:
    previous = {}
    next_look = 0.0
    while True:
        try:
            cases.settle_measurements()
            if time.monotonic() >= next_look:
                next_look = time.monotonic() + INTERVAL_SECONDS
                previous = check_all(previous)
            else:
                check_all_locks(previous)
        except Exception as error:  # for example the app's own database is restarting
            logging.warning("watcher: %s", type(error).__name__)
        time.sleep(TICK_SECONDS)


def start() -> None:
    # shortcut: one thread in the one API process; a second process would look twice.
    threading.Thread(target=_run_forever, daemon=True).start()
