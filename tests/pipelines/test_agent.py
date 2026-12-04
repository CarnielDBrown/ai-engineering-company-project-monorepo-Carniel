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
        "generate_answer",
        lambda question, context: called.update(
            generate=True) or "should not generate",
    )

    result = agent_graph.run_agent_graph("What is an unknown policy?")

    assert "don't have enough HealthCore knowledge" in result["answer"]
    assert [event["node"] for event in result["trace"]] == [
        "receive", "route_intent", "retrieve", "no_context"]
    assert called["generate"] is False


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
        "generate_answer",
        lambda question, retrieved: calls.append(
            ("generate", question, retrieved)) or "Medicare and Medicaid patients are not charged a no-show fee.",
    )

    result = agent_graph.run_agent_graph(
        "Are Medicare patients charged a no-show fee?")

    assert "not charged a no-show fee" in result["answer"]
    assert [event["node"] for event in result["trace"]] == [
        "receive", "route_intent", "retrieve", "generate"]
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
    monkeypatch.setattr(agent_graph, "generate_answer",
                        lambda _, __: "Grounded HealthCore policy answer")

    result = agent_graph.run_agent_graph(question)

    assert result["answer"] == "Grounded HealthCore policy answer"
    assert [event["node"] for event in result["trace"]] == [
        "receive", "route_intent", "retrieve", "generate"]


def test_ticket_question_routes_only_to_ticket_tool(monkeypatch):
    calls = {"retrieve": False, "ticket": False}
    monkeypatch.setattr(agent_graph, "retrieve",
                        lambda _: calls.update(retrieve=True) or [])

    def ticket_lookup(name, arguments):
        calls["ticket"] = True
        return {
            "id": arguments["incident_id"],
            "status": "open",
            "category": "referral_issue",
            "branch": "austin_north",
        }

    monkeypatch.setattr(agent_graph, "call_mcp_tool", ticket_lookup)

    result = agent_graph.run_agent_graph("What is the status of ticket 482?")

    assert calls["ticket"] is True
    assert calls["retrieve"] is False
    assert [event["node"] for event in result["trace"]] == [
        "receive", "route_intent", "lookup_ticket", "synthesize_answer",
    ]


def test_policy_question_routes_only_to_rag(monkeypatch):
    calls = {"retrieve": False, "ticket": False}

    def retrieve(_question):
        calls["retrieve"] = True
        return [{"source_document": "appointment-policy", "text": "No charge more than 24 hours in advance."}]

    monkeypatch.setattr(agent_graph, "retrieve", retrieve)
    monkeypatch.setattr(agent_graph, "call_mcp_tool",
                        lambda name, arguments: calls.update(ticket=True))
    monkeypatch.setattr(agent_graph, "generate_answer", lambda question,
                        context: "No charge more than 24 hours in advance.")

    result = agent_graph.run_agent_graph(
        "What is the cancellation fee policy?")

    assert calls["retrieve"] is True
    assert calls["ticket"] is False
    assert [event["node"] for event in result["trace"]] == [
        "receive", "route_intent", "retrieve", "generate",
    ]


def test_missing_ticket_uses_honest_fallback(monkeypatch):
    monkeypatch.setattr(
        agent_graph,
        "call_mcp_tool",
        lambda name, arguments: {
            "error": "not_found",
            "ticket_id": arguments["incident_id"],
        },
    )

    result = agent_graph.run_agent_graph(
        "What is the status of ticket 999999?")

    assert "couldn't confirm" in result["answer"]
    assert [event["node"] for event in result["trace"]] == [
        "receive", "route_intent", "lookup_ticket", "tool_failure",
    ]
