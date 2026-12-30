"""A case's own test query, for a slow query that was never recorded.

A person pastes it, or the model describes it in a form and code builds it. Its handle is
always "own". It is only planned, or run read-only for at most 5 seconds at a time.

The real question and the query with its values are saved in the table case_private. They
never go to the model, the audit log, the page or the saved workflow: those get "?" or
[value1] instead. Deleting the case erases them.
"""

import re
import statistics
import time
from contextlib import contextmanager
from typing import Literal

import psycopg
from psycopg import errors, sql
from psycopg.rows import dict_row
from pydantic import Field

from app import ask, modes
from app.benchmark import BenchmarkResult
from app.db import connect, current_database
from app.queries import OWN
from app.redact import clean_text, freeze_time, hide_values, remove_literals

RUNS = 15
MIN_RUNS = 3
MAX_MEASURING_SECONDS = 20  # after this no new run starts
SAMPLE = "[sample]"

SWITCHED_OFF = ("running test queries on this database is switched off, so the effect of a fix "
                "cannot be measured; an approver can allow it on the Databases page")
TOO_SLOW = "the test query takes longer than 5 seconds, so it cannot be measured safely"
# Two runs of these give different rows, with or without a new index.
CHANGING = re.compile(r"\b(random|clock_timestamp|statement_timestamp|localtimestamp|localtime|"
                      r"timeofday|gen_random_uuid|tablesample)\b",
                      re.IGNORECASE)


# --- the private record of a case ---------------------------------------------------

def save(case_id: str, question: str, typed_sql: str | None = None) -> None:
    """Called once when a case is opened. typed_sql comes from prepare()."""
    with connect("agent") as conn:
        conn.execute("INSERT INTO case_private (case_id, question, sql, typed)"
                     " VALUES (%s, %s, %s, %s)", (case_id, question, typed_sql, bool(typed_sql)))


def load(case_id: str | None) -> dict:
    """An empty dictionary for an older or deleted case."""
    with connect("agent") as conn:
        cursor = conn.cursor(row_factory=dict_row)
        return cursor.execute("SELECT question, sql, typed FROM case_private WHERE case_id = %s",
                              (case_id,)).fetchone() or {}


def forget(case_id: str) -> None:
    with connect("agent") as conn:
        conn.execute("DELETE FROM case_private WHERE case_id = %s", (case_id,))


def for_model(case_id: str, cleaned_question: str) -> str:
    """What the model reads: the question with [value1], and a pasted query with ?."""
    private = load(case_id)
    if not private:
        return cleaned_question
    text = clean_text(hide_values(private["question"])[0])
    if private["typed"]:
        text += (f"\n\nThe person pasted the slow query. Its handle is {OWN}. Values are shown "
                 f"as ?:\n{remove_literals(private['sql'])}")
    return text


# --- running it ----------------------------------------------------------------------

@contextmanager
def connection():
    """The read-only login that may run it. Without that login it can still be planned."""
    role = "reader" if modes.has_reader(current_database()) else "monitor"
    with connect(role) as conn:
        conn.read_only = True
        yield conn
        conn.rollback()


def why_not_run() -> str | None:
    """Why it may only be planned on the current database, or None."""
    return None if modes.get(current_database())["test_queries"] else SWITCHED_OFF


def why_not_compared(query: str) -> str | None:
    """Why two runs could give different rows although nothing is wrong, or None."""
    text = remove_literals(query)
    if CHANGING.search(text):
        return "the test query gives different results every time, so runs cannot be compared"
    # shortcut: rows that share the same sort value can still trade places at the limit;
    # the comparison of the results would then fail and a person decides.
    if re.search(r"\b(limit|fetch)\b", text, re.I) and not re.search(r"\border\s+by\b", text, re.I):
        return ("the test query takes some rows without sorting them, so results cannot be "
                "compared; add ORDER BY")
    return None


def explain(conn: psycopg.Connection, query: str, options: str) -> dict:
    """The plan of a query, as PostgreSQL reports it. "prepare" allows only one statement."""
    return conn.execute(f"EXPLAIN ({options}, FORMAT JSON) {query}",
                        prepare=True).fetchone()[0][0]


def look_at(query: str) -> tuple[dict, str | None]:
    """Run it once if allowed, else only plan it. Returns: the plan, why nothing can be proved."""
    problem = why_not_run()
    with connection() as conn:
        if not problem:
            try:
                return explain(conn, query, "ANALYZE, BUFFERS"), why_not_compared(query)
            except errors.QueryCanceled:
                problem = TOO_SLOW
                conn.rollback()
        return explain(conn, query, "COSTS"), problem


def prepare(typed: str) -> str:
    """Make a pasted query repeatable, and let the database check it without running it.

    Raises psycopg.Error with the database's own message.
    """
    with connection() as conn:
        moment = conn.execute("SELECT now()").fetchone()[0]
        query = freeze_time(typed, moment).rstrip("; \n\r\t")
        explain(conn, query, "COSTS")
    return query


def _fingerprint(conn: psycopg.Connection, query: str) -> tuple[int, str]:
    """The number of rows and a sum of their hashes, so their order does not matter.

    The database does the adding up: a large result never reaches this program.
    """
    rows, total = conn.execute(
        "SELECT count(*), coalesce(sum(hashtextextended(t::text, 0)), 0)"
        f" FROM (\n{query}\n) t", prepare=True).fetchone()
    conn.rollback()
    return rows, str(total)


def measure(case_id: str) -> BenchmarkResult:
    """Time the case's query as the database reports it: one warm-up, then up to 15 runs."""
    query = load(case_id).get("sql")
    if not query:
        raise ValueError("this case has no test query any more")
    timings = []
    with connection() as conn:
        rows, before = _fingerprint(conn, query)
        started = time.monotonic()
        while len(timings) <= RUNS and (len(timings) <= MIN_RUNS or
                                        time.monotonic() - started < MAX_MEASURING_SECONDS):
            plan = explain(conn, query, "ANALYZE, TIMING OFF, BUFFERS OFF")
            timings.append(plan["Execution Time"])
            conn.rollback()  # also takes back any setting the query changed
        stable = _fingerprint(conn, query) == (rows, before)
    timings = timings[1:]  # the first one filled the cache
    return BenchmarkResult(query_id=OWN, median_ms=round(statistics.median(timings), 3),
                           timings_ms=timings, runs=len(timings), row_count=rows,
                           result_hash=before if stable else None)


# --- built from the model's form --------------------------------------------------------

class SlowQuery(ask.DataQuestion):
    """The query the person complains about, as a form."""
    result: Literal["query"] = "query"
    reason: str = Field("", description="Leave this empty.")


class SlowQueryBuilder(ask.Builder):
    """Builds the query as an application would write it, so an index can help it."""

    def __init__(self, form, schema, question: str, values: list[str], conn, may_run: bool):
        super().__init__(form, schema, question, values)
        self.conn, self.may_run = conn, may_run
        # A fixed moment: "the last 30 days" must mean the same rows before and after a fix.
        self.now = sql.Literal(conn.execute("SELECT now()").fetchone()[0])
        self.not_used: list[str] = []
        self.assumed: list[str] = []  # conditions that are not in the question

    def _check_values(self) -> None:
        # "It takes 20 seconds": such a value is not part of the query.
        self.not_used = [f"[value{number}]" for number in range(1, len(self.values) + 1)
                         if number not in self.used]

    def _limit(self) -> tuple[int | None, str]:
        if not self.form.limit:
            return None, ""  # a limit nobody asked for would make it look fast
        text = self._real(self.form.limit)
        if not text.isdecimal() or not 1 <= int(text) < 2**31:
            raise ask.CannotRun("limit must be a whole number from the question")
        return int(text), ""

    def _compare_text(self, column, operator, text: str):
        return sql.SQL("{} {} {}").format(column, operator, self._add(text))

    def _asked(self, item, name: str) -> str:
        given = (item.value or "").strip()
        if given and given != SAMPLE:
            try:
                return super()._asked(item, name)
            except ask.CannotRun:
                # "Out of stock" means stock = 0. The person sees what was assumed.
                value = self._real(given)  # refuses a hidden value that does not exist
                self.assumed.append(f"{name} {item.operator} {value[:60]}")
                return value
        if not given:
            return super()._asked(item, name)
        if item.operator != "=":
            raise ask.CannotRun(f"{SAMPLE} works only with the operator =")
        if not self.may_run:
            raise ask.CannotRun(f"{SAMPLE} is not possible: running test queries on this "
                                "database is switched off")
        # shortcut: the first value found; a rare or a very common one can be timed
        # differently. The person can put the real value in the question.
        column, _, kind = self._column(item.column)
        found = self.conn.execute(sql.SQL("SELECT {} FROM {} WHERE {} IS NOT NULL LIMIT 1").format(
            column, self._source()[0], column)).fetchone()
        if not found:
            raise ask.CannotRun(f"{name} is always empty")
        self.assumed.append(f"{name} = one value that code picked from the table")
        return str(found[0])[:10] if kind == "date" else str(found[0])


def build(case_id: str, form: SlowQuery) -> tuple[str, SlowQueryBuilder]:
    """Turn the form into this case's query. Returns: the query, and what was assumed.

    Raises CannotRun. Its text goes to the model, so it holds no value.
    """
    private = load(case_id)
    if not private:
        raise ask.CannotRun("only a case can have a test query")
    if private["typed"]:
        raise ask.CannotRun(f"the person pasted the query; use the handle {OWN}")
    question, values = private["question"], hide_values(private["question"])[1]
    with connection() as conn:
        builder = SlowQueryBuilder(form, ask.read_schema(conn), question, values, conn,
                                   may_run=not why_not_run())
        try:
            query, parameters, _ = builder.build()
        except ask.CannotRun as problem:
            text = str(problem)
            for number, value in enumerate(values, start=1):
                if len(value) > 2:  # clean_text hides shorter numbers
                    text = text.replace(value[:60], f"[value{number}]")
            raise ask.CannotRun(clean_text(text))
        text = psycopg.ClientCursor(conn).mogrify(query, parameters)
    return text, builder


def keep(case_id: str, query: str) -> None:
    """Save a built query. A pasted one is never replaced."""
    with connect("agent") as conn:
        conn.execute("UPDATE case_private SET sql = %s WHERE case_id = %s AND NOT typed",
                     (query, case_id))
