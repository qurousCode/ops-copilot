"""Order Pydantic schemas."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import OCRStatus, OrderStatus, Priority, RiderStatus
from app.schemas.audit import AuditLogResponse
from app.schemas.pickup import PickupLocationResponse


class StructuredAddress(BaseModel):
    house_number: Optional[str] = None
    street: Optional[str] = None
    locality: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    postal_code: Optional[str] = None

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class OrderResponse(BaseModel):
    id: str
    pickup_location_id: str
    customer_name: Optional[str] = None
    raw_address: Optional[str] = None
    structured_address: Optional[dict[str, Any]] = None
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)

    weight_g: int
    priority: Priority
    status: OrderStatus
    assigned_rider_id: Optional[str] = None
    completed_by_rider_id: Optional[str] = None
    delivered_at: Optional[datetime] = None
    source_image_path: Optional[str] = None
    ocr_text: Optional[str] = None
    ocr_confidence: Optional[float] = None
    ocr_status: OCRStatus
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class OrderListResponse(BaseModel):
    items: list[OrderResponse]
    total: int
    limit: int = 50
    offset: int = 0


class OrderEditRequest(BaseModel):
    """Editable order fields plus the timestamp observed by the dispatcher."""

    expected_updated_at: datetime
    customer_name: Optional[str] = Field(default=None, max_length=200)
    raw_address: Optional[str] = Field(default=None, max_length=2000)
    latitude: Optional[float] = Field(allow_inf_nan=False, ge=-90, le=90)
    longitude: Optional[float] = Field(allow_inf_nan=False, ge=-180, le=180)
    weight_g: int = Field(gt=0, le=2_147_483_647)
    priority: Priority
    pickup_location_id: str = Field(min_length=1, max_length=36)
    confirm_location: bool = False

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @model_validator(mode="after")
    def validate_edit(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be provided together")
        return self


class OrderRiderSummary(BaseModel):
    id: str
    name: str
    status: RiderStatus
    current_load_g: int
    capacity_g: int
    remaining_capacity_g: int


class OrderDetailResponse(BaseModel):
    order: OrderResponse
    pickup_location: PickupLocationResponse
    assigned_rider: OrderRiderSummary | None = None
    assignment_reason: str | None = None
    routing_distances: dict[str, float | None] = Field(default_factory=dict)
    audit_history: list[AuditLogResponse] = Field(default_factory=list)


class OrderCreateRequest(BaseModel):
    pickup_location_id: str
    raw_address: Optional[str] = None
    weight_g: int = Field(gt=0, description="Order weight in grams")
    priority: Priority = Priority.NORMAL
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def coordinates_must_be_paired(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be provided together")
        return self


class OrderAssignmentInput(BaseModel):
    pickup_location_id: str = Field(min_length=1, max_length=36)
    weight_g: int = Field(gt=0, le=2_147_483_647)
    priority: Priority = Priority.NORMAL
    latitude: Optional[float] = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180, allow_inf_nan=False)

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def coordinates_must_be_paired(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be provided together")
        return self


class OrderIntakeRequest(OrderAssignmentInput):
    customer_name: str = Field(min_length=1, max_length=200)
    raw_address: str = Field(min_length=1, max_length=2000)
    selected_rider_id: Optional[str] = Field(default=None, min_length=1, max_length=36)

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @model_validator(mode="after")
    def required_text_is_not_blank(self):
        if not self.customer_name:
            raise ValueError("customer_name cannot be blank")
        if not self.raw_address:
            raise ValueError("raw_address cannot be blank")
        return self


class AssignmentCandidateResponse(BaseModel):
    rider_id: str
    rider_name: str
    rider_status: str
    score: float
    pickup_distance_km: float
    delivery_distance_km: Optional[float] = None
    active_order_count: int
    capacity_utilization_after: float
    explanation: str


class AssignmentPreviewResponse(BaseModel):
    assigned: bool
    recommended_rider_id: Optional[str] = None
    recommended_rider_name: Optional[str] = None
    selected_rider_id: Optional[str] = None
    selected_rider_name: Optional[str] = None
    score: Optional[float] = None
    selection_method: str = "automatic"
    explanation: str
    candidates: list[AssignmentCandidateResponse] = Field(default_factory=list)
    rejected: list[dict[str, str]] = Field(default_factory=list)


class OrderIntakeResponse(BaseModel):
    order: OrderResponse
    assignment: AssignmentPreviewResponse
    replayed: bool = False


class OrderAssignRequest(BaseModel):
    rider_id: str


class OrderStatusUpdateRequest(BaseModel):
    status: OrderStatus


class OrderFailRequest(BaseModel):
    reason: str = "CUSTOMER_UNAVAILABLE"


class OrderManualAddressRequest(BaseModel):
    raw_address: Optional[str] = None
    structured_address: Optional[StructuredAddress] = None
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def coordinates_must_be_paired(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be provided together")
        return self


class AddressImageUploadResponse(BaseModel):
    order: OrderResponse
    structured_address: Optional[dict[str, Any]] = None
