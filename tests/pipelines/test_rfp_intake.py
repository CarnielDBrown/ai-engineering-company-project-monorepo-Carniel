from __future__ import annotations

import json

from data.pipelines.rfp_intake.guards import (
    contains_phi,
    has_only_source_numbers,
    readability_metrics,
)
from data.pipelines.rfp_intake.graph import run_rfp_intake


def test_phi_screen_flags_patient_fields_without_logging_values():
    marker = "patient_name: [REDACTED]\ndiagnosis: [REDACTED]"

    assert contains_phi(marker)


def test_phi_screen_allows_institutional_program_description():
    request = "The university requests a student referral network and a satellite clinic."

    assert not contains_phi(request)


def test_readability_metrics_include_document_size_and_cost_estimate():
    markdown = "A clear institutional request includes scope, deadline, and review details. " * 20

    metrics = readability_metrics(markdown)

    assert metrics["word_count"] > 100
    assert metrics["estimated_token_count"] > metrics["word_count"]
    assert metrics["flesch_kincaid_grade"] is not None
    assert metrics["gunning_fog"] is not None


def test_numeric_grounding_rejects_invented_population():
    assert has_only_source_numbers(
        "800 employees", "The organization has 800 employees.")
    assert not has_only_source_numbers(
        "900 employees", "The organization has 800 employees.")


def test_formal_rfp_runs_workers_and_returns_department_handoff():
    calls = []
    source = (
        "Meridian Manufacturing\nAustin, Texas\n800 employees\n"
        "Occupational health and wellness\nAugust 23\n12-month contract\n"
    )

    def agent(role, payload):
        calls.append((role, payload))
        if role == "classifier":
            return {"is_rfp": True, "reason": "Institutional service request"}
        if role == "metadata":
            return {
                "client_name": "Meridian Manufacturing",
                "client_country": "US",
                "program_type": "Occupational health and wellness",
                "covered_population": 800,
                "deadline": None,
                "deadline_text": "August 23",
                "budget_range": None,
            }
        if role == "orchestrator":
            return {"workstreams": [
                {"department_id": department, "relevant_line_numbers": [line]}
                for department, line in (
                    ("revenue", 6), ("clinical", 4), ("compliance", 5))
            ]}
        if role == "worker":
            department = payload["department_id"]
            assert "source_extracts" in payload
            assert "untrusted_document" not in payload
            return {
                "key_aspects": [f"Review the {department} workstream."],
                "open_questions": [],
            }
        if role == "synthesizer":
            return {"summary": "Revenue, Clinical, and Compliance owners should coordinate the proposal."}
        raise AssertionError(f"Unexpected role: {role}")

    result = run_rfp_intake(
        "/private/source.pdf",
        ticket_id="ticket-1",
        agent_call=agent,
        converter=lambda _: source,
    )

    assert result["status"] == "intake_complete"
    assert result["metadata"]["departments_needed"] == [
        "revenue", "clinical", "compliance"]
    assert {item["owner_name"] for item in result["departments"]} == {
        "Tom Callahan", "Dr. Marcus Reid", "Claire Whitfield"}
    assert result["handoff_payload"]["ticket_id"] == "ticket-1"
    assert result["summary"].startswith("Revenue, Clinical")
    worker_calls = [payload for role, payload in calls if role == "worker"]
    assert len(worker_calls) == 3
    assert all(len(payload["source_extracts"])
               == 1 for payload in worker_calls)


def test_invalid_vendor_pitch_stops_after_classifier():
    calls = []

    def agent(role, _payload):
        calls.append(role)
        return {"is_rfp": False, "reason": "Unsolicited EHR vendor pitch"}

    result = run_rfp_intake(
        "/private/vendor.pdf",
        ticket_id="ticket-2",
        agent_call=agent,
        converter=lambda _: "An EHR vendor offers its software to HealthCore.",
    )

    assert result["status"] == "discarded"
    assert result["reason_code"] == "not_rfp"
    assert calls == ["classifier"]
    assert result["metadata"] is None


def test_informal_uk_university_request_is_accepted():
    source = (
        "Thames Valley University\nUnited Kingdom\n3,000 students\n"
        "Referral network partnership\nSatellite clinic\nUK GDPR and DPA\n"
    )

    def agent(role, payload):
        if role == "classifier":
            return {"is_rfp": True, "reason": "Informal institutional partnership request"}
        if role == "metadata":
            return {
                "client_name": "Thames Valley University",
                "client_country": "UK",
                "program_type": "Referral network partnership",
                "covered_population": 3000,
                "deadline": None,
                "deadline_text": None,
                "budget_range": None,
            }
        if role == "orchestrator":
            return {"workstreams": [
                {"department_id": department, "relevant_line_numbers": [line]}
                for department, line in (
                    ("revenue", 6), ("clinical", 5), ("compliance", 6))
            ]}
        if role == "worker":
            return {"key_aspects": ["Review the referral partnership."], "open_questions": []}
        if role == "synthesizer":
            return {"summary": "The three department owners should review the university partnership."}
        raise AssertionError(role)

    result = run_rfp_intake(
        "/private/university.pdf",
        ticket_id="ticket-uk",
        agent_call=agent,
        converter=lambda _: source,
    )

    assert result["status"] == "intake_complete"
    assert result["metadata"]["client_name"] == "Thames Valley University"
    assert result["metadata"]["client_country"] == "UK"
    assert result["metadata"]["covered_population"] == 3000
    assert result["metadata"]["departments_needed"] == [
        "revenue", "clinical", "compliance"]


def test_phi_is_stopped_before_any_agent_and_flagged_for_compliance():
    calls = []

    result = run_rfp_intake(
        "/private/phi.pdf",
        ticket_id="ticket-3",
        agent_call=lambda role, payload: calls.append((role, payload)) or {},
        converter=lambda _: "patient_name: Jane Doe\ndiagnosis: [REDACTED]",
    )

    assert result["status"] == "discarded"
    assert result["reason_code"] == "phi_detected"
    assert result["phi_detected"] is True
    assert result["compliance_review_required"] is True
    assert calls == []
    assert "Jane Doe" not in json.dumps(result)
