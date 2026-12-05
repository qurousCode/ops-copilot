"""Proposal Pydantic schemas."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import ProposalStatus, ProposalType


class ReassignmentAlternative(BaseModel):
    rider_id: str
    rider_name: str
    rider_status: str
    routing_score: float
    rank: int
    remaining_capacity_g: int


class ReassignmentExclusion(BaseModel):
    rider_id: str
    rider_name: str
    rider_status: str
    reason: str


class ReassignmentScoreComponents(BaseModel):
    """Weighted contributions in the routing engine's abstract score units."""
    pickup_distance: float
    delivery_distance: Optional[float] = None
    capacity_utilization: float
    active_workload: float
    priority_adjustment: float


class ReassignmentScoreCoefficients(BaseModel):
    """Configured weights used by the deterministic routing score."""
    pickup_distance: float
    delivery_distance: float
    capacity_utilization: float
    active_workload: float


class ReassignmentReasoning(BaseModel):
    summary: str
    decision_source: Literal["system_recommendation", "dispatcher_selected"]
    selected_rider_id: str
    selected_rider_name: str
    rider_status: str
    order_weight_g: int
    current_load_g: int
    capacity_g: int
    remaining_capacity_g: int
    capacity_utilization_after: float
    pickup_distance_km: float
    delivery_distance_km: Optional[float] = None
    active_order_count: int
    priority: str
    priority_distance_factor: float
    priority_capacity_factor: float
    priority_workload_factor: float
    priority_bonus: float
    routing_score: float
    score_direction: Literal["lower_is_better"]
    score_components: ReassignmentScoreComponents
    # Optional for compatibility with proposals persisted before coefficients
    # were included in their explanation.
    score_coefficients: Optional[ReassignmentScoreCoefficients] = None
    rank: int
    feasible_candidate_count: int
    selection_basis: str
    other_feasible_candidates: list[ReassignmentAlternative] = Field(default_factory=list)
    excluded_candidates: list[ReassignmentExclusion] = Field(default_factory=list)


class ProposedChange(BaseModel):
    order_id: str
    from_rider_id: str
    to_rider_id: str
    reasoning: Optional[ReassignmentReasoning] = None

    model_config = ConfigDict(extra="ignore")


class ProposalResponse(BaseModel):
    id: str
    type: ProposalType
    status: ProposalStatus
    source_rider_id: str
    disruption_id: Optional[str] = None
    affected_orders: list[str] = Field(default_factory=list)
    proposed_changes: list[ProposedChange] = Field(default_factory=list)
    reasoning: Optional[str] = None
    warnings: list[str] = Field(default_factory=list)
    confidence: Optional[float] = None
    created_at: datetime
    reviewed_at: Optional[datetime] = None
    reviewed_by: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class ProposalEnvelope(BaseModel):
    proposal: ProposalResponse


class ProposalListResponse(BaseModel):
    items: list[ProposalResponse]
    total: int


class ProposalCreateRequest(BaseModel):
    force_regenerate: bool = False


class ProposalPatchRequest(BaseModel):
    proposed_changes: list[dict[str, Any]]
    dispatcher_note: Optional[str] = None


class ProposalApproveRequest(BaseModel):
    dispatcher_note: Optional[str] = "Approved after capacity review."


class ProposalApproveResponse(BaseModel):
    proposal: ProposalResponse
    updated_orders: list[str]
    updated_riders: list[str]


class ProposalRejectRequest(BaseModel):
    dispatcher_note: Optional[str] = "Target rider no longer available."
