from __future__ import annotations

from datetime import datetime

from conftest import auth_headers, login, register
import database
from routes.seed import SUPPLIERS_SEED, seed_suppliers


def test_seed_is_complete_and_idempotent(client):
    register(client)
    headers = auth_headers(login(client))
    response = client.get("/suppliers", headers=headers)
    assert response.status_code == 200
    assert len(response.json()) == 15
    records_by_name = {supplier["name"]: supplier for supplier in response.json()}
    assert set(records_by_name) == {
        supplier["name"] for supplier in SUPPLIERS_SEED}
    for expected in SUPPLIERS_SEED:
        actual = records_by_name[expected["name"]]
        assert {key: actual[key] for key in expected} == expected
        assert actual["updated_at"]
    assert seed_suppliers() == 0


def test_seed_repairs_legacy_supplier_missing_updated_at(client):
    register(client)
    headers = auth_headers(login(client))
    legacy_supplier = {
        "name": "Legacy vendor",
        "country": "USA",
        "categories": ["medical_supplies"],
        "monthly_rate": 125.0,
        "currency": "USD",
        "status": "active",
        "compliance_agreement": None,
    }
    stored = database.insert_supplier(legacy_supplier)

    assert seed_suppliers() == 0
    response = client.get(f"/suppliers/{stored['id']}", headers=headers)
    assert response.status_code == 200
    assert datetime.fromisoformat(response.json()["updated_at"])


def test_register_supplier_and_list_succeeds_with_legacy_row(client):
    register(client)
    headers = auth_headers(login(client))
    database.insert_supplier({
        "name": "Legacy vendor without timestamp",
        "country": "USA",
        "categories": ["medical_supplies"],
        "monthly_rate": 125.0,
        "currency": "USD",
        "status": "active",
        "compliance_agreement": None,
    })
    supplier = {
        "name": "New registered vendor",
        "country": "USA",
        "categories": ["medical_supplies"],
        "monthly_rate": 250.0,
        "currency": "USD",
        "status": "active",
        "compliance_agreement": None,
    }

    created = client.post("/suppliers", json=supplier, headers=headers)
    assert created.status_code == 201, created.text
    assert created.json()["name"] == supplier["name"]
    listed = client.get("/suppliers", headers=headers)
    assert listed.status_code == 200, listed.text
    assert any(item["name"] == supplier["name"] for item in listed.json())


def test_list_skips_malformed_legacy_supplier_and_registration_still_works(client):
    register(client)
    headers = auth_headers(login(client))
    database.insert_supplier({"name": "Incomplete legacy record"})
    valid_supplier = {
        "name": "Registered after malformed row",
        "country": "USA",
        "categories": ["medical_supplies"],
        "monthly_rate": 250.0,
        "currency": "USD",
        "status": "active",
        "compliance_agreement": None,
    }

    created = client.post("/suppliers", json=valid_supplier, headers=headers)
    assert created.status_code == 201, created.text
    listed = client.get("/suppliers", headers=headers)
    assert listed.status_code == 200, listed.text
    assert all(item["name"] !=
               "Incomplete legacy record" for item in listed.json())
    assert any(item["id"] == created.json()["id"] for item in listed.json())


def test_create_filters_updates_and_delete_suspends_to_preserve_history(client):
    register(client)
    headers = auth_headers(login(client))
    supplier = {
        "name": "Integration vendor",
        "country": "USA",
        "categories": ["medical_supplies", "pharmaceutical"],
        "monthly_rate": 450.0,
        "currency": "USD",
        "status": "active",
        "compliance_agreement": None,
    }
    created_response = client.post(
        "/suppliers", json=supplier, headers=headers)
    assert created_response.status_code == 201
    created = created_response.json()
    supplier_id = created["id"]
    initial_updated_at = datetime.fromisoformat(created["updated_at"])
    assert any(
        item["id"] == supplier_id
        for item in client.get("/suppliers", params={"country": "USA"}, headers=headers).json()
    )
    assert client.get("/suppliers", params={"category": "pharmaceutical"},
                      headers=headers).json()[0]["id"] == supplier_id
    assert client.get(f"/suppliers/{supplier_id}",
                      headers=headers).status_code == 200

    rate_response = client.patch(
        f"/suppliers/{supplier_id}/rate", json={"monthly_rate": 500.5}, headers=headers)
    assert rate_response.status_code == 200
    assert rate_response.json()["monthly_rate"] == 500.5
    assert datetime.fromisoformat(
        rate_response.json()["updated_at"]) >= initial_updated_at

    status_response = client.patch(
        f"/suppliers/{supplier_id}/status", json={"status": "suspended"}, headers=headers)
    assert status_response.status_code == 200
    assert status_response.json()["status"] == "suspended"
    deleted = client.delete(f"/suppliers/{supplier_id}", headers=headers)
    assert deleted.status_code == 200
    assert deleted.json()["id"] == supplier_id
    assert deleted.json()["status"] == "suspended"
    assert client.get(f"/suppliers/{supplier_id}",
                      headers=headers).json()["status"] == "suspended"
    assert any(item["id"] == supplier_id for item in client.get(
        "/suppliers", headers=headers).json())


def test_invalid_values_return_422(client):
    register(client)
    headers = auth_headers(login(client))
    valid = {
        "name": "Validation vendor",
        "country": "USA",
        "categories": ["medical_supplies"],
        "monthly_rate": 10,
        "currency": "USD",
        "status": "active",
    }
    for rate in (0, -1):
        payload = {**valid, "monthly_rate": rate}
        assert client.post("/suppliers", json=payload,
                           headers=headers).status_code == 422
        assert client.patch(
            "/suppliers/1/rate", json={"monthly_rate": rate}, headers=headers).status_code == 422

    assert client.post(
        "/suppliers", json={**valid, "status": "pending"}, headers=headers).status_code == 422
    created = client.post("/suppliers", json=valid, headers=headers).json()
    assert client.patch(f"/suppliers/{created['id']}/status", json={
                        "status": "pending"}, headers=headers).status_code == 422
    assert client.post(
        "/suppliers", json={**valid, "updated_at": "2025-01-01T00:00:00Z"}, headers=headers).status_code == 422
    assert client.post(
        "/suppliers", json={**valid, "currency": "GBP"}, headers=headers).status_code == 422


def test_missing_ids_return_404(client):
    register(client)
    headers = auth_headers(login(client))
    assert client.get("/suppliers/1234", headers=headers).status_code == 404
    assert client.patch("/suppliers/1234/rate",
                        json={"monthly_rate": 5}, headers=headers).status_code == 404
    assert client.patch("/suppliers/1234/status",
                        json={"status": "active"}, headers=headers).status_code == 404
    assert client.delete("/suppliers/1234", headers=headers).status_code == 404


def test_backoffice_origin_can_call_supplier_api(client):
    register(client)
    response = client.options(
        "/suppliers",
        headers={
            "Origin": "http://localhost:3002",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3002"
