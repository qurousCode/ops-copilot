"""Demo / Simulation Pydantic schemas."""
from __future__ import annotations

from pydantic import BaseModel, Field


class DemoResetResponse(BaseModel):
    status: str = "reset"
    riders: int
    pickup_locations: int
    orders: int


class DemoStateResponse(BaseModel):
    demo_mode: bool
    mock_ocr_failure: bool
    mock_llm_failure: bool
    counts: dict[str, int] = Field(default_factory=dict)
