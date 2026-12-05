"""
Domain enums used across models and API schemas.

These are the single source of truth for all status/type values.
Never define these inline in route handlers or LLM prompts.
"""
from __future__ import annotations

import enum


class OrderStatus(str, enum.Enum):
    UNPLACED = "UNPLACED"
    UNASSIGNED = "UNASSIGNED"
    ASSIGNED = "ASSIGNED"
    IN_TRANSIT = "IN_TRANSIT"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"


class RiderStatus(str, enum.Enum):
    AVAILABLE = "AVAILABLE"
    BUSY = "BUSY"
    BROKEN = "BROKEN"
    OFFLINE = "OFFLINE"


class Priority(str, enum.Enum):
    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"


class OCRStatus(str, enum.Enum):
    NOT_PROCESSED = "NOT_PROCESSED"
    PROCESSING = "PROCESSING"
    SUCCEEDED = "SUCCEEDED"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    FAILED = "FAILED"
    MANUAL = "MANUAL"


class ProposalStatus(str, enum.Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    INVALID = "INVALID"
    EXPIRED = "EXPIRED"


class ProposalType(str, enum.Enum):
    REASSIGNMENT = "REASSIGNMENT"


class ActorType(str, enum.Enum):
    SYSTEM = "SYSTEM"
    AI = "AI"
    DISPATCHER = "DISPATCHER"
    RIDER = "RIDER"


class UserRole(str, enum.Enum):
    DISPATCHER = "DISPATCHER"
    RIDER = "RIDER"


class DisruptionStatus(str, enum.Enum):
    OPEN = "OPEN"
    RESOLVED = "RESOLVED"


class DisruptionType(str, enum.Enum):
    VEHICLE_BREAKDOWN = "VEHICLE_BREAKDOWN"
    RIDER_UNAVAILABLE = "RIDER_UNAVAILABLE"
    OTHER = "OTHER"


# ── Valid order state transitions ─────────────────────────────────────────────
# Maps each state to the set of states it may legally transition into.
# This is the machine-readable form of §6 of the implementation spec.
VALID_ORDER_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.UNPLACED: frozenset({OrderStatus.UNASSIGNED}),
    OrderStatus.UNASSIGNED: frozenset({OrderStatus.ASSIGNED}),
    OrderStatus.ASSIGNED: frozenset({
        OrderStatus.IN_TRANSIT,
        OrderStatus.UNASSIGNED,   # reassignment back to pool
        OrderStatus.FAILED,
    }),
    OrderStatus.IN_TRANSIT: frozenset({
        OrderStatus.DELIVERED,
        OrderStatus.FAILED,
    }),
    OrderStatus.DELIVERED: frozenset(),   # terminal
    OrderStatus.FAILED: frozenset(),       # terminal
}
