from datetime import date

from conftest import auth_headers, login, register
import supplier_contracts as contracts


def test_dashboard_includes_canonical_suppliers_no_contracts_and_safe_agreements():
    data = contracts.dashboard(date(2026, 1, 1))
    assert {item["id"] for item in data["suppliers"]} == {
        f"HC-S0{i}" for i in range(1, 8)}
    britmed = next(
        item for item in data["suppliers"] if item["id"] == "HC-S05")
    assert britmed["contract_id"] is None
    assert britmed["contract_status"] == "no_contract"
    assert "bank" not in str(data).casefold()
    assert "example.invalid" not in str(data)
    assert "Fictional Contact" not in str(data)


def test_aggregated_price_alert_and_contract_cap_analysis():
    rows = contracts.price_analysis(date(2026, 1, 1))
    clearpath = next(row for row in rows if row["supplier_id"] == "HC-S03")
    medsupply = next(row for row in rows if row["supplier_id"] == "HC-S01")
    thames = next(row for row in rows if row["supplier_id"] == "HC-S06")
    lingua = next(row for row in rows if row["supplier_id"] == "HC-S07")
    assert clearpath["change_percent"] == 7.0
    assert clearpath["price_alert"] and clearpath["cap_exceeded"]
    assert clearpath["annualized_impact"] > 0
    assert medsupply["change_percent"] == 4.5 and medsupply["price_alert"]
    assert medsupply["cap_allowed"] and not medsupply["cap_exceeded"]
    assert thames["change_percent"] == 2.0 and not thames["price_alert"]
    assert thames["cap_allowed"]
    assert lingua["change_percent"] == 0.0 and not lingua["price_alert"]


def test_missing_agreement_and_gate_for_patient_data_suppliers():
    alerts = contracts.alerts(date(2026, 1, 1))
    missing = {(alert["supplier_id"], alert["owner"])
               for alert in alerts if alert["type"] == "missing_data_agreement"}
    assert ("HC-S04", "Claire Whitfield") in missing
    assert ("HC-S06", "Claire Whitfield") in missing
    assert ("HC-S03", "Claire Whitfield") not in missing
    assert contracts.prepare_communication(
        "HC-S06", "renegotiation_brief")["allowed"] is False
    assert contracts.prepare_communication(
        "HC-S03", "renegotiation_brief")["allowed"] is True


def test_alert_routing_notice_expiry_and_approval_chain():
    events = contracts.alerts(date(2026, 1, 1))
    assert any(item["type"] == "contract_expiry" and item["supplier_id"] ==
               "HC-S07" and item["owner"] == "Dr. Marcus Reid" for item in events)
    assert any(item["type"] == "notice_deadline" and item["supplier_id"] ==
               "HC-S07" and item["owner"] == "Dr. Marcus Reid" for item in events)
    assert contracts.approvals(
        "HC-S03") == ["Dr. Marcus Reid", "Claire Whitfield", "Dr. Sandra Okonkwo"]
    assert contracts.approvals(
        "HC-S01") == ["Dr. Marcus Reid", "Dr. Sandra Okonkwo"]
    assert contracts.approvals(
        "HC-S06") == ["Dr. Marcus Reid", "Claire Whitfield"]


def test_briefing_answers_and_per_patient_rejection():
    clearpath = contracts.answer(
        "What is the ClearPath 7% increase and annual impact?", date(2026, 1, 1))
    assert clearpath["price_analysis"]["change_percent"] == 7.0
    assert clearpath["price_analysis"]["cap_exceeded"]
    assert "Lone Star Diagnostics" in clearpath["answer"]
    assert "no recorded contract" in clearpath["answer"]
    assert contracts.answer("Does BritMed have a contract?", date(2026, 1, 1))[
        "contract_status"] == "no_contract"
    assert contracts.answer("Prepare a ClearPath renegotiation brief", date(
        2026, 1, 1))["status"] == "requires_approval"
    assert contracts.answer("What is ClearPath's notice date?", date(2026, 1, 1))[
        "days_before_expiry"] == 45
    missing = contracts.answer(
        "Which suppliers lack signed agreements?", date(2026, 1, 1))
    assert set(missing["supplier_names"]) == {
        "Lone Star Diagnostics", "Thames Pathology"}
    assert contracts.answer(
        "Show per-patient usage for ClearPath")["status"] == "rejected"


def test_authenticated_api_exposes_dashboard_and_safe_query(client):
    register(client)
    headers = auth_headers(login(client))
    dashboard = client.get("/supplier-contracts", headers=headers)
    assert dashboard.status_code == 200
    assert len(dashboard.json()["suppliers"]) == 7
    answer = client.post("/supplier-contracts/query",
                         json={"question": "Does BritMed have a contract?"}, headers=headers)
    assert answer.status_code == 200
    assert answer.json()["contract_status"] == "no_contract"
    rejected = client.post("/supplier-contracts/query",
                           json={"question": "Show per-patient usage"}, headers=headers)
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert client.get("/supplier-contracts").status_code == 401
