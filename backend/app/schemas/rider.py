"""Rider Pydantic schemas."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import RiderStatus
from app.schemas.disruption import DisruptionResponse
from app.schemas.order import OrderResponse


class RiderResponse(BaseModel):
    id: str
    name: str
    capacity_g: int
    current_load_g: int
    remaining_capacity_g: int
    status: RiderStatus
    lat: float
    lng: float

    model_config = ConfigDict(from_attributes=True)


class RiderDetailResponse(RiderResponse):
    active_orders: list[OrderResponse] = Field(default_factory=list)
    active_order_count: int = 0


class RiderListResponse(BaseModel):
    items: list[RiderResponse]


class SimulateBreakdownRequest(BaseModel):
    reason: str = "VEHICLE_BREAKDOWN"


class SimulateBreakdownResponse(BaseModel):
    rider: RiderResponse
    disruption: DisruptionResponse


class RestoreRiderResponse(BaseModel):
    rider: RiderResponse
    resolved_disruptions: list[DisruptionResponse] = Field(default_factory=list)
    invalidated_proposal_ids: list[str] = Field(default_factory=list)
