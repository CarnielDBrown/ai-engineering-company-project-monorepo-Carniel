"""Runnable LangGraph agent trace and grounding evaluations."""

from __future__ import annotations

import pytest

import agent_graph


def test_empty_question_skips_retrieval(monkeypatch):
    called = {"retrieve": False}

    monkeypatch.setattr(agent_graph, "retrieve", lambda *args,
                        **kwargs: called.update(retrieve=True))

    result = agent_graph.run_agent_graph("   ")

    assert result["error"] == "The question cannot be blank."
    assert [event["node"] for event in result["trace"]] == ["receive", "error"]
    assert called["retrieve"] is False


def test_no_context_routes_to_honest_answer(monkeypatch):
    monkeypatch.setattr(agent_graph, "retrieve", lambda question: [])
    called = {"generate": False}
    monkeypatch.setattr(
        agent_graph,
        "generate_agent_response",
        lambda question, context, memory: called.update(generate=True) or {
            "answer": "should not generate", "memory_proposal": None},
    )

    result = agent_graph.run_agent_graph("What is an unknown policy?")

    assert "don't have enough HealthCore knowledge" in result["answer"]
    assert [event["node"] for event in result["trace"]] == [
        "receive", "retrieve", "no_context"]
    assert called["generate"] is False


def test_general_healthcare_redirect_bypasses_rag_and_uses_redirect_mode(monkeypatch):
    calls = []
    monkeypatch.setattr(agent_graph, "retrieve", lambda _: pytest.fail(
        "General questions must not use HealthCore retrieval"))

    def generate(question, context, memory, *, response_mode="company"):
        calls.append((question, context, response_mode))
        return {"answer": "US and UK rules differ in several areas.", "memory_proposal": None}

    monkeypatch.setattr(agent_graph, "generate_agent_response", generate)

    result = agent_graph.run_agent_graph(
        "In general, how do US and UK health regulations differ?")

    assert calls == [(
        "In general, how do US and UK health regulations differ?", [], "general_healthcare")]
    assert result["answer"].endswith(
        "the applicable HealthCore policy or Compliance.")
    assert result["trace"][-1]["node"] == "scope_redirect"


def test_generated_patient_data_is_replaced_before_graph_response(monkeypatch):
    monkeypatch.setattr(agent_graph, "retrieve", lambda _: [
                        {"text": "Policy context."}])
    monkeypatch.setattr(agent_graph, "generate_agent_response", lambda *_: {
        "answer": "Patient Johnson's diagnosis is diabetes.",
        "memory_proposal": {"fact": "unsafe"},
    })

    result = agent_graph.run_agent_graph(
        "What does HealthCore policy say about referrals?")

    assert "cannot provide patient-identifying" in result["answer"].lower()
    assert result["memory_proposal"] is None


def test_incident_id_routes_to_mcp_and_skips_rag(monkeypatch):
    monkeypatch.setattr(
        agent_graph,
        "lookup_incident_status",
        lambda incident_id: f"Incident {incident_id} is currently open.",
    )
    monkeypatch.setattr(agent_graph, "retrieve", lambda _: pytest.fail(
        "Incident lookup must not use RAG"))
    monkeypatch.setattr(agent_graph, "generate_agent_response", lambda question, context, memory: {
        "answer": "Incident 42 is currently open.", "memory_proposal": None})

    result = agent_graph.run_agent_graph("What is the status of incident #42?")

    assert result["answer"] == "Incident 42 is currently open."
    assert [event["node"]
            for event in result["trace"]] == ["receive", "mcp_incident"]
    assert "MCP" in result["trace"][-1]["produced"]


def test_incident_lookup_failure_returns_safe_fallback(monkeypatch):
    def fail(_incident_id):
        raise RuntimeError("private token or upstream detail")

    monkeypatch.setattr(agent_graph, "lookup_incident_status", fail)

    result = agent_graph.run_agent_graph("Check ticket 17 status")

    assert result["answer"] == "I could not retrieve that incident status safely right now. Please try again later."
    assert "private token" not in result["answer"]
    assert result["trace"][-1]["node"] == "mcp_incident"


def test_grounded_answer_trace_reuses_separate_rag_steps(monkeypatch):
    context = [{
        "source_document": "appointment-policy",
        "section": "Cancellation policy",
        "text": "Medicare or Medicaid patients: not charged a no-show fee.",
    }]
    calls = []
    monkeypatch.setattr(agent_graph, "retrieve", lambda question: calls.append(
        ("retrieve", question)) or context)
    monkeypatch.setattr(
        agent_graph,
        "generate_agent_response",
        lambda question, retrieved, memory: calls.append(
            ("generate", question, retrieved, memory)) or {
                "answer": "Medicare and Medicaid patients are not charged a no-show fee.",
                "memory_proposal": None,
        },
    )

    result = agent_graph.run_agent_graph(
        "Are Medicare patients charged a no-show fee?")

    assert "not charged a no-show fee" in result["answer"]
    assert [event["node"] for event in result["trace"]] == [
        "receive", "retrieve", "generate"]
    assert [call[0] for call in calls] == ["retrieve", "generate"]
    assert agent_graph.get_agent_trace(result["run_id"])[
        "run_id"] == result["run_id"]
    checkpoint = agent_graph.get_checkpoint(result["run_id"])
    assert checkpoint is not None
    assert checkpoint["checkpoint_id"]


@pytest.mark.parametrize("question", [
    "What is an internal referral's target time?",
    "What documents does a new patient need?",
])
def test_two_additional_grounding_paths(question, monkeypatch):
    context = [{"source_document": "policy",
                "text": "Grounded HealthCore policy fact"}]
    monkeypatch.setattr(agent_graph, "retrieve", lambda _: context)
    monkeypatch.setattr(agent_graph, "generate_agent_response",
                        lambda _, __, ___: {
                            "answer": "Grounded HealthCore policy answer",
                            "memory_proposal": None,
                        })

    result = agent_graph.run_agent_graph(question)

    assert result["answer"] == "Grounded HealthCore policy answer"
    assert [event["node"] for event in result["trace"]] == [
        "receive", "retrieve", "generate"]
