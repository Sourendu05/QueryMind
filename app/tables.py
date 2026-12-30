"""All tables of the app's own database, created once when something starts.

audit_log is not here: db/agentdb.sql creates it, so the app cannot change it.
"""

import time

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row

from app.config import get_settings
from app.db import connect

# Any fixed number. Whoever holds it in the database is the one creating tables.
TABLES_LOCK = 8008


def create_tables() -> None:
    """Safe to run again: existing tables are left alone."""
    dimensions = get_settings().embedding_dim
    statements = [
        # One row per case, with its current status.
        """CREATE TABLE IF NOT EXISTS cases (
             id text PRIMARY KEY,
             status text NOT NULL,
             updated_at timestamptz NOT NULL DEFAULT now())""",
        # Added later, for the list of cases. Existing rows keep working without them.
        """ALTER TABLE cases
             ADD COLUMN IF NOT EXISTS question text,
             ADD COLUMN IF NOT EXISTS source text,
             ADD COLUMN IF NOT EXISTS signal text,
             ADD COLUMN IF NOT EXISTS parent_id text,
             ADD COLUMN IF NOT EXISTS database text NOT NULL DEFAULT 'shopdb',
             ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now(),
             ADD COLUMN IF NOT EXISTS hidden_at timestamptz""",  # deleted from the list
        # The real question and test query of a case, with their values (app/testquery.py).
        # Never shown to the model or a person. Erased when the case is deleted.
        """CREATE TABLE IF NOT EXISTS case_private (
             case_id text PRIMARY KEY,
             question text NOT NULL,
             sql text,
             typed boolean NOT NULL)""",
        # case_id is the primary key: one answer per case, so it is used only once.
        """CREATE TABLE IF NOT EXISTS approvals (
             case_id text PRIMARY KEY,
             decision text NOT NULL,
             action text NOT NULL,
             target text NOT NULL,
             sql_hash text NOT NULL,
             approver text NOT NULL,
             created_at timestamptz NOT NULL DEFAULT now(),
             expires_at timestamptz NOT NULL,
             used_at timestamptz)""",
        # An approval is for one database only.
        """ALTER TABLE approvals
             ADD COLUMN IF NOT EXISTS database text NOT NULL DEFAULT 'shopdb'""",
        # Set when a permission given in advance answered instead of a person.
        "ALTER TABLE approvals ADD COLUMN IF NOT EXISTS permission_id text",
        # What the agent may do on each database (app/modes.py). No row: only watch.
        """CREATE TABLE IF NOT EXISTS modes (
             database text PRIMARY KEY,
             mode text NOT NULL,
             actions text[] NOT NULL DEFAULT '{}',
             daily_limit int,
             expires_at timestamptz,
             permission_id text,
             note text,
             changed_at timestamptz NOT NULL DEFAULT now())""",
        # May a case's own test query be run there, or only planned?
        """ALTER TABLE modes
             ADD COLUMN IF NOT EXISTS test_queries boolean NOT NULL DEFAULT false""",
        # Which server all this was allowed for. Another address in .env starts in watch again.
        "ALTER TABLE modes ADD COLUMN IF NOT EXISTS address text",
        # How long each tool took, and whether it failed.
        """CREATE TABLE IF NOT EXISTS tool_metrics (
             id bigserial PRIMARY KEY,
             at timestamptz NOT NULL DEFAULT now(),
             tool text NOT NULL,
             duration_ms double precision NOT NULL,
             ok boolean NOT NULL,
             error text)""",
        # Runbook text and its vector.
        f"""CREATE TABLE IF NOT EXISTS runbook_chunks (
             doc_id text,
             chunk_no int,
             version text NOT NULL,
             model text NOT NULL,
             text text NOT NULL,
             embedding vector({dimensions}) NOT NULL,
             ingested_at timestamptz NOT NULL,
             PRIMARY KEY (doc_id, chunk_no))""",
    ]
    with connect("agent", autocommit=True) as conn:
        # The API and a command can start together; only one may create tables at a time.
        # Asking again and again avoids a deadlock that waiting inside SQL could cause.
        while not conn.execute("SELECT pg_try_advisory_lock(%s)", (TABLES_LOCK,)).fetchone()[0]:
            time.sleep(0.2)
        for statement in statements:
            conn.execute(statement)
        # LangGraph makes its own checkpoint tables.
        conn.row_factory = dict_row
        PostgresSaver(conn).setup()
    # Closing the connection frees the lock.
