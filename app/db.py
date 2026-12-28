"""Database connections. There are five logins with few rights, and never the admin."""

import time

import psycopg

from app.config import get_settings

LOGINS = ("monitor", "change", "app", "agent", "reader")
MAX_RETRIES = 2


def connect(role: str, autocommit: bool = False,
            retries: int = MAX_RETRIES) -> psycopg.Connection:
    """Open a new connection as sp08_<role>. Use it in a `with` block.

    monitor: read-only checks      change: only app/executor.py
    app:     lock demo and reset   agent:  the app's own storage
    reader:  the SQL box
    """
    settings = get_settings()
    logins = {
        "monitor": ("shopdb", settings.monitor_password),
        "change": ("shopdb", settings.change_password),
        "app": ("shopdb", settings.app_password),
        "agent": (settings.agent_database, settings.agent_password),
        # Same password as monitor: both only read, and only this program knows it.
        "reader": ("shopdb", settings.monitor_password),
    }
    if role not in logins:
        raise ValueError(f"unknown database role: {role}")
    database, password = logins[role]
    for attempt in range(retries + 1):
        try:
            return psycopg.connect(
                host=settings.db_host,
                port=settings.db_port,
                dbname=database,
                user=f"sp08_{role}",
                password=password.get_secret_value(),
                connect_timeout=5,
                autocommit=autocommit,
            )
        except psycopg.OperationalError:  # for example, the database is restarting
            if attempt == retries:
                raise
            time.sleep(0.5 * (attempt + 1))


def _check_login(role: str) -> dict:
    """Does this login connect, and how fast?"""
    start = time.perf_counter()
    try:
        with connect(role, retries=0) as conn:
            conn.execute("SELECT 1")
        error = None
    except psycopg.Error as problem:
        error = type(problem).__name__  # the message could name hosts and users
    milliseconds = round((time.perf_counter() - start) * 1000, 1)
    return {"login": f"sp08_{role}", "connected": error is None,
            "ms": milliseconds, "error": error}


def _connections_in_use() -> dict | None:
    """How full the server is, or None if it cannot be asked."""
    try:
        with connect("monitor", retries=0) as conn:
            used, maximum = conn.execute(
                "SELECT count(*), current_setting('max_connections')::int"
                " FROM pg_stat_activity WHERE backend_type = 'client backend'").fetchone()
    except psycopg.Error:
        return None
    return {"used": used, "maximum": maximum}


def check_connections() -> dict:
    """Try every login once. Also how full the server is."""
    logins = [_check_login(role) for role in LOGINS]
    return {"healthy": all(row["connected"] for row in logins),
            "logins": logins, "connections": _connections_in_use()}
