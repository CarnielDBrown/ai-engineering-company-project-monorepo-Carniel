"""Authenticated async upload and polling API for RFP intake tickets."""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import update
from sqlmodel import Session, select

from auth.dependencies import get_current_user
from auth.settings import get_jwt_settings
import database
from database import get_db
from models import (
    RfpDepartmentCheckpoint, RfpDepartmentSection, RfpFinalDocument,
    RfpMetadata, RfpTicket, RfpWorkflowTrace,
)
from services.queue_tasks import run_rfp_intake, run_rfp_response_generation

router = APIRouter(prefix="/rfp-intake", tags=["rfp-intake"])
logger = logging.getLogger("healthcore.rfp_review")
REPO_ROOT = Path(__file__).resolve().parents[3]
RFP_STORAGE_DIR = REPO_ROOT / "data" / "raw" / "rfp-intake"
MAX_UPLOAD_BYTES = int(
    os.getenv("RFP_MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))
_CHUNK_BYTES = 1024 * 1024


class TicketAccepted(BaseModel):
    ticket_id: UUID
    status: Literal["analyzing"]


class MetadataView(BaseModel):
    client_name: str | None
    client_country: str | None
    program_type: str | None
    covered_population: int | None
    deadline: date | None
    deadline_text: str | None
    budget_range: str | None
    currency: str | None
    departments_needed: list[str]
    readability_metrics: dict[str, int | float | None]


class DepartmentView(BaseModel):
    department_id: str
    owner_name: str
    key_aspects: list[str]
    open_questions: list[str]
    draft_content: str | None = None
    evaluation_results: dict | None = None
    needs_human_review: bool = False
    approval_status: str = "pending"
    approver: str | None = None
    approved_at: datetime | None = None
    approval_feedback: str | None = None
    thread_id: str | None = None
    checkpoint_status: str | None = None


class ApprovalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject", "request_changes"]
    feedback: str | None = Field(default=None, max_length=2000)
    revised_content: str | None = Field(default=None, max_length=50000)


class FinalDocumentView(BaseModel):
    ticket_id: UUID
    sections: list[dict[str, str]]
    currency: str
    generated_at: datetime


class ReviewFlagView(BaseModel):
    ticket_id: UUID
    created_at: datetime
    updated_at: datetime


class ResponseGenerationAccepted(BaseModel):
    ticket_id: UUID
    status: Literal["drafting"]


class TicketView(BaseModel):
    ticket_id: UUID
    status: str
    reason_code: str | None
    phi_detected: bool
    compliance_review_required: bool
    created_at: str
    updated_at: str
    handoff_summary: str | None
    metadata: MetadataView | None = None
    departments: list[DepartmentView] = []


def _store_pdf(upload: UploadFile, ticket_id: UUID) -> Path:
    if upload.content_type != "application/pdf":
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Upload a PDF document.",
        )
    if Path(upload.filename or "").suffix.lower() != ".pdf":
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Upload a PDF document.",
        )

    RFP_STORAGE_DIR.mkdir(parents=True, mode=0o700, exist_ok=True)
    os.chmod(RFP_STORAGE_DIR, 0o700)
    destination = RFP_STORAGE_DIR / f"{ticket_id}.pdf"
    descriptor = os.open(
        destination,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )
    total_bytes = 0
    try:
        with os.fdopen(descriptor, "wb") as stored:
            first = upload.file.read(_CHUNK_BYTES)
            if not first.startswith(b"%PDF-"):
                raise HTTPException(
                    status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                    detail="Upload a valid PDF document.",
                )
            if len(first) > MAX_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail="The PDF exceeds the upload size limit.",
                )
            stored.write(first)
            total_bytes += len(first)
            while True:
                chunk = upload.file.read(_CHUNK_BYTES)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail="The PDF exceeds the upload size limit.",
                    )
                stored.write(chunk)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return destination


def _ticket_view(session: Session, ticket: RfpTicket) -> TicketView:
    metadata = session.exec(
        select(RfpMetadata).where(RfpMetadata.ticket_id == ticket.ticket_id)
    ).first()
    departments = session.exec(
        select(RfpDepartmentSection)
        .where(RfpDepartmentSection.ticket_id == ticket.ticket_id)
        .order_by(RfpDepartmentSection.department_id)
    ).all()
    checkpoints = {
        item.department_id: item for item in session.exec(
            select(RfpDepartmentCheckpoint).where(
                RfpDepartmentCheckpoint.ticket_id == ticket.ticket_id)
        ).all()
    }
    from data.pipelines.rfp_intake.guards import contains_phi

    def section_has_phi(item: RfpDepartmentSection) -> bool:
        return bool(
            contains_phi(item.draft_content or "")
            or (item.evaluation_results or {}).get("compliance", {}).get("contains_phi") is True
        )

    return TicketView(
        ticket_id=ticket.ticket_id,
        status=ticket.status,
        reason_code=ticket.reason_code,
        phi_detected=ticket.phi_detected,
        compliance_review_required=ticket.compliance_review_required,
        created_at=ticket.created_at.isoformat(),
        updated_at=ticket.updated_at.isoformat(),
        handoff_summary=ticket.handoff_summary,
        metadata=MetadataView.model_validate(
            metadata, from_attributes=True) if metadata else None,
        departments=[DepartmentView(
            department_id=item.department_id,
            owner_name=item.owner_name,
            key_aspects=item.key_aspects,
            open_questions=item.open_questions,
            draft_content=None if section_has_phi(
                item) else item.draft_content,
            evaluation_results=None if section_has_phi(
                item) else item.evaluation_results,
            needs_human_review=item.needs_human_review,
            approval_status=item.approval_status,
            approver=item.approver,
            approved_at=item.approved_at,
            approval_feedback=item.approval_feedback,
            thread_id=checkpoints[item.department_id].thread_id
            if item.department_id in checkpoints else None,
            checkpoint_status=checkpoints[item.department_id].checkpoint_status
            if item.department_id in checkpoints else None,
        ) for item in departments],
    )


def _can_access_ticket(session: Session, ticket: RfpTicket, current_user: dict) -> bool:
    """Ticket owner, admin, or a department's recorded named approver may read it."""
    if current_user.get("role") == "admin" or str(ticket.created_by_uuid) == str(current_user.get("user_uuid")):
        return True
    actor_name = current_user.get("name")
    if not actor_name:
        profile = database.get_profile_by_user_id(int(current_user["id"]))
        actor_name = profile.get("name") if profile else None
    if actor_name in {"Claire Whitfield", "Carniel Brown"} and ticket.compliance_review_required:
        return True
    if not actor_name:
        return False
    if actor_name == "Carniel Brown":
        from data.pipelines.rfp_intake.approval import APPROVERS
        return session.exec(select(RfpDepartmentSection.id).where(
            RfpDepartmentSection.ticket_id == ticket.ticket_id,
            RfpDepartmentSection.owner_name.in_(tuple(APPROVERS.values())),
        )).first() is not None
    return session.exec(select(RfpDepartmentSection.id).where(
        RfpDepartmentSection.ticket_id == ticket.ticket_id,
        RfpDepartmentSection.owner_name == actor_name,
    )).first() is not None


@router.post(
    "/tickets",
    response_model=TicketAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def upload_rfp(
    file: UploadFile = File(...),
    session: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
) -> TicketAccepted:
    ticket_id = uuid4()
    stored_path = _store_pdf(file, ticket_id)
    ticket = RfpTicket(
        ticket_id=ticket_id,
        raw_pdf_path=str(stored_path),
        created_by_uuid=UUID(str(current_user["user_uuid"])),
    )
    try:
        session.add(ticket)
        session.commit()
    except Exception:
        session.rollback()
        stored_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="RFP intake is unavailable. Please try again later.",
        ) from None

    try:
        run_rfp_intake.delay(str(ticket_id))
    except Exception:
        ticket.status = "discarded"
        ticket.reason_code = "processing_failed"
        session.add(ticket)
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="RFP processing could not be queued. Please try again later.",
        ) from None
    return TicketAccepted(ticket_id=ticket_id, status="analyzing")


@router.get("/tickets", response_model=list[TicketView])
def list_rfp_tickets(
    session: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
) -> list[TicketView]:
    owner_uuid = UUID(str(current_user["user_uuid"]))
    owner_statement = select(RfpTicket).where(
        RfpTicket.created_by_uuid == owner_uuid)
    actor_name = current_user.get("name")
    if not actor_name:
        profile = database.get_profile_by_user_id(int(current_user["id"]))
        actor_name = profile.get("name") if profile else None
    if actor_name:
        if actor_name == "Carniel Brown":
            from data.pipelines.rfp_intake.approval import APPROVERS
            assigned_ids = select(RfpDepartmentSection.ticket_id).where(
                RfpDepartmentSection.owner_name.in_(tuple(APPROVERS.values()))
            )
        else:
            assigned_ids = select(RfpDepartmentSection.ticket_id).where(
                RfpDepartmentSection.owner_name == actor_name
            )
        owner_statement = select(RfpTicket).where(
            (RfpTicket.created_by_uuid == owner_uuid)
            | RfpTicket.ticket_id.in_(assigned_ids)
        )
        if actor_name == "Claire Whitfield":
            owner_statement = select(RfpTicket).where(
                (RfpTicket.created_by_uuid == owner_uuid)
                | RfpTicket.ticket_id.in_(assigned_ids)
                | RfpTicket.compliance_review_required.is_(True)
            )
        elif actor_name == "Carniel Brown":
            owner_statement = select(RfpTicket).where(
                (RfpTicket.created_by_uuid == owner_uuid)
                | RfpTicket.ticket_id.in_(assigned_ids)
                | RfpTicket.compliance_review_required.is_(True)
            )
    tickets = session.exec(
        owner_statement
        .order_by(RfpTicket.created_at.desc())
        .limit(100)
    ).all()
    return [_ticket_view(session, ticket) for ticket in tickets]


@router.get("/review-flags", response_model=list[ReviewFlagView])
def list_review_flags(
    session: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[ReviewFlagView]:
    is_admin = current_user.get("role") == "admin"
    owner_uuid = UUID(str(current_user["user_uuid"]))
    actor_name = current_user.get("name")
    if not actor_name:
        profile = database.get_profile_by_user_id(int(current_user["id"]))
        actor_name = profile.get("name") if profile else None
    secret, _ = get_jwt_settings()
    actor = hmac.new(
        secret.encode("utf-8"),
        f"rfp-review-flags:{current_user['user_uuid']}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    logger.info(
        "event=rfp_review_flags_access decision=allowed scope=%s actor_hmac=%s",
        "all" if is_admin else "owner",
        actor,
    )
    # A review flag includes both intake-level compliance blocks and proposal
    # sections explicitly sent for owner review. Keep the payload metadata-only.
    needs_review = select(RfpDepartmentSection.ticket_id).where(
        RfpDepartmentSection.needs_human_review.is_(True)
    )
    statement = select(
        RfpTicket.ticket_id, RfpTicket.created_at, RfpTicket.updated_at
    ).where(
        RfpTicket.compliance_review_required.is_(True)
        | RfpTicket.ticket_id.in_(needs_review)
        | (RfpTicket.status == "needs_human_review")
    )
    if not is_admin:
        assigned_ids = None
        visibility = RfpTicket.created_by_uuid == owner_uuid
        if actor_name == "Carniel Brown":
            from data.pipelines.rfp_intake.approval import APPROVERS
            assigned_ids = select(RfpDepartmentSection.ticket_id).where(
                RfpDepartmentSection.owner_name.in_(tuple(APPROVERS.values()))
            )
        elif actor_name:
            assigned_ids = select(RfpDepartmentSection.ticket_id).where(
                RfpDepartmentSection.owner_name == actor_name
            )
        if assigned_ids is not None:
            visibility = visibility | RfpTicket.ticket_id.in_(assigned_ids)
        # Intake-level PHI blocks have no generated department sections, so
        # surface them directly to the named Compliance owner and delegate.
        if actor_name in {"Claire Whitfield", "Carniel Brown"}:
            visibility = visibility | RfpTicket.compliance_review_required.is_(
                True)
        statement = statement.where(visibility)
    rows = session.exec(
        statement.order_by(RfpTicket.updated_at.desc(), RfpTicket.ticket_id)
        .offset(offset)
        .limit(limit)
    ).all()
    return [ReviewFlagView(ticket_id=row[0], created_at=row[1], updated_at=row[2]) for row in rows]


@router.post(
    "/tickets/{ticket_id}/retry",
    response_model=TicketAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def retry_rfp_ticket(
    ticket_id: UUID,
    session: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
) -> TicketAccepted:
    owner_uuid = UUID(str(current_user["user_uuid"]))
    ticket = session.exec(
        select(RfpTicket).where(
            RfpTicket.ticket_id == ticket_id,
            RfpTicket.created_by_uuid == owner_uuid,
        )
    ).first()
    if ticket is None:
        raise HTTPException(status_code=404, detail="RFP ticket not found.")
    if ticket.status != "discarded" or ticket.reason_code != "processing_failed":
        raise HTTPException(
            status_code=409, detail="This ticket cannot be retried.")
    if not Path(ticket.raw_pdf_path).is_file():
        raise HTTPException(
            status_code=409, detail="The source PDF is unavailable.")

    claimed = session.exec(
        update(RfpTicket).where(
            RfpTicket.ticket_id == ticket_id,
            RfpTicket.created_by_uuid == owner_uuid,
            RfpTicket.status == "discarded",
            RfpTicket.reason_code == "processing_failed",
        ).values(
            status="analyzing", reason_code=None,
            updated_at=datetime.now(timezone.utc),
        )
    )
    if claimed.rowcount != 1:
        session.rollback()
        raise HTTPException(
            status_code=409, detail="This ticket cannot be retried.")
    session.commit()
    try:
        run_rfp_intake.delay(str(ticket_id))
    except Exception:
        session.exec(
            update(RfpTicket).where(
                RfpTicket.ticket_id == ticket_id,
                RfpTicket.status == "analyzing",
            ).values(
                status="discarded", reason_code="processing_failed",
                updated_at=datetime.now(timezone.utc),
            )
        )
        session.commit()
        raise HTTPException(
            status_code=503, detail="RFP processing could not be queued. Please try again later."
        ) from None
    return TicketAccepted(ticket_id=ticket_id, status="analyzing")


@router.post(
    "/tickets/{ticket_id}/generate-response",
    response_model=ResponseGenerationAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def generate_rfp_response(
    ticket_id: UUID,
    session: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
) -> ResponseGenerationAccepted:
    """Start Part 2 from a completed, owner-visible Part 1 ticket."""
    owner_uuid = UUID(str(current_user["user_uuid"]))
    ticket = session.exec(
        select(RfpTicket).where(
            RfpTicket.ticket_id == ticket_id,
            RfpTicket.created_by_uuid == owner_uuid,
        )
    ).first()
    if ticket is None:
        raise HTTPException(status_code=404, detail="RFP ticket not found.")
    if ticket.status != "intake_complete" or not isinstance(ticket.handoff_payload, dict):
        raise HTTPException(
            status_code=409,
            detail="Response generation requires a completed Part 1 handoff.",
        )
    departments = ticket.handoff_payload.get("departments")
    if not isinstance(departments, list) or len(departments) != 3:
        raise HTTPException(
            status_code=409, detail="Part 1 handoff is incomplete.")
    claimed = session.exec(
        update(RfpTicket)
        .where(
            RfpTicket.ticket_id == ticket_id,
            RfpTicket.created_by_uuid == owner_uuid,
            RfpTicket.status == "intake_complete",
        )
        .values(status="drafting", updated_at=datetime.now(timezone.utc))
    )
    if claimed.rowcount != 1:
        session.rollback()
        raise HTTPException(
            status_code=409, detail="Response generation already started.")
    session.commit()
    try:
        run_rfp_response_generation.delay(str(ticket_id))
    except Exception:
        session.exec(
            update(RfpTicket)
            .where(RfpTicket.ticket_id == ticket_id, RfpTicket.status == "drafting")
            .values(status="intake_complete", updated_at=datetime.now(timezone.utc))
        )
        session.commit()
        raise HTTPException(
            status_code=503,
            detail="Response generation could not be queued. Please try again later.",
        ) from None
    return ResponseGenerationAccepted(ticket_id=ticket_id, status="drafting")


@router.post("/tickets/{ticket_id}/departments/{department_id}/approval")
def submit_department_approval(
    ticket_id: UUID,
    department_id: Literal["revenue", "clinical", "compliance"],
    payload: ApprovalDecision,
    session: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
) -> dict[str, str]:
    """Resume a single department checkpoint; siblings remain independently paused."""
    from data.pipelines.rfp_intake.approval import (
        APPROVERS, APPROVAL_DELEGATES, MAX_APPROVAL_ITERATIONS, arbitrate, final_document,
        validate_decision,
    )
    from data.pipelines.rfp_intake.guards import contains_phi

    ticket = session.get(RfpTicket, ticket_id)
    if ticket is None or not _can_access_ticket(session, ticket, current_user):
        raise HTTPException(status_code=404, detail="RFP ticket not found.")
    if ticket.status not in {"waiting_for_approval", "needs_human_review"}:
        raise HTTPException(
            status_code=409, detail="Ticket is not awaiting approval.")
    section = session.exec(select(RfpDepartmentSection).where(
        RfpDepartmentSection.ticket_id == ticket_id,
        RfpDepartmentSection.department_id == department_id,
    )).first()
    checkpoint = session.exec(select(RfpDepartmentCheckpoint).where(
        RfpDepartmentCheckpoint.ticket_id == ticket_id,
        RfpDepartmentCheckpoint.department_id == department_id,
    )).first()
    if section is None:
        raise HTTPException(
            status_code=409, detail="Department approval section is unavailable.")
    approver = APPROVERS[department_id]
    actor_name = current_user.get("name")
    if not actor_name:
        profile = database.get_profile_by_user_id(int(current_user["id"]))
        actor_name = profile.get("name") if profile else None
    if section.owner_name != approver or (
        actor_name != approver and actor_name not in APPROVAL_DELEGATES
    ):
        raise HTTPException(
            status_code=403,
            detail="Only the named department owner or authorized delegate may decide.")
    if section.approval_status == "approve":
        raise HTTPException(
            status_code=409, detail="This department is already approved.")
    decision = validate_decision(payload.decision)
    evaluation_results = section.evaluation_results or {}
    stored_iteration = evaluation_results.get("iteration", 0)
    try:
        section_iteration = max(0, int(stored_iteration))
    except (TypeError, ValueError):
        section_iteration = 0
    checkpoint_iteration = checkpoint.iteration if checkpoint else section_iteration
    if checkpoint_iteration >= MAX_APPROVAL_ITERATIONS and decision != "approve":
        raise HTTPException(
            status_code=409, detail="Department revision limit reached; escalate for manual handling.")
    if decision == "request_changes" and not (payload.feedback or "").strip():
        raise HTTPException(
            status_code=422, detail="Provide concise feedback for requested changes.")
    if decision == "reject" and not (payload.feedback or "").strip():
        raise HTTPException(
            status_code=422, detail="Provide a reason for rejection.")
    metadata_row = session.exec(select(RfpMetadata).where(
        RfpMetadata.ticket_id == ticket_id)).first()
    metadata = {"client_country": metadata_row.client_country,
                "currency": metadata_row.currency,
                "covered_population": metadata_row.covered_population} if metadata_row else {}
    sections = session.exec(select(RfpDepartmentSection).where(
        RfpDepartmentSection.ticket_id == ticket_id)).all()
    values = [{"department_id": row.department_id,
               "draft_content": row.draft_content,
               "evaluation_results": row.evaluation_results}
              for row in sections]
    phi_conflicts = [item for item in arbitrate(metadata, values)
                     if item["trigger_id"] == "phi-detected"]
    if phi_conflicts and department_id == "compliance" and decision == "request_changes":
        unsafe_departments = {item["department_id"] for item in phi_conflicts}
        for row, value in zip(sections, values):
            if row.department_id in unsafe_departments:
                row.draft_content = "[Content withheld pending a safe owner revision.]"
                row.evaluation_results = {
                    "compliance": {"contains_phi": False, "pass": False},
                    "feedback_for_generator": "Content withheld for Compliance remediation.",
                    "human_revision_submitted": False,
                }
                row.approval_status = "request_changes"
                row.approver = APPROVERS["compliance"]
                row.approved_at = None
                row.approval_feedback = "Content withheld; submit a safe replacement for Compliance review."
                row.needs_human_review = True
                value["draft_content"] = row.draft_content
                value["evaluation_results"] = row.evaluation_results
                session.add(row)
    if phi_conflicts and not (
        department_id == "compliance" and decision in {
            "reject", "request_changes"}
    ):
        raise HTTPException(status_code=409,
                            detail="PHI hard stop: only Compliance may request changes or reject this ticket.")
    if section.approval_status in {"request_changes", "reject"}:
        if decision == "approve" and payload.revised_content is None:
            raise HTTPException(status_code=422,
                                detail="Submit revised content after requesting changes or rejecting.")
    if decision == "approve" and section.needs_human_review and payload.revised_content is None:
        raise HTTPException(status_code=422,
                            detail="Submit a reviewed replacement draft before approval.")
    if (decision != "approve" and payload.revised_content is not None
            and not (department_id == "compliance" and decision == "request_changes")):
        raise HTTPException(status_code=422,
                            detail="Revised content may only be submitted with approval.")
    if payload.revised_content is not None:
        revised = payload.revised_content.strip()
        if not revised or contains_phi(revised):
            raise HTTPException(status_code=422,
                                detail="Revised content must be non-empty and pass PHI screening.")
        section.draft_content = revised
        section.needs_human_review = False
        prior_evaluation = section.evaluation_results or {}
        section.evaluation_results = {
            **prior_evaluation,
            "compliance": {**(prior_evaluation.get("compliance") or {}),
                           "contains_phi": False},
            "feedback_for_generator": "Human revision submitted; original evaluation preserved.",
            "human_revision_submitted": True,
            # A missing SQL checkpoint is recovered below. Use the already
            # resolved iteration so legacy records can submit revisions too.
            "iteration": checkpoint_iteration + 1,
        }
        for value in values:
            if value["department_id"] == department_id:
                value["draft_content"] = revised
                value["evaluation_results"] = section.evaluation_results
    elif decision == "request_changes":
        section.needs_human_review = True
    conflicts = arbitrate(metadata, values)
    relevant_conflicts = [item for item in conflicts
                          if item["department_id"] == department_id
                          or (item["trigger_id"] == "capacity-vs-population"
                              and department_id in {"revenue", "clinical"})]
    if decision == "approve" and relevant_conflicts:
        raise HTTPException(
            status_code=409, detail="Structured arbitration requires changes before approval.")
    if decision == "approve" and (
        (section.evaluation_results or {}).get(
            "compliance", {}).get("contains_phi")
        or contains_phi(section.draft_content or "")
    ):
        raise HTTPException(
            status_code=409, detail="Unsafe content is blocked from approval.")

    # Only resume after all authorization, PHI, policy, and arbitration checks
    # have passed. Each department uses its own persisted thread namespace.
    from rfp_approval_graph import ensure_department_interrupted, resume_department_approval
    try:
        if checkpoint is None:
            # Reconstruct older or partially migrated records from the section
            # state. A fresh namespace avoids accidentally resuming a stale
            # LangGraph thread left behind after its SQL row was lost.
            checkpoint = RfpDepartmentCheckpoint(
                ticket_id=ticket_id,
                department_id=department_id,
                thread_id=f"rfp-{ticket_id}:{department_id}:recovery-{uuid4()}",
                checkpoint_status="interrupted",
                iteration=section_iteration,
            )
            session.add(checkpoint)
        # Also initializes a durable interrupt for legacy records created before
        # graph-backed approval was deployed.
        ensure_department_interrupted(checkpoint.thread_id, department_id)
        resume_department_approval(
            checkpoint.thread_id, department_id, decision)
    except (RuntimeError, OSError):
        raise HTTPException(
            status_code=503,
            detail="Department approval workflow is temporarily unavailable.",
        ) from None

    now = datetime.now(timezone.utc)
    # Human-review tickets are actionable Part 3 work, not terminal states.
    # The first named-owner decision enters the regular approval lifecycle.
    if ticket.status == "needs_human_review":
        ticket.status = "waiting_for_approval"
    section.approval_status = decision
    section.approver = actor_name
    section.approved_at = now if decision == "approve" else None
    section.approval_feedback = payload.feedback
    checkpoint.checkpoint_status = "resumed" if decision == "approve" else "interrupted"
    if decision in {"reject", "request_changes"}:
        checkpoint.iteration += 1
        section.needs_human_review = True
    checkpoint.updated_at = now
    trace_output = {"decision": decision, "approval_status": section.approval_status,
                    "conflict_ids": [item["trigger_id"] for item in relevant_conflicts]}
    session.add(section)
    session.add(checkpoint)
    session.add(RfpWorkflowTrace(
        ticket_id=ticket_id, department_id=department_id,
        agent=f"approval:{actor_name}",
        input_summary={"decision": decision,
                       "feedback_provided": bool(payload.feedback)},
        output_summary=trace_output,
    ))
    session.add(RfpWorkflowTrace(
        ticket_id=ticket_id, department_id=department_id,
        agent="deterministic_arbitration",
        input_summary={"structured_state_only": True},
        output_summary={"trigger_ids": [item["trigger_id"] for item in conflicts],
                        "decision": decision},
    ))
    if decision != "approve":
        session.commit()
        return {"ticket_id": str(ticket_id), "department_id": department_id,
                "approval_status": decision, "status": "waiting_for_approval"}

    approvals = {row.department_id: row.approval_status for row in sections}
    approvals[department_id] = "approve"
    final = None
    if all(approvals.get(required) == "approve"
           for required in ("revenue", "clinical", "compliance")):
        final = final_document(metadata, values, approvals)
        if final is None:
            raise HTTPException(
                status_code=409, detail="Final artifact safety or approval invariant failed.")
        session.add(RfpFinalDocument(
            ticket_id=ticket_id, sections=final["sections"],
            currency=final["currency"], generated_at=now,
        ))
        session.add(RfpWorkflowTrace(
            ticket_id=ticket_id, agent="final_document_synthesizer",
            input_summary={"approved_department_count": 3, "phi_free": True},
            output_summary={"stored": True, "currency": final["currency"]},
        ))
        ticket.status = "done"
    ticket.updated_at = now
    session.add(ticket)
    session.commit()
    return {"ticket_id": str(ticket_id), "department_id": department_id,
            "approval_status": "approve", "status": ticket.status}


@router.get("/tickets/{ticket_id}/final-document", response_model=FinalDocumentView)
def get_final_document(
    ticket_id: UUID,
    session: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
) -> FinalDocumentView:
    owner_uuid = UUID(str(current_user["user_uuid"]))
    ticket = session.get(RfpTicket, ticket_id)
    if ticket is None or not _can_access_ticket(session, ticket, current_user):
        raise HTTPException(status_code=404, detail="RFP ticket not found.")
    artifact = session.get(RfpFinalDocument, ticket_id)
    if ticket.status != "done" or artifact is None:
        raise HTTPException(
            status_code=409, detail="Final document is not available.")
    return FinalDocumentView.model_validate(artifact, from_attributes=True)


@router.get("/tickets/{ticket_id}", response_model=TicketView)
def get_rfp_ticket(
    ticket_id: UUID,
    session: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
) -> TicketView:
    ticket = session.get(RfpTicket, ticket_id)
    if ticket is None or not _can_access_ticket(session, ticket, current_user):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="RFP ticket not found.",
        )
    return _ticket_view(session, ticket)
