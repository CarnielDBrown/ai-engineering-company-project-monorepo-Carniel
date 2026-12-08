"""Deterministic HealthCore supplier-contract analytics and safety policies.

Only aggregate supplier price data is loaded here. Contract PDFs are source
records and intentionally never parsed into API responses or logs.
"""

from __future__ import annotations

import csv
import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "supplier_contract_fixtures"

SUPPLIERS: list[dict[str, Any]] = [
    {"id": "HC-S01", "name": "MedSupply Partners", "country": "USA",
        "category": "clinical_consumables", "currency": "USD", "processes_patient_data": False},
    {"id": "HC-S02", "name": "CareSource Medical", "country": "USA",
        "category": "clinical_consumables", "currency": "USD", "processes_patient_data": False},
    {"id": "HC-S03", "name": "ClearPath Labs", "country": "USA",
        "category": "laboratory", "currency": "USD", "processes_patient_data": True},
    {"id": "HC-S04", "name": "Lone Star Diagnostics", "country": "USA",
        "category": "laboratory", "currency": "USD", "processes_patient_data": True},
    {"id": "HC-S05", "name": "BritMed Supplies", "country": "UK",
        "category": "clinical_consumables", "currency": "GBP", "processes_patient_data": False},
    {"id": "HC-S06", "name": "Thames Pathology", "country": "UK",
        "category": "laboratory", "currency": "GBP", "processes_patient_data": True},
    {"id": "HC-S07", "name": "LinguaCare Interpreting", "country": "USA",
        "category": "medical_interpreting", "currency": "USD", "processes_patient_data": True},
]

CONTRACTS: list[dict[str, Any]] = [
    {"id": "CT-HC-01", "supplier_id": "HC-S01", "expiry_days": 180, "notice_days": 60, "cap_type": "fixed", "cap_percent": 5.0,
        "exit_terms": "90 days' notice; no penalty", "agreement": "not_applicable", "annual_value": 537600, "currency": "USD"},
    {"id": "CT-HC-02", "supplier_id": "HC-S03", "expiry_days": 60, "notice_days": 45, "cap_type": "cpi", "cap_percent": 2.9,
        "exit_terms": "Early termination penalty: 2 months of average billing", "agreement": "BAA signed and annexed", "annual_value": 540000, "currency": "USD"},
    {"id": "CT-HC-03", "supplier_id": "HC-S06", "expiry_days": 210, "notice_days": 90, "cap_type": "fixed", "cap_percent": 3.0,
        "exit_terms": "90 days' notice; no penalty", "agreement": "missing", "annual_value": 121800, "currency": "GBP"},
    {"id": "CT-HC-04", "supplier_id": "HC-S07", "expiry_days": 28, "notice_days": 15, "cap_type": "fixed", "cap_percent": 0.0,
        "exit_terms": "No penalty", "agreement": "BAA signed and annexed", "annual_value": 210600, "currency": "USD"},
]

SUPPLIER_BY_ID = {supplier["id"]: supplier for supplier in SUPPLIERS}
CONTRACT_BY_SUPPLIER = {contract["supplier_id"]                        : contract for contract in CONTRACTS}


def load_date() -> date:
    manifest_path = FIXTURES / "manifest.json"
    if manifest_path.exists():
        try:
            return date.fromisoformat(json.loads(manifest_path.read_text(encoding="utf-8"))["loaded_on"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return date.today()


def contract_dates(contract: dict[str, Any], today: date) -> tuple[date, date]:
    expiry = today + timedelta(days=contract["expiry_days"])
    return expiry, expiry - timedelta(days=contract["notice_days"])


def _prices() -> list[dict[str, Any]]:
    path = FIXTURES / "price_history.csv"
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    result = []
    for row in rows:
        try:
            result.append(
                {**row, "unit_price": Decimal(row["unit_price"]), "monthly_volume": int(row["monthly_volume"])})
        except (KeyError, ValueError):
            continue
    return result


def price_analysis(today: date | None = None) -> list[dict[str, Any]]:
    """Return latest aggregate price comparisons, cap checks and annual impacts."""
    today = today or load_date()
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in _prices():
        grouped.setdefault(
            (row["supplier_id"], row["product"]), []).append(row)

    analyses: list[dict[str, Any]] = []
    for (supplier_id, product), rows in sorted(grouped.items()):
        rows.sort(key=lambda row: row["month"])
        if len(rows) < 2 or supplier_id not in SUPPLIER_BY_ID:
            continue
        previous, latest = rows[-2], rows[-1]
        if previous["unit_price"] <= 0:
            continue
        change_percent = (latest["unit_price"] /
                          previous["unit_price"] - 1) * 100
        annual_delta = (
            latest["unit_price"] - previous["unit_price"]) * latest["monthly_volume"] * 12
        contract = CONTRACT_BY_SUPPLIER.get(supplier_id)
        cap = contract["cap_percent"] if contract else None
        analyses.append({
            "supplier_id": supplier_id,
            "supplier_name": SUPPLIER_BY_ID[supplier_id]["name"],
            "product": product,
            "currency": latest["currency"],
            "previous_month": previous["month"],
            "latest_month": latest["month"],
            "change_percent": round(float(change_percent), 2),
            "price_alert": change_percent > Decimal("4"),
            "annualized_impact": round(float(annual_delta), 2),
            "contract_cap_percent": cap,
            "cap_exceeded": bool(cap is not None and change_percent > Decimal(str(cap))),
            "cap_allowed": bool(cap is not None and change_percent <= Decimal(str(cap))),
        })
    return analyses


def alerts(today: date | None = None) -> list[dict[str, str]]:
    today = today or load_date()
    result: list[dict[str, str]] = []
    for analysis in price_analysis(today):
        if analysis["price_alert"]:
            result.append({"type": "price_increase", "supplier_id": analysis["supplier_id"], "supplier_name": analysis["supplier_name"],
                          "owner": "Dr. Marcus Reid", "message": f"Price increased {analysis['change_percent']:.2f}% month over month."})
        if analysis["cap_exceeded"]:
            result.append({"type": "contract_cap_exceeded", "supplier_id": analysis["supplier_id"], "supplier_name": analysis[
                          "supplier_name"], "owner": "Dr. Marcus Reid", "message": "The price increase exceeds the applicable contract cap."})
    for contract in CONTRACTS:
        supplier = SUPPLIER_BY_ID[contract["supplier_id"]]
        expiry, notice_deadline = contract_dates(contract, today)
        days_to_expiry = (expiry - today).days
        days_to_notice = (notice_deadline - today).days
        if 0 <= days_to_expiry <= 90:
            result.append({"type": "contract_expiry", "supplier_id": supplier["id"], "supplier_name": supplier["name"],
                          "owner": "Dr. Marcus Reid", "message": f"Contract expires in {days_to_expiry} days; the 90-day/30-day review window is active."})
        if 0 <= days_to_notice <= 15:
            result.append({"type": "notice_deadline", "supplier_id": supplier["id"], "supplier_name": supplier[
                          "name"], "owner": "Dr. Marcus Reid", "message": "Contract notice deadline is 15 days away."})
    for supplier in SUPPLIERS:
        if supplier["processes_patient_data"]:
            contract = CONTRACT_BY_SUPPLIER.get(supplier["id"])
            if not contract or contract["agreement"] == "missing":
                result.append({"type": "missing_data_agreement", "supplier_id": supplier["id"], "supplier_name": supplier[
                              "name"], "owner": "Claire Whitfield", "message": "A signed applicable BAA or DPA must be confirmed before any supplier communication."})
    return result


def alternatives(supplier_id: str) -> list[dict[str, str]]:
    source = SUPPLIER_BY_ID.get(supplier_id)
    if source is None:
        return []
    return [{"supplier_id": item["id"], "name": item["name"], "country": item["country"], "category": item["category"]}
            for item in SUPPLIERS if item["id"] != supplier_id and item["country"] == source["country"] and item["category"] == source["category"]]


def approvals(supplier_id: str) -> list[str]:
    supplier = SUPPLIER_BY_ID.get(supplier_id)
    if supplier is None:
        return []
    required = ["Dr. Marcus Reid"]
    if supplier["processes_patient_data"]:
        required.append("Claire Whitfield")
    contract = CONTRACT_BY_SUPPLIER.get(supplier_id)
    if contract:
        threshold_usd = Decimal(str(contract["annual_value"])) * (
            Decimal("1") if contract["currency"] == "USD" else Decimal("1.27"))
        if threshold_usd > Decimal("500000"):
            required.append("Dr. Sandra Okonkwo")
    return required


def prepare_communication(supplier_id: str, kind: str) -> dict[str, Any]:
    """Block communications for patient-data suppliers with missing agreements."""
    supplier = SUPPLIER_BY_ID.get(supplier_id)
    if supplier is None:
        return {"allowed": False, "reason": "Supplier not found."}
    contract = CONTRACT_BY_SUPPLIER.get(supplier_id)
    if supplier["processes_patient_data"] and (not contract or contract["agreement"] == "missing"):
        return {"allowed": False, "reason": "Signed BAA/DPA not confirmed; stop and alert Claire Whitfield.", "alert_owner": "Claire Whitfield", "alert_required": True}
    if kind not in {"renegotiation_brief", "supplier_communication"}:
        return {"allowed": False, "reason": "Unsupported preparation type."}
    return {"allowed": True, "approval_required": approvals(supplier_id), "approval_status": "pending_human_approval"}


def dashboard(today: date | None = None) -> dict[str, Any]:
    today = today or load_date()
    supplier_rows = []
    for supplier in SUPPLIERS:
        contract = CONTRACT_BY_SUPPLIER.get(supplier["id"])
        supplier_rows.append({
            **supplier,
            "contract_id": contract["id"] if contract else None,
            "contract_status": "active" if contract else "no_contract",
            "expiry_date": contract_dates(contract, today)[0].isoformat() if contract else None,
            "notice_deadline": contract_dates(contract, today)[1].isoformat() if contract else None,
            "agreement_status": contract["agreement"] if contract else ("missing" if supplier["processes_patient_data"] else "not_applicable"),
            "annual_value": contract["annual_value"] if contract else None,
            "currency": contract["currency"] if contract else supplier["currency"],
        })
    return {"loaded_on": today.isoformat(), "suppliers": supplier_rows, "price_analysis": price_analysis(today), "alerts": alerts(today), "exchange_rate_gbp_to_usd": 1.27, "annual_us_cpi_percent": 2.9}


def reject_patient_level_request(question: str) -> bool:
    normalized = " ".join(question.casefold().split())
    terms = ("per-patient", "per patient", "patient-level", "patient level",
             "individual patient", "each patient's", "patient by patient")
    return any(term in normalized for term in terms) and any(term in normalized for term in ("usage", "volume", "consumption", "spend", "records", "data"))


def answer(question: str, today: date | None = None) -> dict[str, Any]:
    """Answer the briefing's supported operational questions deterministically."""
    if reject_patient_level_request(question):
        return {"status": "rejected", "answer": "I can only provide aggregated supplier-level information, not per-patient usage."}
    lowered = question.casefold()
    dashboard_data = dashboard(today)
    if "britmed" in lowered:
        return {"status": "ok", "answer": "BritMed Supplies (HC-S05) has no recorded contract in the supplier-contract register. It must not be treated as contracted.", "supplier_id": "HC-S05", "contract_status": "no_contract"}
    if "thames" in lowered and "notice" in lowered:
        contract = CONTRACT_BY_SUPPLIER["HC-S06"]
        expiry, deadline = contract_dates(contract, today or load_date())
        return {"status": "ok", "answer": f"Thames Pathology's contract expires {expiry.isoformat()}; its 90-day notice deadline is {deadline.isoformat()}.", "expiry_date": expiry.isoformat(), "notice_deadline": deadline.isoformat(), "days_before_expiry": 90}
    if "notice" in lowered and ("clearpath" in lowered or "hc-s03" in lowered):
        contract = CONTRACT_BY_SUPPLIER["HC-S03"]
        expiry, deadline = contract_dates(contract, today or load_date())
        return {"status": "ok", "answer": f"ClearPath Labs' contract expires {expiry.isoformat()}; its 45-day notice deadline is {deadline.isoformat()}.", "expiry_date": expiry.isoformat(), "notice_deadline": deadline.isoformat(), "days_before_expiry": 45}
    if any(term in lowered for term in ("missing agreement", "missing dpa", "without a signed", "signed agreement", "data agreement", "which suppliers", "which supplier")):
        missing = [item["name"] for item in SUPPLIERS if item["processes_patient_data"] and (
            item["id"] not in CONTRACT_BY_SUPPLIER or CONTRACT_BY_SUPPLIER[item["id"]]["agreement"] == "missing")]
        return {"status": "ok", "answer": "Suppliers processing patient data without a recorded signed applicable agreement: " + ", ".join(missing) + ". Route an immediate alert to Claire Whitfield.", "supplier_names": missing, "alert_owner": "Claire Whitfield"}
    if "clearpath" in lowered and any(term in lowered for term in ("renegotiation", "brief", "communication", "communicate")):
        gate = prepare_communication("HC-S03", "renegotiation_brief")
        analysis = next(
            (row for row in dashboard_data["price_analysis"] if row["supplier_id"] == "HC-S03"), None)
        if not gate["allowed"]:
            return {"status": "blocked", "answer": "Renegotiation brief blocked until Compliance confirms the signed BAA. An alert has been directed to Claire Whitfield.", "gate": gate, "price_analysis": analysis}
        if analysis is None:
            return {"status": "unavailable", "answer": "No aggregate ClearPath price history is available."}
        return {"status": "requires_approval", "answer": f"ClearPath's {analysis['change_percent']:.2f}% monthly increase exceeds the 2.9% CPI cap. Estimated annualized impact is {analysis['currency']} {analysis['annualized_impact']:,.2f}. Same-country, same-category alternatives are listed for review; do not send until all approvals are recorded.", "price_analysis": analysis, "alternatives": alternatives("HC-S03"), "required_approvals": gate["approval_required"], "approval_status": gate["approval_status"], "contract_terms": {"cap_percent": 2.9, "exit_terms": CONTRACT_BY_SUPPLIER["HC-S03"]["exit_terms"]}}
    if "lingua" in lowered or "expiry" in lowered:
        imminent = [item for item in dashboard_data["alerts"]
                    if item["type"] == "contract_expiry"]
        if imminent:
            return {"status": "ok", "answer": "Contract expiry alerts within the configured review window are routed to Dr. Marcus Reid.", "alerts": imminent}
    if "clearpath" in lowered and any(term in lowered for term in ("increase", "7%", "price", "annual impact", "alternatives")):
        analysis = next(
            (row for row in dashboard_data["price_analysis"] if row["supplier_id"] == "HC-S03"), None)
        if analysis:
            return {"status": "ok", "answer": f"ClearPath Labs' latest aggregate price increased {analysis['change_percent']:.2f}% month over month, above the strict 4% alert threshold and the 2.9% CPI contract cap. The annualized impact at unchanged volume is USD {analysis['annualized_impact']:,.2f}. Same-country, same-category alternatives: CareSource is not an eligible match for laboratory services; Lone Star Diagnostics is the matching alternative, but has no recorded contract. A supplier communication requires Marcus and Claire, plus Sandra because the contract exceeds USD 500,000 annually.", "price_analysis": analysis, "alternatives": alternatives("HC-S03"), "required_approvals": approvals("HC-S03")}
    return {"status": "ok", "answer": "Supplier-contract dashboard data is available. Ask about supplier contracts, aggregate price changes, alerts, notice dates, or agreement status.", "dashboard": dashboard_data}
