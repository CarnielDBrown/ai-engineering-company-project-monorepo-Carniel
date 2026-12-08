"""CRUD endpoints for the persistent supplier directory."""

from __future__ import annotations

from datetime import datetime
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import ValidationError

from auth.dependencies import get_current_user
import database
from cache import cache_get, cache_invalidate_prefix, cache_set
from models import SupplierCreate, SupplierRateUpdate, SupplierResponse, SupplierStatusUpdate, utc_now

router = APIRouter(prefix="/suppliers",
                   tags=["suppliers"], dependencies=[Depends(get_current_user)])
SUPPLIERS_TTL_SECONDS = 30
logger = logging.getLogger(__name__)


def serialize(record: dict[str, Any]) -> SupplierResponse:
    updated_at = record.get("updated_at")
    parsed_updated_at = (
        datetime.fromisoformat(updated_at) if isinstance(updated_at, str) and updated_at
        else utc_now()
    )
    return SupplierResponse.model_validate({**record, "updated_at": parsed_updated_at})


def require_supplier(supplier_id: int) -> dict[str, Any]:
    supplier = database.get_supplier(supplier_id)
    if supplier is None:
        raise HTTPException(status_code=404, detail="Supplier not found")
    return supplier


@router.post("", response_model=SupplierResponse, status_code=status.HTTP_201_CREATED)
def create_supplier(payload: SupplierCreate) -> SupplierResponse:
    record = database.insert_supplier(
        {**payload.model_dump(), "updated_at": utc_now().isoformat()})
    cache_invalidate_prefix("suppliers:")
    return serialize(record)


@router.get("", response_model=list[SupplierResponse])
def get_suppliers(
    country: str | None = Query(default=None),
    category: str | None = Query(default=None),
) -> list[SupplierResponse]:
    cache_key = f"suppliers:list:{country or '*'}:{category or '*'}"
    cached = cache_get(cache_key)
    if cached is not None:
        return cached
    result = []
    for record in database.list_suppliers(country=country, category=category):
        try:
            result.append(serialize(record))
        except (ValidationError, TypeError, ValueError):
            # A malformed legacy row must not take down the entire directory.
            # Keep it in TinyDB for investigation, but omit it from valid API
            # results until its required supplier fields are corrected.
            logger.warning(
                "Skipping malformed supplier record id=%s", record.get("id"))
    cache_set(cache_key, result, SUPPLIERS_TTL_SECONDS)
    return result


@router.get("/{supplier_id}", response_model=SupplierResponse)
def get_supplier(supplier_id: int) -> SupplierResponse:
    try:
        return serialize(require_supplier(supplier_id))
    except (ValidationError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Supplier record is incomplete and unavailable; contact an administrator.",
        ) from exc


@router.patch("/{supplier_id}/rate", response_model=SupplierResponse)
def update_rate(supplier_id: int, payload: SupplierRateUpdate) -> SupplierResponse:
    require_supplier(supplier_id)
    updated = database.update_supplier(
        supplier_id,
        {"monthly_rate": payload.monthly_rate,
            "updated_at": utc_now().isoformat()},
    )
    cache_invalidate_prefix("suppliers:")
    return serialize(updated)  # type: ignore[arg-type]


@router.patch("/{supplier_id}/status", response_model=SupplierResponse)
def update_status(supplier_id: int, payload: SupplierStatusUpdate) -> SupplierResponse:
    updated = database.update_supplier(supplier_id, {"status": payload.status})
    if updated is None:
        raise HTTPException(status_code=404, detail="Supplier not found")
    cache_invalidate_prefix("suppliers:")
    return serialize(updated)


@router.delete("/{supplier_id}", response_model=SupplierResponse)
def remove_supplier(supplier_id: int) -> SupplierResponse:
    """Suspend a supplier rather than deleting its audit history."""
    require_supplier(supplier_id)
    updated = database.update_supplier(supplier_id, {"status": "suspended"})
    if updated is None:
        raise HTTPException(status_code=404, detail="Supplier not found")
    cache_invalidate_prefix("suppliers:")
    return serialize(updated)
