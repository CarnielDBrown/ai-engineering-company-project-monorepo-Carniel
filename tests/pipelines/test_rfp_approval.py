"""Deterministic Part 3 approval and finalization invariants."""

from data.pipelines.rfp_intake.approval import arbitrate, final_document


def _sections(compliance: str = "A BAA will be included for review.") -> list[dict]:
    return [
        {"department_id": "revenue", "draft_content": "Pricing will be reviewed in USD."},
        {"department_id": "clinical", "draft_content": "Capacity will be confirmed."},
        {"department_id": "compliance", "draft_content": compliance},
    ]


def test_approvals_require_all_departments_and_country_correct_currency():
    metadata = {"client_country": "US",
                "currency": "USD", "covered_population": 100}
    approvals = {"revenue": "approve",
                 "clinical": "approve", "compliance": "pending"}
    assert final_document(metadata, _sections(), approvals) is None

    approvals["compliance"] = "approve"
    document = final_document(metadata, _sections(), approvals)
    assert document is not None
    assert document["currency"] == "USD"
    assert len(document["sections"]) == 3

    assert final_document({**metadata, "currency": "GBP"},
                          _sections(), approvals) is None


def test_arbitration_blocks_wrong_country_agreement_and_phi():
    metadata = {"client_country": "UK",
                "currency": "GBP", "covered_population": 100}
    sections = _sections("A BAA will be included for review.")
    conflicts = arbitrate(metadata, sections)
    assert any(conflict["trigger_id"] ==
               "baa-dpa-mismatch" for conflict in conflicts)
    assert all(conflict["arbiter"] for conflict in conflicts)

    sections[0]["draft_content"] = "A patient diagnosis will be disclosed."
    conflicts = arbitrate(metadata, sections)
    assert any(conflict["trigger_id"] ==
               "phi-detected" for conflict in conflicts)
    assert final_document(
        metadata, sections,
        {"revenue": "approve", "clinical": "approve", "compliance": "approve"},
    ) is None


def test_capacity_conflict_is_deterministic_and_scoped_to_structured_values():
    metadata = {"client_country": "US",
                "currency": "USD", "covered_population": 500}
    sections = _sections()
    sections[1]["committed_capacity"] = 100
    conflict = arbitrate(metadata, sections)
    capacity = next(
        item for item in conflict if item["trigger_id"] == "capacity-vs-population")
    assert capacity["arbiter"] == "Tom Callahan"
    assert capacity["department_id"] == "clinical"

    sections[1].pop("committed_capacity")
    sections[1]["evaluation_results"] = {"committed_capacity": 100}
    conflict = arbitrate(metadata, sections)
    assert any(item["trigger_id"] ==
               "capacity-vs-population" for item in conflict)

    sections[1]["evaluation_results"] = {"details": "Capacity is 100."}
    assert not any(
        item["trigger_id"] == "capacity-vs-population"
        for item in arbitrate(metadata, sections)
    )


def test_wrong_country_instrument_in_any_section_triggers_compliance():
    us_metadata = {"client_country": "US",
                   "currency": "USD", "covered_population": 100}
    wrong_us = _sections("A DPA will be included under UK GDPR.")
    conflicts = arbitrate(us_metadata, wrong_us)
    mismatch = next(
        item for item in conflicts if item["trigger_id"] == "baa-dpa-mismatch")
    assert mismatch["department_id"] == "compliance"
    assert mismatch["arbiter"] == "Claire Whitfield"

    uk_metadata = {"client_country": "UK",
                   "currency": "GBP", "covered_population": 100}
    wrong_uk = _sections("A Business Associate Agreement is included.")
    conflicts = arbitrate(uk_metadata, wrong_uk)
    assert any(item["trigger_id"] == "baa-dpa-mismatch" for item in conflicts)


def test_phi_in_evaluation_blocks_final_artifact():
    metadata = {"client_country": "US",
                "currency": "USD", "covered_population": 100}
    sections = _sections()
    sections[1]["evaluation_results"] = {"compliance": {"contains_phi": True}}
    approvals = {department: "approve" for department in (
        "revenue", "clinical", "compliance")}
    assert any(item["trigger_id"] ==
               "phi-detected" for item in arbitrate(metadata, sections))
    assert final_document(metadata, sections, approvals) is None
