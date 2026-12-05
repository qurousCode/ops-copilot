"""Disruption and disruption proposal generation API endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.domain import Disruption, Proposal
from app.schemas.common import APIError
from app.schemas.disruption import DisruptionResponse
from app.schemas.proposal import (
    ProposalCreateRequest,
    ProposalEnvelope,
    ProposalResponse,
)
from app.services.proposals import generate_proposal_stub
from app.services.events import event_bus

router = APIRouter(prefix="/disruptions", tags=["Disruptions"])


@router.get("", response_model=list[DisruptionResponse])
def list_disruptions(db: Session = Depends(get_db)) -> list[DisruptionResponse]:
    """List all disruption records."""
    disruptions = db.query(Disruption).order_by(Disruption.created_at.desc()).all()
    return [DisruptionResponse.model_validate(d) for d in disruptions]


@router.get("/{disruption_id}", response_model=DisruptionResponse)
def get_disruption(disruption_id: str, db: Session = Depends(get_db)) -> DisruptionResponse:
    """Get details of a single disruption."""
    disruption = db.get(Disruption, disruption_id)
    if disruption is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Disruption {disruption_id!r} not found.")
    return DisruptionResponse.model_validate(disruption)


@router.post("/{disruption_id}/proposal", response_model=ProposalEnvelope)
def create_disruption_proposal(
    disruption_id: str,
    body: ProposalCreateRequest = ProposalCreateRequest(),
    db: Session = Depends(get_db),
) -> ProposalEnvelope:
    """
    Generate or retrieve a reassignment proposal for a disrupted rider.
    Calculates feasible candidate riders deterministically and saves proposal as PENDING.
    Does NOT modify live order assignments.
    """
    disruption = db.get(Disruption, disruption_id)
    if disruption is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Disruption {disruption_id!r} not found.")

    was_existing = (not body.force_regenerate and db.query(Proposal)
                    .filter(Proposal.disruption_id == disruption.id, Proposal.status == "PENDING").first() is not None)
    try:
        proposal = generate_proposal_stub(db, disruption, force_regenerate=body.force_regenerate)
        db.commit()
    except APIError:
        # Persist provider failure audit without storing a bad proposal.
        db.commit()
        raise
    db.refresh(proposal)
    if not was_existing:
        event_bus.broadcast_sync("PROPOSAL_CREATED", {"proposal_id": proposal.id, "disruption_id": disruption.id})
        event_bus.broadcast_sync("AUDIT_CREATED", {
            "entity_type": "proposal", "entity_id": proposal.id, "action": "proposal.created",
        })

    return ProposalEnvelope(proposal=ProposalResponse.model_validate(proposal))
