"""Pickup location Pydantic schemas."""
from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, ConfigDict


class PickupLocationCreateRequest(BaseModel):
    name: str
    address: str
    lat: float
    lng: float


class PickupLocationResponse(BaseModel):
    id: str
    name: str
    address: str
    lat: float
    lng: float
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PickupLocationListResponse(BaseModel):
    items: list[PickupLocationResponse]
