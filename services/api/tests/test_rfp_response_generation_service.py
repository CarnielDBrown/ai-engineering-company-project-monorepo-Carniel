"""Persistence tests for the asynchronous RFP Part 2 worker."""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlmodel import Session, SQLModel, create_engine, select

import rfp_intake_service
from models import RfpDepartmentSection, RfpTicket


def test_worker_persists_sections_evaluations_and_nested_handoff(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    ticket_id = uuid4()
    handoff = {
        "ticket_id": str(ticket_id),
        "summary": "A source-grounded sales handoff.",
        "metadata": {"client_country": "US", "currency": "USD"},
        "departments": [
            {"department_id": department, "key_aspects": [
                f"{department} requirement"], "open_questions": []}
            for department in ("revenue", "clinical", "compliance")
        ],
    }
    with Session(engine) as session:
        session.add(RfpTicket(
            ticket_id=ticket_id,
            rfp_id=uuid4(),
            raw_pdf_path="/private/source.pdf",
            created_by_uuid=uuid4(),
            status="drafting",
            handoff_payload=handoff,
        ))
        for department in handoff["departments"]:
            session.add(RfpDepartmentSection(
                ticket_id=ticket_id,
                department_id=department["department_id"],
                owner_name=f"{department['department_id']} owner",
                key_aspects=department["key_aspects"],
                open_questions=[],
            ))
        session.commit()

    generated_sections = [
        {
            "department_id": department,
            "draft_content": f"A reviewed draft for {department}.",
            "evaluation_results": {
                "department_id": department,
                "readability": {"pass": True, "score": 60.0, "details": "Readable."},
                "relevance": {"pass": True, "missing_aspects": [], "details": "Relevant."},
                "compliance": {"pass": True, "rule_ids": [], "violations": [], "contains_phi": False},
                "overall_pass": True,
                "iteration": 1,
            },
            "needs_human_review": False,
        }
        for department in ("revenue", "clinical", "compliance")
    ]
    result = {
        "ticket_id": str(ticket_id),
        "status": "waiting_for_approval",
        "metadata": handoff["metadata"],
        "summary": handoff["summary"],
        "departments": generated_sections,
        "evaluation_results": [item["evaluation_results"] for item in generated_sections],
        "needs_human_review": False,
        "max_generation_iterations": 2,
    }

    from data.pipelines.rfp_intake import response_generation
    monkeypatch.setattr(
        response_generation,
        "run_rfp_response_generation",
        lambda payload, **kwargs: result,
    )

    try:
        outcome = rfp_intake_service.process_rfp_response_generation(
            str(ticket_id), engine=engine)
        assert outcome == {"ticket_id": str(
            ticket_id), "status": "waiting_for_approval"}
        with Session(engine) as session:
            ticket = session.get(RfpTicket, ticket_id)
            assert ticket is not None
            assert ticket.status == "waiting_for_approval"
            assert ticket.handoff_payload["response_generation"]["ticket_id"] == str(
                ticket_id)
            sections = session.exec(
                select(RfpDepartmentSection).where(
                    RfpDepartmentSection.ticket_id == UUID(str(ticket_id))
                )
            ).all()
            assert len(sections) == 3
            assert all(section.draft_content for section in sections)
            assert all(
                section.evaluation_results["overall_pass"] for section in sections)
            assert not any(section.needs_human_review for section in sections)
    finally:
        engine.dispose()
