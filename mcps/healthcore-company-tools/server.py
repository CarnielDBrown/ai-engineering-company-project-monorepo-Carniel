"""OAuth-protected MCP server for HealthCore incident and inventory tools."""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.auth.routes import create_protected_resource_routes
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.routing import Mount
from mcpauth import MCPAuth
from mcpauth.config import (
    AuthServerConfig,
    AuthServerType,
    AuthorizationServerMetadata,
)
from sqlalchemy import func
from sqlmodel import Session, select

import database
from models import ManagedIncident, MedicalSupply, SupplyConsumption, SupplyDelivery
from schemas import ManagedIncidentCreate

logger = logging.getLogger("healthcore.mcp")


class MCPConfigurationError(RuntimeError):
    """Raised when required OAuth resource-server settings are missing."""


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise MCPConfigurationError(f"{name} is required")
    return value


def build_mcp_auth() -> MCPAuth:
    issuer = _required("MCP_OIDC_ISSUER")
    authorization_endpoint = _required("MCP_OIDC_AUTHORIZATION_ENDPOINT")
    token_endpoint = _required("MCP_OIDC_TOKEN_ENDPOINT")
    jwks_uri = _required("MCP_OIDC_JWKS_URI")
    metadata_kwargs = dict(
        issuer=issuer,
        authorization_endpoint=authorization_endpoint,
        token_endpoint=token_endpoint,
        jwks_uri=jwks_uri,
        response_types_supported=["code"],
        grant_types_supported=["authorization_code"],
        code_challenge_methods_supported=["S256"],
        scope_supported=[
            "healthcore.incidents.read",
            "healthcore.incidents.write",
            "healthcore.inventory.read",
        ],
    )
    registration_endpoint = os.getenv("MCP_OIDC_REGISTRATION_ENDPOINT", "").strip()
    if registration_endpoint:
        metadata_kwargs["registration_endpoint"] = registration_endpoint
    metadata = AuthorizationServerMetadata(**metadata_kwargs)
    server_type = AuthServerType.OIDC if "/.well-known/openid-configuration" in jwks_uri else AuthServerType.OAUTH
    return MCPAuth(AuthServerConfig(metadata=metadata, type=server_type))


MCP_AUTH = build_mcp_auth


def _auth_info() -> Any:
    # The middleware context is available while FastMCP executes a tool.
    try:
        return MCP_AUTH_INSTANCE.auth_info
    except NameError:
        return None


def _require_scope(required_scope: str) -> None:
    auth = _auth_info()
    scopes = set(auth.scopes) if auth is not None else set()
    if required_scope not in scopes:
        from mcp.server.fastmcp import Context
        raise PermissionError("forbidden_scope")


def _log_tool(tool: str, client: str, result: str) -> None:
    logger.info(json.dumps({"tool": tool, "client": client, "result": result}, sort_keys=True))


mcp = FastMCP(
    name="HealthCore Company Tools",
    instructions="Read or manage HealthCore operational incidents and read inventory. Never expose patient-identifying data.",
)


@mcp.tool(
    name="incident_create",
    description="Create one operational incident in the real HealthCore incident manager. Requires healthcore.incidents.write.",
)
def incident_create(
    title: str,
    description: str,
    category: str,
    branch: str,
    origin: str,
    is_critical: bool = False,
) -> dict:
    client = _auth_info().subject if _auth_info() is not None else "unknown"
    try:
        _require_scope("healthcore.incidents.write")
        payload = ManagedIncidentCreate(
            title=title,
            description=description,
            category=category,
            branch=branch,
            origin=origin,
            is_critical=is_critical,
        )
        engine = database.get_inventory_engine()
        with Session(engine) as session:
            incident = ManagedIncident(
                title=payload.title,
                description=payload.description,
                category=payload.category,
                branch=payload.branch,
                status="open",
                origin=payload.origin,
                is_critical=payload.is_critical,
                created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
                created_by_uuid=client,
                updated_by_uuid=client,
            )
            session.add(incident)
            session.commit()
            session.refresh(incident)
            result = {
                "id": int(incident.id),
                "status": incident.status,
                "category": incident.category,
                "branch": incident.branch,
                "is_critical": incident.is_critical,
            }
        _log_tool("incident_create", client, "success")
        return result
    except PermissionError as error:
        _log_tool("incident_create", client, str(error))
        raise
    except Exception as error:
        _log_tool("incident_create", client, "validation_or_service_error")
        return {"error": "validation_or_service_error", "message": "The incident could not be created."}


@mcp.tool(
    name="incident_update_status",
    description="Update an incident status through a controlled real status transition. Requires healthcore.incidents.write.",
)
def incident_update_status(incident_id: int, status: str, corrective_action: str | None = None) -> dict:
    client = _auth_info().subject if _auth_info() is not None else "unknown"
    try:
        _require_scope("healthcore.incidents.write")
        if status not in {"in_progress", "resolved", "discarded"}:
            return {"error": "validation_error", "message": "Status is not a valid incident transition."}
        if status == "resolved" and not (corrective_action or "").strip():
            return {"error": "validation_error", "message": "Resolving requires corrective_action."}
        engine = database.get_inventory_engine()
        with Session(engine) as session:
            incident = session.get(ManagedIncident, incident_id)
            if incident is None:
                _log_tool("incident_update_status", client, "not_found")
                return {"error": "not_found", "message": "Incident not found."}
            allowed = {"open": {"in_progress", "discarded"}, "in_progress": {"resolved", "discarded"}}
            if status not in allowed.get(incident.status, set()):
                return {"error": "conflict", "message": "The requested incident status transition is not allowed."}
            previous = incident.status
            incident.status = status
            incident.updated_at = datetime.now(timezone.utc)
            incident.updated_by_uuid = client
            if status == "resolved":
                incident.corrective_action = corrective_action.strip()
            session.add(incident)
            session.commit()
            session.refresh(incident)
            result = {"id": incident_id, "from_status": previous, "status": incident.status}
        _log_tool("incident_update_status", client, "success")
        return result
    except PermissionError as error:
        _log_tool("incident_update_status", client, str(error))
        raise
    except Exception:
        _log_tool("incident_update_status", client, "service_error")
        return {"error": "service_error", "message": "The incident status could not be updated."}


@mcp.tool(
    name="incident_lookup",
    description="Look up one operational incident by numeric ID. Requires healthcore.incidents.read.",
)
def incident_lookup(incident_id: int) -> dict:
    client = _auth_info().subject if _auth_info() is not None else "unknown"
    try:
        _require_scope("healthcore.incidents.read")
        engine = database.get_inventory_engine()
        with Session(engine) as session:
            incident = session.get(ManagedIncident, incident_id)
            if incident is None:
                _log_tool("incident_lookup", client, "not_found")
                return {"error": "not_found", "message": "Incident not found."}
            result = {
                "id": incident_id,
                "status": incident.status,
                "category": incident.category,
                "branch": incident.branch,
                "origin": incident.origin,
                "is_critical": incident.is_critical,
                "created_at": incident.created_at.isoformat(),
                "updated_at": incident.updated_at.isoformat(),
            }
        _log_tool("incident_lookup", client, "success")
        return result
    except PermissionError as error:
        _log_tool("incident_lookup", client, str(error))
        raise
    except Exception:
        _log_tool("incident_lookup", client, "service_error")
        return {"error": "service_error", "message": "The incident service is unavailable."}


@mcp.tool(
    name="inventory_lookup",
    description="Query live derived stock by numeric product ID or name/SKU. Requires healthcore.inventory.read.",
)
def inventory_lookup(product_id: int | None = None, product_query: str | None = None) -> dict:
    client = _auth_info().subject if _auth_info() is not None else "unknown"
    try:
        _require_scope("healthcore.inventory.read")
        if product_id is None and not (product_query or "").strip():
            return {"error": "validation_error", "message": "Provide product_id or product_query."}
        engine = database.get_inventory_engine()
        with Session(engine) as session:
            supply = session.get(MedicalSupply, product_id) if product_id is not None else session.exec(
                select(MedicalSupply).where(
                    (MedicalSupply.name.ilike(f"%{product_query.strip()}%"))
                    | (MedicalSupply.sku.ilike(f"%{product_query.strip()}%"))
                ).limit(1)
            ).first()
            if supply is None:
                _log_tool("inventory_lookup", client, "not_found")
                return {"error": "not_found", "message": "Product not found."}
            deliveries = session.exec(select(func.sum(SupplyDelivery.quantity)).where(SupplyDelivery.supply_id == supply.id)).one()
            consumptions = session.exec(select(func.sum(SupplyConsumption.quantity)).where(SupplyConsumption.supply_id == supply.id)).one()
            result = {
                "product_id": int(supply.id),
                "name": supply.name,
                "sku": supply.sku,
                "category": supply.category,
                "country": supply.country,
                "current_stock": int(deliveries or 0) - int(consumptions or 0),
            }
        _log_tool("inventory_lookup", client, "success")
        return result
    except PermissionError as error:
        _log_tool("inventory_lookup", client, str(error))
        raise
    except Exception:
        _log_tool("inventory_lookup", client, "service_error")
        return {"error": "service_error", "message": "The inventory service is unavailable."}


@mcp.tool(
    name="inventory_write_rejected",
    description="Controlled read-only guard: never changes inventory and explains that write operations are forbidden.",
)
def inventory_write_rejected() -> dict:
    client = _auth_info().subject if _auth_info() is not None else "unknown"
    _log_tool("inventory_write_rejected", client, "controlled_forbidden")
    return {
        "error": "write_forbidden",
        "message": "Inventory writes are forbidden by this MCP server; use the inventory UI/API workflow.",
    }


def create_http_app():
    """Create a Streamable HTTP app protected by MCP Auth bearer middleware."""
    auth = build_mcp_auth()
    global MCP_AUTH_INSTANCE
    MCP_AUTH_INSTANCE = auth
    mcp_app = mcp.streamable_http_app()
    mcp_app.add_middleware(auth.bearer_auth_middleware("jwt", audience=_required("MCP_RESOURCE_AUDIENCE"), required_scopes=None))

    resource_url = os.getenv("MCP_RESOURCE_URL", "http://127.0.0.1:8001/mcp")
    issuer = os.getenv("MCP_OIDC_ISSUER", "").strip()
    protected_routes = create_protected_resource_routes(
        resource_url=AnyHttpUrl(resource_url),
        authorization_servers=[AnyHttpUrl(issuer)],
        scopes_supported=[
            "healthcore.incidents.read",
            "healthcore.incidents.write",
            "healthcore.inventory.read",
        ],
        resource_name="HealthCore Company Tools",
    )

    outer_routes = [auth.metadata_route(), *protected_routes, Mount("/mcp", app=mcp_app)]
    app = Starlette(routes=outer_routes)
    app.state.mcp_auth = auth
    return app


if __name__ == "__main__":
    app = create_http_app()
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("MCP_PORT", "8001")))
