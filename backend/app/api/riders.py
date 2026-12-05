"""Rider API endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.domain import Disruption, Order, Rider
from app.models.enums import ActorType, DisruptionStatus, DisruptionType, OrderStatus, RiderStatus
from app.schemas.common import APIError
from app.schemas.order import OrderResponse
from app.schemas.rider import (
    RiderDetailResponse,
    RiderListResponse,
    RiderResponse,
    RestoreRiderResponse,
    SimulateBreakdownRequest,
    SimulateBreakdownResponse,
)
from app.services import audit
from app.services.riders import restore_rider
from app.services.events import event_bus

router = APIRouter(prefix="/riders", tags=["Riders"])


@router.get("", response_model=RiderListResponse)
def list_riders(db: Session = Depends(get_db)) -> RiderListResponse:
    """Return all current riders."""
    riders = db.query(Rider).order_by(Rider.name.asc()).all()
    return RiderListResponse(items=[RiderResponse.model_validate(r) for r in riders])


@router.get("/{rider_id}", response_model=RiderDetailResponse)
def get_rider(rider_id: str, db: Session = Depends(get_db)) -> RiderDetailResponse:
    """Return details for a specific rider, including active assigned orders."""
    rider = db.get(Rider, rider_id)
    if rider is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Rider {rider_id!r} not found.")

    active_orders = (
        db.query(Order)
        .filter(
            Order.assigned_rider_id == rider.id,
            Order.status.in_([OrderStatus.ASSIGNED, OrderStatus.IN_TRANSIT]),
        )
        .all()
    )

    resp = RiderDetailResponse(
        id=rider.id,
        name=rider.name,
        capacity_g=rider.capacity_g,
        current_load_g=rider.current_load_g,
        remaining_capacity_g=rider.remaining_capacity_g,
        status=rider.status,
        lat=rider.lat,
        lng=rider.lng,
        active_orders=[OrderResponse.model_validate(o) for o in active_orders],
        active_order_count=len(active_orders),
    )
    return resp


@router.post("/{rider_id}/simulate-breakdown", response_model=SimulateBreakdownResponse)
def simulate_breakdown(
    rider_id: str,
    body: SimulateBreakdownRequest = SimulateBreakdownRequest(),
    db: Session = Depends(get_db),
) -> SimulateBreakdownResponse:
    """
    Simulate a vehicle breakdown disruption for a rider.
    Marks rider BROKEN and creates an OPEN disruption record.
    Does NOT automatically reassign orders.
    """
    rider = db.query(Rider).filter(Rider.id == rider_id).with_for_update().first()
    if rider is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Rider {rider_id!r} not found.")

    prev_status = rider.status.value
    rider.status = RiderStatus.BROKEN

    # Create disruption record
    try:
        dtype = DisruptionType(body.reason)
    except Exception:
        dtype = DisruptionType.VEHICLE_BREAKDOWN

    disruption = Disruption(
        rider_id=rider.id,
        type=dtype,
        status=DisruptionStatus.OPEN,
    )
    db.add(disruption)
    db.flush()

    audit.log_rider_status_changed(db, rider, previous_status=prev_status, actor=ActorType.DISPATCHER)
    audit.log_disruption_created(db, disruption, actor=ActorType.DISPATCHER)

    db.commit()
    db.refresh(rider)
    db.refresh(disruption)
    event_bus.broadcast_sync("RIDER_UPDATED", {
        "rider_id": rider.id, "status": rider.status.value,
        "current_load_g": rider.current_load_g,
    })
    event_bus.broadcast_sync("DISRUPTION_CREATED", {"disruption_id": disruption.id, "rider_id": rider.id})
    event_bus.broadcast_sync("AUDIT_CREATED", {
        "entity_type": "rider", "entity_id": rider.id, "action": "rider.status_changed",
    })
    event_bus.broadcast_sync("AUDIT_CREATED", {
        "entity_type": "disruption", "entity_id": disruption.id, "action": "disruption.created",
    })

    return SimulateBreakdownResponse(
        rider=RiderResponse.model_validate(rider),
        disruption=disruption,
    )


@router.post("/{rider_id}/restore", response_model=RestoreRiderResponse)
def restore_rider_endpoint(
    rider_id: str,
    db: Session = Depends(get_db),
) -> RestoreRiderResponse:
    """Restore a broken rider and resolve their open disruption records."""
    rider, disruptions, proposals = restore_rider(db, rider_id)
    db.commit()
    db.refresh(rider)
    for disruption in disruptions:
        db.refresh(disruption)
    for proposal in proposals:
        db.refresh(proposal)

    event_bus.broadcast_sync("RIDER_UPDATED", {
        "rider_id": rider.id,
        "status": rider.status.value,
        "current_load_g": rider.current_load_g,
    })
    for disruption in disruptions:
        event_bus.broadcast_sync("DISRUPTION_UPDATED", {
            "disruption_id": disruption.id,
            "rider_id": rider.id,
            "status": disruption.status.value,
        })
        event_bus.broadcast_sync("AUDIT_CREATED", {
            "entity_type": "disruption",
            "entity_id": disruption.id,
            "action": "disruption.resolved",
        })
    for proposal in proposals:
        event_bus.broadcast_sync("PROPOSAL_UPDATED", {"proposal_id": proposal.id})
        event_bus.broadcast_sync("AUDIT_CREATED", {
            "entity_type": "proposal",
            "entity_id": proposal.id,
            "action": "proposal.invalidated",
        })
    event_bus.broadcast_sync("AUDIT_CREATED", {
        "entity_type": "rider",
        "entity_id": rider.id,
        "action": "rider.status_changed",
    })

    return RestoreRiderResponse(
        rider=RiderResponse.model_validate(rider),
        resolved_disruptions=disruptions,
        invalidated_proposal_ids=[proposal.id for proposal in proposals],
    )
