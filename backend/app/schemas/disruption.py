"""Disruption Pydantic schemas."""
from __future__ import annotations

from datetime import datetime
from typing import Optional
from pydantic import BaseModel, ConfigDict

from app.models.enums import DisruptionStatus, DisruptionType


class DisruptionResponse(BaseModel):
    id: str
    rider_id: str
    type: DisruptionType
    status: DisruptionStatus
    created_at: datetime
    resolved_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)
