"""The four fixes the app can run. The SQL is always built here, from checked names.

create_index   a B-tree index (app/indexes.py)
analyze        refresh a table's statistics
vacuum         clean up dead rows, and refresh the statistics
reindex        rebuild a broken index

None of them changes a row, and none of them drops anything.
"""

from typing import Literal

from pydantic import BaseModel

from app import indexes
from app.db import LAB, connect

KINDS = ("create_index", "analyze", "vacuum", "reindex")
MAX_BYTES = 2 * 1024**3        # a bigger table is work for a person, at a quiet time
MAX_OPEN_SECONDS = 60          # a transaction open this long would make the fix wait
BUSY_CONNECTIONS = 0.8


class Maintenance(BaseModel, frozen=True):
    kind: Literal["analyze", "vacuum", "reindex"]
    table: str
    index: str | None = None

    @property
    def sql(self) -> str:
        if self.kind == "analyze":
            return f'ANALYZE public."{self.table}"'
        if self.kind == "vacuum":
            return f'VACUUM (ANALYZE) public."{self.table}"'
        return f'REINDEX INDEX CONCURRENTLY public."{self.index}"'


Action = indexes.IndexSpec | Maintenance


def action_of(proposal: dict, database: str = LAB) -> Action:
    """Rebuild the action from a saved proposal. Raises ValueError if it is not allowed."""
    kind = proposal.get("action") or "create_index"
    if kind == "create_index":
        return indexes.make_spec(proposal["table"], proposal["columns"],
                                 any_table=database != LAB)
    if database == LAB:
        raise ValueError("only an index may be created in the lab")
    if kind not in KINDS:
        raise ValueError("unknown action")
    for name in [proposal["table"]] + ([proposal.get("index")] if kind == "reindex" else []):
        if not indexes.TABLE.fullmatch(name or ""):
            raise ValueError("that is not a table or index name")
    return Maintenance(kind=kind, table=proposal["table"],
                       index=proposal.get("index") if kind == "reindex" else None)


# Asked as the login that would make the change, about the table it would change.
RIGHTS = """
SELECT pg_has_role(current_user, c.relowner, 'USAGE') AS owner,
       pg_table_size(c.oid) AS bytes
  FROM pg_class c
 WHERE c.relname = %s AND c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
"""


def database_problem(action: Action) -> str | None:
    """Why this fix cannot run on the current database as it is now, or None."""
    with connect("change", autocommit=True) as conn:
        row = conn.execute(RIGHTS, (action.table,)).fetchone()
        if row is None:
            return "there is no such ordinary table in the public schema"
        owner, size = row
        may = owner
        if not owner and conn.info.server_version >= 170000 and action.kind != "create_index":
            may = conn.execute("SELECT has_table_privilege(%s, 'MAINTAIN')",
                               (f'public."{action.table}"',)).fetchone()[0]
        if not may:
            return f"the change login may not run {action.kind} on {action.table}"
    if action.kind != "analyze" and size > MAX_BYTES:
        return "the table is larger than 2 GB; a person should choose a quiet time"
    if action.kind == "create_index":
        return indexes.database_problem(action)
    if action.kind == "reindex":
        return _reindex_problem(action)
    return None


def _reindex_problem(action: Maintenance) -> str | None:
    if action.index.endswith(("_ccnew", "_ccold")):
        return "this is left over from an interrupted rebuild; a person should remove it"
    with connect("monitor", autocommit=True) as conn:
        row = conn.execute(
            "SELECT x.indisvalid, EXISTS (SELECT FROM pg_stat_progress_create_index p"
            "  WHERE p.index_relid = x.indexrelid) FROM pg_index x"
            " WHERE x.indexrelid = to_regclass(%s) AND x.indrelid = to_regclass(%s)",
            (f'public."{action.index}"', f'public."{action.table}"')).fetchone()
    if row is None:
        return "there is no such index on this table"
    valid, being_built = row
    if being_built:
        return "somebody is building this index right now"
    return "the index is not broken any more" if valid else None


def too_busy() -> str | None:
    """Why now is a bad moment to change the current database, or None."""
    with connect("monitor", autocommit=True) as conn:
        used, limit, blocked, open_for = conn.execute(
            "SELECT count(*), current_setting('max_connections')::int,"
            " count(*) FILTER (WHERE cardinality(pg_blocking_pids(pid)) > 0),"
            " coalesce(max(extract(epoch FROM now() - xact_start))"
            "   FILTER (WHERE datname = current_database()), 0)::float"
            " FROM pg_stat_activity WHERE backend_type = 'client backend'").fetchone()
    if blocked:
        return "sessions are waiting for a lock"
    if used > limit * BUSY_CONNECTIONS:
        return "almost all connections are in use"
    if open_for > MAX_OPEN_SECONDS:
        return f"a transaction has been open for {open_for:.0f} seconds"
    return None
