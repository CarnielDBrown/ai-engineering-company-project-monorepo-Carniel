"""Typed, read-only external tools for the HealthCore support agent."""

from __future__ import annotations

from concurrent.futures import TimeoutError as FuturesTimeoutError
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func
from sqlmodel import Session, select

import database
from models import ManagedIncident, MedicalSupply, SupplyConsumption, SupplyDelivery

TOOL_TIMEOUT_SECONDS = 3.0
_TOOL_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="agent-tool")


class TicketLookupInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket_id: int = Field(gt=0)


class TicketLookupOutput(BaseModel):
    found: bool
    ticket_id: int | None = None
    status: str | None = None
    category: str | None = None
    source: str | None = None
    branch: str | None = None
    is_critical: bool | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    error: str | None = None


class InventoryLookupInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: int | None = Field(default=None, gt=0)
    product_query: str | None = Field(
        default=None, min_length=1, max_length=100)
    product_query: str | None = Field(default=None, min_length=1, max_length=100)


class InventoryLookupOutput(BaseModel):
    found: bool
    product_id: int | None = None
    name: str | None = None
    sku: str | None = None
    category: str | None = None
    country: str | None = None
    current_stock: int | None = None
    error: str | None = None


def _lookup_ticket_now(ticket_id: int) -> TicketLookupOutput:
    engine = database.get_inventory_engine()
    with Session(engine) as session:
        incident = session.get(ManagedIncident, ticket_id)
        if incident is None:
            return TicketLookupOutput(found=False, ticket_id=ticket_id, error="Ticket not found")
        return TicketLookupOutput(
            found=True,
            ticket_id=ticket_id,
            status=incident.status,
            category=incident.category,
            source=incident.origin,
            branch=incident.branch,
            is_critical=incident.is_critical,
            created_at=incident.created_at,
            updated_at=incident.updated_at,
        )


def lookup_ticket(ticket_id: int) -> TicketLookupOutput:
    """Read one operational incident by ID; free-text fields are never returned."""
    payload = TicketLookupInput(ticket_id=ticket_id)
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(_lookup_ticket_now, payload.ticket_id)
            return future.result(timeout=TOOL_TIMEOUT_SECONDS)
        future = _TOOL_EXECUTOR.submit(_lookup_ticket_now, payload.ticket_id)
        return future.result(timeout=TOOL_TIMEOUT_SECONDS)
    except Exception as error:
        if isinstance(error, FuturesTimeoutError) or isinstance(error, TimeoutError) or error.__class__.__name__ == "TimeoutError":
            return TicketLookupOutput(found=False, ticket_id=payload.ticket_id, error="timeout")
        return TicketLookupOutput(found=False, ticket_id=payload.ticket_id, error="service_error")


def _lookup_inventory_now(payload: InventoryLookupInput) -> InventoryLookupOutput:
    engine = database.get_inventory_engine()
    with Session(engine) as session:
        supply: MedicalSupply | None = None
        if payload.product_id is not None:
            supply = session.get(MedicalSupply, payload.product_id)
        elif payload.product_query:
            query = payload.product_query.strip()
            supply = session.exec(
                select(MedicalSupply).where(
                    (MedicalSupply.name.ilike(f"%{query}%"))
                    | (MedicalSupply.sku.ilike(f"%{query}%"))
                ).limit(1)
            ).first()
        if supply is None:
            return InventoryLookupOutput(found=False, product_id=payload.product_id, error="Product not found")

        deliveries = session.exec(
            select(func.sum(SupplyDelivery.quantity)).where(
                SupplyDelivery.supply_id == supply.id)
        ).one()
        consumptions = session.exec(
            select(func.sum(SupplyConsumption.quantity)).where(
                SupplyConsumption.supply_id == supply.id)
            select(func.sum(SupplyDelivery.quantity)).where(SupplyDelivery.supply_id == supply.id)
        ).one()
        consumptions = session.exec(
            select(func.sum(SupplyConsumption.quantity)).where(SupplyConsumption.supply_id == supply.id)
        ).one()
        stock = int(deliveries or 0) - int(consumptions or 0)
        return InventoryLookupOutput(
            found=True,
            product_id=int(supply.id),
            name=supply.name,
            sku=supply.sku,
            category=supply.category,
            country=supply.country,
            current_stock=stock,
        )


def lookup_inventory(product_id: int | None = None, product_query: str | None = None) -> InventoryLookupOutput:
    """Read live product stock by ID or name/SKU; this function has no write operations."""
    payload = InventoryLookupInput(
        product_id=product_id, product_query=product_query)
    if payload.product_id is None and not payload.product_query:
        return InventoryLookupOutput(found=False, error="Missing product lookup")
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(_lookup_inventory_now, payload)
            return future.result(timeout=TOOL_TIMEOUT_SECONDS)
    payload = InventoryLookupInput(product_id=product_id, product_query=product_query)
    if payload.product_id is None and not payload.product_query:
        return InventoryLookupOutput(found=False, error="Missing product lookup")
    try:
        future = _TOOL_EXECUTOR.submit(_lookup_inventory_now, payload)
        return future.result(timeout=TOOL_TIMEOUT_SECONDS)
    except Exception as error:
        if isinstance(error, FuturesTimeoutError) or isinstance(error, TimeoutError) or error.__class__.__name__ == "TimeoutError":
            return InventoryLookupOutput(found=False, error="timeout")
        return InventoryLookupOutput(found=False, error="service_error")
