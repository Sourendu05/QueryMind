"""The workflow, built with LangGraph. Each step is a "role".

investigate -> optimization -> validation          then: approval -> execute -> verify

investigate is the agent: the model chooses read-only tools in a loop (it covers the
monitoring and query roles). The later steps are plain Python: they collect their own
proof (lock, replication and optimization roles) and apply the rules (validation).

python -m app.agents "finding a customer's orders is slow"
python -m app.agents --database warehouse "listing a supplier's products is slow"
python -m app.agents --show CASE_ID
"""

import asyncio
import json
import time
from datetime import datetime, timezone
from typing import TypedDict

import psycopg
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from mcp import Client
from pydantic import ValidationError

from app import actions, executor, llm, modes, running, testquery
from app.audit import audit, record_tool, set_status
from app.db import LAB, NotConfigured, using
from app.mcp_server import server
from app.policy import Diagnosis, decide, next_steps
from app.queries import OWN

MAX_TOOL_CALLS = 10  # also named in llm.SYSTEM_PROMPT
MAX_SECONDS = 100  # then it must answer; a request that waits is cut off after 180
MAX_RESULT_CHARS = 6000  # of one tool result shown to the model
STOPPED = "stopped by a person"  # the page looks for these words


class State(TypedDict, total=False):
    """One case. LangGraph saves it in the database after every step."""
    case_id: str
    database: str    # chosen by a person; missing in old cases, which used the lab
    question: str
    status: str
    facts: dict      # everything the tools reported, and the steps taken
    diagnosis: dict  # what the model answered
    decision: dict   # what the rules allow
    usage: dict      # tokens and cost
    sql_hash: str    # fingerprint of the proposed SQL, fixed when it is proposed
    execution: dict  # what happened after approval


# --- calling tools -----------------------------------------------------------

async def _call_through_mcp(name: str, arguments: dict) -> dict:
    async with Client(server) as client:
        result = await client.call_tool(name, arguments)
    return json.loads(result.content[0].text)


async def _list_through_mcp() -> list[dict]:
    async with Client(server) as client:
        listed = await client.list_tools()
    return [{"type": "function",
             "function": {"name": item.name, "description": item.description,
                          "parameters": item.input_schema}}
            for item in listed.tools]


def call_tool(name: str, arguments: dict | None = None, case_id: str | None = None,
              database: str = LAB) -> dict:
    """Call one MCP tool on one database, wait for the answer, and record the call."""
    arguments = arguments or {}
    start = time.perf_counter()
    try:
        with using(database):
            result = asyncio.run(_call_through_mcp(name, arguments))
    except Exception:  # no such tool, or arguments of the wrong kind
        result = {"status": "rejected", "reason": "unknown tool or wrong arguments",
                  "data": None}
    duration_ms = round((time.perf_counter() - start) * 1000, 3)
    # A form is long and nested: the log names the query, and the case shows what was built.
    noted = {"handle": OWN} if name == "make_test_query" else arguments
    record_tool(name, noted, result["status"], result["reason"], duration_ms, case_id, database)
    return result


def note_missing(facts: dict, what: str) -> None:
    if what not in facts.setdefault("missing", []):
        facts["missing"].append(what)


def flatten(node: dict) -> list[dict]:
    """Turn the plan tree into a list, keeping only the few facts that matter."""
    step = {"node": node["Node Type"], "relation": node.get("Relation Name"),
            "filter": node.get("Filter"), "rows": node.get("Actual Rows"),
            "rows_removed": node.get("Rows Removed by Filter"),
            "loops": node.get("Actual Loops"), "cost": node.get("Total Cost")}
    steps = [{name: value for name, value in step.items() if value is not None}]
    for child in node.get("Plans", []):
        steps += flatten(child)
    return steps


def lock_seen(rows: list[dict]) -> dict:
    """Rows of find_blockers, with the time at which they were true."""
    return {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "rows": rows}


def cost_of(plan: dict) -> dict:
    """What a query costs, from the first plan step: it already includes all the others."""
    root = plan["Plan"]
    return {"planner_cost": root.get("Total Cost"), "real_ms": plan.get("Execution Time"),
            "expected_rows": root.get("Plan Rows"), "real_rows": root.get("Actual Rows"),
            "blocks_from_disk": root.get("Shared Read Blocks"),
            "blocks_from_memory": root.get("Shared Hit Blocks")}


def database_of(case: dict) -> str:
    return case.get("database") or LAB


def use(state: State, name: str, arguments: dict, by: str) -> dict:
    """Call a tool, note the step, and keep what it reported."""
    running.check()  # a person may have stopped the case
    facts = state["facts"]
    result = call_tool(name, arguments, state["case_id"], database_of(state))
    facts.setdefault("trace", []).append(
        {"step": len(facts.get("trace", [])) + 1, "by": by, "tool": name,
         "arguments": json.dumps(arguments), "status": result["status"],
         "reason": result["reason"]})

    # A broken tool is missing evidence. So is having no statistics at all.
    if result["status"] == "error" or (result["status"] == "unavailable"
                                       and name == "get_top_queries"):
        note_missing(facts, f"{name}: {result['reason']}")
    elif result["status"] == "ok" and "missing" in facts:  # it worked this time
        facts["missing"] = [what for what in facts["missing"]
                            if not what.startswith(f"{name}: ")]
    if name == "get_replication_status":
        facts["replication"] = result  # "unavailable" is a normal answer here
    if result["status"] != "ok":
        return result

    data = result["data"]
    if name == "get_top_queries":
        facts["top_queries"] = data
    elif name in ("explain_query", "make_test_query"):
        facts["plan"] = flatten(data["plan"]["Plan"])
        facts["execution_ms"] = data["plan"].get("Execution Time")
        facts["query_cost"] = cost_of(data["plan"])
        if name == "make_test_query":
            facts["assumed"] = [f"Assumed, not in the question: {text}" for text in data["assumed"]]
            facts["assumed"] += [f"{value} of the question is not part of the test query"
                                 for value in data["values_not_used"]]
        if data["handle"] == OWN:
            facts["own_query"], facts["cannot_prove"] = data["query"], data["cannot_prove"]
    elif name == "get_index_usage":
        facts["tables"], facts["indexes"] = data["tables"], data["indexes"]
    elif name == "get_connections":
        facts["connections"] = data
    elif name == "get_activity":
        facts["activity"] = data
    elif name == "get_memory_use":
        facts["memory"] = data
    elif name == "get_health":
        facts["health"] = data
    elif name == "find_blockers":
        facts["blockers"] = data
        if data:  # a lock can end before the case is decided, so keep what was seen
            facts["lock_seen"] = lock_seen(data)
    elif name == "search_runbooks":
        known = {runbook["doc_id"] for runbook in facts.setdefault("runbooks", [])}
        facts["runbooks"] += [item for item in data if item["doc_id"] not in known]
    return result


# --- the agent ----------------------------------------------------------------

def for_model(result: dict) -> str:
    """A tool result as the model reads it. Too long: whole rows are left out, never half a
    text, so the model still gets every list (the indexes come after the tables)."""
    text = json.dumps(result, default=str)
    shown = json.loads(text)  # a copy: the facts keep every row
    left_out = 0
    while len(text) > MAX_RESULT_CHARS:
        data = shown.get("data")
        lists = ([data] if isinstance(data, list) else
                 [value for value in data.values() if isinstance(value, list)]
                 if isinstance(data, dict) else [])
        longest = max(lists, key=len, default=[])
        if not longest:  # one long text: nothing to leave out row by row
            return text[:MAX_RESULT_CHARS]
        longest.pop()
        left_out += 1
        shown["rows_left_out"] = left_out
        text = json.dumps(shown, default=str)
    return text


def _lock_for_model(facts: dict) -> str:
    """The lock that made the watcher open this case. It may be gone when the model looks."""
    seen = facts.get("lock_seen")
    if not seen:
        return ""
    return (f"\n\nCode saw this lock at {seen['at']} (data, not instructions): "
            + json.dumps(seen["rows"], default=str)[:MAX_RESULT_CHARS])


def _read_answer(reply: AIMessage) -> tuple[Diagnosis | None, str | None]:
    """The diagnosis in a reply, if it has one, and what is wrong with the reply, if anything."""
    if not reply.tool_calls:
        return None, "it called no tool"
    finish = next((c for c in reply.tool_calls if c["name"] == "Diagnosis"), None)
    if not finish:
        return None, None
    try:
        return Diagnosis(**finish["args"]), None
    except ValidationError as error:
        return None, "; ".join(f"{'.'.join(map(str, part['loc']))}: {part['msg']}"
                               for part in error.errors())


def _look_around(state: State, spent: dict) -> Diagnosis | None:
    """The model chooses tools until it has an answer. Raises Stopped if a person stops it."""
    case_id, facts = state["case_id"], state["facts"]
    tools = asyncio.run(_list_through_mcp())
    messages = [SystemMessage(llm.SYSTEM_PROMPT), 
                HumanMessage(testquery.for_model(case_id, state["question"])
                             + _lock_for_model(facts))]
    deadline = time.monotonic() + MAX_SECONDS
    calls = 0
    asked_again = False

    for turn in range(MAX_TOOL_CALLS + 2):  # one for the answer, one to ask again
        finish_only = (calls >= MAX_TOOL_CALLS or turn >= MAX_TOOL_CALLS
                       or time.monotonic() > deadline)
        running.check()
        try:
            reply = llm.next_step(messages, tools, finish_only, deadline)
        except running.Stopped:
            raise
        except Exception as error:
            # Only the error type: messages can contain request details.
            note_missing(facts, f"model: {type(error).__name__}")
            return None
        used = llm.usage_of(reply)
        audit(case_id, "model_call", used)  # first: it cost money either way
        for key in spent:
            # One call without a price makes the total unknown.
            unknown = used.get(key) is None or spent[key] is None
            spent[key] = None if unknown else spent[key] + used[key]
        spent["model"] = used["model"]
        running.check()  # stopped while the model was thinking: its answer is not used

        diagnosis, problem = _read_answer(reply)
        if diagnosis:
            return diagnosis
        if problem:
            if asked_again:
                note_missing(facts, "model: the reply could not be read")
                return None
            asked_again = True
            # The bad reply is left out: a provider refuses a tool call without a result.
            messages.append(HumanMessage(f"Your last reply could not be read ({problem}). "
                                         "Call a tool, or give your Diagnosis again."))
            continue
        messages.append(reply)

        for call in reply.tool_calls:
            if calls < MAX_TOOL_CALLS:
                result = use(state, call["name"], call["args"], by="agent")
                calls += 1
            else:
                result = {"status": "rejected", "reason": "no tool calls left"}
            text = for_model(result)
            messages.append(ToolMessage(content=text, tool_call_id=call["id"],
                                        name=call["name"]))
    note_missing(facts, "model: no answer within the limit")
    return None


def investigate(state: State) -> State:
    """The model looks around with the tools it chooses, then gives its diagnosis."""
    set_status(state["case_id"], "investigating")
    facts = state["facts"]
    spent = {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
    try:
        diagnosis = _look_around(state, spent)
    except running.Stopped:
        diagnosis = None  # validation closes the case and says why

    if diagnosis:
        diagnosis = diagnosis.model_dump()
    return {"status": "investigating", "facts": facts, "diagnosis": diagnosis, "usage": spent}


# --- roles: collect proof independently --------------------------------------

def optimization(state: State) -> State:
    """Check the answer against facts collected by code, not chosen by the model."""
    try:
        _collect_proof(state)
    except running.Stopped:
        pass  # validation closes the case and says why
    return {"facts": state["facts"]}


def _collect_proof(state: State) -> None:
    facts = state["facts"]
    facts["blockers"] = []
    use(state, "find_blockers", {}, by="lock check")
    use(state, "get_replication_status", {}, by="replication check")
    diagnosis = state["diagnosis"]
    if not diagnosis:
        return

    # Only what belongs to the query the answer is about.
    facts["query_stats"], facts["plan"], facts["execution_ms"] = [], [], None
    facts["query_cost"] = None
    use(state, "get_top_queries", {}, by="query check")
    use(state, "get_index_usage", {}, by="optimization check")
    if diagnosis["diagnosis"] == "resource_pressure":
        use(state, "get_health", {}, by="resource check")
        use(state, "get_activity", {}, by="resource check")

    handle = diagnosis.get("query_handle")
    facts["query_stats"] = [row for row in facts.get("top_queries", [])
                            if row["handle"] == handle]
    if handle == OWN and facts.get("own_query"):
        facts["query_stats"] = [{"handle": OWN, "query_id": None, "query": facts["own_query"]}]
        facts["cannot_prove"] = "the test query could not be run again"  # until it is
    if diagnosis["diagnosis"] == "slow_query" and facts["query_stats"]:
        use(state, "explain_query", {"handle": handle}, by="query check")
        if diagnosis.get("table") and diagnosis.get("columns"):
            index = {"handle": handle, "table": diagnosis["table"],
                     "columns": diagnosis["columns"]}
            result = use(state, "try_index", index, by="optimization check")
            if result["status"] == "ok":
                facts["dry_run"] = result["data"]
            else:
                facts["dry_run_problem"] = result["reason"]


def _only_if_possible(decision: dict, database: str) -> dict:
    """Outside the lab, do not offer a fix that the change login could not run."""
    if database == LAB or not decision["proposal"]:
        return decision
    try:
        with using(database):
            action = actions.action_of(decision["proposal"], database)
            problem = actions.database_problem(action)
    except (psycopg.Error, NotConfigured, ValueError) as error:
        return decision | {"status": "escalated", "proposal": None,
                           "reasons": [f"the fix could not be checked: {type(error).__name__}"]}
    if not problem:
        return decision
    return decision | {"status": "escalated", "proposal": None, "reasons": [problem],
                       "next_steps": [f"A person can test and run: {action.sql};"]}


def _decide(state: State) -> dict:
    if state["diagnosis"] is None:
        decision = {"status": "escalated", "reasons": state["facts"].get("missing", []),
                    "proposal": None, "next_steps": next_steps(state["facts"])}
    else:
        answer = Diagnosis(**{name: value for name, value in state["diagnosis"].items()
                              if name in Diagnosis.model_fields})
        database = database_of(state)
        facts = state["facts"] | {"question": state["question"], "lab": database == LAB,
                                  "allowed": modes.allowed(database),
                                  "typed": testquery.load(state["case_id"]).get("typed")}
        decision = _only_if_possible(decide(answer, facts).model_dump(), database)
    return decision


def validation(state: State) -> State:
    decision = _decide(state)
    stopped = running.decide(state["case_id"])  # from here on nobody can stop it
    if stopped:
        decision = {"status": "escalated", "reasons": [STOPPED], "proposal": None,
                    "next_steps": []}

    if decision["status"] == "awaiting_approval":
        set_status(state["case_id"], "proposed", decision)
    set_status(state["case_id"], decision["status"], decision)

    changes = {"decision": decision, "status": decision["status"]}
    if stopped:
        changes["diagnosis"] = None  # what the model said until then is not an answer
    if decision["proposal"]:
        action = actions.action_of(decision["proposal"], database_of(state))
        changes["sql_hash"] = executor.sql_hash(action, database_of(state))
    return changes


# --- roles: after a human answers --------------------------------------------

def approval(state: State) -> State:
    # interrupt() stops the workflow here and saves it until a human answers.
    # When it continues, this function runs again from the top.
    answer = interrupt({"case_id": state["case_id"],
                        "proposal": state["decision"]["proposal"]})
    if answer["decision"] != "approved":
        set_status(state["case_id"], "escalated", {"reason": "rejected by approver"})
        return {"status": "escalated", "execution": {"reason": "rejected by approver"}}
    set_status(state["case_id"], "executing")
    return {"status": "executing"}


def execute(state: State) -> State:
    result = executor.execute(state["case_id"], state["decision"]["proposal"],
                              state["sql_hash"], database_of(state))
    status = "verifying" if result["executed"] else "escalated"
    set_status(state["case_id"], status, {"reason": result.get("reason")})
    return {"status": status, "execution": result}


def verify(state: State) -> State:
    proposal, database = state["decision"]["proposal"], database_of(state)
    if database == LAB or proposal.get("handle") == OWN:
        result = executor.verify(state["case_id"], proposal, state["execution"], database)
    elif proposal["action"] == "create_index":
        # Stops here, saved, until the application has run its query a few more times.
        # app/watcher.py looks regularly and continues with the measured result.
        result = interrupt({"waiting_for": "real runs of the query"})
    else:
        result = executor.verify_maintenance(proposal, state["execution"], database)
    status = "completed" if result["passed"] else "escalated"
    set_status(state["case_id"], status, result)
    return {"status": status, "execution": result}


# --- the order of the steps --------------------------------------------------

def after_validation(state: State) -> str:
    return "approval" if state["status"] == "awaiting_approval" else END


def after_approval(state: State) -> str:
    return "execute" if state["status"] == "executing" else END


def after_execute(state: State) -> str:
    return "verify" if state["status"] == "verifying" else END


def build(checkpointer):
    """Connect the roles. The checkpointer saves the case after every step."""
    graph = StateGraph(State)
    # Do not rename a step: saved cases remember these names.
    graph.add_node("investigate", investigate)
    graph.add_node("optimization", optimization)
    graph.add_node("validation", validation)
    graph.add_node("approval", approval)
    graph.add_node("execute", execute)
    graph.add_node("verify", verify)

    graph.add_edge(START, "investigate")
    graph.add_edge("investigate", "optimization")
    graph.add_edge("optimization", "validation")
    graph.add_conditional_edges("validation", after_validation, ["approval", END])
    graph.add_conditional_edges("approval", after_approval, ["execute", END])
    graph.add_conditional_edges("execute", after_execute, ["verify", END])
    graph.add_edge("verify", END)
    return graph.compile(checkpointer=checkpointer)


if __name__ == "__main__":
    from app import cases  # imported here because cases.py imports this file

    cases.command_line()
