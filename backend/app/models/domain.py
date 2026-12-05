"""
SQLAlchemy ORM models for the ops-copilot domain.

Rules:
- All models inherit from Base (app.db.session).
- All IDs are UUIDs generated server-side.
- All timestamps are UTC.
- Nullable vs non-nullable matches the implementation specification exactly.
- Business logic (state machines, capacity) lives in services/, not here.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    DateTime,
    Enum as SAEnum,
    Float,
    ForeignKey,
    Integer,
    Index,
    String,
    Text,
    CheckConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base
from app.models.enums import (
    ActorType,
    DisruptionStatus,
    DisruptionType,
    OCRStatus,
    OrderStatus,
    Priority,
    ProposalStatus,
    ProposalType,
    RiderStatus,
    UserRole,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _new_uuid() -> str:
    return str(uuid.uuid4())


# ── PickupLocation ─────────────────────────────────────────────────────────────

class PickupLocation(Base):
    """
    A fixed pickup point (store / warehouse / depot).
    Multiple pickup locations are required by the specification.
    """
    __tablename__ = "pickup_locations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    address: Mapped[str] = mapped_column(Text, nullable=False)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    # Relationships
    orders: Mapped[list[Order]] = relationship("Order", back_populates="pickup_location")

    def __repr__(self) -> str:
        return f"<PickupLocation id={self.id!r} name={self.name!r}>"


# ── Rider ──────────────────────────────────────────────────────────────────────

class Rider(Base):
    """
    A delivery rider.

    capacity_g:       maximum bag weight in grams (hard constraint, never exceeded)
    current_load_g:   sum of weight_g of all currently ASSIGNED/IN_TRANSIT orders
    """
    __tablename__ = "riders"
    __table_args__ = (
        CheckConstraint("capacity_g > 0", name="ck_rider_capacity_positive"),
        CheckConstraint("current_load_g >= 0", name="ck_rider_load_nonnegative"),
        CheckConstraint(
            "current_load_g <= capacity_g",
            name="ck_rider_load_le_capacity",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    capacity_g: Mapped[int] = mapped_column(Integer, nullable=False)
    current_load_g: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[RiderStatus] = mapped_column(
        SAEnum(RiderStatus, name="rider_status", create_type=False),
        nullable=False,
        default=RiderStatus.AVAILABLE,
    )
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    # Relationships
    orders: Mapped[list[Order]] = relationship(
        "Order", back_populates="assigned_rider", foreign_keys="Order.assigned_rider_id"
    )
    disruptions: Mapped[list[Disruption]] = relationship("Disruption", back_populates="rider")

    @property
    def remaining_capacity_g(self) -> int:
        return self.capacity_g - self.current_load_g

    @property
    def is_operational(self) -> bool:
        """Rider can accept new orders only when AVAILABLE or BUSY."""
        return self.status in (RiderStatus.AVAILABLE, RiderStatus.BUSY)

    def __repr__(self) -> str:
        return (
            f"<Rider id={self.id!r} name={self.name!r} "
            f"load={self.current_load_g}/{self.capacity_g}g>"
        )


class AuthUser(Base):
    """Login identity. Password material is stored only as a password hash."""
    __tablename__ = "auth_users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    username: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    role: Mapped[UserRole] = mapped_column(SAEnum(UserRole, name="user_role"), nullable=False)
    rider_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("riders.id", ondelete="SET NULL"), nullable=True, unique=True
    )
    is_active: Mapped[bool] = mapped_column(default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class AuthSession(Base):
    """Revocable server-side session; only a digest of the browser token is persisted."""
    __tablename__ = "auth_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("auth_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


# ── Order ──────────────────────────────────────────────────────────────────────

class Order(Base):
    """
    A delivery order.

    Invariant: an order is NEVER deleted.  Status changes but the row persists.
    """
    __tablename__ = "orders"
    __table_args__ = (Index("uq_orders_intake_key", "intake_key", unique=True),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)

    # Pickup source
    pickup_location_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pickup_locations.id"), nullable=False, index=True
    )

    # Delivery address fields
    customer_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    raw_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    structured_address: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Physical attributes
    weight_g: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    priority: Mapped[Priority] = mapped_column(
        SAEnum(Priority, name="priority", create_type=False),
        nullable=False,
        default=Priority.NORMAL,
    )

    # State
    status: Mapped[OrderStatus] = mapped_column(
        SAEnum(OrderStatus, name="order_status", create_type=False),
        nullable=False,
        default=OrderStatus.UNASSIGNED,
        index=True,
    )

    # Assignment
    assigned_rider_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("riders.id"), nullable=True, index=True
    )
    completed_by_rider_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("riders.id", ondelete="SET NULL"), nullable=True, index=True
    )
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    intake_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    intake_payload_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # OCR / image pipeline (Phase 4)
    source_image_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    ocr_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    ocr_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    ocr_status: Mapped[OCRStatus] = mapped_column(
        SAEnum(OCRStatus, name="ocr_status", create_type=False),
        nullable=False,
        default=OCRStatus.NOT_PROCESSED,
    )

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    # Relationships
    pickup_location: Mapped[PickupLocation] = relationship(
        "PickupLocation", back_populates="orders"
    )
    assigned_rider: Mapped[Rider | None] = relationship(
        "Rider", back_populates="orders", foreign_keys=[assigned_rider_id]
    )

    def __repr__(self) -> str:
        return (
            f"<Order id={self.id!r} status={self.status.value!r} "
            f"weight={self.weight_g}g>"
        )


# ── Disruption ─────────────────────────────────────────────────────────────────

class Disruption(Base):
    """Records a rider disruption event (e.g. vehicle breakdown)."""
    __tablename__ = "disruptions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    rider_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("riders.id"), nullable=False, index=True
    )
    type: Mapped[DisruptionType] = mapped_column(
        SAEnum(DisruptionType, name="disruption_type", create_type=False),
        nullable=False,
    )
    status: Mapped[DisruptionStatus] = mapped_column(
        SAEnum(DisruptionStatus, name="disruption_status", create_type=False),
        nullable=False,
        default=DisruptionStatus.OPEN,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Relationships
    rider: Mapped[Rider] = relationship("Rider", back_populates="disruptions")
    proposals: Mapped[list[Proposal]] = relationship("Proposal", back_populates="disruption")

    def __repr__(self) -> str:
        return f"<Disruption id={self.id!r} rider={self.rider_id!r} type={self.type.value!r}>"


# ── Proposal ───────────────────────────────────────────────────────────────────

class Proposal(Base):
    """
    An AI-generated reassignment proposal.

    Invariant: a proposal ONLY becomes live operational data after an explicit
    dispatcher approval through the /proposals/{id}/approve endpoint.
    This model stores the *suggestion* only.
    """
    __tablename__ = "proposals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    type: Mapped[ProposalType] = mapped_column(
        SAEnum(ProposalType, name="proposal_type", create_type=False),
        nullable=False,
        default=ProposalType.REASSIGNMENT,
    )
    status: Mapped[ProposalStatus] = mapped_column(
        SAEnum(ProposalStatus, name="proposal_status", create_type=False),
        nullable=False,
        default=ProposalStatus.PENDING,
        index=True,
    )
    source_rider_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("riders.id"), nullable=False, index=True
    )
    disruption_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("disruptions.id"), nullable=True, index=True
    )

    # JSON blobs — stored but never directly applied to operational tables
    affected_orders: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    proposed_changes: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    reasoning: Mapped[str | None] = mapped_column(Text, nullable=True)
    warnings: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reviewed_by: Mapped[str | None] = mapped_column(String(200), nullable=True)

    # Relationships
    disruption: Mapped[Disruption | None] = relationship(
        "Disruption", back_populates="proposals"
    )

    def __repr__(self) -> str:
        return f"<Proposal id={self.id!r} status={self.status.value!r}>"


# ── AuditLog ───────────────────────────────────────────────────────────────────

class AuditLog(Base):
    """
    Append-only audit trail.
    Rows must never be deleted or modified by application code.
    """
    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    actor_type: Mapped[ActorType] = mapped_column(
        SAEnum(ActorType, name="actor_type", create_type=False),
        nullable=False,
    )
    details: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, index=True
    )

    def __repr__(self) -> str:
        return (
            f"<AuditLog id={self.id!r} action={self.action!r} "
            f"entity={self.entity_type}/{self.entity_id}>"
        )
