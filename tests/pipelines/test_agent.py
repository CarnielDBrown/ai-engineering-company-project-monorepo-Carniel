"""Runnable LangGraph agent trace and grounding evaluations."""

from __future__ import annotations

import pytest

import agent_graph
import agent_tools


def test_empty_question_skips_retrieval(monkeypatch):
    called = {"retrieve": False}

    monkeypatch.setattr(agent_graph, "retrieve", lambda *args, **kwargs: called.update(retrieve=True))

    result = agent_graph.run_agent_graph("   ")

    assert result["error"] == "The question cannot be blank."
    assert [event["node"] for event in result["trace"]] == ["receive", "error"]
    assert called["retrieve"] is False


def test_incident_id_routes_to_mcp_and_skips_rag(monkeypatch):
    monkeypatch.setattr(
        agent_graph, "lookup_incident_status",
        lambda incident_id: f"Incident {incident_id} is currently open.",
    )
    monkeypatch.setattr(agent_graph, "retrieve", lambda _: pytest.fail("Incident lookup must not use RAG"))
    monkeypatch.setattr(agent_graph, "lookup_ticket", lambda *_: pytest.fail("Incident lookup must use MCP"))

    result = agent_graph.run_agent_graph("What is the status of incident #42?")

    assert result["answer"] == "Incident 42 is currently open."
    assert [event["node"] for event in result["trace"]] == [
        "receive", "route_intent", "mcp_incident",
    ]


def test_incident_lookup_failure_returns_safe_fallback(monkeypatch):
    monkeypatch.setattr(
        agent_graph, "lookup_incident_status",
        lambda _incident_id: (_ for _ in ()).throw(RuntimeError("private token detail")),
    )

    result = agent_graph.run_agent_graph("Check incident 17 status")

    assert result["answer"] == "I could not retrieve that incident status right now. Please try again later."
    assert "private token" not in result["answer"]
    assert result["trace"][-1]["node"] == "mcp_incident"


def test_no_context_routes_to_honest_answer(monkeypatch):
    monkeypatch.setattr(agent_graph, "retrieve", lambda question: [])
    called = {"generate": False}
    monkeypatch.setattr(
        agent_graph,
        "generate_answer",
        lambda question, context: called.update(
            generate=True) or "should not generate",
        lambda question, context: called.update(generate=True) or "should not generate",
    )

    result = agent_graph.run_agent_graph("What is an unknown policy?")

    assert "don't have enough HealthCore knowledge" in result["answer"]
    assert [event["node"] for event in result["trace"]] == [
        "receive", "route_intent", "retrieve", "no_context"]
    assert [event["node"] for event in result["trace"]] == ["receive", "route_intent", "retrieve", "no_context"]
    assert called["generate"] is False


def test_grounded_answer_trace_reuses_separate_rag_steps(monkeypatch):
    context = [{
        "source_document": "appointment-policy",
        "section": "Cancellation policy",
        "text": "Medicare or Medicaid patients: not charged a no-show fee.",
    }]
    calls = []
    monkeypatch.setattr(agent_graph, "retrieve", lambda question: calls.append(("retrieve", question)) or context)
    monkeypatch.setattr(
        agent_graph,
        "generate_answer",
        lambda question, retrieved: calls.append(("generate", question, retrieved)) or "Medicare and Medicaid patients are not charged a no-show fee.",
    )

    result = agent_graph.run_agent_graph("Are Medicare patients charged a no-show fee?")

    assert "not charged a no-show fee" in result["answer"]
    assert [event["node"] for event in result["trace"]] == [
        "receive", "route_intent", "retrieve", "generate"]
    assert [event["node"] for event in result["trace"]] == ["receive", "route_intent", "retrieve", "generate"]
    assert [call[0] for call in calls] == ["retrieve", "generate"]
    assert agent_graph.get_agent_trace(result["run_id"])["run_id"] == result["run_id"]
    checkpoint = agent_graph.get_checkpoint(result["run_id"])
    assert checkpoint is not None
    assert checkpoint["checkpoint_id"]


@pytest.mark.parametrize("question", [
    "What is an internal referral's target time?",
    "What documents does a new patient need?",
])
def test_two_additional_grounding_paths(question, monkeypatch):
    context = [{"source_document": "policy", "text": "Grounded HealthCore policy fact"}]
    monkeypatch.setattr(agent_graph, "retrieve", lambda _: context)
    monkeypatch.setattr(agent_graph, "generate_answer", lambda _, __: "Grounded HealthCore policy answer")

    result = agent_graph.run_agent_graph(question)

    assert result["answer"] == "Grounded HealthCore policy answer"
    assert [event["node"] for event in result["trace"]] == ["receive", "route_intent", "retrieve", "generate"]


def test_ticket_question_routes_only_to_ticket_tool(monkeypatch):
    calls = {"retrieve": False, "ticket": False}
    monkeypatch.setattr(agent_graph, "retrieve", lambda _: calls.update(retrieve=True) or [])

    def ticket_lookup(ticket_id):
        calls["ticket"] = True
        return agent_tools.TicketLookupOutput(
            found=True,
            ticket_id=ticket_id,
            status="open",
            category="referral_issue",
            source="staff_report",
            branch="austin_north",
        )

    monkeypatch.setattr(agent_graph, "lookup_ticket", ticket_lookup)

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
    monkeypatch.setattr(agent_graph, "lookup_ticket", lambda ticket_id: calls.update(ticket=True))
    monkeypatch.setattr(agent_graph, "generate_answer", lambda question, context: "No charge more than 24 hours in advance.")

    result = agent_graph.run_agent_graph("What is the cancellation fee policy?")

    assert calls["retrieve"] is True
    assert calls["ticket"] is False
    assert [event["node"] for event in result["trace"]] == [
        "receive", "route_intent", "retrieve", "generate",
    ]


def test_missing_ticket_uses_honest_fallback(monkeypatch):
    monkeypatch.setattr(
        agent_graph,
        "lookup_ticket",
        lambda ticket_id: agent_tools.TicketLookupOutput(
            found=False,
            ticket_id=ticket_id,
            error="Ticket not found",
        ),
    )

    result = agent_graph.run_agent_graph("What is the status of ticket 999999?")

    assert "couldn't confirm" in result["answer"]
    assert [event["node"] for event in result["trace"]] == [
        "receive", "route_intent", "retrieve", "generate"]


def test_ticket_question_routes_only_to_mcp_tool(monkeypatch):
    calls = {"retrieve": False, "ticket": False}
    monkeypatch.setattr(agent_graph, "retrieve",
                        lambda _: calls.update(retrieve=True) or [])

    def ticket_lookup(name, arguments):
        calls["ticket"] = True
        return {
            "ticket_id": arguments["incident_id"],
            "found": True,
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


def test_combined_ticket_and_policy_uses_both_sources(monkeypatch):
    calls = []
    monkeypatch.setattr(agent_graph, "retrieve", lambda question: calls.append("retrieve") or [
        {"source_document": "policy", "text": "Check policy details."}])
    monkeypatch.setattr(agent_graph, "call_mcp_tool", lambda name, arguments: calls.append((name, arguments)) or {
        "ticket_id": 31, "status": "open", "category": "referral", "branch": "north", "found": True})
    monkeypatch.setattr(agent_graph, "generate_answer", lambda question, context: calls.append(("generate", context)) or "Grounded combined answer")

    result = agent_graph.run_agent_graph("What is the policy for ticket 31?")

    assert result["answer"] == "Grounded combined answer"
    assert calls[0] == "retrieve"
    assert calls[1][0] == "incident_lookup"
    assert calls[-1][0] == "generate"
    assert [event["node"] for event in result["trace"]] == [
        "receive", "route_intent", "retrieve", "lookup_ticket", "synthesize_answer",
    ]


def test_incident_status_uses_mcp_migration_client(monkeypatch):
    calls = []
    monkeypatch.setattr(agent_graph, "call_mcp_tool", lambda name, arguments: calls.append((name, arguments)) or {
        "id": 42, "status": "open"})
    monkeypatch.setattr(agent_graph, "retrieve", lambda _: pytest.fail("status lookup should not use RAG"))

    result = agent_graph.run_agent_graph("What is the status of incident 42?")

    assert result["answer"] == "Incident 42 is currently open."
    assert calls == [("incident_lookup", {"incident_id": 42})]


def test_inventory_tool_error_returns_safe_fallback(monkeypatch):
    monkeypatch.setattr(agent_graph, "call_mcp_tool", lambda *_: {"error": "service_error", "message": "private backend detail"})

    result = agent_graph.run_agent_graph("How much stock for supply gloves?")

    assert "couldn't confirm" in result["answer"]
    assert "private backend" not in result["answer"]
    assert result["trace"][-1]["node"] == "tool_failure"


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
        "receive", "route_intent", "lookup_ticket", "tool_failure",
    ]


def test_combined_lookup_failure_keeps_grounded_context(monkeypatch):
    context = [{"source_document": "policy", "text": "Grounded policy fact."}]
    calls = []
    monkeypatch.setattr(agent_graph, "retrieve", lambda _: context)
    monkeypatch.setattr(
        agent_graph,
        "lookup_ticket",
        lambda ticket_id: agent_tools.TicketLookupOutput(
            found=False, ticket_id=ticket_id, error="service_error",
        ),
    )
    monkeypatch.setattr(
        agent_graph,
        "generate_answer",
        lambda question, grounded: calls.append((question, grounded)) or "Policy fact with ticket-status limitation.",
    )

    result = agent_graph.run_agent_graph(
        "What is the cancellation policy and status of ticket 482?"
    )

    assert result["answer"] == "Policy fact with ticket-status limitation."
    assert calls[0][1][0] == context[0]
    assert "Operational result" == calls[0][1][-1]["section"]
