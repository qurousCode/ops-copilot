"""Proposal lifecycle. Provider suggestions never mutate live assignments."""
from __future__ import annotations

from datetime import datetime, timezone
from copy import copy

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.domain import Disruption, Order, Proposal, Rider
from app.models.enums import ActorType, OrderStatus, ProposalStatus, ProposalType, RiderStatus
from app.schemas.common import APIError
from app.services import audit
from app.services.ai.reassignment import ReassignmentProposal, get_reassignment_provider
from app.services.capacity import add_load, remove_load
from app.services.routing import find_best_rider
from app.schemas.proposal import ReassignmentAlternative, ReassignmentExclusion, ReassignmentReasoning, ReassignmentScoreComponents, ReassignmentScoreCoefficients

ACTIVE = (OrderStatus.ASSIGNED, OrderStatus.IN_TRANSIT)


def _error(code: str, message: str, status: int = 409, **details) -> APIError:
    return APIError(status_code=status, code=code, message=message, details=details)


def _active_workload_counts(db: Session, rider_ids: set[str]) -> dict[str, int]:
    if not rider_ids:
        return {}
    rows = (
        db.query(Order.assigned_rider_id, func.count(Order.id))
        .filter(Order.assigned_rider_id.in_(rider_ids), Order.status.in_(ACTIVE))
        .group_by(Order.assigned_rider_id)
        .all()
    )
    return {rider_id: int(count) for rider_id, count in rows if rider_id is not None}


def _score_candidates(order: Order, riders: list[Rider], loads: dict[str, int], workloads: dict[str, int]):
    if order.pickup_location is None:
        return None
    candidates = []
    for rider in riders:
        candidate = copy(rider)
        candidate.current_load_g = loads[rider.id]
        candidates.append(candidate)
    return find_best_rider(order, order.pickup_location, candidates, active_workloads=workloads)


def _reasoning_for_candidate(
    *, order: Order, selected, result, riders_by_id: dict[str, Rider], decision_source: str,
) -> dict:
    ranked = result.candidates
    rank = next(index for index, candidate in enumerate(ranked, start=1) if candidate.rider_id == selected.rider_id)
    feasible_count = len(ranked)
    if decision_source == "dispatcher_selected":
        basis = (
            f"Dispatcher selected this feasible rider. The backend score ranks the rider {rank} of "
            f"{feasible_count} feasible candidates; lower scores are better."
        )
        summary = (
            f"You selected {selected.rider_name}. The backend validated availability, capacity, "
            "and routing coordinates, and recalculated the score details below."
        )
    elif rank == 1:
        basis = "Lowest routing score among feasible candidates; equal scores are resolved by rider ID."
        summary = (
            f"{selected.rider_name} ranked first by the backend routing score. This rider was operational "
            f"({selected.rider_status}), had {selected.remaining_capacity_g:,} g free for the "
            f"{order.weight_g:,} g order, and had verified coordinates for pickup scoring."
        )
    else:
        basis = (
            f"The recommendation provider selected this backend-validated feasible candidate. "
            f"The backend routing score ranks it {rank} of {feasible_count}; lower scores are better."
        )
        summary = (
            f"The recommendation provider selected {selected.rider_name}, a feasible rider ranked "
            f"{rank} of {feasible_count} by the backend routing score (lower is better)."
        )

    alternatives = [
        ReassignmentAlternative(
            rider_id=candidate.rider_id,
            rider_name=candidate.rider_name,
            rider_status=candidate.rider_status,
            routing_score=candidate.score,
            rank=index,
            remaining_capacity_g=(candidate.remaining_capacity_g if candidate.remaining_capacity_g is not None else 0),
        )
        for index, candidate in enumerate(ranked, start=1)
        if candidate.rider_id != selected.rider_id
    ]
    exclusions = [
        ReassignmentExclusion(
            rider_id=rider_id,
            rider_name=riders_by_id[rider_id].name,
            rider_status=riders_by_id[rider_id].status.value,
            reason=reason,
        )
        for rider_id, reason in result.rejected
        if rider_id in riders_by_id
    ]
    reasoning = ReassignmentReasoning(
        summary=summary,
        decision_source=decision_source,
        selected_rider_id=selected.rider_id,
        selected_rider_name=selected.rider_name,
        rider_status=selected.rider_status,
        order_weight_g=order.weight_g,
        current_load_g=selected.current_load_g if selected.current_load_g is not None else 0,
        capacity_g=selected.capacity_g if selected.capacity_g is not None else 0,
        remaining_capacity_g=selected.remaining_capacity_g if selected.remaining_capacity_g is not None else 0,
        capacity_utilization_after=selected.capacity_util_after,
        pickup_distance_km=selected.pickup_dist_km,
        delivery_distance_km=selected.delivery_dist_km,
        active_order_count=selected.active_order_count,
        priority=selected.priority or (order.priority.value if hasattr(order.priority, "value") else str(order.priority)),
        priority_distance_factor=selected.priority_distance_factor,
        priority_capacity_factor=selected.priority_capacity_factor,
        priority_workload_factor=selected.priority_workload_factor,
        priority_bonus=selected.priority_bonus,
        routing_score=selected.score,
        score_direction="lower_is_better",
        score_components=ReassignmentScoreComponents(**selected.score_components),
        score_coefficients=ReassignmentScoreCoefficients(**selected.score_coefficients),
        rank=rank,
        feasible_candidate_count=feasible_count,
        selection_basis=basis,
        other_feasible_candidates=alternatives,
        excluded_candidates=exclusions,
    )
    return reasoning.model_dump(mode="json")


def generate_proposal_stub(db: Session, disruption: Disruption, *, force_regenerate: bool = False) -> Proposal:
    """Generate backend-feasible candidates, validate provider output, then persist."""
    replaced_pending = []
    if not force_regenerate:
        pending = db.query(Proposal).filter(
            Proposal.disruption_id == disruption.id, Proposal.status == ProposalStatus.PENDING
        ).first()
        if pending:
            return pending
    else:
        replaced_pending = db.query(Proposal).filter(
            Proposal.disruption_id == disruption.id, Proposal.status == ProposalStatus.PENDING
        ).with_for_update().all()
    orders = db.query(Order).filter(Order.assigned_rider_id == disruption.rider_id, Order.status.in_(ACTIVE)).order_by(Order.id).all()
    # Include every other rider so the scorer can return exact status, capacity,
    # and location rejection reasons for excluded candidates as well.
    riders = db.query(Rider).order_by(Rider.id).all()
    source = db.get(Rider, disruption.rider_id)
    if source is None:
        raise _error("STALE_PROPOSAL", "Disrupted rider no longer exists.")
    simulated = {r.id: r.current_load_g for r in riders}
    simulated_workloads = _active_workload_counts(db, {r.id for r in riders})
    initial_loads = simulated.copy()
    initial_workloads = simulated_workloads.copy()
    context_orders = []
    for order in orders:
        result = _score_candidates(order, riders, simulated, simulated_workloads)
        ranked = [] if result is None else [
            {
                "rider_id": candidate.rider_id,
                "rider_name": candidate.rider_name,
                "status": candidate.rider_status,
                "score": candidate.score,
                "pickup_distance_km": candidate.pickup_dist_km,
                "delivery_distance_km": candidate.delivery_dist_km,
                "remaining_capacity_g": candidate.remaining_capacity_g,
                "capacity_g": candidate.capacity_g,
                "current_load_g": candidate.current_load_g,
                "capacity_utilization_after": candidate.capacity_util_after,
                "active_order_count": candidate.active_order_count,
                "priority": candidate.priority,
                "priority_distance_factor": candidate.priority_distance_factor,
                "priority_capacity_factor": candidate.priority_capacity_factor,
                "priority_workload_factor": candidate.priority_workload_factor,
                "priority_bonus": candidate.priority_bonus,
                "score_components": candidate.score_components,
            }
            for candidate in result.candidates
        ]
        rejected = [] if result is None else [
            {"rider_id": rider_id, "reason": reason}
            for rider_id, reason in result.rejected
        ]
        context_orders.append({"id": order.id, "weight_g": order.weight_g,
                               "priority": order.priority.value, "candidates": ranked,
                               "excluded_candidates": rejected})
        # Preserve the existing deterministic candidate simulation: the next
        # affected order sees the top-scoring feasible choice's load/workload.
        if ranked:
            selected_id = ranked[0]["rider_id"]
            simulated[selected_id] += order.weight_g
            simulated_workloads[selected_id] = simulated_workloads.get(selected_id, 0) + 1
    context = {
        "source_rider_id": source.id,
        "orders": context_orders,
        "candidate_riders": [
            {"rider_id": r.id, "status": r.status.value, "capacity_g": r.capacity_g,
             "current_load_g": initial_loads[r.id], "active_order_count": initial_workloads.get(r.id, 0),
             "lat": r.lat, "lng": r.lng}
            for r in riders
        ],
    }
    try:
        proposed = get_reassignment_provider().propose(context)
        proposed = ReassignmentProposal.model_validate(proposed)
        allowed = {o["id"]: {c["rider_id"] for c in o["candidates"]} for o in context_orders}
        seen: set[str] = set()
        totals: dict[str, int] = {}
        weights = {o.id: o.weight_g for o in orders}
        capacities = {r.id: r.capacity_g for r in riders}
        for change in proposed.proposed_changes:
            if change.order_id not in allowed:
                raise ValueError(f"Unknown affected order {change.order_id}.")
            if change.order_id in seen:
                raise ValueError(f"Duplicate order {change.order_id}.")
            if change.from_rider_id != source.id or change.to_rider_id not in allowed[change.order_id]:
                raise ValueError(f"Provider recommendation is outside backend candidate set for {change.order_id}.")
            seen.add(change.order_id)
            totals[change.to_rider_id] = totals.get(change.to_rider_id, 0) + weights[change.order_id]
        for rider_id, grams in totals.items():
            if grams > capacities[rider_id] - initial_loads[rider_id]:
                raise ValueError(f"Aggregate capacity exceeded for rider {rider_id}.")
    except Exception as exc:
        audit._log(db, entity_type="disruption", entity_id=disruption.id, action="reassignment.provider_failed",
                   actor_type=ActorType.AI, details={"error": str(exc)[:500]})
        raise _error("PROVIDER_FAILED", "Could not produce a valid reassignment proposal.", 502, reason=str(exc)[:300]) from exc

    order_context = {order["id"]: order for order in context_orders}
    proposed_changes = []
    for change in proposed.proposed_changes:
        item = change.model_dump(exclude_none=True)
        order = next(o for o in orders if o.id == change.order_id)
        # Re-score in the sequence of the provider's actual plan, so workload
        # and capacity evidence reflects the approved target choices in this proposal.
        result = _score_candidates(order, riders, initial_loads, initial_workloads)
        if result is None:
            raise _error("PROVIDER_FAILED", "Could not score an affected order without a pickup location.", 502)
        selected = next((c for c in result.candidates if c.rider_id == change.to_rider_id), None)
        if selected is None:
            raise _error("PROVIDER_FAILED", "Provider selected a rider that is not feasible under backend scoring.", 502)
        item["reasoning"] = _reasoning_for_candidate(
            order=order,
            selected=selected,
            result=result,
            riders_by_id={r.id: r for r in riders},
            decision_source="system_recommendation",
        )
        proposed_changes.append(item)
        initial_loads[selected.rider_id] += order.weight_g
        initial_workloads[selected.rider_id] = initial_workloads.get(selected.rider_id, 0) + 1

    proposal = Proposal(type=ProposalType.REASSIGNMENT, status=ProposalStatus.PENDING,
        source_rider_id=source.id, disruption_id=disruption.id,
        affected_orders=[o.id for o in orders],
        proposed_changes=proposed_changes,
        reasoning=proposed.reasoning, warnings=proposed.warnings, confidence=proposed.confidence)
    db.add(proposal)
    db.flush()
    for old_proposal in replaced_pending:
        old_proposal.status = ProposalStatus.INVALID
        old_proposal.reviewed_at = datetime.now(timezone.utc)
        old_proposal.reviewed_by = "DISPATCHER"
        audit.log_proposal_invalidated(
            db,
            old_proposal,
            reason=f"Replaced by refreshed proposal {proposal.id}.",
            actor=ActorType.DISPATCHER,
        )
    audit.log_proposal_created(db, proposal, actor=ActorType.AI)
    return proposal


def edit_proposal(db: Session, proposal: Proposal, proposed_changes: list[dict], dispatcher_note: str | None = None, reviewer: str = "DISPATCHER") -> Proposal:
    if proposal.status != ProposalStatus.PENDING:
        raise _error("PROPOSAL_NOT_PENDING", f"Only PENDING proposals can be edited. Current status is {proposal.status.value}.")
    old = proposal.proposed_changes or []
    # Preserve original AI recommendation in an audit entry, while validating shape now.
    from app.services.ai.reassignment import ReassignmentChange
    try:
        normalized = []
        for change in proposed_changes:
            # Ignore any client-sent explanation and always recalculate it from
            # the routing scorer below. This also keeps clients that submit the
            # full proposal response backward-compatible.
            payload = ({key: change.get(key) for key in ("order_id", "from_rider_id", "to_rider_id")}
                       if isinstance(change, dict) else change)
            normalized.append(ReassignmentChange.model_validate(payload).model_dump(exclude_none=True))
    except Exception as exc:
        raise _error("VALIDATION_ERROR", "Invalid proposed change structure.", 422, reason=str(exc)) from exc
    ids = [c["order_id"] for c in normalized]
    if len(ids) != len(set(ids)) or any(i not in (proposal.affected_orders or []) for i in ids):
        raise _error("VALIDATION_ERROR", "Changes must reference unique affected orders.", 422)
    order_map = {o.id: o for o in db.query(Order).filter(Order.id.in_(ids)).all()} if ids else {}
    riders = db.query(Rider).order_by(Rider.id).all()
    rider_map = {r.id: r for r in riders}
    loads = {r.id: r.current_load_g for r in riders}
    workloads = _active_workload_counts(db, set(rider_map))
    reasoning_by_order = {}
    for change in normalized:
        order = order_map.get(change["order_id"])
        target = rider_map.get(change["to_rider_id"])
        if (order is None or order.status not in ACTIVE
                or order.assigned_rider_id != proposal.source_rider_id
                or change["from_rider_id"] != proposal.source_rider_id):
            raise _error("STALE_PROPOSAL", f"Order {change['order_id']} is no longer eligible for this proposal.")
        if target is None:
            raise _error("INVALID_CANDIDATE", f"Target rider {change['to_rider_id']} does not exist.", 422)
        result = _score_candidates(order, riders, loads, workloads)
        if result is None:
            raise _error("INVALID_CANDIDATE", f"Order {order.id} has no pickup location to verify routing.", 422)
        selected = next((candidate for candidate in result.candidates if candidate.rider_id == target.id), None)
        if selected is None:
            reason = next((why for rider_id, why in result.rejected if rider_id == target.id), "not in the feasible candidate set")
            raise _error("INVALID_CANDIDATE", f"Target rider {target.name} is not feasible: {reason}.", 422,
                         rider_id=target.id, rejection_reason=reason)
        reasoning_by_order[order.id] = _reasoning_for_candidate(
            order=order,
            selected=selected,
            result=result,
            riders_by_id=rider_map,
            decision_source="dispatcher_selected",
        )
        loads[target.id] += order.weight_g
        workloads[target.id] = workloads.get(target.id, 0) + 1
    for change in normalized:
        change["reasoning"] = reasoning_by_order[change["order_id"]]
    proposal.proposed_changes = normalized
    if dispatcher_note:
        proposal.reasoning = f"{proposal.reasoning or ''} [Dispatcher note: {dispatcher_note}]"
    audit._log(db, entity_type="proposal", entity_id=proposal.id, action="proposal.edited",
        actor_type=ActorType.DISPATCHER, details={"dispatcher_note": dispatcher_note, "changes_count": len(normalized), "original_changes": old, "updated_changes": normalized})
    return proposal


def approve_proposal(db: Session, proposal: Proposal, dispatcher_note: str | None = None, reviewer: str = "DISPATCHER") -> tuple[Proposal, list[str], list[str]]:
    if proposal.status == ProposalStatus.APPROVED:
        raise _error("INVALID_STATE", "Proposal has already been approved. Re-approval is not permitted.")
    if proposal.status != ProposalStatus.PENDING:
        raise _error("PROPOSAL_NOT_PENDING", f"Proposal is not PENDING (status: {proposal.status.value}).")
    changes = proposal.proposed_changes or []
    orders = {o.id: o for o in db.query(Order).filter(Order.id.in_([c.get("order_id") for c in changes])).with_for_update().all()} if changes else {}
    rider_ids = {proposal.source_rider_id} | {c.get("from_rider_id") for c in changes} | {c.get("to_rider_id") for c in changes}
    riders = {r.id: r for r in db.query(Rider).filter(Rider.id.in_(rider_ids)).with_for_update().all()}
    try:
        if not changes:
            raise ValueError("Proposal contains no reassignment changes.")
        source_rider = riders.get(proposal.source_rider_id)
        if source_rider is None or source_rider.status != RiderStatus.BROKEN:
            raise ValueError("Disrupted source rider is missing or no longer marked BROKEN.")
        seen = set()
        extra_load: dict[str, int] = {}
        for c in changes:
            oid, source_id, target_id = c.get("order_id"), c.get("from_rider_id"), c.get("to_rider_id")
            if oid in seen or oid not in (proposal.affected_orders or []):
                raise ValueError("Duplicate or unapproved affected order.")
            seen.add(oid)
            order, target = orders.get(oid), riders.get(target_id)
            if (source_id != proposal.source_rider_id or order is None or order.status not in ACTIVE
                    or order.assigned_rider_id != proposal.source_rider_id):
                raise ValueError(f"Order {oid} is stale or no longer assigned to the expected rider.")
            if target is None or target.status not in (RiderStatus.AVAILABLE, RiderStatus.BUSY):
                raise ValueError(f"Target rider {target_id} is missing or unavailable.")
            if target_id == source_id:
                raise ValueError("An order cannot be reassigned to its current rider.")
            extra_load[target_id] = extra_load.get(target_id, 0) + order.weight_g
        for rid, weight in extra_load.items():
            rider = riders[rid]
            if rider.current_load_g + weight > rider.capacity_g:
                raise ValueError(f"Capacity exceeded for rider {rid}.")
    except Exception as exc:
        raise _error("STALE_PROPOSAL", "Proposal is no longer valid; no assignments were changed.", reason=str(exc)) from exc

    touched: set[str] = set()
    updated_orders = []
    for c in changes:
        order = orders[c["order_id"]]
        source, target = riders[c["from_rider_id"]], riders[c["to_rider_id"]]
        remove_load(source, order.weight_g)
        add_load(target, order.weight_g)
        order.assigned_rider_id = target.id
        audit.log_order_assigned(db, order, target, actor=ActorType.DISPATCHER)
        updated_orders.append(order.id)
        touched.update((source.id, target.id))
    proposal.status = ProposalStatus.APPROVED
    proposal.reviewed_at = datetime.now(timezone.utc)
    proposal.reviewed_by = reviewer
    audit.log_proposal_approved(db, proposal, reviewed_by=reviewer, actor=ActorType.DISPATCHER)
    audit._log(db, entity_type="proposal", entity_id=proposal.id, action="reassignment.committed", actor_type=ActorType.DISPATCHER,
               details={"orders": updated_orders, "dispatcher_note": dispatcher_note})
    return proposal, updated_orders, sorted(touched)


def reject_proposal(db: Session, proposal: Proposal, dispatcher_note: str | None = None, reviewer: str = "DISPATCHER") -> Proposal:
    if proposal.status != ProposalStatus.PENDING:
        raise _error("PROPOSAL_NOT_PENDING", f"Proposal is not in PENDING state (status: {proposal.status.value}).")
    proposal.status = ProposalStatus.REJECTED
    proposal.reviewed_at = datetime.now(timezone.utc)
    proposal.reviewed_by = reviewer
    audit.log_proposal_rejected(db, proposal, reviewed_by=reviewer, actor=ActorType.DISPATCHER)
    return proposal
