"""Unit tests for Part 2 proposal generation and guardrails."""

from __future__ import annotations

import json

from data.pipelines.rfp_intake.response_generation import (
    MAX_GENERATION_ITERATIONS,
    run_rfp_response_generation,
)


def _handoff(country: str = "US") -> dict:
    return {
        "ticket_id": "c2ca6f6d-31e7-4bb3-a3b0-f8c0bc16703f",
        "summary": "Prepare a proposal based on the supplied requirements.",
        "metadata": {"client_country": country, "currency": "USD" if country == "US" else "GBP"},
        "departments": [
            {"department_id": name, "key_aspects": [
                f"Cover {name} requirements."], "open_questions": []}
            for name in ("revenue", "clinical", "compliance")
        ],
    }


def _agent(country: str = "US", *, calls: list | None = None):
    def agent(role, payload):
        if calls is not None:
            calls.append((role, payload))
        if role.startswith("generator_"):
            department = role.removeprefix("generator_")
            if department == "revenue":
                currency = "USD" if country == "US" else "GBP"
                content = (f"We will review pricing in {currency}. We will not set a price here. "
                           "The owner must confirm the plan. We will ask for the missing facts.")
            elif department == "clinical":
                content = ("We will review the service needs. We will not promise capacity. "
                           "The owner must confirm the plan. We will ask for missing facts.")
            elif country == "US":
                content = ("A Business Associate Agreement (BAA) will be included for review. "
                           "The owner must review this draft. We will confirm each open point.")
            else:
                content = ("A Data Processing Agreement (DPA) that cites UK GDPR will be included for review. "
                           "The owner must review this draft. We will confirm each open point.")
            return {"draft_content": content}
        if role == "relevance_evaluator":
            return {"missing_aspects": [], "details": "The section addresses the supplied requirements."}
        raise AssertionError(f"Unexpected agent role: {role}")
    return agent


def test_generates_three_evaluated_sections_with_country_rules():
    for country, currency, clause in (
        ("US", "USD", "BAA"),
        ("UK", "GBP", "UK GDPR"),
    ):
        result = run_rfp_response_generation(
            _handoff(country), agent_call=_agent(country))

        assert result["status"] == "under_evaluation", result["evaluation_results"]
        assert {section["department_id"] for section in result["departments"]} == {
            "revenue", "clinical", "compliance"
        }
        revenue = next(
            section for section in result["departments"] if section["department_id"] == "revenue")
        compliance = next(
            section for section in result["departments"] if section["department_id"] == "compliance")
        assert currency in revenue["draft_content"]
        assert clause in compliance["draft_content"]
        for section in result["departments"]:
            assert section["evaluation_results"]["overall_pass"] is True
            assert section["evaluation_results"]["readability"]["pass"] is True
            assert section["evaluation_results"]["relevance"]["pass"] is True
            assert section["evaluation_results"]["compliance"]["pass"] is True


def test_phi_response_is_withheld_and_never_sent_to_relevance_evaluator():
    calls = []

    def agent(role, payload):
        calls.append((role, payload))
        if role == "generator_revenue":
            return {"draft_content": "Patient Alex diagnosis is included in this proposal."}
        if role.startswith("generator_"):
            return {"draft_content": "A clear safe draft is ready for owner review."}
        if role == "relevance_evaluator":
            assert "Patient Alex" not in json.dumps(payload)
            return {"missing_aspects": [], "details": "Reviewed."}
        raise AssertionError(role)

    result = run_rfp_response_generation(_handoff(), agent_call=agent)
    revenue = next(
        section for section in result["departments"] if section["department_id"] == "revenue")

    assert revenue["needs_human_review"] is True
    assert "Patient Alex" not in revenue["draft_content"]
    assert revenue["evaluation_results"]["compliance"]["contains_phi"] is True
    assert not any(
        role == "relevance_evaluator" and "Patient Alex" in json.dumps(payload)
        for role, payload in calls
    )


def test_generation_retries_are_bounded_and_failure_keeps_safe_draft():
    generator_calls = 0

    def failing_agent(role, _payload):
        nonlocal generator_calls
        if role == "generator_revenue":
            generator_calls += 1
            raise RuntimeError("model unavailable")
        if role.startswith("generator_"):
            return {"draft_content": "A safe section is ready for review."}
        if role == "relevance_evaluator":
            return {"missing_aspects": [], "details": "Reviewed."}
        raise AssertionError(role)

    result = run_rfp_response_generation(_handoff(), agent_call=failing_agent)
    revenue = next(
        section for section in result["departments"] if section["department_id"] == "revenue")

    assert generator_calls == MAX_GENERATION_ITERATIONS
    assert revenue["needs_human_review"] is True
    assert "withheld" in revenue["draft_content"].lower()
    assert result["status"] == "needs_human_review"
