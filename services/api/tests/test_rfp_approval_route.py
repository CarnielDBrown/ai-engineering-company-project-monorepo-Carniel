"""Department approval route tests for owner isolation and finalization gates."""

from __future__ import annotations

from datetime import date
from uuid import UUID

import database
import routes.rfp_intake as rfp_route
from conftest import auth_headers, login, register
from main import app
from models import RfpDepartmentCheckpoint, RfpDepartmentSection, RfpFinalDocument, RfpMetadata, RfpTicket
from sqlmodel import Session, SQLModel, create_engine, select


def test_approval_is_named_owner_scoped_and_final_requires_all_approvers(client, tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'approval.sqlite3'}", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)

    def get_test_db():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[database.get_db] = get_test_db
    try:
        approver_names = {
            "revenue": "Tom Callahan",
            "clinical": "Dr. Marcus Reid",
            "compliance": "Claire Whitfield",
        }
        headers = {}
        for department, name in approver_names.items():
            email = f"{department}@example.com"
            register(client, email, name=name)
            headers[department] = auth_headers(login(client, email))
        register(client, "carniel@example.com", name="Carniel Brown")
        delegate_headers = auth_headers(login(client, "carniel@example.com"))

        monkeypatch.setattr(rfp_route, "RFP_STORAGE_DIR", tmp_path / "raw")
        monkeypatch.setattr(rfp_route.run_rfp_intake,
                            "delay", lambda *_args, **_kwargs: None)
        uploader = register(client, "uploader@example.com")
        uploader_headers = auth_headers(login(client, "uploader@example.com"))
        uploaded = client.post(
            "/rfp-intake/tickets", headers=uploader_headers,
            files={"file": ("request.pdf", b"%PDF-1.4\nrequest",
                            "application/pdf")},
        )
        assert uploaded.status_code == 202
        ticket_id = UUID(uploaded.json()["ticket_id"])

        with Session(engine) as session:
            ticket = session.get(RfpTicket, ticket_id)
            ticket.status = "waiting_for_approval"
            session.add(RfpMetadata(
                rfp_id=ticket.rfp_id, ticket_id=ticket_id,
                client_country="US", currency="USD", deadline=date(2027, 1, 1),
                departments_needed=["revenue", "clinical", "compliance"],
                readability_metrics={},
            ))
            contents = {
                "revenue": "Pricing will be reviewed in USD.",
                "clinical": "Capacity will be confirmed.",
                "compliance": "A Business Associate Agreement (BAA) will be included for review.",
            }
            for department, name in approver_names.items():
                session.add(RfpDepartmentSection(
                    ticket_id=ticket_id, department_id=department, owner_name=name,
                    key_aspects=[], open_questions=[], draft_content=contents[department],
                    evaluation_results={"compliance": {"contains_phi": False}},
                ))
                session.add(RfpDepartmentCheckpoint(
                    ticket_id=ticket_id, department_id=department,
                    thread_id=f"rfp-{ticket_id}:{department}", checkpoint_status="interrupted",
                ))
            session.commit()

        outsider = register(client, "outsider@example.com")
        outsider_headers = auth_headers(login(client, "outsider@example.com"))
        hidden = client.get(
            f"/rfp-intake/tickets/{ticket_id}", headers=outsider_headers)
        assert hidden.status_code == 404
        delegate_view = client.get(
            f"/rfp-intake/tickets/{ticket_id}", headers=delegate_headers)
        assert delegate_view.status_code == 200
        delegate_tickets = client.get(
            "/rfp-intake/tickets", headers=delegate_headers)
        assert delegate_tickets.status_code == 200
        assert any(item["ticket_id"] == str(ticket_id)
                   for item in delegate_tickets.json())
        denied = client.post(
            f"/rfp-intake/tickets/{ticket_id}/departments/revenue/approval",
            headers=headers["clinical"], json={"decision": "approve"},
        )
        assert denied.status_code == 403

        revenue_approved = client.post(
            f"/rfp-intake/tickets/{ticket_id}/departments/revenue/approval",
            headers=delegate_headers, json={"decision": "approve"},
        )
        assert revenue_approved.status_code == 200, revenue_approved.text
        with Session(engine) as session:
            revenue = session.exec(select(RfpDepartmentSection).where(
                RfpDepartmentSection.ticket_id == ticket_id,
                RfpDepartmentSection.department_id == "revenue",
            )).first()
            assert revenue.approver == "Carniel Brown"
            assert session.get(
                RfpTicket, ticket_id).status == "waiting_for_approval"
            assert session.get(RfpFinalDocument, ticket_id) is None
            checkpoints = session.exec(select(RfpDepartmentCheckpoint).where(
                RfpDepartmentCheckpoint.ticket_id == ticket_id
            )).all()
            assert sum(item.checkpoint_status ==
                       "resumed" for item in checkpoints) == 1
            assert sum(item.checkpoint_status ==
                       "interrupted" for item in checkpoints) == 2

        # Simulate a legacy/partially migrated record whose section exists but
        # whose SQL checkpoint row was lost. Approval should recover it safely.
        with Session(engine) as session:
            clinical_checkpoint = session.exec(select(RfpDepartmentCheckpoint).where(
                RfpDepartmentCheckpoint.ticket_id == ticket_id,
                RfpDepartmentCheckpoint.department_id == "clinical",
            )).first()
            session.delete(clinical_checkpoint)
            session.commit()

        for department in ("clinical", "compliance"):
            response = client.post(
                f"/rfp-intake/tickets/{ticket_id}/departments/{department}/approval",
                headers=headers[department], json={"decision": "approve"},
            )
            assert response.status_code == 200, response.text
        with Session(engine) as session:
            recovered_checkpoint = session.exec(select(RfpDepartmentCheckpoint).where(
                RfpDepartmentCheckpoint.ticket_id == ticket_id,
                RfpDepartmentCheckpoint.department_id == "clinical",
            )).first()
            assert recovered_checkpoint is not None
            assert recovered_checkpoint.checkpoint_status == "resumed"
        with Session(engine) as session:
            assert session.get(RfpTicket, ticket_id).status == "done"
            assert session.get(RfpFinalDocument, ticket_id) is not None

        with Session(engine) as session:
            ticket = session.get(RfpTicket, ticket_id)
            ticket.status = "waiting_for_approval"
            final = session.get(RfpFinalDocument, ticket_id)
            session.delete(final)
            compliance = session.exec(select(RfpDepartmentSection).where(
                RfpDepartmentSection.ticket_id == ticket_id,
                RfpDepartmentSection.department_id == "compliance",
            )).first()
            compliance.draft_content = "Unsafe patient diagnosis and identifier."
            compliance.evaluation_results = {
                "compliance": {"contains_phi": True}}
            compliance.approval_status = "pending"
            compliance.approver = None
            compliance.approved_at = None
            session.commit()
        unsafe_view = client.get(
            f"/rfp-intake/tickets/{ticket_id}", headers=uploader_headers,
        )
        assert unsafe_view.status_code == 200
        unsafe_departments = {
            item["department_id"]: item
            for item in unsafe_view.json()["departments"]
        }
        assert unsafe_departments["compliance"]["draft_content"] is None
        assert unsafe_departments["compliance"]["evaluation_results"] is None
        assert unsafe_departments["revenue"]["draft_content"] is not None
        assert unsafe_departments["clinical"]["draft_content"] is not None
        with Session(engine) as session:
            compliance_checkpoint = session.exec(select(RfpDepartmentCheckpoint).where(
                RfpDepartmentCheckpoint.ticket_id == ticket_id,
                RfpDepartmentCheckpoint.department_id == "compliance",
            )).first()
            compliance_checkpoint.iteration = 1
            # The setup above already completed Compliance's original graph.
            # Model a separate open remediation round rather than attempting
            # to resume a completed LangGraph thread.
            compliance_checkpoint.thread_id = f"rfp-{ticket_id}:compliance-remediation"
            session.commit()
        remediation = client.post(
            f"/rfp-intake/tickets/{ticket_id}/departments/compliance/approval",
            headers=headers["compliance"],
            json={"decision": "request_changes", "feedback": "Remove unsafe content.",
                  "revised_content": "Compliance review required; source text withheld."},
        )
        assert remediation.status_code == 200, remediation.text
        with Session(engine) as session:
            remediated = session.exec(select(RfpDepartmentSection).where(
                RfpDepartmentSection.ticket_id == ticket_id,
                RfpDepartmentSection.department_id == "compliance",
            )).first()
            assert "Unsafe patient" not in remediated.draft_content
            assert remediated.needs_human_review is True

            ticket = session.get(RfpTicket, ticket_id)
            ticket.status = "needs_human_review"
            clinical = session.exec(select(RfpDepartmentSection).where(
                RfpDepartmentSection.ticket_id == ticket_id,
                RfpDepartmentSection.department_id == "clinical",
            )).first()
            clinical.approval_status = "pending"
            clinical.needs_human_review = True
            clinical_checkpoint = session.exec(select(RfpDepartmentCheckpoint).where(
                RfpDepartmentCheckpoint.ticket_id == ticket_id,
                RfpDepartmentCheckpoint.department_id == "clinical",
            )).first()
            clinical_checkpoint.thread_id = f"rfp-{ticket_id}:clinical-review-round"
            clinical_checkpoint.checkpoint_status = "interrupted"
            session.add(ticket)
            session.add(clinical)
            session.add(clinical_checkpoint)
            session.commit()

        missing_revision = client.post(
            f"/rfp-intake/tickets/{ticket_id}/departments/clinical/approval",
            headers=headers["clinical"], json={"decision": "approve"},
        )
        assert missing_revision.status_code == 422
        resumed = client.post(
            f"/rfp-intake/tickets/{ticket_id}/departments/clinical/approval",
            headers=headers["clinical"],
            json={"decision": "approve",
                  "revised_content": "Reviewed safe clinical replacement."},
        )
        assert resumed.status_code == 200, resumed.text
        assert resumed.json()["status"] == "waiting_for_approval"
        with Session(engine) as session:
            assert session.get(
                RfpTicket, ticket_id).status == "waiting_for_approval"
            reviewed = session.exec(select(RfpDepartmentSection).where(
                RfpDepartmentSection.ticket_id == ticket_id,
                RfpDepartmentSection.department_id == "clinical",
            )).first()
            assert reviewed.draft_content == "Reviewed safe clinical replacement."
            assert reviewed.needs_human_review is False
    finally:
        app.dependency_overrides.pop(database.get_db, None)
        engine.dispose()
