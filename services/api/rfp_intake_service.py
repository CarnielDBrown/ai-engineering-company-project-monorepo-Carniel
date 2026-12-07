"""Persist safe outputs from the dedicated asynchronous RFP intake graph."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlmodel import Session

from database import get_inventory_engine
from data.pipelines.rfp_intake.graph import (
    RfpPhiDetectedError,
    call_rfp_agent,
    run_rfp_intake,
)
from data.pipelines.rfp_intake.guards import has_only_source_numbers
from data.pipelines.rfp_intake.schemas import DepartmentAnalysis, IntakeSynthesis
from models import RfpDepartmentSection, RfpMetadata, RfpTicket

_METADATA_FIELDS = frozenset({
    "client_name",
    "client_country",
    "program_type",
    "covered_population",
    "deadline",
    "deadline_text",
    "budget_range",
})


def _call_pipeline_agent(role: str, payload: dict[str, Any]) -> dict[str, Any]:
    if role == "synthesizer":
        payload = {
            **payload,
            "required_response_schema": {
                "summary": "A concise Sales-facing handoff as a single string"
            },
        }
    elif role == "worker":
        payload = {
            **payload,
            "required_response_schema": {
                "key_aspects": ["Source-grounded department requirements"],
                "open_questions": ["Questions for missing information"],
            },
        }
    result = call_rfp_agent(role, payload)
    if role == "synthesizer":
        metadata = {
            key: value for key, value in payload["metadata"].items()
            if key != "readability_metrics"
        }
        grounding_source = json.dumps(
            [metadata, payload["departments"]], ensure_ascii=True)
        for _attempt in range(2):
            summary = result.get("summary")
            try:
                IntakeSynthesis.model_validate(result)
                valid_shape = True
            except ValidationError:
                valid_shape = False
            if valid_shape and has_only_source_numbers(summary, grounding_source):
                break
            result = call_rfp_agent(role, {
                **payload,
                "numeric_grounding_requirement": (
                    "Return only a JSON object with a summary string. Use only "
                    "numbers present in the RFP metadata or department results; "
                    "do not introduce dates, years, regulation numbers, "
                    "population figures, or other unsupported numbers."
                ),
            })
    if role == "worker":
        grounding_source = json.dumps(
            [payload["metadata"], payload["source_extracts"]], ensure_ascii=True)
        for _attempt in range(2):
            try:
                DepartmentAnalysis.model_validate(result)
                valid_shape = True
            except ValidationError:
                valid_shape = False
            if valid_shape and has_only_source_numbers(result, grounding_source):
                break
            result = call_rfp_agent(role, {
                **payload,
                "numeric_grounding_requirement": (
                    "Return only a JSON object with key_aspects and open_questions "
                    "as arrays of strings. Use only numbers present in the supplied metadata or source "
                    "extracts. Do not add dates, years, regulation numbers, "
                    "population figures, or other numbers not present there."
                ),
            })
    if role != "metadata":
        return result
    return {key: value for key, value in result.items() if key in _METADATA_FIELDS}


def _blocked_outcome(ticket_id: str, reason_code: str, *, phi: bool = False) -> dict[str, Any]:
    return {
        "ticket_id": ticket_id,
        "status": "discarded",
        "reason_code": reason_code,
        "phi_detected": phi,
        "compliance_review_required": phi,
        "metadata": None,
        "departments": [],
        "summary": None,
        "handoff_payload": None,
    }


def process_rfp_ticket(ticket_id: str, *, engine=None) -> dict[str, str]:
    """Run one ticket using identifier-only queue input and safe persistence."""
    try:
        parsed_ticket_id = UUID(ticket_id)
    except (TypeError, ValueError, AttributeError):
        return {"ticket_id": "", "status": "failure"}

    active_engine = engine or get_inventory_engine()
    with Session(active_engine) as session:
        ticket = session.get(RfpTicket, parsed_ticket_id)
        if ticket is None:
            return {"ticket_id": str(parsed_ticket_id), "status": "not_found"}
        if ticket.status != "analyzing":
            return {"ticket_id": str(parsed_ticket_id), "status": ticket.status}
        pdf_path = ticket.raw_pdf_path

    try:
        outcome = run_rfp_intake(
            pdf_path,
            ticket_id=str(parsed_ticket_id),
            agent_call=_call_pipeline_agent,
        )
    except RfpPhiDetectedError:
        outcome = _blocked_outcome(
            str(parsed_ticket_id), "phi_detected", phi=True)
    except Exception:
        outcome = _blocked_outcome(
            str(parsed_ticket_id), "processing_failed")

    with Session(active_engine) as session:
        ticket = session.get(RfpTicket, parsed_ticket_id)
        if ticket is None:
            return {"ticket_id": str(parsed_ticket_id), "status": "not_found"}
        if ticket.status != "analyzing":
            return {"ticket_id": str(parsed_ticket_id), "status": ticket.status}
        ticket.status = outcome["status"]
        ticket.reason_code = outcome["reason_code"]
        ticket.phi_detected = outcome["phi_detected"]
        ticket.compliance_review_required = outcome[
            "compliance_review_required"]
        ticket.updated_at = datetime.now(timezone.utc)
        ticket.handoff_summary = outcome["summary"]
        ticket.handoff_payload = outcome["handoff_payload"]

        if outcome["status"] == "intake_complete":
            metadata = dict(outcome["metadata"])
            if metadata.get("currency") is None:
                metadata["currency"] = {
                    "US": "USD",
                    "UK": "GBP",
                }.get(metadata.get("client_country"))
            outcome["metadata"] = metadata
            handoff = dict(outcome["handoff_payload"])
            handoff["metadata"] = metadata
            ticket.handoff_payload = handoff
            database_metadata = dict(metadata)
            if isinstance(database_metadata.get("deadline"), str):
                database_metadata["deadline"] = date.fromisoformat(
                    database_metadata["deadline"])
            session.add(RfpMetadata(
                rfp_id=ticket.rfp_id,
                ticket_id=ticket.ticket_id,
                **database_metadata,
            ))
            for department in outcome["departments"]:
                session.add(RfpDepartmentSection(
                    ticket_id=ticket.ticket_id,
                    department_id=department["department_id"],
                    owner_name=department["owner_name"],
                    key_aspects=department["key_aspects"],
                    open_questions=department["open_questions"],
                ))

        try:
            session.add(ticket)
            session.commit()
        except Exception:
            session.rollback()
            failed_ticket = session.get(RfpTicket, parsed_ticket_id)
            if failed_ticket is not None:
                if failed_ticket.status != "analyzing":
                    return {
                        "ticket_id": str(parsed_ticket_id),
                        "status": failed_ticket.status,
                    }
                failed_ticket.status = "discarded"
                failed_ticket.reason_code = "processing_failed"
                failed_ticket.phi_detected = False
                failed_ticket.compliance_review_required = False
                failed_ticket.handoff_summary = None
                failed_ticket.handoff_payload = None
                failed_ticket.updated_at = datetime.now(timezone.utc)
                session.add(failed_ticket)
                session.commit()
            return {"ticket_id": str(parsed_ticket_id), "status": "discarded"}

        return {
            "ticket_id": str(parsed_ticket_id),
            "status": ticket.status,
        }
