"""An incident report in Markdown, built by code from what was saved for a case."""

from psycopg.rows import dict_row

from app import cases
from app.db import connect


def block(value) -> str:
    """Untrusted text (model, database, runbooks) only ever goes inside a code block,
    so it cannot add links or images to the report."""
    return "```text\n" + str(value).replace("```", "'''") + "\n```"


def events(case_id: str) -> list[dict]:
    """The audit lines of one case, oldest first."""
    with connect("agent") as conn:
        cursor = conn.cursor(row_factory=dict_row)
        return cursor.execute(
            "SELECT at, actor, event, detail FROM audit_log WHERE case_id = %s ORDER BY id",
            (case_id,)).fetchall()


def build(case: dict) -> str:
    view = cases.case_view(case)
    diagnosis = view["diagnosis"] or {}
    decision = view["decision"] or {}
    execution = view["execution"] or {}
    lines = [f"# Incident report: case {view['case_id']}", "",
             f"**Database:** {view['database']}", "",
             f"**Status:** {view['status']}", ""]

    def section(title: str, items: list) -> None:
        if items:
            lines.extend([f"## {title}", "", block("\n".join(map(str, items))), ""])

    section("What was reported", [view["question"]])
    section("Answer", [f"{diagnosis.get('diagnosis', 'none')}: {diagnosis.get('answer', '')}"])
    section("Evidence", diagnosis.get("evidence", []))
    section("What was looked at, in order",
            [f"{s['step']}. [{s['by']}] {s['tool']} {s['arguments']} -> {s['status']}"
             for s in view["trace"] or []])
    section("The case's own test query (values hidden)",
            [view["own_query"], *(view["assumed"] or [])]
            if view["own_query"] else [])
    proposal = view["proposal"]
    if proposal:
        section("Proposed change", [
            proposal["sql"], *([f"Why: {proposal['why']}"] if proposal.get("why") else []),
            *([f"Planner cost in the dry run: {proposal['cost_before']:.0f} -> "
               f"{proposal['cost_after']:.0f}"] if proposal.get("cost_before") else []),
            f"Undo: {cases.undo(view)}"])
    section("Why nothing more was done", decision.get("reasons", []))
    section("What a person can try", decision.get("next_steps", []))
    before, after = execution.get("before"), execution.get("after")
    if before and after and "median_ms" not in before:
        section("Measured result", [f"Before: {before}", f"After: {after}",
                                    f"Faster by: {execution.get('improvement_percent', '-')}%"])
    elif before and after:
        section("Measured result", [
            f"Median before: {before['median_ms']} ms", f"Median after: {after['median_ms']} ms",
            f"Faster by: {execution['improvement_percent']}%",
            "Same results: " + ("not compared, the data changed" if execution["same_results"] is None
                                else str(execution["same_results"]))])
    section("Runbooks cited", [f"{r['doc_id']} version {r['version']}"
                               for r in view["runbooks"] or []
                               if r["doc_id"] in diagnosis.get("runbook_ids", [])])

    history = events(view["case_id"])
    section("Approvals and changes (UTC)", [
        f"{e['at']:%Y-%m-%d %H:%M:%S} {e['actor']} {e['event']}" for e in history
        if e["event"].startswith(("status:", "approval:", "execut"))])
    usage = view["usage"] or {}
    section("Model use", [f"Model: {usage.get('model')}",
                          f"Input tokens: {usage.get('input_tokens')}",
                          f"Output tokens: {usage.get('output_tokens')}",
                          f"Estimated cost (USD): {usage.get('cost_usd')}"])
    return "\n".join(lines)
