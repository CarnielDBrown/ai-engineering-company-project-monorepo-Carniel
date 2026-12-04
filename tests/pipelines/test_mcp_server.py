"""MCP server discovery, authorization, and read-only tool tests."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, "mcps/healthcore-company-tools")


def configure_mcp_env(monkeypatch):
    monkeypatch.setenv("MCP_OIDC_ISSUER", "https://issuer.example")
    monkeypatch.setenv("MCP_OIDC_AUTHORIZATION_ENDPOINT", "https://issuer.example/authorize")
    monkeypatch.setenv("MCP_OIDC_TOKEN_ENDPOINT", "https://issuer.example/token")
    monkeypatch.setenv("MCP_OIDC_JWKS_URI", "https://issuer.example/jwks")
    monkeypatch.setenv("MCP_RESOURCE_AUDIENCE", "https://healthcore.example/mcp")
    monkeypatch.setenv("MCP_RESOURCE_URL", "https://healthcore.example/mcp")


def test_mcp_http_app_exposes_metadata_and_mcp_routes(monkeypatch):
    configure_mcp_env(monkeypatch)
    import server

    app = server.create_http_app()
    paths = {route.path for route in app.routes}

    assert "/mcp" in paths
    assert "/.well-known/oauth-authorization-server" in paths
    assert any("oauth-protected-resource" in path for path in paths)


def test_mcp_tool_discovery_lists_read_and_write_tools(monkeypatch):
    configure_mcp_env(monkeypatch)
    import server

    tool_names = {tool.name for tool in server.mcp._tool_manager.list_tools()}

    assert "incident_create" in tool_names
    assert "incident_update_status" in tool_names
    assert "incident_lookup" in tool_names
    assert "inventory_lookup" in tool_names
    assert "inventory_write_rejected" in tool_names


def test_inventory_write_attempt_is_controlled_and_read_only(monkeypatch):
    configure_mcp_env(monkeypatch)
    import server

    server.MCP_AUTH_INSTANCE = SimpleNamespace(auth_info=SimpleNamespace(subject="test-client", scopes=["healthcore.inventory.read"]))
    result = server.inventory_write_rejected()

    assert result["error"] == "write_forbidden"
    assert "MCP server" in result["message"]


def test_mcp_http_rejects_missing_bearer_token(monkeypatch):
    configure_mcp_env(monkeypatch)
    import server
    from fastapi.testclient import TestClient

    app = server.create_http_app()

    with TestClient(app) as client:
        response = client.get("/mcp/")

    assert response.status_code in {401, 403}


def test_inventory_read_requires_inventory_scope(monkeypatch):
    configure_mcp_env(monkeypatch)
    import server

    server.MCP_AUTH_INSTANCE = SimpleNamespace(auth_info=SimpleNamespace(subject="test-client", scopes=["healthcore.incidents.read"]))

    with pytest.raises(PermissionError, match="forbidden_scope"):
        server.inventory_lookup(product_query="gloves")


def test_incident_lookup_contract_excludes_free_text(monkeypatch):
    configure_mcp_env(monkeypatch)
    import server

    tool = next(tool for tool in server.mcp._tool_manager.list_tools() if tool.name == "incident_lookup")

    assert set(tool.parameters["properties"]) == {"incident_id"}
