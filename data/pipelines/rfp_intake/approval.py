"""Deterministic, department-independent approval and completion rules.

Checkpoint rows are persisted by the API service rather than held in a process-local
LangGraph saver. Each department has an independent ticket-namespaced thread id, so
one interruption cannot block another department's decision.
"""

from __future__ import annotations

from typing import Any

from data.pipelines.rfp_intake.guards import contains_phi

APPROVERS = {
    "revenue": "Tom Callahan",
    "clinical": "Dr. Marcus Reid",
    "compliance": "Claire Whitfield",
}
# Explicitly authorized cross-department delegate for approval decisions.
APPROVAL_DELEGATES = frozenset({"Carniel Brown"})
REQUIRED_DEPARTMENTS = tuple(APPROVERS)
MAX_APPROVAL_ITERATIONS = 3


def arbitrate(metadata: dict[str, Any], sections: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Return structured conflicts with fixed human arbiters; never negotiates via LLM."""
    conflicts: list[dict[str, str]] = []
    for section in sections:
        evaluation = section.get("evaluation_results") or {}
        compliance = evaluation.get("compliance") or {}
        if compliance.get("contains_phi") is True or contains_phi(
            str(section.get("draft_content") or "")
        ):
            conflicts.append({
                "trigger_id": "phi-detected",
                "department_id": str(section.get("department_id", "unknown")),
                "arbiter": APPROVERS["compliance"],
                "resolution": "hard_stop_block_and_request_changes",
            })

    country = metadata.get("client_country")
    all_draft_text = " ".join(
        str(section.get("draft_content") or "") for section in sections
    ).lower()
    has_baa = "baa" in all_draft_text or "business associate agreement" in all_draft_text
    has_dpa = "dpa" in all_draft_text or "data processing agreement" in all_draft_text
    has_uk_gdpr = "uk gdpr" in all_draft_text or "uk general data protection regulation" in all_draft_text
    if ((country == "US" and (not has_baa or has_dpa))
            or (country == "UK" and (not has_dpa or not has_uk_gdpr or has_baa))):
        conflicts.append({
            "trigger_id": "baa-dpa-mismatch",
            "department_id": "compliance",
            "arbiter": APPROVERS["compliance"],
            "resolution": "request_changes_until_country_correct",
        })

    revenue = next((section for section in sections if section.get(
        "department_id") == "revenue"), {})
    clinical = next((section for section in sections if section.get(
        "department_id") == "clinical"), {})
    population = metadata.get("covered_population")
    revenue_evaluation = revenue.get("evaluation_results") or {}
    clinical_evaluation = clinical.get("evaluation_results") or {}
    revenue_population = revenue.get(
        "committed_population",
        revenue_evaluation.get("committed_population", population),
    )
    clinical_capacity = clinical.get(
        "committed_capacity",
        clinical_evaluation.get("committed_capacity"),
    )
    compliance_no_phi = not any(
        item["trigger_id"] == "phi-detected" for item in conflicts)
    if (isinstance(revenue_population, (int, float))
            and isinstance(clinical_capacity, (int, float))
            and clinical_capacity < revenue_population and compliance_no_phi):
        conflicts.append({
            "trigger_id": "capacity-vs-population",
            "department_id": "clinical",
            "arbiter": APPROVERS["revenue"],
            "resolution": "revise_revenue_or_clinical_commitment",
        })
    return conflicts


def validate_decision(decision: str) -> str:
    if decision not in {"approve", "reject", "request_changes"}:
        raise ValueError(
            "Decision must be approve, reject, or request_changes.")
    return decision


def final_document(
    metadata: dict[str, Any], sections: list[dict[str, Any]], approvals: dict[str, str]
) -> dict[str, Any] | None:
    """Build a minimal artifact only when all named owners approved and content is safe."""
    if set(sections_by_department(sections)) != set(REQUIRED_DEPARTMENTS):
        return None
    if any(approvals.get(department) != "approve" for department in REQUIRED_DEPARTMENTS):
        return None
    if arbitrate(metadata, sections):
        return None
    safe_sections: list[dict[str, str]] = []
    for section in sections:
        content = str(section.get("draft_content") or "")
        if not content.strip() or contains_phi(content):
            return None
        safe_sections.append({
            "department_id": str(section["department_id"]),
            "content": content,
        })
    currency = metadata.get("currency")
    expected = {"US": "USD", "UK": "GBP"}.get(metadata.get("client_country"))
    if not expected or currency != expected:
        return None
    return {"sections": safe_sections, "currency": currency}


def sections_by_department(sections: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(section.get("department_id")): section for section in sections}
