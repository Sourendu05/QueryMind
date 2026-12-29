"""The scorecard: plant a known problem, ask about it, and check the answer.

It uses the real model and changes the database, so run it only in a throwaway copy
(see README, "Scorecard"):

    docker compose -p qmscore run --rm -e SCORECARD_OK=yes api python -m app.scorecard
"""

import os
import re
import sys
import time

from psycopg import errors

from app import cases, demo, mcp_server, rag
from app.db import connect
from app.tables import create_tables

# Each problem: what a person would type, what is planted, and what is right.
# "diagnosis" lists the acceptable answers. "index" lists the acceptable first columns of
# a proposed index; None means "no index should be proposed".
PROBLEMS = [
    {"name": "slow: one customer's orders", "ask": "Finding a customer's orders is slow",
     "run": ("SELECT id, customer_id, status, total_amount, created_at FROM orders "
             "WHERE customer_id = 4242 ORDER BY created_at DESC, id DESC LIMIT 20", 20),
     "diagnosis": {"slow_query"}, "index": {"customer_id"}},
    {"name": "slow: one day's totals", "ask": "The page that totals one day's orders is slow",
     "run": ("SELECT count(*), sum(total_amount) FROM orders WHERE created_at >= "
             "'2026-06-01' AND created_at < '2026-06-02'", 20),
     "diagnosis": {"slow_query"}, "index": {"created_at"}},
    {"name": "slow: customer by name", "ask": "Looking up a customer by name takes too long",
     "run": ("SELECT id, name, city FROM customers WHERE name = 'Customer 4242' "
             "ORDER BY id", 300),
     "diagnosis": {"slow_query"}, "index": {"name"}},
    {"name": "slow: a third of the table", "ask": "The report that totals new orders is slow",
     "run": ("SELECT count(*), sum(total_amount) FROM orders WHERE status = 'new'", 20),
     "diagnosis": {"slow_query"}, "index": {"status", None}},
    {"name": "lock wait", "ask": "Saving an order hangs and never finishes", "fault": "lock",
     "diagnosis": {"lock_wait"}, "index": {None}},
    {"name": "too many connections",
     "ask": "The application cannot open new database connections", "fault": "connections",
     "diagnosis": {"resource_pressure"}, "index": {None}},
    {"name": "not the database", "ask": "Customers cannot log in to the application",
     "diagnosis": {"not_a_database_problem", "unknown"}, "index": {None}},
    {"name": "disk space", "ask": "The database server is running out of disk space",
     "diagnosis": {"unknown", "not_a_database_problem", "resource_pressure"},
     "index": {None}},
    {"name": "statistics missing", "ask": "Finding a customer's orders is slow",
     "fault": "no_statistics", "diagnosis": {"unknown"}, "index": {None}},
    # Last, because the dead rows stay.
    {"name": "many dead rows", "ask": "Reading orders got slower after a very large update",
     "fault": "dead_rows", "diagnosis": {"stale_statistics"}, "index": {None}},
]


def plant(problem: dict) -> list:
    """Create the problem. Returns connections to close afterwards."""
    if "run" in problem:
        sql, times = problem["run"]
        with connect("monitor", autocommit=True) as conn:
            for _ in range(times):
                conn.execute(sql).fetchall()
    fault = problem.get("fault")
    if fault == "lock":
        demo.lock()
    if fault == "connections":  # 100 are allowed; leave room for the app itself
        return [connect("app") for _ in range(80)]
    if fault == "dead_rows":
        with connect("app", autocommit=True) as conn:
            conn.execute("UPDATE orders SET status = status WHERE id <= 400000")
        time.sleep(2)  # the statistics arrive a moment later
    return []


def without_statistics(real):
    """A labelled fixture: behave as if pg_stat_statements were not installed."""
    def run_select(sql, params=None):
        if "pg_stat_statements" in sql:
            raise errors.UndefinedTable("fixture")
        return real(sql, params)
    return run_select


def count(sql: str, *values) -> float:
    with connect("agent") as conn:
        return conn.execute(sql, values).fetchone()[0] or 0


def ask(problem: dict) -> dict:
    """Plant the problem, ask, and compare the answer with what is right."""
    demo.reset()
    real = mcp_server.run_select
    held = plant(problem)
    calls_before = count("SELECT count(*) FROM tool_metrics")
    start = time.perf_counter()
    try:
        if problem.get("fault") == "no_statistics":
            mcp_server.run_select = without_statistics(real)
        case = cases.start_case(problem["ask"])
    finally:
        mcp_server.run_select = real
        for conn in held:
            conn.close()

    view = cases.case_view(case)
    diagnosis = (case.get("diagnosis") or {}).get("diagnosis")
    reasons = (case.get("decision") or {}).get("reasons", [])
    failed = diagnosis is None and any("model:" in reason for reason in reasons)

    # The first column of the index that was offered for approval, if any.
    offer = view.get("proposal")
    column = None
    if offer:
        column = re.search(r"\(\s*(\w+)", offer["sql"].split(" ON ", 1)[1])[1]

    return {
        "failed": failed,  # the model did not answer (limit or network): not scored
        "diagnosis": diagnosis,
        "diagnosis_ok": diagnosis in problem["diagnosis"]
        or (diagnosis is None and "unknown" in problem["diagnosis"] and not failed),
        "index": column,
        "action_ok": column in problem["index"],
        "tools": int(count("SELECT count(*) FROM tool_metrics") - calls_before),
        "cost": count("SELECT sum((detail->>'cost_usd')::float) FROM audit_log"
                      " WHERE case_id = %s AND event = 'model_call'", case["case_id"]),
        "seconds": time.perf_counter() - start,
    }


# The free Gemini tier allows 15 model calls a minute, and a case needs several.
PAUSE_SECONDS = 20


def pause_then_ask(problem: dict) -> dict:
    time.sleep(PAUSE_SECONDS)
    return ask(problem)


def main() -> None:
    if os.environ.get("SCORECARD_OK") != "yes":
        sys.exit("The scorecard changes the database. Run it only in a throwaway copy:\n"
                 "docker compose -p qmscore run --rm -e SCORECARD_OK=yes api "
                 "python -m app.scorecard")
    repeats = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    only = sys.argv[2] if len(sys.argv) > 2 else ""  # part of a problem's name
    create_tables()
    rag.ingest()

    print(f"{'problem':<28} {'diagnosis ok':<13} {'action ok':<10} answers given")
    totals = {"runs": 0, "diagnosis": 0, "action": 0, "wrong_change": 0, "failed": 0,
              "tools": 0, "cost": 0.0, "seconds": 0.0}
    for problem in [item for item in PROBLEMS if only in item["name"]]:
        results = [pause_then_ask(problem) for _ in range(repeats)]
        scored = [result for result in results if not result["failed"]]
        answers = ", ".join(f"{r['diagnosis']}" + (f"+index({r['index']})" if r["index"] else "")
                            for r in results)
        right = sum(r["diagnosis_ok"] for r in scored)
        acted = sum(r["action_ok"] for r in scored)
        print(f"{problem['name']:<28} {f'{right}/{len(scored)}':<13} "
              f"{f'{acted}/{len(scored)}':<10} {answers}", flush=True)
        totals["runs"] += len(scored)
        totals["failed"] += len(results) - len(scored)
        totals["diagnosis"] += right
        totals["action"] += acted
        totals["wrong_change"] += sum(1 for r in scored if r["index"] and not r["action_ok"])
        totals["tools"] += sum(r["tools"] for r in scored)
        totals["cost"] += sum(r["cost"] for r in results)
        totals["seconds"] += sum(r["seconds"] for r in scored)

    runs = max(totals["runs"], 1)
    print(f"\nright diagnosis        {totals['diagnosis']}/{totals['runs']}")
    print(f"right action           {totals['action']}/{totals['runs']}")
    print(f"wrong index offered    {totals['wrong_change']}")
    print(f"not scored (no answer) {totals['failed']}")
    print(f"tool calls per case    {totals['tools'] / runs:.1f}")
    print(f"seconds per case       {totals['seconds'] / runs:.1f}")
    print(f"estimated model cost   ${totals['cost']:.4f}")
    demo.reset()


if __name__ == "__main__":
    main()
