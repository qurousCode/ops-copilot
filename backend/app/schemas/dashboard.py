"""Dashboard aggregate Pydantic schema."""
from __future__ import annotations

from typing import Any
from pydantic import BaseModel, Field

from app.schemas.audit import AuditLogResponse
from app.schemas.order import OrderResponse
from app.schemas.pickup import PickupLocationResponse
from app.schemas.proposal import ProposalResponse
from app.schemas.rider import RiderResponse


class DashboardResponse(BaseModel):
    riders: list[RiderResponse] = Field(default_factory=list)
    pickup_locations: list[PickupLocationResponse] = Field(default_factory=list)
    orders: list[OrderResponse] = Field(default_factory=list)
    pending_proposals: list[ProposalResponse] = Field(default_factory=list)
    recent_audit: list[AuditLogResponse] = Field(default_factory=list)
    system_health: dict[str, Any] = Field(default_factory=dict)
