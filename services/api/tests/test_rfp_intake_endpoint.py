from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from datetime import date
from io import BytesIO
import logging
from uuid import UUID, uuid4

import pytest
from reportlab.pdfgen import canvas
from sqlmodel import Session, SQLModel, create_engine

import database
import rfp_intake_service
import routes.rfp_intake as rfp_route
from conftest import auth_headers, login, register
from main import app
from models import RfpDepartmentSection, RfpMetadata, RfpTicket


@pytest.fixture
def rfp_engine(client, tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'rfp-intake.sqlite3'}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)

    def get_test_db():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[database.get_db] = get_test_db
    yield engine
    app.dependency_overrides.pop(database.get_db, None)
    engine.dispose()


def test_authenticated_upload_persists_ticket_and_returns_quickly(
    client, rfp_engine, tmp_path, monkeypatch
):
    monkeypatch.setattr(rfp_route, "RFP_STORAGE_DIR", tmp_path / "raw")
    queued = []
    monkeypatch.setattr(
        rfp_route,
        "run_rfp_intake",
        SimpleNamespace(delay=lambda ticket_id: queued.append(ticket_id)),
    )
    register(client)
    headers = auth_headers(login(client))

    response = client.post(
        "/rfp-intake/tickets",
        headers=headers,
        files={"file": ("patient-name.pdf",
                        b"%PDF-1.4\nprivate source", "application/pdf")},
    )

    assert response.status_code == 202
    ticket_id = response.json()["ticket_id"]
    assert response.json()["status"] == "analyzing"
    assert queued == [ticket_id]
    stored = Path(tmp_path / "raw" / f"{ticket_id}.pdf")
    assert stored.read_bytes() == b"%PDF-1.4\nprivate source"
    assert stored.stat().st_mode & 0o777 == 0o600
    assert "patient-name.pdf" not in response.text

    polled = client.get("/rfp-intake/tickets", headers=headers)
    assert polled.status_code == 200
    assert polled.json()[0]["ticket_id"] == ticket_id
    assert polled.json()[0]["status"] == "analyzing"
    assert "raw_pdf_path" not in polled.text
    assert "private source" not in polled.text

    with Session(rfp_engine) as session:
        ticket = session.get(RfpTicket, UUID(ticket_id))
        assert ticket is not None
        assert ticket.created_by_uuid is not None
        ticket.status = "intake_complete"
        ticket.handoff_summary = "The department owners should coordinate the proposal."
        session.add(RfpMetadata(
            rfp_id=ticket.rfp_id,
            ticket_id=ticket.ticket_id,
            client_name="Meridian Manufacturing",
            client_country="US",
            program_type="Occupational health",
            covered_population=800,
            deadline=date(2026, 8, 23),
            currency="USD",
            departments_needed=["revenue", "clinical", "compliance"],
            readability_metrics={"word_count": 120,
                                 "estimated_token_count": 162},
        ))
        session.add(RfpDepartmentSection(
            ticket_id=ticket.ticket_id,
            department_id="revenue",
            owner_name="Tom Callahan",
            key_aspects=["Review payment structure."],
            open_questions=[],
        ))
        session.add(ticket)
        session.commit()

    detail = client.get(f"/rfp-intake/tickets/{ticket_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["metadata"]["deadline"] == "2026-08-23"
    assert detail.json()["departments"][0]["owner_name"] == "Tom Callahan"
    assert detail.json()[
        "handoff_summary"] == "The department owners should coordinate the proposal."


def test_upload_requires_authentication_and_valid_pdf_signature(
    client, rfp_engine, tmp_path, monkeypatch
):
    storage = tmp_path / "raw"
    monkeypatch.setattr(rfp_route, "RFP_STORAGE_DIR", storage)

    unauthenticated = client.post(
        "/rfp-intake/tickets",
        files={"file": ("request.pdf", b"%PDF-1.4\n", "application/pdf")},
    )
    assert unauthenticated.status_code == 401

    register(client)
    headers = auth_headers(login(client))
    invalid = client.post(
        "/rfp-intake/tickets",
        headers=headers,
        files={"file": ("request.pdf", b"not a PDF", "application/pdf")},
    )
    assert invalid.status_code == 415
    assert not list(storage.glob("*.pdf"))


def test_ticket_is_not_visible_to_another_user(client, rfp_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(rfp_route, "RFP_STORAGE_DIR", tmp_path / "raw")
    monkeypatch.setattr(
        rfp_route,
        "run_rfp_intake",
        SimpleNamespace(delay=lambda _ticket_id: None),
    )
    register(client, "first@example.com")
    first_headers = auth_headers(login(client, "first@example.com"))
    response = client.post(
        "/rfp-intake/tickets",
        headers=first_headers,
        files={"file": ("request.pdf", b"%PDF-1.4\nrequest",
                        "application/pdf")},
    )
    ticket_id = response.json()["ticket_id"]

    register(client, "second@example.com")
    second_headers = auth_headers(login(client, "second@example.com"))
    hidden = client.get(
        f"/rfp-intake/tickets/{ticket_id}", headers=second_headers)

    assert hidden.status_code == 404


def test_upload_rejects_file_over_configured_size_limit(
    client, rfp_engine, tmp_path, monkeypatch
):
    storage = tmp_path / "raw"
    monkeypatch.setattr(rfp_route, "RFP_STORAGE_DIR", storage)
    monkeypatch.setattr(rfp_route, "MAX_UPLOAD_BYTES", 8)
    register(client)
    headers = auth_headers(login(client))

    response = client.post(
        "/rfp-intake/tickets",
        headers=headers,
        files={"file": ("request.pdf", b"%PDF-1.4\nlarge", "application/pdf")},
    )

    assert response.status_code == 413
    assert not list(storage.glob("*.pdf"))


def test_review_flags_are_owner_scoped_and_exclude_source_details(
    client, rfp_engine, admin_headers, caplog
):
    caplog.set_level(logging.INFO, logger="healthcore.rfp_review")
    register(client, "review-user@example.com")
    user = database.get_user_by_email("review-user@example.com")
    user_headers = auth_headers(login(client, "review-user@example.com"))
    flagged_id = uuid4()
    with Session(rfp_engine) as session:
        session.add(RfpTicket(
            ticket_id=flagged_id, created_by_uuid=UUID(user["user_uuid"]),
            raw_pdf_path="/private/source.pdf", status="discarded",
            reason_code="phi_detected", phi_detected=True,
            compliance_review_required=True,
        ))
        session.add(RfpTicket(
            ticket_id=uuid4(), created_by_uuid=uuid4(),
            raw_pdf_path="/private/other-flagged.pdf", status="discarded",
            reason_code="phi_detected", phi_detected=True,
            compliance_review_required=True,
        ))
        session.add(RfpTicket(
            ticket_id=uuid4(), created_by_uuid=UUID(user["user_uuid"]),
            raw_pdf_path="/private/other.pdf", status="discarded",
            reason_code="not_rfp", compliance_review_required=False,
        ))
        session.commit()

    assert client.get("/rfp-intake/review-flags").status_code == 401
    user_response = client.get(
        "/rfp-intake/review-flags", headers=user_headers)
    assert user_response.status_code == 200
    assert [item["ticket_id"]
            for item in user_response.json()] == [str(flagged_id)]
    response = client.get("/rfp-intake/review-flags", headers=admin_headers)
    assert response.status_code == 200
    assert len(response.json()) == 2
    assert {item["ticket_id"] for item in response.json()} >= {str(flagged_id)}
    assert set(response.json()[0]) == {"ticket_id", "created_at", "updated_at"}
    assert "/private/" not in response.text
    assert "event=rfp_review_flags_access decision=allowed scope=owner actor_hmac=" in caplog.text
    assert "event=rfp_review_flags_access decision=allowed scope=all actor_hmac=" in caplog.text
    assert str(flagged_id) not in caplog.text


def test_review_flags_include_assigned_human_review_and_intake_compliance_blocks(
    client, rfp_engine
):
    register(client, "clinical-owner@example.com", name="Dr. Marcus Reid")
    clinical_headers = auth_headers(
        login(client, "clinical-owner@example.com"))
    register(client, "compliance-owner@example.com", name="Claire Whitfield")
    compliance_headers = auth_headers(
        login(client, "compliance-owner@example.com"))

    review_id = uuid4()
    phi_id = uuid4()
    with Session(rfp_engine) as session:
        session.add(RfpTicket(
            ticket_id=review_id, created_by_uuid=uuid4(),
            raw_pdf_path="/private/review.pdf", status="needs_human_review",
        ))
        session.add(RfpDepartmentSection(
            ticket_id=review_id, department_id="clinical",
            owner_name="Dr. Marcus Reid", key_aspects=[], open_questions=[],
            draft_content="Safe draft awaiting clinical owner review.",
            needs_human_review=True,
        ))
        session.add(RfpTicket(
            ticket_id=phi_id, created_by_uuid=uuid4(),
            raw_pdf_path="/private/blocked.pdf", status="discarded",
            reason_code="phi_detected", phi_detected=True,
            compliance_review_required=True,
        ))
        session.commit()

    clinical_flags = client.get(
        "/rfp-intake/review-flags", headers=clinical_headers)
    assert clinical_flags.status_code == 200
    assert [item["ticket_id"]
            for item in clinical_flags.json()] == [str(review_id)]

    compliance_flags = client.get(
        "/rfp-intake/review-flags", headers=compliance_headers)
    assert compliance_flags.status_code == 200
    assert [item["ticket_id"]
            for item in compliance_flags.json()] == [str(phi_id)]


def test_admin_review_flags_are_paginated(client, rfp_engine, admin_headers):
    with Session(rfp_engine) as session:
        for _ in range(2):
            session.add(RfpTicket(
                ticket_id=uuid4(), created_by_uuid=uuid4(),
                raw_pdf_path="/private/source.pdf", status="discarded",
                reason_code="phi_detected", phi_detected=True,
                compliance_review_required=True,
            ))
        session.commit()

    first = client.get(
        "/rfp-intake/review-flags?limit=1&offset=0", headers=admin_headers)
    second = client.get(
        "/rfp-intake/review-flags?limit=1&offset=1", headers=admin_headers)
    assert first.status_code == second.status_code == 200
    assert len(first.json()) == len(second.json()) == 1
    assert first.json()[0]["ticket_id"] != second.json()[0]["ticket_id"]
    assert client.get("/rfp-intake/review-flags?limit=101",
                      headers=admin_headers).status_code == 422


def test_retry_is_owner_scoped_and_only_allows_processing_failures(
    client, rfp_engine, tmp_path, monkeypatch
):
    monkeypatch.setattr(rfp_route, "RFP_STORAGE_DIR", tmp_path / "raw")
    queued = []
    monkeypatch.setattr(rfp_route, "run_rfp_intake", SimpleNamespace(
        delay=lambda ticket_id: queued.append(ticket_id)))
    register(client, "first@example.com")
    first_headers = auth_headers(login(client, "first@example.com"))
    response = client.post(
        "/rfp-intake/tickets", headers=first_headers,
        files={"file": ("request.pdf", b"%PDF-1.4\nrequest",
                        "application/pdf")},
    )
    ticket_id = response.json()["ticket_id"]
    with Session(rfp_engine) as session:
        ticket = session.get(RfpTicket, UUID(ticket_id))
        ticket.status = "discarded"
        ticket.reason_code = "processing_failed"
        session.add(ticket)
        session.commit()

    register(client, "second@example.com")
    second_headers = auth_headers(login(client, "second@example.com"))
    assert client.post(
        f"/rfp-intake/tickets/{ticket_id}/retry", headers=second_headers).status_code == 404
    retried = client.post(
        f"/rfp-intake/tickets/{ticket_id}/retry", headers=first_headers)
    assert retried.status_code == 202
    assert retried.json() == {"ticket_id": ticket_id, "status": "analyzing"}
    assert queued == [ticket_id, ticket_id]
    assert client.post(
        f"/rfp-intake/tickets/{ticket_id}/retry", headers=first_headers).status_code == 409

    with Session(rfp_engine) as session:
        ticket = session.get(RfpTicket, UUID(ticket_id))
        ticket.status = "discarded"
        ticket.reason_code = "phi_detected"
        session.add(ticket)
        session.commit()
    assert client.post(
        f"/rfp-intake/tickets/{ticket_id}/retry", headers=first_headers).status_code == 409
    assert queued == [ticket_id, ticket_id]


def test_retry_queue_failure_restores_failed_status(client, rfp_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(rfp_route, "RFP_STORAGE_DIR", tmp_path / "raw")
    monkeypatch.setattr(rfp_route, "run_rfp_intake",
                        SimpleNamespace(delay=lambda _: None))
    register(client)
    headers = auth_headers(login(client))
    response = client.post(
        "/rfp-intake/tickets", headers=headers,
        files={"file": ("request.pdf", b"%PDF-1.4\nrequest",
                        "application/pdf")},
    )
    ticket_id = response.json()["ticket_id"]
    with Session(rfp_engine) as session:
        ticket = session.get(RfpTicket, UUID(ticket_id))
        ticket.status = "discarded"
        ticket.reason_code = "processing_failed"
        session.add(ticket)
        session.commit()

    def fail_queue(_ticket_id):
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr(rfp_route, "run_rfp_intake",
                        SimpleNamespace(delay=fail_queue))
    retried = client.post(
        f"/rfp-intake/tickets/{ticket_id}/retry", headers=headers)

    assert retried.status_code == 503
    with Session(rfp_engine) as session:
        ticket = session.get(RfpTicket, UUID(ticket_id))
        assert ticket.status == "discarded"
        assert ticket.reason_code == "processing_failed"


def test_uploaded_phi_marker_pdf_is_blocked_before_agents_and_not_exposed(
    client, rfp_engine, tmp_path, monkeypatch, caplog
):
    buffer = BytesIO()
    document = canvas.Canvas(buffer)
    document.drawString(72, 720, "patient_name: [REDACTED]")
    document.drawString(72, 700, "diagnosis: [REDACTED]")
    document.save()
    monkeypatch.setattr(rfp_route, "RFP_STORAGE_DIR", tmp_path / "raw")
    monkeypatch.setattr(rfp_route, "run_rfp_intake",
                        SimpleNamespace(delay=lambda _: None))

    def forbidden_agent(*_args, **_kwargs):
        pytest.fail("Patient-data markers must not reach an agent")

    monkeypatch.setattr(rfp_intake_service, "call_rfp_agent", forbidden_agent)
    register(client)
    headers = auth_headers(login(client))
    response = client.post(
        "/rfp-intake/tickets", headers=headers,
        files={"file": ("synthetic.pdf", buffer.getvalue(),
                        "application/pdf")},
    )
    assert response.status_code == 202
    ticket_id = response.json()["ticket_id"]

    result = rfp_intake_service.process_rfp_ticket(
        ticket_id, engine=rfp_engine)
    detail = client.get(f"/rfp-intake/tickets/{ticket_id}", headers=headers)

    assert result["status"] == "discarded"
    assert detail.status_code == 200
    assert detail.json()["reason_code"] == "phi_detected"
    assert detail.json()["compliance_review_required"] is True
    assert detail.json()["metadata"] is None
    assert detail.json()["departments"] == []
    assert "patient_name" not in detail.text
    assert "diagnosis" not in detail.text
    assert "patient_name" not in caplog.text
    assert "diagnosis" not in caplog.text
