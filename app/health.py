"""Health numbers of one database: connections, latency, free storage and standby lag.

Every number is a Reading. What cannot be measured is "unavailable" with a reason, never 0.
Which value is bad is decided in app/policy.py; this file only measures.

app/mcp_server.py offers these numbers to the agent and app/main.py to the web page.
"""

import shutil
import threading
import time
from datetime import datetime, timezone
from typing import Literal

import psycopg
from psycopg.rows import dict_row
from pydantic import BaseModel

from app import cloudwatch
from app.config import get_other_databases, get_settings
from app.db import LAB, NotConfigured, connect, current_database, explain_failure

IO_VERSION = 160000        # pg_stat_io exists since PostgreSQL 16
FIRST_SAMPLE_SECONDS = 2   # the very first time, two samples are taken this far apart
KEEP_SECONDS = 55          # a younger result is used again, so that every reader sees the same
OLD_SAMPLE_SECONDS = 600   # an older sample says little about now: start again
# These run in our own Docker setup, on the same disk as this container.
DOCKER_HOSTS = {"db", "standby"}

# The names of all numbers, with their unit, in the order the page shows them.
UNITS = {
    "connections_in_use": "connections", "connections_maximum": "connections",
    "connections_percent": "percent", "connect_time": "ms",
    "read_latency": "ms", "write_latency": "ms",
    "storage_free": "bytes", "storage_free_percent": "percent",
    "disk_read_latency": "ms", "disk_write_latency": "ms",
    "replica_lag_seconds": "seconds", "replica_lag_bytes": "bytes",
    "cloudwatch_lag": "seconds",
}


class Reading(BaseModel):
    """One number, where it comes from and when it was measured."""
    name: str
    unit: str
    source: str
    measured_at: datetime
    status: Literal["ok", "unavailable"]
    value: float | None = None
    reason: str | None = None       # why it is unavailable, or a note about the value
    operations: int | None = None   # latency only: over how many reads or writes


def ok(name: str, value: float, source: str, note: str | None = None,
       operations: int | None = None, measured_at: datetime | None = None) -> Reading:
    return Reading(name=name, unit=UNITS[name], source=source, status="ok",
                   value=float(f"{value:.6g}") if value < 1000 else round(value, 1),
                   reason=note, operations=operations,
                   measured_at=measured_at or datetime.now(timezone.utc))


def unavailable(name: str, reason: str, source: str) -> Reading:
    return Reading(name=name, unit=UNITS[name], source=source, status="unavailable",
                   reason=reason, measured_at=datetime.now(timezone.utc))


def _one(conn: psycopg.Connection, sql: str) -> dict:
    return conn.cursor(row_factory=dict_row).execute(sql).fetchone()


# --- connections ---------------------------------------------------------------------

CONNECTIONS = """
SELECT (SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'client backend') AS in_use,
       current_setting('max_connections')::int AS maximum
"""


def connections(conn: psycopg.Connection) -> list[Reading]:
    row = _one(conn, CONNECTIONS)
    source = "PostgreSQL, pg_stat_activity"
    return [ok("connections_in_use", row["in_use"], source),
            ok("connections_maximum", row["maximum"], "PostgreSQL, max_connections"),
            ok("connections_percent", 100 * row["in_use"] / row["maximum"], source),
            ok("connect_time", conn.open_ms, "this app, opening one new connection")]


# --- read and write latency ------------------------------------------------------------

# Totals of the whole server since its statistics began. PostgreSQL 18 also counts its
# write-ahead log here; it is left out, so the number means the same on every version.
IO_TOTALS = """
SELECT current_setting('track_io_timing') AS timing, max(stats_reset)::text AS reset,
       coalesce(sum(reads), 0)::bigint AS reads, coalesce(sum(read_time), 0) AS read_ms,
       coalesce(sum(writes), 0)::bigint AS writes, coalesce(sum(write_time), 0) AS write_ms
  FROM pg_stat_io WHERE object <> 'wal'
"""
LATENCY_SOURCE = "PostgreSQL, pg_stat_io (as PostgreSQL sees it, whole server)"

# For each database: (time, totals) of the last sample, and (time, readings) of the last result.
_lock = threading.Lock()
_samples: dict[str, tuple[float, dict]] = {}
_results: dict[str, tuple[float, list[Reading]]] = {}


def between(before: dict, after: dict) -> list[Reading]:
    """The average time of one read and one write between two samples."""
    found = []
    for name, count, total in [("read_latency", "reads", "read_ms"),
                               ("write_latency", "writes", "write_ms")]:
        operations = after[count] - before[count]
        spent = after[total] - before[total]
        if before["reset"] != after["reset"] or operations < 0 or spent < 0:
            found.append(unavailable(name, "the statistics were reset between two samples; "
                                     "the next sample can be used", LATENCY_SOURCE))
        elif operations == 0:
            what = "read from" if name == "read_latency" else "written to"
            reason = f"nothing to measure: nothing was {what} disk between two samples"
            if after[count]:  # not a reading of now, so it stays in the text and has no value
                reason += (f"; the average since the statistics began is "
                           f"{after[total] / after[count]:.3g} ms over {after[count]:,} {count}")
            found.append(unavailable(name, reason, LATENCY_SOURCE))
        else:
            found.append(ok(name, spent / operations, LATENCY_SOURCE, operations=operations))
    return found


def latency(conn: psycopg.Connection) -> list[Reading]:
    """conn must be in autocommit mode: one transaction always sees the same totals."""
    def neither(reason: str) -> list[Reading]:
        return [unavailable(name, reason, LATENCY_SOURCE)
                for name in ("read_latency", "write_latency")]

    if conn.info.server_version < IO_VERSION:
        return neither("PostgreSQL 16 or newer is needed")
    database, now = current_database(), time.monotonic()
    with _lock:
        sampled_at, before = _samples.get(database, (0.0, None))
        result_at, result = _results.get(database, (0.0, None))
    if result and now - result_at < KEEP_SECONDS:
        return result

    after = _one(conn, IO_TOTALS)
    if after["timing"] != "on":
        with _lock:
            _samples.pop(database, None)
        return neither("the server setting track_io_timing is off")
    if before is None or now - sampled_at > OLD_SAMPLE_SECONDS:
        before = after
        time.sleep(FIRST_SAMPLE_SECONDS)
        after = _one(conn, IO_TOTALS)
    result = between(before, after)
    with _lock:
        _samples[database] = (time.monotonic(), after)
        _results[database] = (time.monotonic(), result)
    return result


# --- free storage ------------------------------------------------------------------------

def _host() -> str:
    """The address of the current database."""
    if current_database() == LAB:
        return get_settings().db_host
    other = get_other_databases().get(current_database())
    return getattr(other, "host", "")


def storage() -> list[Reading]:
    """No SQL can ask how full the disk is."""
    names = ("storage_free", "storage_free_percent")
    if _host().lower().endswith(".rds.amazonaws.com"):
        return rds(_host())
    if _host() not in DOCKER_HOSTS:
        return [unavailable(name, "PostgreSQL cannot see the free space of its server's disk",
                            "none") for name in names]
    disk = shutil.disk_usage("/")  # this container, on the same disk as the database's
    source = "Docker's disk"
    note = "on Windows and Mac this is a virtual disk: the computer's own disk can fill up first"
    return [ok("storage_free", disk.free, source, note),
            ok("storage_free_percent", 100 * disk.free / disk.total, source, note)]


# Reading name: (metric, factor to our unit). CloudWatch counts seconds; we show milliseconds.
RDS_METRICS = {"storage_free": ("FreeStorageSpace", 1),
               "disk_read_latency": ("ReadLatency", 1000),
               "disk_write_latency": ("WriteLatency", 1000),
               "cloudwatch_lag": ("ReplicaLag", 1)}


def rds(host: str) -> list[Reading]:
    """What Amazon measures outside PostgreSQL."""
    answer = cloudwatch.read(host)
    found = []
    for name, (metric, factor) in RDS_METRICS.items():
        source = f"Amazon CloudWatch, {metric}"
        value, at = (None, None) if isinstance(answer, str) else answer.get(metric, (None, None))
        if value is not None and value >= 0:
            found.append(ok(name, value * factor, source, measured_at=at))
        else:
            reason = answer if isinstance(answer, str) else "CloudWatch has no recent value"
            if name == "cloudwatch_lag" and not isinstance(answer, str):
                reason = "CloudWatch has no value: only a read replica reports it"
            found.append(unavailable(name, reason, source))
    return found


# --- standby lag ---------------------------------------------------------------------------

# Asked on the primary: one row for each standby. replay_lag_seconds is empty when a standby
# has had nothing new to apply for a while; bytes_behind is always measured. pg_basebackup is
# a copy still being made.
STANDBYS = (
    "SELECT application_name, state, sync_state,"
    " extract(epoch FROM replay_lag)::float AS replay_lag_seconds,"
    " pg_wal_lsn_diff(CASE WHEN pg_is_in_recovery() THEN pg_last_wal_replay_lsn()"
    "   ELSE pg_current_wal_lsn() END, replay_lsn)::bigint AS bytes_behind"
    " FROM pg_stat_replication WHERE application_name <> 'pg_basebackup'")

# Asked on the standby itself.
OWN_LAG = """
SELECT EXISTS (SELECT FROM pg_stat_wal_receiver WHERE status = 'streaming') AS receiving,
       pg_wal_lsn_diff(pg_last_wal_receive_lsn(), pg_last_wal_replay_lsn())::bigint
         AS bytes_waiting,
       extract(epoch FROM now() - pg_last_xact_replay_timestamp())::float AS last_change_age
"""


def lag_on_standby(row: dict) -> list[Reading]:
    """last_change_age also grows when the primary has nothing to do, so it only counts as
    lag while something received is still waiting to be applied."""
    source = "PostgreSQL, measured on the standby itself"
    age, waiting = row["last_change_age"], row["bytes_waiting"]
    if not row["receiving"] or waiting is None:
        reason = "the standby receives nothing from its primary, so its lag cannot be known"
        if age is not None:
            reason += f"; the last change it applied is {age:.0f} s old"
        return [unavailable("replica_lag_seconds", reason, source),
                unavailable("replica_lag_bytes", reason, source)]
    if waiting <= 0:
        return [ok("replica_lag_seconds", 0, source, "everything it received is applied"),
                ok("replica_lag_bytes", 0, source)]
    behind = ok("replica_lag_bytes", waiting, source, "received but not applied yet")
    if age is None:
        return [unavailable("replica_lag_seconds", "no change was applied since the standby "
                            "started", source), behind]
    return [ok("replica_lag_seconds", age, source, "the age of the last change it applied"), behind]


def lag_on_primary(rows: list[dict]) -> list[Reading]:
    """With several standbys: the one that is furthest behind."""
    source = "PostgreSQL, measured on the primary"
    if not rows:
        return [unavailable(name, "no standby is connected, so there is no lag to measure",
                            source) for name in ("replica_lag_seconds", "replica_lag_bytes")]
    seconds = [row["replay_lag_seconds"] for row in rows if row["replay_lag_seconds"] is not None]
    behind = [row["bytes_behind"] for row in rows if row["bytes_behind"] is not None]
    return [ok("replica_lag_seconds", max(seconds), source) if seconds else
            unavailable("replica_lag_seconds", "nothing new to measure: the standby has had "
                        "nothing to apply for a while", source),
            ok("replica_lag_bytes", max(behind), source) if behind else
            unavailable("replica_lag_bytes", "the standby has not reported yet", source)]


def lag(conn: psycopg.Connection) -> list[Reading]:
    if _one(conn, "SELECT pg_is_in_recovery() AS standby")["standby"]:
        return lag_on_standby(_one(conn, OWN_LAG))
    return lag_on_primary(conn.cursor(row_factory=dict_row).execute(STANDBYS).fetchall())


def deadlocks(conn: psycopg.Connection) -> dict:
    """How often PostgreSQL ended a circle of sessions that waited for each other."""
    return _one(conn, "SELECT deadlocks, stats_reset::text AS counted_since"
                      " FROM pg_stat_database WHERE datname = current_database()")


# --- all of them ---------------------------------------------------------------------------

def _measured(names: list[str], measure, *arguments) -> list[Reading]:
    """One number that fails must not hide the others."""
    try:
        return measure(*arguments)
    except psycopg.errors.InsufficientPrivilege:
        reason = "the login may not read it"
    except psycopg.Error as error:
        reason = f"the database could not say ({type(error).__name__})"
    return [unavailable(name, reason, "PostgreSQL") for name in names]


def read() -> list[Reading]:
    """Every number of the current database. Never raises, and writes nothing."""
    from_database = [([n for n in UNITS if n.startswith("connect")], connections),
                     (["read_latency", "write_latency"], latency),
                     (["replica_lag_seconds", "replica_lag_bytes"], lag)]
    found = storage()
    try:
        with connect("monitor", autocommit=True, retries=0) as conn:
            for names, measure in from_database:
                found += _measured(names, measure, conn)
    except NotConfigured as problem:
        found += [unavailable(name, str(problem), "none")
                  for names, _ in from_database for name in names]
    except psycopg.Error as error:
        done = {reading.name for reading in found}
        found += [unavailable(name, explain_failure(error), "PostgreSQL")
                  for names, _ in from_database for name in names if name not in done]
    order = list(UNITS)
    return sorted(found, key=lambda reading: order.index(reading.name))
