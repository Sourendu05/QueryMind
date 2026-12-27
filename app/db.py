"""Database connections. There are four logins with few rights, and never the admin."""

import psycopg

from app.config import get_settings


def connect(role: str, autocommit: bool = False) -> psycopg.Connection:
    """Open a new connection as sp08_<role>. Use it in a `with` block.

    monitor: read-only checks      change: only app/executor.py
    app:     lock demo and reset   agent:  the app's own storage
    """
    settings = get_settings()
    logins = {
        "monitor": ("shopdb", settings.monitor_password),
        "change": ("shopdb", settings.change_password),
        "app": ("shopdb", settings.app_password),
        "agent": (settings.agent_database, settings.agent_password),
    }
    if role not in logins:
        raise ValueError(f"unknown database role: {role}")
    database, password = logins[role]
    return psycopg.connect(
        host=settings.db_host,
        port=settings.db_port,
        dbname=database,
        user=f"sp08_{role}",
        password=password.get_secret_value(),
        connect_timeout=5,
        autocommit=autocommit,
    )
