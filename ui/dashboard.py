"""The web page. It talks only to the API, at API_URL.

Text from the model, the database and the runbooks is shown with st.text, st.code or
tables, never as markdown, so it cannot add links or images to the page.
"""

import json
import os
from urllib.parse import quote

import httpx
import streamlit as st

API_URL = os.environ.get("API_URL", "http://localhost:8000")
SYMPTOM = "Finding a customer's orders is slow"
STATUS_LABELS = {
    "awaiting_approval": "Waiting for your approval",
    "completed": "Completed",
    "escalated": "Escalated: a person needs to look",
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
        return 0, "The API took too long. Check the case again before retrying."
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


# --- pieces used on several pages --------------------------------------------

def current_case() -> dict | None:
    """The case being worked on, read fresh from the API."""
    with st.expander("Open another case by its ID"):
        typed = st.text_input("Case ID").strip()
        if st.button("Open case") and typed:
            st.session_state.case_id = typed
    case_id = st.session_state.get("case_id")
    if not case_id:
        st.info("No case yet. Start one on the Investigate page.")
        return None
    return api("GET", f"/cases/{quote(case_id, safe='')}")


def show_status(case: dict) -> None:
    st.subheader(STATUS_LABELS.get(case["status"], case["status"]))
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
    if "the index already exists" in reasons:
        st.info("To run the story again, press Reset on the Demo controls page.")


# --- pages -------------------------------------------------------------------

def investigate() -> None:
    st.header("Investigate")
    question = st.text_area("What is wrong?", SYMPTOM, max_chars=500)
    if st.button("Investigate", type="primary"):
        with st.spinner("Collecting evidence..."):
            case = api("POST", "/cases", json={"question": question})
        if case:
            st.session_state.case_id = case["case_id"]
    case = current_case()
    if not case:
        return
    show_status(case)

    diagnosis = case.get("diagnosis") or {}
    if diagnosis:
        kinds = {"slow_query": "Slow query", "lock_wait": "Waiting on a lock"}
        st.write("**Diagnosis:**", kinds.get(diagnosis["diagnosis"], "Unknown"))
        st.write("**Evidence**")
        for line in diagnosis["evidence"]:
            st.text(f"- {line}")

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

    cited = diagnosis.get("runbook_ids") or []
    if cited:
        st.write("**Runbooks cited**")
        for runbook in case.get("runbooks") or []:
            if runbook["doc_id"] in cited:
                with st.expander(f"{runbook['doc_id']}, version {runbook['version']}"):
                    st.text(runbook["text"])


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

    diagnosis = case["diagnosis"]
    st.write("**Exact SQL that would run**")
    st.code(offer["sql"], language="sql", wrap_lines=True)
    st.write("**Risk:**", diagnosis["risk"].capitalize())
    st.write("**How to undo it**")
    st.code(diagnosis["rollback"], language=None)
    st.write("**Trade-offs**")
    for line in diagnosis["trade_offs"]:
        st.text(f"- {line}")
    st.write(f"**Expiry:** an approval is valid for {offer['approval_minutes']} minutes "
             "after you click Approve, and is used once.")

    if case["status"] != "awaiting_approval":
        return
    if st.session_state.role != "approver":
        st.info("Only the approver key can approve or reject.")
        return
    left, right = st.columns(2)
    answer = None
    if left.button("Approve", type="primary"):
        answer = "approve"
    if right.button("Reject"):
        answer = "reject"
    if answer:
        with st.spinner("Working: measure, change, measure again..."):
            result = api("POST", f"/cases/{quote(case['case_id'], safe='')}/{answer}")
        if result:
            st.session_state.message = (
                f"Your answer was saved. Case status: {STATUS_LABELS[result['status']]}. "
                "See the Results page.")
            st.rerun()


def results() -> None:
    st.header("Results")
    case = current_case()
    if not case:
        return
    show_status(case)
    run = case.get("execution") or {}
    before, after = run.get("before"), run.get("after")
    if not before or not after:
        st.info("There is no before and after measurement for this case.")
        return

    left, middle, right = st.columns(3)
    left.metric("Before", f"{before['median_ms']} ms")
    middle.metric("After", f"{after['median_ms']} ms")
    right.metric("Faster by", f"{run['improvement_percent']}%")
    st.write("**Same results as before:**", "Yes" if run["same_results"] else "No")
    st.bar_chart({"Run": ["1. Before", "2. After"],
                  "Median time (ms)": [before["median_ms"], after["median_ms"]]},
                 x="Run", y="Median time (ms)")


def demo_controls() -> None:
    st.header("Demo controls")
    if st.session_state.role == "approver":
        st.write("**Lock wait:** one session locks an order and a second one waits. "
                 "It releases itself after 120 seconds.")
        if st.button("Lock") and (done := api("POST", "/demo/lock")):
            st.success(f"Session {done['waiter_pid']} is now waiting for session "
                       f"{done['blocker_pid']}. Go to Investigate.")
        if st.button("Release") and (done := api("POST", "/demo/release")):
            st.success("Released." if done["released"] else "Nothing was locked.")
        st.write("**Start again:** remove the index and run the slow query again.")
        if st.button("Reset"):
            with st.spinner("Resetting..."):
                done = api("POST", "/demo/reset")
            if done:
                st.session_state.pop("case_id", None)
                st.success(f"Reset done. The slow query takes {done['q1_median_ms']} ms.")
    else:
        st.info("Only the approver key can lock, release or reset.")

    sql_box()


def sql_box() -> None:
    st.write("**Try your own SQL.** A SELECT shows its result. Anything that could change "
             "the database is refused.")
    sql = st.text_area("SQL", "SELECT * FROM orders LIMIT 5", max_chars=5000)
    st.caption("Examples to copy")
    st.code("SELECT status, count(*) FROM orders GROUP BY status\n"
            "DROP TABLE orders\nDELETE FROM orders", language="sql")
    if not st.button("Run SQL"):
        return
    status, body = send("POST", "/sql", st.session_state.key, json={"sql": sql})
    if status != 200:
        st.error(explain(status, body))
        return
    table = {}
    for number, name in enumerate(body["columns"]):
        label = f"{name} ({number + 1})" if name in table else name
        table[label] = [row[number] for row in body["rows"]]
    st.success(f"{len(body['rows'])} rows" + (" (only the first ones)." if body["more"] else "."))
    st.dataframe(table)


def audit_and_metrics() -> None:
    st.header("Audit and metrics")
    if st.button("Check database connection") and (health := api("GET", "/database/health")):
        if health["healthy"]:
            st.success("Every login can connect to the database.")
        else:
            st.error("At least one login cannot connect.")
        st.dataframe(health["logins"])
        if usage := health["connections"]:
            st.write(f"Connections in use: {usage['used']} of {usage['maximum']}")
    totals = api("GET", "/metrics")
    if totals:
        model = totals["model"]
        cost = model["estimated_cost_usd"]
        columns = st.columns(4)
        columns[0].metric("Model calls", model["calls"])
        columns[1].metric("Input tokens", model["input_tokens"])
        columns[2].metric("Output tokens", model["output_tokens"])
        columns[3].metric("Estimated cost", "unknown" if cost is None else f"${cost}")
        st.write("**Cases by status**")
        st.dataframe([{"status": name, "cases": n} for name, n in totals["cases"].items()])
        st.write("**Tool calls, time and errors**")
        st.dataframe(totals["tools"])

    # A button, because reading these also runs tools and adds audit lines.
    st.write("**Database right now**")
    if st.button("Load top queries and index usage") and (now := api("GET", "/database")):
        top, usage = now["top_queries"], now["index_usage"]
        st.write("Top queries")
        if top["status"] == "ok":
            st.dataframe(top["data"])
        else:
            st.warning(f"Unavailable: {top['reason']}")
        if usage["status"] == "ok":
            st.write("Tables")
            st.dataframe(usage["data"]["tables"])
            st.write("Indexes")
            st.dataframe(usage["data"]["indexes"])
        else:
            st.warning(f"Unavailable: {usage['reason']}")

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

page = st.sidebar.radio("Page", list(PAGES))
st.sidebar.caption(f"Signed in as {st.session_state.role}")
if "message" in st.session_state:
    st.success(st.session_state.pop("message"))
PAGES[page]()
