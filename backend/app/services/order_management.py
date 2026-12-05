"""Server-side order search, sorting, details, and safe dispatcher edits."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import case, or_
from sqlalchemy.orm import Session

from app.models.domain import AuditLog, Order, PickupLocation, Rider
from app.models.enums import ActorType, OrderStatus, Priority, RiderStatus
from app.schemas.common import APIError
from app.schemas.order import OrderEditRequest
from app.services import audit
from app.services.capacity import CapacityExceededError, CapacityStateError, validate_load_replacement
from app.services.state_machine import apply_order_transition


SORT_OPTIONS = {
    "newest": lambda: (Order.created_at.desc(), Order.id.asc()),
    "oldest": lambda: (Order.created_at.asc(), Order.id.asc()),
    "priority_high": lambda: (
        case((Order.priority == Priority.HIGH, 0), (Order.priority == Priority.NORMAL, 1), else_=2),
        Order.created_at.desc(), Order.id.asc(),
    ),
    "priority_low": lambda: (
        case((Order.priority == Priority.LOW, 0), (Order.priority == Priority.NORMAL, 1), else_=2),
        Order.created_at.desc(), Order.id.asc(),
    ),
    "weight_high": lambda: (Order.weight_g.desc(), Order.created_at.desc(), Order.id.asc()),
    "weight_low": lambda: (Order.weight_g.asc(), Order.created_at.desc(), Order.id.asc()),
    "rider": lambda: (Rider.name.asc(), Order.created_at.desc(), Order.id.asc()),
    "status": lambda: (Order.status.asc(), Order.created_at.desc(), Order.id.asc()),
}


def list_orders(
    db: Session,
    *,
    q: str | None,
    status: OrderStatus | None,
    rider_id: str | None,
    rider_status: RiderStatus | None,
    priority: Priority | None,
    pickup_location_id: str | None,
    assignment_state: str | None,
    min_weight_g: int | None,
    max_weight_g: int | None,
    created_from: datetime | None,
    created_to: datetime | None,
    sort_by: str,
    limit: int,
    offset: int,
) -> tuple[list[Order], int]:
    if sort_by not in SORT_OPTIONS:
        raise APIError(422, "VALIDATION_ERROR", f"Unsupported sort_by value {sort_by!r}.", {"allowed": list(SORT_OPTIONS)})
    if min_weight_g is not None and max_weight_g is not None and min_weight_g > max_weight_g:
        raise APIError(422, "VALIDATION_ERROR", "min_weight_g cannot exceed max_weight_g.")
    if any(value is not None and (value.tzinfo is None or value.utcoffset() is None)
           for value in (created_from, created_to)):
        raise APIError(422, "VALIDATION_ERROR", "created_from and created_to must include a timezone.")
    if created_from and created_to and created_from > created_to:
        raise APIError(422, "VALIDATION_ERROR", "created_from cannot be later than created_to.")

    query = db.query(Order).outerjoin(Rider, Order.assigned_rider_id == Rider.id)
    if q and q.strip():
        term = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{term}%"
        query = query.filter(or_(
            Order.id.ilike(pattern, escape="\\"),
            Order.customer_name.ilike(pattern, escape="\\"),
            Order.raw_address.ilike(pattern, escape="\\"),
            Rider.name.ilike(pattern, escape="\\"),
        ))
    if status is not None:
        query = query.filter(Order.status == status)
    if rider_id:
        query = query.filter(Order.assigned_rider_id == rider_id)
    if rider_status is not None:
        query = query.filter(Rider.status == rider_status)
    if priority is not None:
        query = query.filter(Order.priority == priority)
    if pickup_location_id:
        query = query.filter(Order.pickup_location_id == pickup_location_id)
    if assignment_state == "ASSIGNED":
        query = query.filter(Order.assigned_rider_id.is_not(None))
    elif assignment_state == "UNASSIGNED":
        query = query.filter(Order.assigned_rider_id.is_(None))
    if min_weight_g is not None:
        query = query.filter(Order.weight_g >= min_weight_g)
    if max_weight_g is not None:
        query = query.filter(Order.weight_g <= max_weight_g)
    if created_from is not None:
        query = query.filter(Order.created_at >= created_from)
    if created_to is not None:
        query = query.filter(Order.created_at <= created_to)

    total = query.count()
    orders = query.order_by(*SORT_OPTIONS[sort_by]()).offset(offset).limit(limit).all()
    return orders, total


def order_details(db: Session, order_id: str) -> tuple[Order, PickupLocation, Rider | None, list[AuditLog], str | None]:
    order = db.get(Order, order_id)
    if order is None:
        raise APIError(404, "NOT_FOUND", f"Order {order_id!r} not found.")
    pickup = db.get(PickupLocation, order.pickup_location_id)
    rider = db.get(Rider, order.assigned_rider_id) if order.assigned_rider_id else None
    history = (db.query(AuditLog).filter(
        AuditLog.entity_type == "order", AuditLog.entity_id == order_id
    ).order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(100).all())
    assignment_reason = None
    if rider is not None:
        assignment = next((entry for entry in history if entry.action == "order.assigned"
                           and entry.details.get("rider_id") == rider.id), None)
        if assignment:
            assignment_reason = (assignment.details.get("assignment_reason")
                                 or assignment.details.get("assignment_explanation")
                                 or assignment.details.get("explanation")
                                 or assignment.details.get("reason"))
            if not assignment_reason and assignment.details.get("routing_score") is not None:
                assignment_reason = f"Selected by the routing score ({assignment.details['routing_score']})."
    return order, pickup, rider, history, assignment_reason


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def edit_order(
    db: Session,
    order_id: str,
    body: OrderEditRequest,
    *,
    actor_id: str,
    actor_name: str,
) -> tuple[Order, Rider | None, dict[str, dict[str, object]]]:
    order = db.query(Order).filter(Order.id == order_id).with_for_update().first()
    if order is None:
        raise APIError(404, "NOT_FOUND", f"Order {order_id!r} not found.")
    if _utc(order.updated_at) != _utc(body.expected_updated_at):
        raise APIError(409, "STALE_ORDER", "This order changed after you opened it. Reload the latest order before saving.",
                       {"current_updated_at": order.updated_at.isoformat()})
    if order.status not in (OrderStatus.UNPLACED, OrderStatus.UNASSIGNED, OrderStatus.ASSIGNED):
        raise APIError(409, "ORDER_NOT_EDITABLE", f"Orders in {order.status.value} state cannot be edited.")

    pickup = db.query(PickupLocation).filter(PickupLocation.id == body.pickup_location_id).with_for_update().first()
    if pickup is None:
        raise APIError(404, "NOT_FOUND", f"Pickup location {body.pickup_location_id!r} not found.")

    address_changed = (order.raw_address or None) != (body.raw_address or None)
    same_saved_coordinates = order.latitude == body.latitude and order.longitude == body.longitude
    if (address_changed and order.latitude is not None and order.longitude is not None
            and same_saved_coordinates and not body.confirm_location):
        raise APIError(409, "LOCATION_CONFIRMATION_REQUIRED",
                       "The address changed but its saved coordinates did not. Confirm that these verified coordinates still match, or enter the newly verified coordinates.")

    if (order.latitude is not None and body.latitude is None
            and order.status != OrderStatus.UNPLACED):
        raise APIError(409, "LOCATION_REQUIRED", "A placed or assigned order cannot have its verified coordinates cleared.")

    rider = None
    projected_load: int | None = None
    if order.status == OrderStatus.ASSIGNED:
        rider = db.query(Rider).filter(Rider.id == order.assigned_rider_id).with_for_update().first()
        if rider is None:
            raise APIError(409, "STALE_ASSIGNMENT", "The assigned rider no longer exists. Refresh before editing.")
        try:
            projected_load = validate_load_replacement(rider, order.weight_g, body.weight_g)
        except CapacityStateError as exc:
            raise APIError(409, "CAPACITY_DATA_STALE", str(exc),
                           {"rider_id": rider.id, "current_load_g": rider.current_load_g,
                            "order_weight_g": order.weight_g}) from exc
        except CapacityExceededError as exc:
            raise APIError(409, "CAPACITY_EXCEEDED",
                           f"This weight change would exceed {rider.name}'s bag capacity.",
                           {"rider_id": rider.id, "rider_name": rider.name,
                            "capacity_g": rider.capacity_g, "current_load_g": rider.current_load_g,
                            "projected_load_g": exc.current_load_g + exc.order_weight_g,
                            "remaining_capacity_g": rider.capacity_g - rider.current_load_g}) from exc

    mutable = {
        "customer_name": body.customer_name or None,
        "raw_address": body.raw_address or None,
        "latitude": body.latitude,
        "longitude": body.longitude,
        "weight_g": body.weight_g,
        "priority": body.priority,
        "pickup_location_id": body.pickup_location_id,
    }
    changes: dict[str, dict[str, object]] = {}
    for field, new_value in mutable.items():
        old_value = getattr(order, field)
        normalized_old = old_value.value if hasattr(old_value, "value") else old_value
        normalized_new = new_value.value if hasattr(new_value, "value") else new_value
        if normalized_old != normalized_new:
            changes[field] = {"old": normalized_old, "new": normalized_new}

    if not changes:
        return order, rider, changes

    old_status = order.status
    old_weight = order.weight_g
    for field, new_value in mutable.items():
        setattr(order, field, new_value)
    if rider is not None and old_weight != order.weight_g:
        # The replacement was validated above through the shared capacity service.
        assert projected_load is not None
        rider.current_load_g = projected_load

    if order.status == OrderStatus.UNPLACED and order.latitude is not None and order.longitude is not None:
        apply_order_transition(order, OrderStatus.UNASSIGNED)
        changes["status"] = {"old": old_status.value, "new": order.status.value}

    previous_updated = _utc(order.updated_at)
    order.updated_at = max(datetime.now(timezone.utc), previous_updated + timedelta(microseconds=1))
    audit._log(db, entity_type="order", entity_id=order.id, action="order.edited",
               actor_type=ActorType.DISPATCHER,
               details={"changes": changes, "actor_id": actor_id, "actor_name": actor_name})
    db.flush()
    return order, rider, changes
