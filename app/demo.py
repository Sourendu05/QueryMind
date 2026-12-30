"""Demo buttons for humans: make a lock wait, release it, reset. Never MCP tools.

To make a lock wait: one connection (the blocker) changes order 1 and does not finish.
A second one (the waiter) tries to change the same row, and has to wait.
"""

import threading
import time
from datetime import datetime, timedelta, timezone

import psycopg

from app.benchmark import run_benchmark
from app.db import connect
from app.queries import QUERIES

SQL = "UPDATE orders SET status = status WHERE id = 1"  # changes nothing
AUTO_RELEASE_SECONDS = 120
AUTO_RELEASE = f"{AUTO_RELEASE_SECONDS}s"
MAX_WAIT = "3s"  # the longest a demo button waits for someone else's lock

# Only one button may work at a time, and the two connections are remembered here.
_one_at_a_time = threading.Lock()
_blocker = None  # the connection that holds the lock
_waiter = None   # the thread that waits for it
_details = {}    # their numbers, and when the lock ends by itself


class DemoBusy(Exception):
    pass


def _wait_for_lock(conn: psycopg.Connection) -> None:
    """Runs in its own thread, so the API is not stuck while this waits."""
    try:
        conn.execute(SQL)
        conn.rollback()
    finally:
        conn.close()


def _start_blocker() -> psycopg.Connection:
    conn = connect("app")
    # PostgreSQL itself ends this idle session after 120s, even if the API stops.
    conn.execute(f"SET idle_in_transaction_session_timeout = '{AUTO_RELEASE}'")
    conn.execute(f"SET lock_timeout = '{MAX_WAIT}'")
    conn.commit()
    try:
        conn.execute(SQL)  # no commit, so the row stays locked
    except psycopg.errors.LockNotAvailable:
        conn.close()
        raise DemoBusy("order 1 is already locked by another session")
    return conn


def _wait_until_blocked(pid: int) -> None:
    with connect("monitor", autocommit=True) as conn:
        for _ in range(50):  # up to 5 seconds
            row = conn.execute("SELECT cardinality(pg_blocking_pids(%s)) > 0", (pid,)).fetchone()
            if row[0]:
                return
            time.sleep(0.1)


def is_locked() -> bool:
    """Read without waiting for a button that is working. Also right after an auto-release."""
    waiter = _waiter
    return bool(waiter and waiter.is_alive())


def state() -> dict:
    return {"locked": True} | _details if is_locked() else {"locked": False}


def lock() -> dict:
    global _blocker, _waiter, _details
    with _one_at_a_time:
        if is_locked():
            raise DemoBusy("the lock demo is already running")
        _blocker = _start_blocker()

        waiting = connect("app")
        pid = waiting.info.backend_pid
        ends = datetime.now(timezone.utc) + timedelta(seconds=AUTO_RELEASE_SECONDS)
        _details = {"blocker_pid": _blocker.info.backend_pid, "waiter_pid": pid,
                    "releases_at": ends}
        _waiter = threading.Thread(target=_wait_for_lock, args=(waiting,), daemon=True)
        _waiter.start()
        _wait_until_blocked(pid)

        return {"blocker_pid": _blocker.info.backend_pid, "waiter_pid": pid,
                "auto_release": AUTO_RELEASE}


def release() -> dict:
    global _blocker, _waiter
    with _one_at_a_time:
        was_locked = is_locked()
        if _blocker:
            _blocker.close()  # closing undoes its change, which frees the waiter
        if _waiter:
            _waiter.join(timeout=5)
        _blocker = None
        _waiter = None
        return {"released": was_locked}


def slow(query_id: str) -> dict:
    """Run one approved test query many times, so it shows up as slow."""
    result = run_benchmark(query_id)
    return {"query_id": query_id, "title": QUERIES[query_id].title,
            "median_ms": result.median_ms}


def reset() -> dict:
    """Remove the agent's indexes and the statistics, then run Q1 again."""
    release()  # first: a held lock would make removing the index wait
    with connect("app", autocommit=True) as conn:
        conn.execute(f"SET lock_timeout = '{MAX_WAIT}'")
        try:
            conn.execute("SELECT demo_reset()")
        except psycopg.errors.LockNotAvailable:
            raise DemoBusy("another session is using the orders table; try again")
    baseline = run_benchmark("Q1")
    return {"reset": True, "q1_median_ms": baseline.median_ms}
