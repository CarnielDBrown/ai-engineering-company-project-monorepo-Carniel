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
from pydantic import BaseModel
from sqlalchemy import update
from sqlmodel import Session, select

from auth.dependencies import get_current_user
from auth.settings import get_jwt_settings
from database import get_db
from models import RfpDepartmentSection, RfpMetadata, RfpTicket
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
        departments=[
            DepartmentView.model_validate(item, from_attributes=True)
            for item in departments
        ],
    )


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
    tickets = session.exec(
        select(RfpTicket)
        .where(RfpTicket.created_by_uuid == owner_uuid)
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
    statement = select(
        RfpTicket.ticket_id, RfpTicket.created_at, RfpTicket.updated_at
    ).where(RfpTicket.compliance_review_required.is_(True))
    if not is_admin:
        statement = statement.where(RfpTicket.created_by_uuid == owner_uuid)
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


@router.get("/tickets/{ticket_id}", response_model=TicketView)
def get_rfp_ticket(
    ticket_id: UUID,
    session: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
) -> TicketView:
    owner_uuid = UUID(str(current_user["user_uuid"]))
    ticket = session.exec(
        select(RfpTicket).where(
            RfpTicket.ticket_id == ticket_id,
            RfpTicket.created_by_uuid == owner_uuid,
        )
    ).first()
    if ticket is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="RFP ticket not found.",
        )
    return _ticket_view(session, ticket)
