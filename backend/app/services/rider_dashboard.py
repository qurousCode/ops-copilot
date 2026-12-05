"""Queries and actions constrained to the authenticated rider identity."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import status
from sqlalchemy.orm import Session, joinedload

from app.models.domain import Order, Rider
from app.models.enums import ActorType, OrderStatus
from app.schemas.rider_dashboard import RiderDashboardResponse, RiderOrderResponse
from app.schemas.pickup import PickupLocationResponse
from app.schemas.rider import RiderResponse
from app.services import audit
from app.services.capacity import remove_load
from app.services.events import event_bus
from app.services.state_machine import apply_order_transition


class RiderActionError(Exception):
    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        self.message = message
        super().__init__(message)


def get_rider_dashboard(db: Session, rider_id: str) -> RiderDashboardResponse:
    rider = db.get(Rider, rider_id)
    if rider is None:
        raise RiderActionError(status.HTTP_404_NOT_FOUND, "Rider profile was not found.")

    active = (
        db.query(Order)
        .options(joinedload(Order.pickup_location))
        .filter(
            Order.assigned_rider_id == rider_id,
            Order.status.in_([OrderStatus.ASSIGNED, OrderStatus.IN_TRANSIT]),
        )
        .order_by(Order.created_at.asc())
        .all()
    )
    history = (
        db.query(Order)
        .options(joinedload(Order.pickup_location))
        .filter(
            Order.completed_by_rider_id == rider_id,
            Order.status.in_([OrderStatus.DELIVERED, OrderStatus.FAILED]),
        )
        .order_by(Order.updated_at.desc())
        .limit(50)
        .all()
    )
    pickups_by_id = {order.pickup_location.id: order.pickup_location for order in active + history}
    return RiderDashboardResponse(
        rider=RiderResponse.model_validate(rider),
        active_orders=[RiderOrderResponse.model_validate(order) for order in active],
        order_history=[RiderOrderResponse.model_validate(order) for order in history],
        pickup_locations=[
            PickupLocationResponse.model_validate(pickup)
            for pickup in pickups_by_id.values()
        ],
    )


def update_rider_order_status(
    db: Session, rider_id: str, order_id: str, requested_status: OrderStatus
) -> Order:
    if requested_status not in (OrderStatus.IN_TRANSIT, OrderStatus.DELIVERED):
        raise RiderActionError(status.HTTP_422_UNPROCESSABLE_ENTITY, "Riders may only start or complete delivery.")

    order = db.query(Order).filter(Order.id == order_id).with_for_update().first()
    if order is None:
        raise RiderActionError(status.HTTP_404_NOT_FOUND, "Order was not found.")
    if order.assigned_rider_id != rider_id:
        raise RiderActionError(status.HTTP_404_NOT_FOUND, "Order was not found.")
    if requested_status == OrderStatus.IN_TRANSIT and order.status != OrderStatus.ASSIGNED:
        raise RiderActionError(status.HTTP_409_CONFLICT, "Only an assigned order can be started.")
    if requested_status == OrderStatus.DELIVERED and order.status != OrderStatus.IN_TRANSIT:
        raise RiderActionError(status.HTTP_409_CONFLICT, "Only an in-transit order can be completed.")

    previous_status = order.status.value
    apply_order_transition(order, requested_status)
    if requested_status == OrderStatus.DELIVERED:
        rider = db.query(Rider).filter(Rider.id == rider_id).with_for_update().first()
        if rider is None:
            raise RiderActionError(status.HTTP_404_NOT_FOUND, "Rider profile was not found.")
        order.completed_by_rider_id = rider_id
        order.delivered_at = datetime.now(timezone.utc)
        remove_load(rider, order.weight_g)
        audit.log_order_delivered(
            db, order, rider_id, order.delivered_at.isoformat(), ActorType.RIDER
        )
    audit.log_order_status_changed(
        db, order, previous_status=previous_status, actor=ActorType.RIDER
    )
    db.commit()
    db.refresh(order)
    event_bus.broadcast_sync("ORDER_UPDATED", {
        "order_id": order.id,
        "status": order.status.value,
        "assigned_rider_id": order.assigned_rider_id,
        "completed_by_rider_id": order.completed_by_rider_id,
        "delivered_at": order.delivered_at.isoformat() if order.delivered_at else None,
    })
    rider = db.get(Rider, rider_id)
    event_bus.broadcast_sync("RIDER_UPDATED", {
        "rider_id": rider_id,
        "status": rider.status.value,
        "current_load_g": rider.current_load_g,
    })
    return order
