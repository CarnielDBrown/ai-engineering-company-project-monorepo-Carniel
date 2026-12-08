from __future__ import annotations

from datetime import date
from uuid import uuid4

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

import rfp_intake_service
from models import RfpDepartmentSection, RfpMetadata, RfpTicket
from data.pipelines.rfp_intake.graph import RfpPhiDetectedError


@pytest.fixture
def rfp_engine(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'rfp-service.sqlite3'}")
    SQLModel.metadata.create_all(engine)
    yield engine
    engine.dispose()


def _create_ticket(engine):
    ticket_id = uuid4()
    rfp_id = uuid4()
    ticket = RfpTicket(
        ticket_id=ticket_id,
        rfp_id=rfp_id,
        raw_pdf_path="/isolated/data/raw/rfp-intake/ticket.pdf",
        created_by_uuid=uuid4(),
    )
    with Session(engine) as session:
        session.add(ticket)
        session.commit()
    return ticket_id, rfp_id


def test_metadata_agent_adapter_drops_fields_owned_by_pipeline(monkeypatch):
    monkeypatch.setattr(
        rfp_intake_service,
        "call_rfp_agent",
        lambda *_args, **_kwargs: {
            "client_name": "Thames Valley University",
            "client_country": "UK",
            "currency": "GBP",
            "departments_needed": ["revenue", "clinical", "compliance"],
            "readability_metrics": {"word_count": 10},
        },
    )

    result = rfp_intake_service._call_pipeline_agent("metadata", {})

    assert result == {
        "client_name": "Thames Valley University",
        "client_country": "UK",
    }


def test_synthesizer_agent_receives_explicit_output_schema(monkeypatch):
    calls = []

    def call_agent(role, payload):
        calls.append((role, payload))
        return {"summary": "Coordinate the three department reviews."}

    monkeypatch.setattr(rfp_intake_service, "call_rfp_agent", call_agent)
    result = rfp_intake_service._call_pipeline_agent(
        "synthesizer", {"metadata": {}, "departments": []})

    assert result == {"summary": "Coordinate the three department reviews."}
    assert calls[0][1]["required_response_schema"] == {
        "summary": "A concise Sales-facing handoff as a single string"}


def test_synthesizer_retries_unsupported_numbers(monkeypatch):
    calls = []

    def call_agent(role, payload):
        calls.append((role, payload))
        if len(calls) == 1:
            return {"summary": "Review the 2018 regulation with Compliance."}
        return {"summary": "Review UK GDPR with Compliance."}

    monkeypatch.setattr(rfp_intake_service, "call_rfp_agent", call_agent)
    result = rfp_intake_service._call_pipeline_agent("synthesizer", {
        "metadata": {"client_country": "UK", "readability_metrics": {"word_count": 2018}},
        "departments": [{"department_id": "compliance", "key_aspects": ["Review UK GDPR."]}],
    })

    assert result == {"summary": "Review UK GDPR with Compliance."}
    assert len(calls) == 2
    assert "numeric_grounding_requirement" in calls[1][1]


def test_worker_retries_unsupported_numbers_without_weakening_grounding(monkeypatch):
    calls = []

    def call_agent(role, payload):
        calls.append((role, payload))
        if len(calls) == 1:
            return {"key_aspects": ["Review 2018 regulation."], "open_questions": []}
        return {"key_aspects": ["Review UK GDPR requirements."], "open_questions": []}

    monkeypatch.setattr(rfp_intake_service, "call_rfp_agent", call_agent)
    result = rfp_intake_service._call_pipeline_agent("worker", {
        "metadata": {"client_country": "UK"},
        "source_extracts": [{"line_number": 1, "text": "UK GDPR and DPA"}],
    })

    assert result["key_aspects"] == ["Review UK GDPR requirements."]
    assert len(calls) == 2
    assert "numeric_grounding_requirement" in calls[1][1]


def test_worker_retries_malformed_department_output(monkeypatch):
    calls = []

    def call_agent(role, payload):
        calls.append((role, payload))
        if len(calls) == 1:
            return {"key_aspects": "Review the request", "open_questions": []}
        return {"key_aspects": ["Review the request"], "open_questions": []}

    monkeypatch.setattr(rfp_intake_service, "call_rfp_agent", call_agent)
    result = rfp_intake_service._call_pipeline_agent("worker", {
        "metadata": {"client_country": "UK"},
        "source_extracts": [],
    })

    assert result["key_aspects"] == ["Review the request"]
    assert len(calls) == 2
    assert "required_response_schema" in calls[0][1]


def test_worker_retry_is_bounded_and_preserves_invalid_result_for_graph(monkeypatch):
    calls = []
    invalid = {"key_aspects": [
        "Review 2018 regulation."], "open_questions": []}
    monkeypatch.setattr(
        rfp_intake_service, "call_rfp_agent",
        lambda role, payload: calls.append((role, payload)) or invalid,
    )

    result = rfp_intake_service._call_pipeline_agent("worker", {
        "metadata": {"client_country": "UK"},
        "source_extracts": [{"line_number": 1, "text": "UK GDPR and DPA"}],
    })

    assert result == invalid
    assert len(calls) == 3


def test_worker_persists_metadata_department_sections_and_handoff(rfp_engine, monkeypatch):
    ticket_id, rfp_id = _create_ticket(rfp_engine)
    graph_calls = []
    outcome = {
        "ticket_id": str(ticket_id),
        "status": "intake_complete",
        "reason_code": None,
        "phi_detected": False,
        "compliance_review_required": False,
        "metadata": {
            "client_name": "Meridian Manufacturing",
            "client_country": "US",
            "program_type": "Occupational health",
            "covered_population": 800,
            "deadline": "2026-08-23",
            "deadline_text": "August 23",
            "budget_range": None,
            "departments_needed": ["revenue", "clinical", "compliance"],
            "readability_metrics": {"word_count": 120, "estimated_token_count": 162},
        },
        "departments": [
            {
                "department_id": "revenue",
                "owner_name": "Tom Callahan",
                "key_aspects": ["Review the financial structure."],
                "open_questions": [],
            },
            {
                "department_id": "clinical",
                "owner_name": "Dr. Marcus Reid",
                "key_aspects": ["Assess clinic capacity."],
                "open_questions": ["Which clinics are in scope?"],
            },
            {
                "department_id": "compliance",
                "owner_name": "Claire Whitfield",
                "key_aspects": ["Review BAA requirements."],
                "open_questions": [],
            },
        ],
        "summary": "The three owners should coordinate the institutional proposal.",
        "handoff_payload": {
            "ticket_id": str(ticket_id),
            "summary": "The three owners should coordinate the institutional proposal.",
            "metadata": {},
            "departments": [],
        },
    }

    def run_graph(*_args, **_kwargs):
        graph_calls.append(True)
        return outcome

    monkeypatch.setattr(rfp_intake_service, "run_rfp_intake", run_graph)

    result = rfp_intake_service.process_rfp_ticket(
        str(ticket_id), engine=rfp_engine)
    duplicate_delivery = rfp_intake_service.process_rfp_ticket(
        str(ticket_id), engine=rfp_engine)

    assert result == {"ticket_id": str(ticket_id), "status": "intake_complete"}
    assert duplicate_delivery == result
    assert len(graph_calls) == 1
    with Session(rfp_engine) as session:
        stored_ticket = session.get(RfpTicket, ticket_id)
        metadata = session.get(RfpMetadata, rfp_id)
        departments = session.exec(select(RfpDepartmentSection).where(
            RfpDepartmentSection.ticket_id == ticket_id)).all()
        assert stored_ticket is not None
        assert stored_ticket.handoff_payload["ticket_id"] == str(ticket_id)
        assert metadata is not None and metadata.currency == "USD"
        assert metadata.covered_population == 800
        assert metadata.deadline == date(2026, 8, 23)
        assert {item.department_id for item in departments} == {
            "revenue", "clinical", "compliance"}
        assert "raw_pdf_path" not in stored_ticket.handoff_payload


def test_phi_agent_output_sets_review_flag_without_persisting_content(rfp_engine, monkeypatch):
    ticket_id, _rfp_id = _create_ticket(rfp_engine)
    monkeypatch.setattr(
        rfp_intake_service,
        "run_rfp_intake",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RfpPhiDetectedError("agent_output_phi_detected")),
    )

    result = rfp_intake_service.process_rfp_ticket(
        str(ticket_id), engine=rfp_engine)

    assert result["status"] == "discarded"
    with Session(rfp_engine) as session:
        stored_ticket = session.get(RfpTicket, ticket_id)
        assert stored_ticket is not None
        assert stored_ticket.reason_code == "phi_detected"
        assert stored_ticket.phi_detected is True
        assert stored_ticket.compliance_review_required is True
        assert stored_ticket.handoff_summary is None
        assert not session.exec(select(RfpMetadata)).all()
        assert not session.exec(select(RfpDepartmentSection)).all()
