"""Pydantic schemas for Ops Copilot REST API."""
from app.schemas.audit import AuditListResponse, AuditLogResponse
from app.schemas.common import APIError, ErrorDetail, ErrorResponse
from app.schemas.dashboard import DashboardResponse
from app.schemas.demo import DemoResetResponse, DemoStateResponse
from app.schemas.disruption import DisruptionResponse
from app.schemas.order import (
    AddressImageUploadResponse,
    OrderAssignRequest,
    OrderCreateRequest,
    OrderFailRequest,
    OrderListResponse,
    OrderManualAddressRequest,
    OrderResponse,
    OrderStatusUpdateRequest,
    StructuredAddress,
)
from app.schemas.pickup import (
    PickupLocationCreateRequest,
    PickupLocationListResponse,
    PickupLocationResponse,
)
from app.schemas.proposal import (
    ProposalApproveRequest,
    ProposalApproveResponse,
    ProposalCreateRequest,
    ProposalEnvelope,
    ProposalListResponse,
    ProposalPatchRequest,
    ProposalRejectRequest,
    ProposalResponse,
    ProposedChange,
)
from app.schemas.rider import (
    RiderDetailResponse,
    RiderListResponse,
    RiderResponse,
    RestoreRiderResponse,
    SimulateBreakdownRequest,
    SimulateBreakdownResponse,
)

__all__ = [
    "AddressImageUploadResponse",
    "APIError",
    "AuditListResponse",
    "AuditLogResponse",
    "DashboardResponse",
    "DemoResetResponse",
    "DemoStateResponse",
    "DisruptionResponse",
    "ErrorDetail",
    "ErrorResponse",
    "OrderAssignRequest",
    "OrderCreateRequest",
    "OrderFailRequest",
    "OrderListResponse",
    "OrderManualAddressRequest",
    "OrderResponse",
    "OrderStatusUpdateRequest",
    "PickupLocationCreateRequest",
    "PickupLocationListResponse",
    "PickupLocationResponse",
    "ProposalApproveRequest",
    "ProposalApproveResponse",
    "ProposalCreateRequest",
    "ProposalEnvelope",
    "ProposalListResponse",
    "ProposalPatchRequest",
    "ProposalRejectRequest",
    "ProposalResponse",
    "ProposedChange",
    "RiderDetailResponse",
    "RiderListResponse",
    "RiderResponse",
    "RestoreRiderResponse",
    "SimulateBreakdownRequest",
    "SimulateBreakdownResponse",
    "StructuredAddress",
]
