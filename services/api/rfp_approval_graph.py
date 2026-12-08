"""Durable, PHI-minimal LangGraph pause/resume for department approvals."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

ApprovalDecision = Literal["approve", "request_changes", "reject"]


class ApprovalState(TypedDict, total=False):
    """Checkpoint only the department and decision, never RFP content."""

    department_id: str
    decision: ApprovalDecision


def _checkpoint_path() -> Path:
    configured_path = os.getenv("RFP_CHECKPOINT_DB")
    if configured_path:
        path = Path(configured_path).expanduser()
    else:
        path = Path(__file__).resolve().parent / "data" / \
            "rfp_approval_checkpoints.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _build_graph(checkpointer: SqliteSaver):
    def wait_for_approval(state: ApprovalState) -> dict[str, ApprovalDecision]:
        decision = interrupt({
            "department_id": state["department_id"],
            "approval_status": "pending",
        })
        if decision not in {"approve", "request_changes", "reject"}:
            raise ValueError(
                "Invalid approval decision supplied to the graph.")
        return {"decision": decision}

    def after_decision(state: ApprovalState) -> str:
        return END if state.get("decision") == "approve" else "wait_for_approval"

    builder = StateGraph(ApprovalState)
    builder.add_node("wait_for_approval", wait_for_approval)
    builder.add_edge(START, "wait_for_approval")
    builder.add_conditional_edges("wait_for_approval", after_decision)
    return builder.compile(checkpointer=checkpointer)


def _config(thread_id: str) -> dict[str, dict[str, str]]:
    return {"configurable": {"thread_id": thread_id}}


def ensure_department_interrupted(thread_id: str, department_id: str) -> None:
    """Create the durable LangGraph interrupt for one ticket/department."""
    with SqliteSaver.from_conn_string(str(_checkpoint_path())) as checkpointer:
        graph = _build_graph(checkpointer)
        config = _config(thread_id)
        existing = graph.get_state(config)
        if existing.values:
            return
        result = graph.invoke({"department_id": department_id}, config=config)
        if not result.get("__interrupt__"):
            raise RuntimeError("Approval graph did not reach its interrupt.")


def resume_department_approval(
    thread_id: str,
    department_id: str,
    decision: ApprovalDecision,
) -> None:
    """Resume only the specified department's durable thread."""
    if decision not in {"approve", "request_changes", "reject"}:
        raise ValueError("Invalid approval decision supplied to the graph.")
    with SqliteSaver.from_conn_string(str(_checkpoint_path())) as checkpointer:
        graph = _build_graph(checkpointer)
        config = _config(thread_id)
        snapshot = graph.get_state(config)
        if not snapshot.values or not snapshot.next:
            raise RuntimeError("Department approval graph is not interrupted.")
        if snapshot.values.get("department_id") != department_id:
            raise RuntimeError(
                "Department approval thread does not match the request.")
        result = graph.invoke(Command(resume=decision), config=config)
        if decision == "approve":
            if result.get("decision") != "approve" or result.get("__interrupt__"):
                raise RuntimeError(
                    "Approval graph did not complete the approval.")
        elif not result.get("__interrupt__"):
            raise RuntimeError(
                "Approval graph did not re-interrupt for follow-up.")
