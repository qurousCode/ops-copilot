"""Proposals API endpoints."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.domain import Order, Proposal, Rider
from app.models.enums import ProposalStatus
from app.schemas.common import APIError
from app.schemas.proposal import (
    ProposalApproveRequest,
    ProposalApproveResponse,
    ProposalListResponse,
    ProposalPatchRequest,
    ProposalRejectRequest,
    ProposalResponse,
)
from app.services.proposals import approve_proposal, edit_proposal, reject_proposal
from app.services import audit
from app.services.events import event_bus
from app.models.enums import ActorType

router = APIRouter(prefix="/proposals", tags=["Proposals"])


@router.get("", response_model=ProposalListResponse)
def list_proposals(
    status: Optional[ProposalStatus] = None,
    source_rider_id: Optional[str] = None,
    limit: int = Query(ge=1, le=200, default=50),
    offset: int = Query(ge=0, default=0),
    db: Session = Depends(get_db),
) -> ProposalListResponse:
    """Return paginated and filtered list of proposals."""
    query = db.query(Proposal)
    if status is not None:
        query = query.filter(Proposal.status == status)
    if source_rider_id is not None:
        query = query.filter(Proposal.source_rider_id == source_rider_id)

    total = query.count()
    items = query.order_by(Proposal.created_at.desc()).offset(offset).limit(limit).all()
    return ProposalListResponse(
        items=[ProposalResponse.model_validate(p) for p in items],
        total=total,
    )


@router.get("/{proposal_id}", response_model=ProposalResponse)
def get_proposal(proposal_id: str, db: Session = Depends(get_db)) -> ProposalResponse:
    """Return complete proposal details including proposed changes and metadata."""
    proposal = db.get(Proposal, proposal_id)
    if proposal is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Proposal {proposal_id!r} not found.")
    return ProposalResponse.model_validate(proposal)


@router.patch("/{proposal_id}", response_model=ProposalResponse)
def patch_proposal(
    proposal_id: str,
    body: ProposalPatchRequest,
    db: Session = Depends(get_db),
) -> ProposalResponse:
    """
    Dispatcher edits a PENDING proposal.
    Only PENDING proposals are editable. Does NOT modify live order state.
    """
    proposal = db.get(Proposal, proposal_id)
    if proposal is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Proposal {proposal_id!r} not found.")

    updated = edit_proposal(
        db,
        proposal,
        proposed_changes=body.proposed_changes,
        dispatcher_note=body.dispatcher_note,
        reviewer="DISPATCHER",
    )
    db.commit()
    db.refresh(updated)
    event_bus.broadcast_sync("PROPOSAL_UPDATED", {"proposal_id": updated.id})
    event_bus.broadcast_sync("AUDIT_CREATED", {
        "entity_type": "proposal", "entity_id": updated.id, "action": "proposal.edited",
    })
    return ProposalResponse.model_validate(updated)


@router.post("/{proposal_id}/approve", response_model=ProposalApproveResponse)
def approve_proposal_endpoint(
    proposal_id: str,
    body: ProposalApproveRequest = ProposalApproveRequest(),
    db: Session = Depends(get_db),
) -> ProposalApproveResponse:
    """
    Approve and commit a reassignment proposal atomically.
    This is the only endpoint that can apply proposal reassignments to operational state.
    Validates live order states and rider capacities before executing any mutation.
    """
    proposal = db.query(Proposal).filter(Proposal.id == proposal_id).with_for_update().first()
    if proposal is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Proposal {proposal_id!r} not found.")

    try:
        approved_prop, updated_orders, updated_riders = approve_proposal(
            db, proposal, dispatcher_note=body.dispatcher_note, reviewer="DISPATCHER",
        )
        db.commit()
    except APIError as exc:
        db.rollback()
        audit._log(db, entity_type="proposal", entity_id=proposal_id, action="reassignment.validation_failed",
                   actor_type=ActorType.DISPATCHER, details={"code": exc.code, "message": exc.message, "details": exc.details})
        db.commit()
        event_bus.broadcast_sync("AUDIT_CREATED", {
            "entity_type": "proposal", "entity_id": proposal_id,
            "action": "reassignment.validation_failed",
        })
        raise
    except Exception:
        db.rollback()
        raise
    db.refresh(approved_prop)
    event_bus.broadcast_sync("PROPOSAL_APPROVED", {"proposal_id": approved_prop.id})
    event_bus.broadcast_sync("REASSIGNMENT_COMMITTED", {
        "proposal_id": approved_prop.id, "order_ids": updated_orders, "rider_ids": updated_riders,
    })
    for order_id in updated_orders:
        order = db.get(Order, order_id)
        previous_rider_id = next(
            (change.get("from_rider_id") for change in approved_prop.proposed_changes
             if change.get("order_id") == order_id),
            None,
        )
        event_bus.broadcast_sync("ORDER_ASSIGNED", {
            "order_id": order_id,
            "rider_id": order.assigned_rider_id if order is not None else None,
            "proposal_id": approved_prop.id,
        })
        event_bus.broadcast_sync("ORDER_UPDATED", {
            "order_id": order_id,
            "status": order.status.value if order is not None else None,
            "assigned_rider_id": order.assigned_rider_id if order is not None else None,
            "previous_rider_id": previous_rider_id,
        })
    for rider_id in updated_riders:
        rider = db.get(Rider, rider_id)
        event_bus.broadcast_sync("RIDER_UPDATED", {
            "rider_id": rider_id,
            "status": rider.status.value if rider is not None else None,
            "current_load_g": rider.current_load_g if rider is not None else None,
        })
    event_bus.broadcast_sync("AUDIT_CREATED", {
        "entity_type": "proposal", "entity_id": approved_prop.id, "action": "proposal.approved",
    })

    return ProposalApproveResponse(
        proposal=ProposalResponse.model_validate(approved_prop),
        updated_orders=updated_orders,
        updated_riders=updated_riders,
    )


@router.post("/{proposal_id}/reject", response_model=ProposalResponse)
def reject_proposal_endpoint(
    proposal_id: str,
    body: ProposalRejectRequest = ProposalRejectRequest(),
    db: Session = Depends(get_db),
) -> ProposalResponse:
    """
    Dispatcher rejects a PENDING proposal.
    Leaves live order assignments completely unchanged.
    """
    proposal = db.get(Proposal, proposal_id)
    if proposal is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Proposal {proposal_id!r} not found.")

    rejected = reject_proposal(
        db,
        proposal,
        dispatcher_note=body.dispatcher_note,
        reviewer="DISPATCHER",
    )
    db.commit()
    db.refresh(rejected)
    event_bus.broadcast_sync("PROPOSAL_REJECTED", {"proposal_id": rejected.id})
    event_bus.broadcast_sync("AUDIT_CREATED", {
        "entity_type": "proposal", "entity_id": rejected.id, "action": "proposal.rejected",
    })
    return ProposalResponse.model_validate(rejected)
