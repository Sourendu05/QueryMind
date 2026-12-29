"""Looks for trouble every minute and opens a case. It never approves or changes anything.

Off unless WATCHER=on, because every case is a paid model call.
"""

import logging
import threading
import time

from app import cases, mcp_server
from app.config import get_settings
from app.db import connect
from app.queries import QUERIES

INTERVAL_SECONDS = 60
LOCK_SECONDS = 20   # a lock wait this long is worth a case
SLOW_MS = 15        # average time of the runs since the last look
MIN_NEW_CALLS = 5
MAX_PER_HOUR = 4    # cases the watcher may open


def look(previous: dict) -> tuple[list[tuple[str, str]], dict]:
    """Returns (signal, question) pairs, and the statistics to compare with next time.

    The tools are called directly, so looking adds nothing to the audit log.
    """
    found = []
    blockers = mcp_server.find_blockers()
    for row in blockers.data or []:
        if (row["waiting_seconds"] or 0) >= LOCK_SECONDS:
            found.append((f"lock:{row['waiter_pid']}",
                          "A database session has been waiting for a lock and has not finished"))
            break

    now = {}
    for row in mcp_server.get_top_queries().data or []:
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


def may_open(signal: str) -> bool:
    """One case per signal per hour, and a limit on all of them."""
    with connect("agent") as conn:
        same, total = conn.execute(
            "SELECT count(*) FILTER (WHERE signal = %s), count(*) FROM cases"
            " WHERE source = 'watcher' AND created_at > now() - interval '1 hour'",
            (signal,)).fetchone()
    return same == 0 and total < MAX_PER_HOUR


def check_once(previous: dict) -> dict:
    found, now = look(previous)
    for signal, question in found:
        if may_open(signal):
            cases.start_case(question, source="watcher", signal=signal)
    return now


def _run_forever() -> None:
    previous = {}
    while True:
        try:
            previous = check_once(previous)
        except Exception as error:  # for example the database is restarting
            logging.warning("watcher: %s", type(error).__name__)
        time.sleep(INTERVAL_SECONDS)


def start() -> None:
    """Start looking in the background, if WATCHER=on."""
    if get_settings().watcher:
        # shortcut: one thread in the one API process; a second process would look twice.
        threading.Thread(target=_run_forever, daemon=True).start()
