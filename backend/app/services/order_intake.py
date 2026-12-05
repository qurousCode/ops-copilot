"""Transactional new-order intake and deterministic rider recommendations."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.domain import AuditLog, Order, PickupLocation, Rider
from app.models.enums import ActorType, OCRStatus, OrderStatus, Priority
from app.schemas.order import OrderAssignmentInput, OrderIntakeRequest
from app.services import audit
from app.services.assignment import assign_order
from app.services.routing import RoutingCandidate, RoutingResult, find_best_rider


class OrderIntakeError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        self.status_code = status_code
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class IntakeOutcome:
    order: Order
    routing: RoutingResult
    explanation: str
    selection_method: str
    replayed: bool = False


def _active_workloads(db: Session, rider_ids: list[str]) -> dict[str, int]:
    if not rider_ids:
        return {}
    rows = (
        db.query(Order.assigned_rider_id, func.count(Order.id))
        .filter(
            Order.assigned_rider_id.in_(rider_ids),
            Order.status.in_((OrderStatus.ASSIGNED, OrderStatus.IN_TRANSIT)),
        )
        .group_by(Order.assigned_rider_id)
        .all()
    )
    return {rider_id: int(count) for rider_id, count in rows if rider_id is not None}


def _recommendation(
    db: Session,
    request: OrderAssignmentInput,
    *,
    riders: list[Rider] | None = None,
) -> tuple[PickupLocation, list[Rider], RoutingResult]:
    pickup = db.get(PickupLocation, request.pickup_location_id)
    if pickup is None:
        raise OrderIntakeError(404, "NOT_FOUND", "Select a pickup source that exists in the system.")
    riders = riders if riders is not None else db.query(Rider).order_by(Rider.id).all()
    if request.latitude is None or request.longitude is None:
        return pickup, riders, RoutingResult(
            assigned=False,
            rider_id=None,
            score=None,
            pickup_dist_km=None,
            delivery_dist_km=None,
            capacity_util_after=None,
            reason="Delivery coordinates are not verified. The order will remain UNPLACED until its location is confirmed.",
        )

    draft = Order(
        pickup_location_id=pickup.id,
        weight_g=request.weight_g,
        priority=request.priority,
        latitude=request.latitude,
        longitude=request.longitude,
    )
    workloads = _active_workloads(db, [rider.id for rider in riders])
    result = find_best_rider(
        draft, pickup, riders, active_workloads=workloads,
    )
    return pickup, riders, result


def preview_order_assignment(db: Session, request: OrderAssignmentInput) -> tuple[list[Rider], RoutingResult]:
    """Preview feasible riders from current data without mutating state."""
    _pickup, riders, result = _recommendation(db, request)
    return riders, result


def _payload_hash(request: OrderIntakeRequest) -> str:
    serialized = json.dumps(
        request.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def payload_hash_for_request(request: OrderIntakeRequest) -> str:
    return _payload_hash(request)


def _existing_outcome(db: Session, order: Order) -> IntakeOutcome:
    intake_entry = (
        db.query(AuditLog)
        .filter(AuditLog.entity_type == "order", AuditLog.entity_id == order.id, AuditLog.action == "order.intake")
        .order_by(AuditLog.created_at.desc())
        .first()
    )
    assignment_entry = (
        db.query(AuditLog)
        .filter(AuditLog.entity_type == "order", AuditLog.entity_id == order.id, AuditLog.action == "order.assigned")
        .order_by(AuditLog.created_at.asc())
        .first()
    )
    details = intake_entry.details if intake_entry else {}
    assigned_details = assignment_entry.details if assignment_entry else {}
    rider_id = assigned_details.get("rider_id")
    rider = db.get(Rider, rider_id) if rider_id else None
    candidate = None
    if rider is not None:
        candidate = RoutingCandidate(
            rider_id=rider.id,
            rider_name=rider.name,
            rider_status=rider.status.value,
            score=float(assigned_details.get("routing_score") or 0),
            pickup_dist_km=float(assigned_details.get("pickup_distance_km") or 0),
            delivery_dist_km=assigned_details.get("delivery_distance_km"),
            active_order_count=int(assigned_details.get("active_order_count") or 0),
            capacity_util_after=float(assigned_details.get("capacity_utilization_after") or 0),
            explanation=str(assigned_details.get("assignment_explanation") or "Previously selected and persisted at intake."),
        )
    reason = str(details.get("assignment_reason") or "The original intake decision is preserved in the audit trail.")
    routing = RoutingResult(
        assigned=assignment_entry is not None,
        rider_id=rider_id,
        score=candidate.score if candidate else None,
        pickup_dist_km=candidate.pickup_dist_km if candidate else None,
        delivery_dist_km=candidate.delivery_dist_km if candidate else None,
        capacity_util_after=candidate.capacity_util_after if candidate else None,
        reason=reason,
        candidates=[candidate] if candidate else [],
    )
    return IntakeOutcome(
        order=order,
        routing=routing,
        explanation=reason,
        selection_method=str(details.get("selection_method") or "automatic"),
        replayed=True,
    )


def find_idempotent_order(db: Session, key: str, payload_hash: str) -> IntakeOutcome | None:
    order = db.query(Order).filter(Order.intake_key == key).first()
    if order is None:
        return None
    if order.intake_payload_hash != payload_hash:
        raise OrderIntakeError(
            409,
            "IDEMPOTENCY_KEY_REUSED",
            "This request key was already used with different order details. Start a new order request.",
        )
    return _existing_outcome(db, order)


def create_intake_order(
    db: Session,
    request: OrderIntakeRequest,
    idempotency_key: str,
) -> IntakeOutcome:
    """Create, route, assign, and audit a dispatcher intake in one transaction."""
    payload_hash = _payload_hash(request)
    existing = find_idempotent_order(db, idempotency_key, payload_hash)
    if existing is not None:
        return existing

    # All rider rows are locked in a stable order before reading capacity and
    # workload. Concurrent intakes serialize here so they cannot overbook a bag.
    riders = db.query(Rider).order_by(Rider.id).with_for_update().all()
    pickup, riders, routing = _recommendation(db, request, riders=riders)

    selected_candidate: RoutingCandidate | None = None
    selection_method = "automatic"
    if request.selected_rider_id:
        selected_candidate = next(
            (candidate for candidate in routing.candidates if candidate.rider_id == request.selected_rider_id),
            None,
        )
        if selected_candidate is None:
            rider = next((r for r in riders if r.id == request.selected_rider_id), None)
            if rider is None:
                raise OrderIntakeError(404, "NOT_FOUND", "The selected rider does not exist.")
            rejected = dict(routing.rejected).get(rider.id)
            reason = rejected or "No eligible rider can be selected until the delivery location is verified."
            raise OrderIntakeError(409, "RIDER_NOT_ELIGIBLE", f"{rider.name} cannot take this order: {reason}")
        selection_method = "dispatcher_override"
    elif routing.candidates:
        selected_candidate = routing.candidates[0]

    order_status = (
        OrderStatus.UNPLACED
        if request.latitude is None or request.longitude is None
        else OrderStatus.UNASSIGNED
    )
    order = Order(
        pickup_location_id=pickup.id,
        customer_name=request.customer_name,
        raw_address=request.raw_address,
        weight_g=request.weight_g,
        priority=request.priority,
        latitude=request.latitude,
        longitude=request.longitude,
        status=order_status,
        ocr_status=OCRStatus.NOT_PROCESSED,
        intake_key=idempotency_key,
        intake_payload_hash=payload_hash,
    )
    db.add(order)
    db.flush()
    audit.log_order_created(db, order, actor=ActorType.DISPATCHER)

    if selected_candidate is not None:
        rider = next(r for r in riders if r.id == selected_candidate.rider_id)
        if selection_method == "dispatcher_override":
            explanation = (
                f"Dispatcher selected {rider.name}; the rider is eligible. "
                f"{selected_candidate.explanation}"
            )
        else:
            explanation = routing.reason
        assignment_details = {
            "selection_method": selection_method,
            "assignment_explanation": explanation,
            "pickup_distance_km": selected_candidate.pickup_dist_km,
            "delivery_distance_km": selected_candidate.delivery_dist_km,
            "active_order_count": selected_candidate.active_order_count,
            "capacity_utilization_after": selected_candidate.capacity_util_after,
            "priority": request.priority.value,
        }
        assign_order(
            db,
            order,
            rider,
            routing_score=selected_candidate.score,
            routing_details=assignment_details,
            actor=ActorType.DISPATCHER,
        )
        routing = RoutingResult(
            assigned=True,
            rider_id=rider.id,
            score=selected_candidate.score,
            pickup_dist_km=selected_candidate.pickup_dist_km,
            delivery_dist_km=selected_candidate.delivery_dist_km,
            capacity_util_after=selected_candidate.capacity_util_after,
            reason=explanation,
            rejected=routing.rejected,
            candidates=routing.candidates,
        )
    else:
        explanation = routing.reason

    audit.log_order_intake(
        db,
        order,
        assignment_reason=explanation,
        selection_method=selection_method,
    )
    return IntakeOutcome(order, routing, explanation, selection_method)
