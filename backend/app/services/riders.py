"""Rider recovery and other rider state transitions."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.domain import Disruption, Proposal, Rider
from app.models.enums import ActorType, DisruptionStatus, ProposalStatus, RiderStatus
from app.schemas.common import APIError
from app.services import audit


def restore_rider(db: Session, rider_id: str) -> tuple[Rider, list[Disruption], list[Proposal]]:
    """Restore a broken rider and close disruptions tied to the outage.

    Pending reassignment proposals based on those disruptions are invalidated so
    they cannot be approved against the rider's recovered state. Existing order
    assignments and rider load are intentionally left unchanged.
    """
    rider = db.query(Rider).filter(Rider.id == rider_id).with_for_update().first()
    if rider is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Rider {rider_id!r} not found.")
    if rider.status != RiderStatus.BROKEN:
        raise APIError(
            status_code=409,
            code="INVALID_STATE",
            message=f"Rider {rider.name} cannot be restored because their status is {rider.status.value}.",
        )

    now = datetime.now(timezone.utc)
    previous_status = rider.status.value
    rider.status = RiderStatus.AVAILABLE

    open_disruptions = (
        db.query(Disruption)
        .filter(
            Disruption.rider_id == rider.id,
            Disruption.status == DisruptionStatus.OPEN,
        )
        .with_for_update()
        .all()
    )
    for disruption in open_disruptions:
        disruption.status = DisruptionStatus.RESOLVED
        disruption.resolved_at = now

    disruption_ids = [disruption.id for disruption in open_disruptions]
    pending_proposals = (
        db.query(Proposal)
        .filter(
            Proposal.disruption_id.in_(disruption_ids),
            Proposal.status == ProposalStatus.PENDING,
        )
        .with_for_update()
        .all()
        if disruption_ids
        else []
    )
    for proposal in pending_proposals:
        proposal.status = ProposalStatus.INVALID
        proposal.reviewed_at = now
        proposal.reviewed_by = "DISPATCHER"

    audit.log_rider_status_changed(
        db, rider, previous_status=previous_status, actor=ActorType.DISPATCHER
    )
    for disruption in open_disruptions:
        audit.log_disruption_resolved(db, disruption, actor=ActorType.DISPATCHER)
    for proposal in pending_proposals:
        audit.log_proposal_invalidated(
            db,
            proposal,
            reason="Source rider was restored before the proposal was approved.",
            actor=ActorType.DISPATCHER,
        )

    return rider, open_disruptions, pending_proposals
