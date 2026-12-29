"""The web page. It talks only to the API, at API_URL.

Text from the model, the database and the runbooks is shown with st.text, st.code or
tables, never as markdown, so it cannot add links or images to the page.
"""

import json
import os
import time
from urllib.parse import quote

import httpx
import streamlit as st

API_URL = os.environ.get("API_URL", "http://localhost:8000")
LAB = "shopdb"
SYMPTOM = "Finding a customer's orders is slow"
STATUS_SECONDS = 120  # how long a status is remembered; an absent server is slow to check
STATUS_LABELS = {
    "awaiting_approval": "Waiting for your approval",
    "verifying": "Fixed. Now measuring how the application's query really runs",
    "completed": "Completed",
    "escalated": "Escalated: a person needs to look",
}
DIAGNOSIS_LABELS = {
    "slow_query": "Slow query",
    "lock_wait": "Waiting on a lock",
    "resource_pressure": "The server is under pressure",
    "stale_statistics": "Dead rows or old statistics",
    "broken_index": "A broken index",
    "not_a_database_problem": "Not a database problem",
}


# --- talking to the API ------------------------------------------------------

def send(method: str, path: str, key: str, **options) -> tuple[int, object]:
    """Return (status code, body). Status 0 means the API did not answer."""
    if not key.isascii():
        return 401, None
    try:
        reply = httpx.request(method, API_URL + path, headers={"X-API-Key": key},
                              timeout=180, **options)
    except httpx.TimeoutException:
        return 0, ("The API is still working. Wait a moment, then look under 'Open an earlier "
                   "case'. Do not approve twice.")
    except httpx.HTTPError:
        return 0, "Cannot reach the API. Is it running?"
    try:
        return reply.status_code, reply.json()
    except ValueError:
        return reply.status_code, None


def explain(status: int, body) -> str:
    """A friendly message for a failed request."""
    if status == 0:
        return body
    detail = body.get("detail") if isinstance(body, dict) else None
    if status == 401:
        return "That access key was not accepted."
    if status == 422:
        return "Please check what you typed: it is too short or too long."
    if isinstance(detail, str):
        return detail[0].upper() + detail[1:] + "."
    return f"Something went wrong in the API (error {status}). Try again."


def api(method: str, path: str, **options):
    """Call the API. On failure show why and return None."""
    status, body = send(method, path, st.session_state.key, **options)
    if status == 200:
        return body
    if status == 401:  # the key stopped working
        st.session_state.clear()
        st.rerun()
    st.error(explain(status, body))
    return None


# --- which database ------------------------------------------------------------

def load_databases(fresh: bool = False) -> list[dict]:
    """Every database with its status. Remembered shortly: a remote check takes time."""
    seen = st.session_state.get("databases")
    if fresh or not seen or time.monotonic() - seen[0] > STATUS_SECONDS:
        with st.spinner("Checking the databases..."):
            rows = api("GET", "/databases")
        if rows is None:
            return []
        st.session_state.databases = seen = (time.monotonic(), rows)
    return seen[1]


def choose_database() -> None:
    """The sidebar menu. Only a person chooses; the model cannot."""
    rows = load_databases()
    working = [row["name"] for row in rows if row["connected"]]
    before = st.session_state.get("database", LAB)
    modes = {row["name"]: row["mode"] for row in rows}

    def label(name: str) -> str:
        if name not in working:
            return f"{name} (not connected)"
        return f"{name} ({modes.get(name, 'watch')})"

    # A database that was chosen stays chosen when its connection breaks. Falling back to
    # another one would send the next question to the wrong database.
    options = working if before in working else [before, *working]
    chosen = st.sidebar.selectbox("Database", options, index=options.index(before),
                                  format_func=label)
    if chosen != before:
        st.session_state.pop("case_id", None)  # a case belongs to one database
    st.session_state.database = chosen
    down = [row["name"] for row in rows if not row["connected"]]
    if down:
        st.sidebar.caption(f"Not connected: {', '.join(down)}. See the Databases page.")
    if "auto" in modes.values():
        st.sidebar.warning("Auto is on. The agent fixes problems without asking.")
        if st.session_state.role == "approver" and st.sidebar.button("Stop Auto now"):
            done = api("POST", "/automation/stop")
            if done:
                st.session_state.pop("databases", None)
                st.session_state.message = f"Auto stopped on: {', '.join(done['stopped'])}."
                st.rerun()
    if chosen != LAB:
        st.sidebar.caption("Table names and cleaned query text of this database are sent to "
                           "the AI model. Use only data you are allowed to share.")


# --- pieces used on several pages --------------------------------------------

def current_case() -> dict | None:
    """The case being worked on, read fresh from the API."""
    with st.expander("Open an earlier case"):
        earlier_cases()
    case_id = st.session_state.get("case_id")
    if not case_id:
        st.info("No case yet. Start one on the Investigate page.")
        return None
    return api("GET", f"/cases/{quote(case_id, safe='')}")


def earlier_cases() -> None:
    # Cases from older versions are not in the list, but their ID still opens them.
    typed = st.text_input("Case ID").strip()
    if st.button("Open this ID") and typed:
        st.session_state.case_id = typed
    rows = api("GET", "/cases", params={"database": st.session_state.database})
    if not rows:
        st.write("No earlier cases.")
        return
    labels = {}
    for row in rows:
        status = STATUS_LABELS.get(row["status"], row["status"])
        by = "" if row["source"] == "person" else f" (opened by {row['source']})"
        by += ", fixed by Auto" if row["automatic"] else ""
        labels[row["case_id"]] = f"{status}: {row['question'][:70]}{by}"
    chosen = st.selectbox("Recent cases", list(labels), format_func=labels.get)
    if st.button("Open case"):
        st.session_state.case_id = chosen


def show_status(case: dict) -> None:
    st.subheader(STATUS_LABELS.get(case["status"], case["status"]))
    st.text(f"Database: {case['database']}")
    st.caption("Case ID")
    st.code(case["case_id"], language=None)
    reasons = (case.get("decision") or {}).get("reasons") or []
    reason = (case.get("execution") or {}).get("reason")
    for text in reasons + ([reason] if reason else []):
        st.text(f"Why: {text}")
    steps = (case.get("decision") or {}).get("next_steps") or []
    if steps:
        st.write("**What you can try next** (nothing here runs by itself)")
        for text in steps:
            st.text(f"- {text}")
    if any("already exists" in text for text in reasons):
        st.info("To run the story again, press Reset on the Demo controls page.")
    if case.get("follow_up"):
        st.info("The change did not help enough, so the agent looked again in a new case:")
        st.code(case["follow_up"], language=None)


# --- Investigate -------------------------------------------------------------

def investigate() -> None:
    st.header("Investigate")
    database = st.session_state.database
    question = st.text_area(f"What is wrong with {database}?",
                            SYMPTOM if database == LAB else "", max_chars=500,
                            placeholder="Say what you were doing, for example: "
                                        "listing one supplier's products is slow")
    if st.button("Investigate", type="primary"):
        with st.spinner("The agent is looking around..."):
            case = api("POST", "/cases",
                       json={"question": question, "database": database})
        if case:
            st.session_state.case_id = case["case_id"]
    case = current_case()
    if not case:
        return
    show_status(case)
    show_diagnosis(case)
    show_steps(case)
    show_evidence(case)
    show_runbooks(case)


def show_diagnosis(case: dict) -> None:
    diagnosis = case.get("diagnosis")
    if not diagnosis:
        return
    st.write("**Diagnosis:**", DIAGNOSIS_LABELS.get(diagnosis["diagnosis"], "Unknown"))
    st.text(diagnosis.get("answer", ""))
    st.write("**Evidence**")
    for line in diagnosis["evidence"]:
        st.text(f"- {line}")


def show_steps(case: dict) -> None:
    """Every tool call, in order. "agent" steps were chosen by the model."""
    if case.get("trace"):
        st.write("**What was looked at, step by step**")
        st.dataframe(case["trace"])


def show_evidence(case: dict) -> None:
    """What was collected from the database."""
    for blocked in case.get("blockers") or []:
        st.warning(f"Session {blocked['waiter_pid']} is waiting for session "
                   f"{blocked['blocker_pid']}. Nothing is ended automatically.")
        st.dataframe([blocked])
    if case.get("plan"):
        st.write("**Execution plan** (how the database ran the query)")
        st.dataframe(case["plan"])
    if case.get("query_stats"):
        st.write("**Query statistics**")
        st.dataframe(case["query_stats"])
    show_replication(case.get("replication"))


def show_replication(replication: dict | None) -> None:
    """How far the standby database is behind, or why that is not known."""
    if not replication:
        return  # cases saved before this was collected
    st.write("**Replication** (a standby copy of the database)")
    if replication["status"] == "ok":
        st.dataframe(replication["data"])
        st.caption("bytes_behind is data the standby has not applied yet. The seconds are "
                   "empty when there has been nothing new to measure.")
    else:
        st.text(f"{replication['status'].capitalize()}: {replication['reason']}")


def show_runbooks(case: dict) -> None:
    cited = (case.get("diagnosis") or {}).get("runbook_ids") or []
    if not cited:
        return
    st.write("**Runbooks cited**")
    for runbook in case.get("runbooks") or []:
        if runbook["doc_id"] in cited:
            with st.expander(f"{runbook['doc_id']}, version {runbook['version']}"):
                st.text(runbook["text"])


# --- Databases ----------------------------------------------------------------

def yes_no(value) -> str:
    return "Yes" if value else "No"


def databases_page() -> None:
    st.header("Databases")
    fresh = st.button("Check again")
    rows = load_databases(fresh)
    for row in rows:
        show_database(row)
    st.caption("To add a PostgreSQL database, list it in .env. The README shows how.")
    with st.expander(f"Details: this app's own logins for {LAB}"):
        st.write("The app uses a different login, with few rights, for each kind of work.")
        if st.button("Check the logins"):
            logins = api("GET", "/databases/logins")
            if logins:
                st.dataframe(logins)


def show_database(row: dict) -> None:
    with st.container(border=True):
        st.subheader(row["name"])
        if not row["connected"]:
            st.error("Not connected")
            st.text(f"Why: {row['problem']}")
            return
        st.success(f"Connected in {row['ms']} ms")
        kind = "standby copy" if row["standby"] else "primary"
        st.text(f"PostgreSQL {row['version'].split()[0]}, {kind}, {row['connections_used']} of "
                f"{row['connections_maximum']} connections in use")
        st.dataframe([{
            "Encrypted": yes_no(row["encrypted"]),
            "Finds slow queries": yes_no(row["query_statistics"]),
            "Tests index ideas": yes_no(row["index_dry_run"]),
            "SQL box": yes_no(row["sql_box"]),
            "Can be changed": yes_no(row["can_change"])}])
        for warning in row["warnings"]:
            st.text(f"Note: {warning}")
        show_mode(row)


MODES = {"watch": "Watch: find problems and advise",
         "ask": "Ask: prepare a fix and wait for my approval",
         "auto": "Auto: fix without asking, within limits"}
FIXES = {"create_index": "Create a missing index", "analyze": "Refresh old statistics",
         "vacuum": "Clean up dead rows", "reindex": "Rebuild a broken index"}


def show_mode(row: dict) -> None:
    """What the agent may do here, and for an approver the way to change it."""
    name = row["name"]
    st.write(f"**What the agent may do:** {MODES[row['mode']]}")
    if row["mode"] == "auto":
        st.text(f"Allowed: {', '.join(FIXES[kind] for kind in row['actions'])}. At most "
                f"{row['daily_limit']} a day ({row['used_today']} used in the last 24 hours), "
                f"until {row['expires_at'][:16].replace('T', ' ')} UTC.")
    if row["note"]:
        st.text(f"Note: {row['note']}")
    if name == LAB:
        st.caption("The lab always asks, and only creates indexes.")
        return
    if not row["can_change"]:
        st.caption("There is no login for making changes, so the agent can only watch. The "
                   "README shows how to add one.")
        return
    if st.session_state.role != "approver":
        return
    with st.expander("Change this"):
        change_mode(name, row["mode"])


def change_mode(name: str, now: str) -> None:
    mode = st.radio("Mode", list(MODES), index=list(MODES).index(now),
                    format_func=MODES.get, key=f"mode-{name}")
    body = {"mode": mode}
    if mode == "auto":
        st.write("You approve these fixes in advance. Every one is still checked, measured "
                 "and written to the audit log. The agent never deletes anything.")
        body["actions"] = st.multiselect("Fixes it may run", list(FIXES), list(FIXES),
                                         format_func=FIXES.get, key=f"fixes-{name}")
        body["daily_limit"] = st.number_input("At most this many a day", 1, 10, 3,
                                              key=f"limit-{name}")
        body["days"] = st.number_input("For how many days", 1, 30, 7, key=f"days-{name}")
    if st.button("Save", key=f"save-{name}") and api("PUT", f"/databases/{name}/mode",
                                                     json=body):
        st.session_state.pop("databases", None)
        st.session_state.message = f"{name} is now in {mode} mode."
        st.rerun()


# --- Proposal ----------------------------------------------------------------

def proposal() -> None:
    st.header("Proposal")
    case = current_case()
    if not case:
        return
    show_status(case)
    offer = case.get("proposal")
    if not offer:
        st.info("This case proposes no change.")
        return
    show_offer(offer, case["diagnosis"], case["undo"])

    if case["status"] != "awaiting_approval":
        return
    if st.session_state.role != "approver":
        st.info("Only the approver key can approve or reject.")
        return
    approve_or_reject(case["case_id"])


def show_offer(offer: dict, diagnosis: dict, undo: str) -> None:
    """What would run, and what it costs."""
    st.write("**Exact SQL that would run**")
    st.code(offer["sql"], language="sql", wrap_lines=True)
    if offer.get("why"):
        st.text(f"Why: {offer['why']}")
    if offer["action"] == "create_index":
        st.write("**Dry run** (the index does not exist yet)")
        st.text(f"Planner cost {offer['cost_before']:.0f} now, {offer['cost_after']:.0f} "
                "with the index.")
        proof = (f"test query {offer['test_query']}" if offer.get("test_query") else
                 "the next real runs of the application's own query, for up to 24 hours")
    else:
        proof = "the database's own numbers, right after the fix"
    st.write(f"**Proof after approval:** {proof}.")
    st.write("**Risk:**", diagnosis["risk"].capitalize())
    st.write("**How to undo it**")
    st.code(undo, language=None)
    st.write("**Trade-offs**")
    for line in diagnosis["trade_offs"]:
        st.text(f"- {line}")
    st.write(f"**Expiry:** approve within {offer['approval_minutes']} minutes of this "
             "proposal. An approval is used once.")


def approve_or_reject(case_id: str) -> None:
    left, right = st.columns(2)
    answer = None
    if left.button("Approve", type="primary"):
        answer = "approve"
    if right.button("Reject"):
        answer = "reject"
    if not answer:
        return
    with st.spinner("Working: measure, change, measure again..."):
        result = api("POST", f"/cases/{quote(case_id, safe='')}/{answer}")
    if result:
        # Shown after the page reloads with the new status.
        st.session_state.message = (
            f"Your answer was saved. Case status: {STATUS_LABELS[result['status']]}. "
            "See the Results page.")
        st.rerun()


# --- Results -----------------------------------------------------------------

def results() -> None:
    st.header("Results")
    case = current_case()
    if not case:
        return
    show_status(case)
    report_button(case["case_id"])
    run = case.get("execution") or {}
    before = run.get("before")
    after = run.get("after")
    if case["status"] == "verifying" and before:
        st.info("The index is built. The proof comes from the application's own query: at "
                "least 5 new runs are needed. Look again later.")
        return
    if not before or not after:
        st.info("There is no before and after measurement for this case.")
        return
    if "median_ms" not in before:
        show_numbers(run)
        return

    left, middle, right = st.columns(3)
    left.metric("Before", f"{before['median_ms']} ms")
    middle.metric("After", f"{after['median_ms']} ms")
    right.metric("Faster by", f"{run['improvement_percent']}%")
    st.write("**Same results as before:**", "Yes" if run["same_results"] else "No")
    st.bar_chart({"Run": ["1. Before", "2. After"],
                  "Median time (ms)": [before["median_ms"], after["median_ms"]]},
                 x="Run", y="Median time (ms)")


def show_numbers(run: dict) -> None:
    """The proof on a database outside the lab."""
    before, after = run["before"], run["after"]
    if "mean_ms" in before:
        left, middle, right = st.columns(3)
        left.metric("Average before (all runs so far)", f"{before['mean_ms']} ms")
        middle.metric("Average after", f"{after['mean_ms']} ms")
        right.metric("Faster by", f"{run['improvement_percent']}%")
        st.caption(f"Measured on {after['calls']} real runs since the index was ready. "
                   "\"Before\" is the average since the database's statistics began. Results are "
                   "not compared here: the query belongs to the application, so it is not run "
                   "by this app.")
        return
    st.dataframe([{"When": "Before", **before}, {"When": "After", **after}])


def report_button(case_id: str) -> None:
    """The whole case as one Markdown file, for the handover."""
    report = api("GET", f"/cases/{quote(case_id, safe='')}/report")
    if report:
        st.download_button("Download the incident report", report["markdown"],
                           file_name=f"incident-{case_id[:8]}.md")


# --- Demo controls -----------------------------------------------------------

def demo_controls() -> None:
    st.header("Demo controls")
    if st.session_state.database != LAB:
        st.info(f"The demo buttons only work on {LAB}. Other databases have none.")
    elif st.session_state.role == "approver":
        demo_buttons()
    else:
        st.info("Only the approver key can lock, release or reset.")
    sql_box()


def demo_buttons() -> None:
    st.write("**Lock wait:** one session locks an order and a second one waits. "
             "It releases itself after 120 seconds.")
    if st.button("Lock"):
        done = api("POST", "/demo/lock")
        if done:
            st.success(f"Session {done['waiter_pid']} is now waiting for session "
                       f"{done['blocker_pid']}. Go to Investigate.")
    if st.button("Release"):
        done = api("POST", "/demo/release")
        if done:
            st.success("Released." if done["released"] else "Nothing was locked.")

    slow_query_button()

    st.write("**Start again:** remove the agent's indexes and run the slow query again.")
    if st.button("Reset"):
        with st.spinner("Resetting..."):
            done = api("POST", "/demo/reset")
        if done:
            st.session_state.pop("case_id", None)
            st.success(f"Reset done. The slow query takes {done['q1_median_ms']} ms.")


def slow_query_button() -> None:
    st.write("**Another slow query:** run one test query many times, then ask about it.")
    queries = api("GET", "/demo/queries")
    if not queries:
        return
    titles = {query["query_id"]: query["title"].capitalize() for query in queries}
    chosen = st.selectbox("Test query", list(titles), format_func=titles.get)
    if st.button("Run it"):
        done = api("POST", f"/demo/slow/{chosen}")
        if done:
            st.success(f"Done: {done['title']} takes {done['median_ms']} ms. "
                       "Now describe it on the Investigate page.")


def sql_box() -> None:
    database = st.session_state.database
    status = next((row for row in load_databases() if row["name"] == database), None)
    if not status or not status["sql_box"]:
        st.info(f"{database} has no login for the SQL box.")
        return
    st.write("**Try your own SQL.** A SELECT shows its result. Anything that could change "
             "the database is refused.")
    example = ("SELECT * FROM orders LIMIT 5" if database == LAB else
               "SELECT table_name FROM information_schema.tables "
               "WHERE table_schema = 'public'")
    sql = st.text_area(f"SQL for {database}", example, max_chars=5000)
    if database == LAB:
        st.caption("Examples to copy")
        st.code("SELECT status, count(*) FROM orders GROUP BY status\n"
                "DROP TABLE orders\nDELETE FROM orders", language="sql")
    if st.button("Run SQL"):
        result = api("POST", "/sql", json={"sql": sql, "database": database})
        if result:
            show_sql_result(result)


def show_sql_result(result: dict) -> None:
    table = {}
    for number, name in enumerate(result["columns"]):
        # Two columns can have the same name; a table here needs different ones.
        label = f"{name} ({number + 1})" if name in table else name
        table[label] = [row[number] for row in result["rows"]]
    note = " (the rest is not shown)." if result["more"] else "."
    st.success(f"{len(result['rows'])} rows{note}")
    st.dataframe(table)


# --- Audit and metrics -------------------------------------------------------

def audit_and_metrics() -> None:
    st.header("Audit and metrics")
    totals()
    database_now()
    audit_log()


def totals() -> None:
    metrics = api("GET", "/metrics")
    if not metrics:
        return
    model = metrics["model"]
    cost = model["estimated_cost_usd"]
    columns = st.columns(4)
    columns[0].metric("Model calls", model["calls"])
    columns[1].metric("Input tokens", model["input_tokens"])
    columns[2].metric("Output tokens", model["output_tokens"])
    columns[3].metric("Estimated cost", "unknown" if cost is None else f"${cost}")
    st.caption("Model figures count the agent's calls, not runbook search.")
    st.write("**Cases by status**")
    st.dataframe([{"status": name, "cases": n} for name, n in metrics["cases"].items()])
    st.write("**Tool calls, time and errors**")
    st.dataframe(metrics["tools"])


def database_now() -> None:
    st.write(f"**{st.session_state.database} right now**")
    # A button, because reading these also runs tools and adds audit lines.
    if not st.button("Load top queries and index usage"):
        return
    now = api("GET", "/database", params={"database": st.session_state.database})
    if not now:
        return
    top = now["top_queries"]
    st.write("Top queries")
    if top["status"] == "ok":
        st.dataframe(top["data"])
    else:
        st.warning(f"Unavailable: {top['reason']}")

    usage = now["index_usage"]
    if usage["status"] == "ok":
        st.write("Tables")
        st.dataframe(usage["data"]["tables"])
        st.write("Indexes")
        st.dataframe(usage["data"]["indexes"])
    else:
        st.warning(f"Unavailable: {usage['reason']}")


def audit_log() -> None:
    st.write("**Audit log** (newest first, times in UTC)")
    rows = api("GET", "/audit?limit=200")
    if rows:
        for row in rows:
            row["detail"] = json.dumps(row["detail"])
        st.dataframe(rows)


# --- sign in, then the menu --------------------------------------------------

def sign_in() -> None:
    with st.form("sign_in"):
        key = st.text_input("Access key", type="password").strip()
        if not st.form_submit_button("Sign in"):
            return
    if not key:
        st.error("Type your access key.")
        return
    status, body = send("GET", "/me", key)
    if status != 200:
        st.error(explain(status, body))
        return
    st.session_state.key = key  # kept only for this browser tab
    st.session_state.role = body["role"]
    st.rerun()


PAGES = {
    "Investigate": investigate,
    "Databases": databases_page,
    "Proposal": proposal,
    "Results": results,
    "Demo controls": demo_controls,
    "Audit and metrics": audit_and_metrics,
}

st.set_page_config(page_title="QueryMind", layout="wide")
st.title("QueryMind")

if "key" not in st.session_state:
    sign_in()
    st.stop()  # nothing else is shown until the API accepts the key

choose_database()
page = st.sidebar.radio("Page", list(PAGES))
st.sidebar.caption(f"Signed in as {st.session_state.role}")
if "message" in st.session_state:
    st.success(st.session_state.pop("message"))
PAGES[page]()
