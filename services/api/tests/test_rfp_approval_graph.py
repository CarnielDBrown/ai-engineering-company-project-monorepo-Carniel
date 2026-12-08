"""Durable RFP approval graph interruption and namespace isolation tests."""

from __future__ import annotations

from uuid import uuid4

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver

from rfp_approval_graph import (
    _build_graph,
    _checkpoint_path,
    _config,
    ensure_department_interrupted,
    resume_department_approval,
)


def _snapshot(thread_id: str):
    """Read durable graph state through a fresh checkpointer connection."""
    with SqliteSaver.from_conn_string(str(_checkpoint_path())) as checkpointer:
        return _build_graph(checkpointer).get_state(_config(thread_id))


def test_approval_graph_pauses_then_resumes_and_persists(tmp_path, monkeypatch):
    monkeypatch.setenv("RFP_CHECKPOINT_DB", str(
        tmp_path / "checkpoints.sqlite3"))
    thread_id = f"rfp-{uuid4()}:revenue"

    ensure_department_interrupted(thread_id, "revenue")
    paused = _snapshot(thread_id)
    assert paused.values == {"department_id": "revenue"}
    assert paused.next == ("wait_for_approval",)
    assert paused.tasks[0].interrupts[0].value == {
        "department_id": "revenue", "approval_status": "pending",
    }

    # Each call opens a new graph/checkpointer, proving persisted resume state.
    resume_department_approval(thread_id, "revenue", "request_changes")
    revised_pause = _snapshot(thread_id)
    assert revised_pause.values["decision"] == "request_changes"
    assert revised_pause.next == ("wait_for_approval",)

    resume_department_approval(thread_id, "revenue", "approve")
    completed = _snapshot(thread_id)
    assert completed.values["decision"] == "approve"
    assert completed.next == ()
    with pytest.raises(RuntimeError, match="not interrupted"):
        resume_department_approval(thread_id, "revenue", "approve")


def test_department_threads_are_independent(tmp_path, monkeypatch):
    monkeypatch.setenv("RFP_CHECKPOINT_DB", str(
        tmp_path / "checkpoints.sqlite3"))
    ticket_id = uuid4()
    revenue_thread = f"rfp-{ticket_id}:revenue"
    clinical_thread = f"rfp-{ticket_id}:clinical"

    ensure_department_interrupted(revenue_thread, "revenue")
    ensure_department_interrupted(clinical_thread, "clinical")
    resume_department_approval(clinical_thread, "clinical", "approve")

    # Approval of B must not consume or alter A's persisted interrupt.
    revenue_paused = _snapshot(revenue_thread)
    clinical_completed = _snapshot(clinical_thread)
    assert revenue_paused.next == ("wait_for_approval",)
    assert revenue_paused.values == {"department_id": "revenue"}
    assert clinical_completed.next == ()
    assert clinical_completed.values["decision"] == "approve"

    resume_department_approval(revenue_thread, "revenue", "request_changes")
    assert _snapshot(revenue_thread).values["decision"] == "request_changes"


def test_department_thread_rejects_cross_department_resume(tmp_path, monkeypatch):
    monkeypatch.setenv("RFP_CHECKPOINT_DB", str(
        tmp_path / "checkpoints.sqlite3"))
    thread_id = f"rfp-{uuid4()}:clinical"
    ensure_department_interrupted(thread_id, "clinical")

    with pytest.raises(RuntimeError, match="does not match"):
        resume_department_approval(thread_id, "revenue", "approve")
    assert _snapshot(thread_id).next == ("wait_for_approval",)


def test_invalid_decisions_are_rejected_without_consuming_interrupt(tmp_path, monkeypatch):
    monkeypatch.setenv("RFP_CHECKPOINT_DB", str(
        tmp_path / "checkpoints.sqlite3"))
    thread_id = f"rfp-{uuid4()}:compliance"
    ensure_department_interrupted(thread_id, "compliance")

    with pytest.raises(ValueError, match="Invalid approval decision"):
        resume_department_approval(thread_id, "compliance", "approved")
    assert _snapshot(thread_id).next == ("wait_for_approval",)
