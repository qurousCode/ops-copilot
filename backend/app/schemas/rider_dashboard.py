"""Data visible to one authenticated rider."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.models.enums import OrderStatus, Priority
from app.schemas.pickup import PickupLocationResponse
from app.schemas.rider import RiderResponse


class RiderOrderResponse(BaseModel):
    id: str
    pickup_location: PickupLocationResponse
    customer_name: str | None = None
    raw_address: str | None = None
    structured_address: dict[str, Any] | None = None
    latitude: float | None = None
    longitude: float | None = None
    weight_g: int
    priority: Priority
    status: OrderStatus
    assigned_rider_id: str | None = None
    completed_by_rider_id: str | None = None
    created_at: datetime
    updated_at: datetime
    delivered_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)


class RiderDashboardResponse(BaseModel):
    rider: RiderResponse
    active_orders: list[RiderOrderResponse]
    order_history: list[RiderOrderResponse]
    pickup_locations: list[PickupLocationResponse]


class RiderOrderActionResponse(RiderOrderResponse):
    rider: RiderResponse
