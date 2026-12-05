"""
Audit service.

Creates AuditLog entries for required domain mutations.
All calls are synchronous and happen inside the caller's DB session.

Required audit events (per IMPLEMENTATION.md §8):
  - order.created
  - order.assigned
  - order.unassigned
  - order.status_changed
  - rider.created
  - rider.status_changed
  - disruption.created
  - disruption.resolved
  - proposal.created
  - proposal.approved
  - proposal.rejected
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.models.enums import ActorType


def _log(
    db: Session,
    *,
    entity_type: str,
    entity_id: str,
    action: str,
    actor_type: ActorType,
    details: dict[str, Any] | None = None,
) -> None:
    """Internal helper — creates and adds an AuditLog row to the session."""
    from app.models.domain import AuditLog  # late import avoids init-time circularity

    entry = AuditLog(
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        actor_type=actor_type,
        details=details or {},
    )
    db.add(entry)


# ── Order audit events ─────────────────────────────────────────────────────────

def log_order_created(db: Session, order, actor: ActorType = ActorType.SYSTEM) -> None:
    _log(
        db,
        entity_type="order",
        entity_id=order.id,
        action="order.created",
        actor_type=actor,
        details={
            "status": order.status.value if hasattr(order.status, "value") else order.status,
            "customer_name": getattr(order, "customer_name", None),
            "weight_g": order.weight_g,
            "priority": order.priority.value if hasattr(order.priority, "value") else order.priority,
            "pickup_location_id": order.pickup_location_id,
        },
    )


def log_order_assigned(
    db: Session,
    order,
    rider,
    routing_score: float | None = None,
    routing_details: dict[str, Any] | None = None,
    actor: ActorType = ActorType.SYSTEM,
) -> None:
    _log(
        db,
        entity_type="order",
        entity_id=order.id,
        action="order.assigned",
        actor_type=actor,
        details={
            "rider_id": rider.id,
            "rider_name": rider.name,
            "weight_g": order.weight_g,
            "routing_score": routing_score,
            **(routing_details or {}),
        },
    )


def log_order_intake(
    db: Session,
    order,
    *,
    assignment_reason: str,
    selection_method: str,
) -> None:
    _log(
        db,
        entity_type="order",
        entity_id=order.id,
        action="order.intake",
        actor_type=ActorType.DISPATCHER,
        details={
            "status": order.status.value,
            "assignment_reason": assignment_reason,
            "selection_method": selection_method,
        },
    )


def log_order_delivered(db: Session, order, rider_id: str, delivered_at: str, actor: ActorType) -> None:
    _log(
        db,
        entity_type="order",
        entity_id=order.id,
        action="order.delivered",
        actor_type=actor,
        details={"rider_id": rider_id, "delivered_at": delivered_at},
    )


def log_order_unassigned(
    db: Session,
    order,
    previous_rider_id: str | None,
    reason: str,
    actor: ActorType = ActorType.SYSTEM,
) -> None:
    _log(
        db,
        entity_type="order",
        entity_id=order.id,
        action="order.unassigned",
        actor_type=actor,
        details={
            "previous_rider_id": previous_rider_id,
            "reason": reason,
        },
    )


def log_order_status_changed(
    db: Session,
    order,
    previous_status: str,
    actor: ActorType = ActorType.SYSTEM,
) -> None:
    _log(
        db,
        entity_type="order",
        entity_id=order.id,
        action="order.status_changed",
        actor_type=actor,
        details={
            "from": previous_status,
            "to": order.status.value if hasattr(order.status, "value") else order.status,
        },
    )


# ── Rider audit events ─────────────────────────────────────────────────────────

def log_rider_created(db: Session, rider, actor: ActorType = ActorType.SYSTEM) -> None:
    _log(
        db,
        entity_type="rider",
        entity_id=rider.id,
        action="rider.created",
        actor_type=actor,
        details={
            "name": rider.name,
            "capacity_g": rider.capacity_g,
            "lat": rider.lat,
            "lng": rider.lng,
        },
    )


def log_rider_status_changed(
    db: Session,
    rider,
    previous_status: str,
    actor: ActorType = ActorType.SYSTEM,
) -> None:
    _log(
        db,
        entity_type="rider",
        entity_id=rider.id,
        action="rider.status_changed",
        actor_type=actor,
        details={
            "from": previous_status,
            "to": rider.status.value if hasattr(rider.status, "value") else rider.status,
        },
    )


# ── Disruption audit events ────────────────────────────────────────────────────

def log_disruption_created(
    db: Session, disruption, actor: ActorType = ActorType.DISPATCHER
) -> None:
    _log(
        db,
        entity_type="disruption",
        entity_id=disruption.id,
        action="disruption.created",
        actor_type=actor,
        details={
            "rider_id": disruption.rider_id,
            "type": disruption.type.value if hasattr(disruption.type, "value") else disruption.type,
        },
    )


def log_disruption_resolved(
    db: Session, disruption, actor: ActorType = ActorType.DISPATCHER
) -> None:
    _log(
        db,
        entity_type="disruption",
        entity_id=disruption.id,
        action="disruption.resolved",
        actor_type=actor,
        details={
            "rider_id": disruption.rider_id,
        },
    )


def log_proposal_invalidated(
    db: Session, proposal, reason: str, actor: ActorType = ActorType.DISPATCHER
) -> None:
    _log(
        db,
        entity_type="proposal",
        entity_id=proposal.id,
        action="proposal.invalidated",
        actor_type=actor,
        details={"reason": reason, "disruption_id": proposal.disruption_id},
    )


# ── Proposal audit events ──────────────────────────────────────────────────────

def log_proposal_created(
    db: Session, proposal, actor: ActorType = ActorType.AI
) -> None:
    _log(
        db,
        entity_type="proposal",
        entity_id=proposal.id,
        action="proposal.created",
        actor_type=actor,
        details={
            "source_rider_id": proposal.source_rider_id,
            "disruption_id": proposal.disruption_id,
            "affected_orders_count": len(proposal.affected_orders or []),
            # Preserve structured score provenance with the proposal audit event.
            "proposed_changes": proposal.proposed_changes or [],
        },
    )


def log_proposal_approved(
    db: Session,
    proposal,
    reviewed_by: str,
    actor: ActorType = ActorType.DISPATCHER,
) -> None:
    _log(
        db,
        entity_type="proposal",
        entity_id=proposal.id,
        action="proposal.approved",
        actor_type=actor,
        details={"reviewed_by": reviewed_by},
    )


def log_proposal_rejected(
    db: Session,
    proposal,
    reviewed_by: str,
    actor: ActorType = ActorType.DISPATCHER,
) -> None:
    _log(
        db,
        entity_type="proposal",
        entity_id=proposal.id,
        action="proposal.rejected",
        actor_type=actor,
        details={"reviewed_by": reviewed_by},
    )


def log_ocr_image_uploaded(db: Session, order, filename: str, saved_path: str,
                           actor: ActorType = ActorType.DISPATCHER) -> None:
    _log(db, entity_type="order", entity_id=order.id, action="ocr.image_uploaded",
         actor_type=actor, details={"filename": filename, "saved_path": saved_path})


def log_ocr_processing_started(db: Session, order, actor: ActorType = ActorType.SYSTEM) -> None:
    _log(db, entity_type="order", entity_id=order.id, action="ocr.started",
         actor_type=actor, details={"source_image_path": order.source_image_path})


def log_ocr_completed(db: Session, order, raw_text: str, confidence: float, provider: str,
                      actor: ActorType = ActorType.AI) -> None:
    _log(db, entity_type="order", entity_id=order.id, action="ocr.completed", actor_type=actor,
         details={"ocr_text": raw_text, "confidence": confidence, "provider": provider})


def log_ocr_low_confidence(db: Session, order, raw_text: str, confidence: float,
                           threshold: float, actor: ActorType = ActorType.AI) -> None:
    _log(db, entity_type="order", entity_id=order.id, action="ocr.low_confidence",
         actor_type=actor, details={"ocr_text": raw_text, "confidence": confidence,
                                   "threshold": threshold})


def log_ocr_failed(db: Session, order, reason: str, actor: ActorType = ActorType.AI) -> None:
    _log(db, entity_type="order", entity_id=order.id, action="ocr.failed",
         actor_type=actor, details={"reason": reason})


def log_address_structuring_completed(db: Session, order, structured_address: dict[str, Any],
                                      provider: str, actor: ActorType = ActorType.AI) -> None:
    _log(db, entity_type="order", entity_id=order.id,
         action="address.structuring_completed", actor_type=actor,
         details={"structured_address": structured_address, "provider": provider})


def log_address_structuring_failed(db: Session, order, reason: str,
                                   actor: ActorType = ActorType.AI) -> None:
    _log(db, entity_type="order", entity_id=order.id,
         action="address.structuring_failed", actor_type=actor, details={"reason": reason})


def log_geocoding_completed(db: Session, order, latitude: float, longitude: float,
                            provider: str, actor: ActorType = ActorType.SYSTEM) -> None:
    _log(db, entity_type="order", entity_id=order.id, action="geocoding.completed",
         actor_type=actor, details={"latitude": latitude, "longitude": longitude,
                                   "provider": provider})


def log_geocoding_failed(db: Session, order, reason: str,
                         actor: ActorType = ActorType.SYSTEM) -> None:
    _log(db, entity_type="order", entity_id=order.id, action="geocoding.failed",
         actor_type=actor, details={"reason": reason})


def log_manual_address_updated(db: Session, order, raw_address: str | None,
                               structured_address: dict[str, Any] | None,
                               latitude: float | None, longitude: float | None,
                               actor: ActorType = ActorType.DISPATCHER) -> None:
    _log(db, entity_type="order", entity_id=order.id, action="order.manual_address",
         actor_type=actor, details={"raw_address": raw_address,
                                   "structured_address": structured_address,
                                   "latitude": latitude, "longitude": longitude})
