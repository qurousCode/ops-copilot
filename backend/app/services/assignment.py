"""
Order assignment service.

Orchestrates: validate → capacity check → state transition → DB mutation → audit.
All steps happen atomically inside a single session transaction.
The caller must call db.commit() after this function returns.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.enums import ActorType, OrderStatus
from app.services import audit
from app.services.capacity import validate_capacity, add_load, remove_load
from app.services.routing import RoutingResult, find_best_rider
from app.services.state_machine import apply_order_transition, is_order_assignable


class AssignmentError(ValueError):
    """Raised when an assignment cannot be completed due to a domain rule."""


def assign_order(
    db: Session,
    order,
    rider,
    routing_score: float | None = None,
    routing_details: dict | None = None,
    actor: ActorType = ActorType.SYSTEM,
) -> None:
    """
    Assign `order` to `rider`.

    Validates:
      1. Order is in an assignable state.
      2. Rider has sufficient capacity.
      3. State transition is valid.

    Mutates:
      - order.status → ASSIGNED
      - order.assigned_rider_id → rider.id
      - rider.current_load_g += order.weight_g

    Creates:
      - AuditLog for order.assigned

    Raises:
      - AssignmentError if order is not assignable.
      - CapacityExceededError if rider cannot carry the order.
      - InvalidTransitionError if state transition is not permitted.
    """
    if not is_order_assignable(order):
        raise AssignmentError(
            f"Order {order.id!r} is not assignable (current status: {order.status.value!r}). "
            f"Order must be in UNASSIGNED state."
        )

    # Capacity check (raises CapacityExceededError)
    validate_capacity(rider, order.weight_g)

    # State transition (raises InvalidTransitionError)
    apply_order_transition(order, OrderStatus.ASSIGNED)

    # Mutate rider load
    add_load(rider, order.weight_g)

    # Link order to rider
    order.assigned_rider_id = rider.id

    # Audit
    audit.log_order_assigned(
        db, order, rider, routing_score=routing_score,
        routing_details=routing_details, actor=actor,
    )


def unassign_order(
    db: Session,
    order,
    reason: str = "manual unassignment",
    actor: ActorType = ActorType.SYSTEM,
) -> None:
    """
    Return `order` to UNASSIGNED and release the rider's capacity.

    Used for: disruption handling, manual requeue, failed assignment recovery.
    The order is NEVER deleted.
    """
    if order.status != OrderStatus.ASSIGNED:
        raise AssignmentError(
            f"Order {order.id!r} cannot be unassigned from status {order.status.value!r}. "
            f"Only ASSIGNED orders can be returned to UNASSIGNED."
        )

    previous_rider_id = order.assigned_rider_id

    # Load rider if we have a reference
    rider = getattr(order, "assigned_rider", None)
    if rider is not None:
        remove_load(rider, order.weight_g)

    # State transition
    apply_order_transition(order, OrderStatus.UNASSIGNED)
    order.assigned_rider_id = None

    # Audit
    audit.log_order_unassigned(db, order, previous_rider_id, reason=reason, actor=actor)


def auto_assign_order(
    db: Session,
    order,
    pickup_location,
    riders: list,
    actor: ActorType = ActorType.SYSTEM,
    settings=None,
) -> RoutingResult:
    """
    Run the routing engine and assign the order if a feasible rider is found.

    Returns a RoutingResult.  If no rider is feasible the order remains
    UNASSIGNED (never deleted).
    """
    from app.models.domain import Rider
    result = find_best_rider(order, pickup_location, riders, settings=settings)

    if not result.assigned:
        return result  # order stays UNASSIGNED — explicitly returned to caller

    # Fetch the selected rider from the session to ensure it is managed
    selected_rider = db.get(Rider, result.rider_id)
    if selected_rider is None:
        raise AssignmentError(f"Rider {result.rider_id!r} not found in database.")

    assign_order(db, order, selected_rider, routing_score=result.score, actor=actor)
    return result
