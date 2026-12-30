"""Database connections, with few rights and never as the admin.

shopdb (the lab) has five logins. Another database has one for monitoring and, if its owner
wants them, one for reading the data and one for changes. Code that should look at another
database runs inside:  with using("warehouse"): ...
"""

import time
from contextlib import contextmanager
from contextvars import ContextVar

import psycopg

from app.config import get_other_databases, get_settings

LAB = "shopdb"
LOGINS = ("monitor", "change", "app", "agent", "reader")
MAX_RETRIES = 2

READ_LIMITS = ("SET default_transaction_read_only = on; SET statement_timeout = '5s';"
               " SET lock_timeout = '2s'")
# The fixes do not stop the application while they wait, so they may wait a little.
CHANGE_LIMITS = "SET statement_timeout = '120s'; SET lock_timeout = '30s'"

# Which database "monitor" and "reader" connect to. Each running case has its own value.
_current: ContextVar[str] = ContextVar("current_database", default=LAB)


class NotConfigured(Exception):
    """This database cannot be used; the text says why."""


@contextmanager
def using(database: str):
    """Look at this database until the block ends."""
    token = _current.set(database)
    try:
        yield
    finally:
        _current.reset(token)


def current_database() -> str:
    return _current.get()


# What PostgreSQL's client says when it cannot connect, and what that means for a person.
FAILURES = [
    (("failed to resolve", "could not translate host name"),
     "the address was not found; check the host name"),
    (("password authentication failed", "no password supplied"), "wrong login name or password"),
    (("no pg_hba.conf entry",), "the server does not accept this login from this address"),
    (("certificate", "does not support SSL"),
     "the server's certificate could not be checked, or it offers no encryption"),
    (("database", "does not exist"), "there is no database with this name"),
    (("too many", "remaining connection slots"), "the server has no free connection"),
    (("starting up", "shutting down"), "the server is starting or stopping; try again"),
    (("timeout expired", "Connection refused", "No route to host", "unreachable"),
     "no answer; the server is off, or a firewall does not let this computer in"),
]


def explain_failure(error: psycopg.Error) -> str:
    """Which kind of problem it is. Never the whole message: it can name hosts and logins."""
    text = str(error)
    for signs, meaning in FAILURES:
        found = all if signs[0] == "database" else any
        if found(sign in text for sign in signs):
            return f"cannot connect: {meaning}"
    return f"cannot connect ({type(error).__name__})"


def _lab_login(role: str) -> dict:
    settings = get_settings()
    logins = {
        "monitor": (LAB, settings.monitor_password),
        "change": (LAB, settings.change_password),
        "app": (LAB, settings.app_password),
        "agent": (settings.agent_database, settings.agent_password),
        # Same password as monitor: both only read, and only this program knows it.
        "reader": (LAB, settings.monitor_password),
    }
    if role not in logins:
        raise ValueError(f"unknown database role: {role}")
    database, password = logins[role]
    return {"host": settings.db_host, "port": settings.db_port, "dbname": database,
            "user": f"sp08_{role}", "password": password.get_secret_value()}


def _other_login(name: str, role: str) -> dict:
    if role not in ("monitor", "reader", "change"):
        raise NotConfigured("this login exists only for the lab")
    other = get_other_databases().get(name)
    if other is None:
        raise NotConfigured("unknown database")
    if isinstance(other, str):
        raise NotConfigured(other)
    user, password = other.user, other.password
    if role == "reader":
        user, password = other.reader_user, other.reader_password
        if not user:
            raise NotConfigured("this database has no login for questions about its data")
    if role == "change":
        user, password = other.change_user, other.change_password
        if not user:
            raise NotConfigured("this database has no login for making changes")
    login = {"host": other.host, "port": other.port, "dbname": other.database, "user": user,
             "password": password.get_secret_value(), "sslmode": other.sslmode}
    if other.sslmode.startswith("verify"):
        login["sslrootcert"] = other.sslrootcert
    return login


def connect(role: str, autocommit: bool = False, retries: int = MAX_RETRIES,
            timeout: int = 5) -> psycopg.Connection:
    """Open a new connection. Use it in a `with` block.

    monitor: read-only checks      change: only app/executor.py and app/actions.py
    app:     lock demo and reset   agent:  the app's own storage
    reader:  Ask your data
    """
    # The app's own records are always in agentdb, whatever database is looked at.
    name = LAB if role == "agent" else current_database()
    login = _lab_login(role) if name == LAB else _other_login(name, role)
    for attempt in range(retries + 1):
        start = time.perf_counter()
        try:
            conn = psycopg.connect(**login, connect_timeout=timeout,
                                   application_name="querymind")
            conn.open_ms = round((time.perf_counter() - start) * 1000, 1)
            break
        except psycopg.OperationalError:  # for example, the database is restarting
            if attempt == retries:
                raise
            time.sleep(0.5 * (attempt + 1))
    if name != LAB:
        # The lab's logins have these limits built in. Here the app sets them itself.
        try:
            conn.execute(CHANGE_LIMITS if role == "change" else READ_LIMITS)
            conn.commit()
        except psycopg.Error:
            conn.close()
            raise
    conn.autocommit = autocommit
    return conn
