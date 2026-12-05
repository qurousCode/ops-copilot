"""Pickup locations API endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.domain import PickupLocation
from app.schemas.pickup import (
    PickupLocationCreateRequest,
    PickupLocationListResponse,
    PickupLocationResponse,
)

router = APIRouter(prefix="/pickup-locations", tags=["Pickup Locations"])


@router.get("", response_model=PickupLocationListResponse)
def list_pickup_locations(db: Session = Depends(get_db)) -> PickupLocationListResponse:
    """Return all configured pickup locations."""
    locations = db.query(PickupLocation).order_by(PickupLocation.name.asc()).all()
    return PickupLocationListResponse(
        items=[PickupLocationResponse.model_validate(loc) for loc in locations]
    )


@router.post("", response_model=PickupLocationResponse, status_code=status.HTTP_201_CREATED)
def create_pickup_location(
    body: PickupLocationCreateRequest,
    db: Session = Depends(get_db),
) -> PickupLocationResponse:
    """Create a new pickup location (multiple pickup locations supported)."""
    loc = PickupLocation(
        name=body.name,
        address=body.address,
        lat=body.lat,
        lng=body.lng,
    )
    db.add(loc)
    db.commit()
    db.refresh(loc)
    return PickupLocationResponse.model_validate(loc)
