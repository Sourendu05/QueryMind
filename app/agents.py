"""The workflow, built with LangGraph. Each step is a plain function (a "role").

monitoring -> query -> lock -> replication -> optimization -> validation
                                        then: approval -> execute -> verify

Each role gets the case (State) and returns the parts it changed. Collection and checks
are plain Python; the model only interprets, in `optimization`.

python -m app.agents "finding a customer's orders is slow"
python -m app.agents --show CASE_ID
"""

import asyncio
import json
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from mcp import Client

from app import executor, llm
from app.audit import audit, set_status
from app.mcp_server import server
from app.policy import Diagnosis, decide, next_steps
from app.queries import CHANGES


class State(TypedDict, total=False):
    """One case. LangGraph saves it in the database after every step."""
    case_id: str
    question: str
    status: str
    facts: dict      # everything collected by plain Python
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


def call_tool(name: str, arguments: dict | None = None) -> dict:
    """Call one MCP tool and wait for the answer."""
    return asyncio.run(_call_through_mcp(name, arguments or {}))


def note_missing(facts: dict, what: str) -> None:
    facts.setdefault("missing", []).append(what)


def gather(facts: dict, name: str, arguments: dict | None = None):
    """Return a tool's data. A failure is noted as missing evidence, never filled in."""
    result = call_tool(name, arguments)
    if result["status"] != "ok":
        note_missing(facts, f"{name}: {result['reason']}")
        return None
    return result["data"]


def flatten(node: dict) -> list[dict]:
    """Turn the plan tree into a list, keeping only the few facts that matter."""
    step = {"node": node["Node Type"], "relation": node.get("Relation Name"),
            "filter": node.get("Filter"), "rows": node.get("Actual Rows"),
            "rows_removed": node.get("Rows Removed by Filter"),
            "loops": node.get("Actual Loops")}
    steps = [{name: value for name, value in step.items() if value is not None}]
    for child in node.get("Plans", []):
        steps += flatten(child)
    return steps


# --- roles: collect evidence -------------------------------------------------

def monitoring(state: State) -> State:
    set_status(state["case_id"], "investigating")
    facts = state["facts"]

    top_queries = gather(facts, "get_top_queries") or []
    # The slowest query that is on the allow-list.
    approved = [query for query in top_queries if query["query_id"]]
    facts["query_id"] = approved[0]["query_id"] if approved else None
    facts["query_stats"] = approved[:1]

    facts["connections"] = gather(facts, "get_connections")

    usage = gather(facts, "get_index_usage") or {"tables": [], "indexes": []}
    facts["tables"] = usage["tables"]
    facts["indexes"] = [index["definition"] for index in usage["indexes"]]
    facts["index_names"] = [index["index"] for index in usage["indexes"]]
    facts["invalid_indexes"] = [index["index"] for index in usage["indexes"]
                                if not index["valid"]]
    return {"status": "investigating", "facts": facts}


def query(state: State) -> State:
    facts = state["facts"]
    facts["plan"] = []
    if facts["query_id"]:
        data = gather(facts, "explain_query", {"query_id": facts["query_id"]})
        if data:
            facts["plan"] = flatten(data["plan"]["Plan"])
            facts["execution_ms"] = data["plan"].get("Execution Time")
    return {"facts": facts}


def lock(state: State) -> State:
    facts = state["facts"]
    facts["blockers"] = gather(facts, "find_blockers") or []
    return {"facts": facts}


def replication(state: State) -> State:
    facts = state["facts"]
    result = call_tool("get_replication_status")
    facts["replication"] = result
    # "unavailable" is normal (there is no standby). A broken check is not.
    if result["status"] == "error":
        note_missing(facts, f"get_replication_status: {result['reason']}")
    return {"facts": facts}


# --- roles: interpret and check ----------------------------------------------

def optimization(state: State) -> State:
    facts = state["facts"]
    if facts["blockers"]:
        topic = "waiting on a lock held by another session"
    else:
        topic = state["question"]
    facts["runbooks"] = gather(facts, "search_runbooks", {"question": topic}) or []

    try:
        answer, usage = llm.diagnose(state["question"], facts)
    except Exception as error:
        # Only the error type: messages can contain request details.
        note_missing(facts, f"model: {type(error).__name__}")
        return {"facts": facts, "diagnosis": None, "usage": {}}

    audit(state["case_id"], "model_call", usage)  # first: it cost money either way
    if answer is None:
        note_missing(facts, "model: the reply could not be read")
        return {"facts": facts, "diagnosis": None, "usage": usage}

    # The rollback command is fixed text: the model once invented an index name.
    change = CHANGES.get(answer.change_id)
    answer.rollback = f"A human runs: DROP INDEX {change.index_name};" if change else "none"
    return {"facts": facts, "diagnosis": answer.model_dump(), "usage": usage}


def validation(state: State) -> State:
    if state["diagnosis"] is None:
        decision = {"status": "escalated", "reasons": state["facts"]["missing"],
                    "change_id": None, "next_steps": next_steps(state["facts"])}
    else:
        decision = decide(Diagnosis(**state["diagnosis"]), state["facts"]).model_dump()

    if decision["status"] == "awaiting_approval":
        set_status(state["case_id"], "proposed", decision)
    set_status(state["case_id"], decision["status"], decision)

    changes = {"decision": decision, "status": decision["status"]}
    if decision["change_id"]:
        changes["sql_hash"] = executor.sql_hash(decision["change_id"])
    return changes


# --- roles: after a human answers --------------------------------------------

def approval(state: State) -> State:
    # interrupt() stops the workflow here and saves it until a human answers.
    # When it continues, this function runs again from the top.
    answer = interrupt({"case_id": state["case_id"],
                        "change_id": state["decision"]["change_id"]})
    if answer["decision"] != "approved":
        set_status(state["case_id"], "escalated", {"reason": "rejected by approver"})
        return {"status": "escalated", "execution": {"reason": "rejected by approver"}}
    set_status(state["case_id"], "executing")
    return {"status": "executing"}


def execute(state: State) -> State:
    result = executor.execute(state["case_id"], state["decision"]["change_id"],
                              state["sql_hash"])
    status = "verifying" if result["executed"] else "escalated"
    set_status(state["case_id"], status, {"reason": result.get("reason")})
    return {"status": status, "execution": result}


def verify(state: State) -> State:
    result = executor.verify(state["decision"]["change_id"], state["execution"])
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
    graph.add_node("monitoring", monitoring)
    graph.add_node("query", query)
    graph.add_node("lock", lock)
    graph.add_node("replication", replication)
    graph.add_node("optimization", optimization)
    graph.add_node("validation", validation)
    graph.add_node("approval", approval)
    graph.add_node("execute", execute)
    graph.add_node("verify", verify)

    graph.add_edge(START, "monitoring")
    graph.add_edge("monitoring", "query")
    graph.add_edge("query", "lock")
    graph.add_edge("lock", "replication")
    graph.add_edge("replication", "optimization")
    graph.add_edge("optimization", "validation")
    graph.add_conditional_edges("validation", after_validation, ["approval", END])
    graph.add_conditional_edges("approval", after_approval, ["execute", END])
    graph.add_conditional_edges("execute", after_execute, ["verify", END])
    graph.add_edge("verify", END)
    return graph.compile(checkpointer=checkpointer)


if __name__ == "__main__":
    from app import cases  # imported here because cases.py imports this file

    cases.command_line()
