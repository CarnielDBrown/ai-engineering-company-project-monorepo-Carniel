"""Owner-scoped Part 2 kickoff route tests."""

from __future__ import annotations

from datetime import date
from uuid import UUID
from types import SimpleNamespace

import pytest
from sqlmodel import Session, SQLModel, create_engine

import database
import routes.rfp_intake as rfp_route
from conftest import auth_headers, login, register
from main import app
from models import RfpDepartmentSection, RfpMetadata, RfpTicket


@pytest.fixture
def rfp_engine(client, tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'rfp-response-route.sqlite3'}",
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


def _ready_ticket(client, engine, tmp_path, monkeypatch):
    monkeypatch.setattr(rfp_route, "RFP_STORAGE_DIR", tmp_path / "raw")
    monkeypatch.setattr(
        rfp_route,
        "run_rfp_intake",
        SimpleNamespace(delay=lambda _ticket_id: None),
    )
    register(client)
    headers = auth_headers(login(client))
    uploaded = client.post(
        "/rfp-intake/tickets",
        headers=headers,
        files={"file": ("request.pdf", b"%PDF-1.4\nrequest",
                        "application/pdf")},
    )
    ticket_id = UUID(uploaded.json()["ticket_id"])
    with Session(engine) as session:
        ticket = session.get(RfpTicket, ticket_id)
        ticket.status = "intake_complete"
        ticket.handoff_payload = {
            "ticket_id": str(ticket_id),
            "summary": "A source-grounded handoff.",
            "metadata": {"client_country": "US", "currency": "USD"},
            "departments": [
                {"department_id": department, "key_aspects": [], "open_questions": []}
                for department in ("revenue", "clinical", "compliance")
            ],
        }
        session.add(ticket)
        session.add(RfpMetadata(
            rfp_id=ticket.rfp_id,
            ticket_id=ticket_id,
            client_country="US",
            currency="USD",
            deadline=date(2027, 1, 1),
            departments_needed=["revenue", "clinical", "compliance"],
            readability_metrics={},
        ))
        for department in ("revenue", "clinical", "compliance"):
            session.add(RfpDepartmentSection(
                ticket_id=ticket_id,
                department_id=department,
                owner_name=f"{department} owner",
                key_aspects=[],
                open_questions=[],
            ))
        session.commit()
    return str(ticket_id), headers


def test_generate_response_is_owner_scoped_and_claims_once(
    client, rfp_engine, tmp_path, monkeypatch
):
    ticket_id, owner_headers = _ready_ticket(
        client, rfp_engine, tmp_path, monkeypatch)
    queued = []
    monkeypatch.setattr(
        rfp_route,
        "run_rfp_response_generation",
        SimpleNamespace(delay=lambda value: queued.append(value)),
    )

    started = client.post(
        f"/rfp-intake/tickets/{ticket_id}/generate-response",
        headers=owner_headers,
    )
    assert started.status_code == 202
    assert started.json()["status"] == "drafting"
    assert queued == [ticket_id]

    duplicate = client.post(
        f"/rfp-intake/tickets/{ticket_id}/generate-response",
        headers=owner_headers,
    )
    assert duplicate.status_code == 409

    register(client, "other@example.com")
    other_headers = auth_headers(login(client, "other@example.com"))
    hidden = client.post(
        f"/rfp-intake/tickets/{ticket_id}/generate-response",
        headers=other_headers,
    )
    assert hidden.status_code == 404


def test_queue_failure_restores_intake_complete_state(
    client, rfp_engine, tmp_path, monkeypatch
):
    ticket_id, owner_headers = _ready_ticket(
        client, rfp_engine, tmp_path, monkeypatch)

    def fail_queue(_ticket_id):
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr(
        rfp_route,
        "run_rfp_response_generation",
        SimpleNamespace(delay=fail_queue),
    )
    failed = client.post(
        f"/rfp-intake/tickets/{ticket_id}/generate-response",
        headers=owner_headers,
    )

    assert failed.status_code == 503
    with Session(rfp_engine) as session:
        ticket = session.get(RfpTicket, UUID(ticket_id))
        assert ticket is not None
        assert ticket.status == "intake_complete"
