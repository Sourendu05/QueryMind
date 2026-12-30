"""Index proposals. The model may only name a table and columns; this file writes the SQL.

Every name is checked before it reaches a statement, and again before anything runs.
"""

import re

from pydantic import BaseModel

from app.db import connect

ALLOWED_TABLES = ("orders", "customers")
TABLE = re.compile(r"[a-z_][a-z0-9_]{0,62}")
MAX_COLUMNS = 3
PREFIX = "qm_idx_"  # demo_reset() removes indexes that start with this
COLUMN = re.compile(r"\s*([a-z_][a-z0-9_]*)(?:\s+(asc|desc))?\s*", re.IGNORECASE)


class IndexSpec(BaseModel, frozen=True):
    table: str
    columns: tuple[str, ...]  # each "name" or "name DESC"
    outside_lab: bool = False

    @property
    def kind(self) -> str:
        return "create_index"

    @property
    def column_names(self) -> list[str]:
        return [column.split()[0] for column in self.columns]

    @property
    def name(self) -> str:
        return f"{PREFIX}{self.table}_{'_'.join(self.column_names)}"[:63]

    @property
    def dry_run_sql(self) -> str:
        if not self.outside_lab:
            return self.sql
        # Quoted, because a foreign table or column can have a name such as "order".
        columns = ", ".join(" ".join([f'"{part}"' if number == 0 else part
                                      for number, part in enumerate(column.split())])
                            for column in self.columns)
        return f'CREATE INDEX "{self.name}" ON public."{self.table}" ({columns})'

    @property
    def sql(self) -> str:
        if self.outside_lab:  # built while the application keeps writing
            return self.dry_run_sql.replace("CREATE INDEX", "CREATE INDEX CONCURRENTLY", 1)
        return f"CREATE INDEX {self.name} ON public.{self.table} ({', '.join(self.columns)})"


def make_spec(table: str, columns: list[str], any_table: bool = False) -> IndexSpec:
    """Check the names and put them in one form. Raises ValueError with the reason.

    any_table is for every database except the lab.
    """
    if any_table and not TABLE.fullmatch(table or ""):
        raise ValueError("that is not a table name")
    if not any_table and table not in ALLOWED_TABLES:
        raise ValueError("this table may not be indexed")
    if not 1 <= len(columns) <= MAX_COLUMNS:
        raise ValueError(f"an index needs 1 to {MAX_COLUMNS} columns")
    clean = []
    for column in columns:
        found = COLUMN.fullmatch(column)
        if not found:
            raise ValueError("that is not a column name")
        name = found[1].lower()
        clean.append(f"{name} DESC" if (found[2] or "").lower() == "desc" else name)
    spec = IndexSpec(table=table, columns=tuple(clean), outside_lab=any_table)
    if len(set(spec.column_names)) != len(spec.column_names):
        raise ValueError("a column is named twice")
    return spec


def database_problem(spec: IndexSpec) -> str | None:
    """Why this index cannot be created on the database as it is now, or None."""
    with connect("monitor", autocommit=True) as conn:
        known = {row[0] for row in conn.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_schema = 'public' AND table_name = %s", (spec.table,))}
        existing = conn.execute(
            "SELECT i.relname, array_agg(a.attname::text ORDER BY k.position)"
            " FROM pg_index x"
            " JOIN pg_class i ON i.oid = x.indexrelid"
            " JOIN pg_class t ON t.oid = x.indrelid"
            " CROSS JOIN LATERAL unnest(x.indkey) WITH ORDINALITY AS k(number, position)"
            " JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = k.number"
            " WHERE t.relname = %s AND t.relnamespace = 'public'::regnamespace"
            # Only plain indexes count: one with a WHERE or on lower(name) cannot do this job,
            # and INCLUDE columns cannot be searched.
            " AND x.indpred IS NULL AND x.indexprs IS NULL AND k.position <= x.indnkeyatts"
            " GROUP BY i.relname", (spec.table,)).fetchall()

    if not known:
        return "there is no such table in the public schema, or it may not be read"
    missing = [name for name in spec.column_names if name not in known]
    if missing:
        return f"the table has no column {missing[0]}"
    # An index that already starts with the same columns does the same job.
    wanted = spec.column_names
    for name, columns in existing:
        if columns[:len(wanted)] == wanted:
            return f"an index with these columns already exists ({name})"
    return None


def query_number(handle: str) -> int | None:
    """PostgreSQL's queryid behind a handle such as s3fa9c1, or None if it is not one."""
    try:
        number = int(handle.removeprefix("s"), 16)
    except ValueError:
        return None
    if number >= 2**63:
        number -= 2**64
    return number if -2**63 <= number < 2**63 else None
