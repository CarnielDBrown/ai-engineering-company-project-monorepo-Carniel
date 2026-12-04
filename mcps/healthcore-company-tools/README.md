# HealthCore Company MCP Server

A Streamable HTTP MCP server exposing the real HealthCore incident and inventory services.

## Transport and authentication

The server uses Streamable HTTP on port `8001`. MCP Auth validates bearer JWTs against a configured OAuth 2.1/OIDC provider. Configure these environment variables; no secrets or tokens belong in source control:

- `MCP_OIDC_ISSUER`
- `MCP_OIDC_AUTHORIZATION_ENDPOINT`
- `MCP_OIDC_TOKEN_ENDPOINT`
- `MCP_OIDC_JWKS_URI`
- `MCP_RESOURCE_AUDIENCE`
- `MCP_RESOURCE_URL`
- Optional `MCP_OIDC_REGISTRATION_ENDPOINT`

The server mounts authorization metadata and RFC 9728 protected-resource metadata. Tool calls require one of:

- `healthcore.incidents.read` for incident lookup.
- `healthcore.incidents.write` for incident create/status update.
- `healthcore.inventory.read` for inventory lookup.

Missing, invalid, or insufficient authorization returns distinct authentication/authorization errors.

## Tools

- `incident_create`: creates one operational incident and requires `healthcore.incidents.write`.
- `incident_update_status`: updates an incident through the existing controlled status transition rules and requires `healthcore.incidents.write`.
- `incident_lookup`: reads an incident's operational status/category/branch/origin/timestamps and requires `healthcore.incidents.read`.
- `inventory_lookup`: reads live derived stock by product ID or name/SKU and requires `healthcore.inventory.read`.
- `inventory_write_rejected`: does not mutate inventory and returns `write_forbidden`.

The incident tools deliberately omit descriptions, corrective actions, audit actor IDs, and audit event free text from lookup output. The server does not expose patient fields.

## LangGraph migration

`services/api/agent_graph.py` loads MCP tools through `langchain-mcp-adapters` in `mcps/healthcore-company-tools/mcp_client.py`. The graph no longer imports or calls `agent_tools.lookup_ticket` or `agent_tools.lookup_inventory`. Set `HEALTHCORE_MCP_URL` and `MCP_ACCESS_TOKEN` for the MCP client environment.

## Run

```bash
docker compose up --build mcp
```

The MCP endpoint is `http://localhost:8001/mcp`. When forwarded in Codespaces, use the public HTTPS URL in `MCP_RESOURCE_URL` and `MCP_RESOURCE_AUDIENCE`.

## Validation

Verified locally with synthetic OIDC metadata:

- `/.well-known/oauth-protected-resource/mcp` returns 200.
- `/.well-known/oauth-authorization-server` returns 200 with issuer, JWKS, and S256 PKCE metadata.
- `/mcp/` without bearer credentials returns 401.
- A no-bearer `tools/list` POST to `/mcp/` returns 401.

```bash
uv run --project services/api python -m pytest tests/pipelines/test_mcp_server.py tests/pipelines/test_agent.py tests/pipelines/test_agent_tools.py
```
