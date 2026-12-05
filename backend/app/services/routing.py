"""
Deterministic routing engine.

Contract:
  - Takes a list of candidates (riders) and an order.
  - Applies hard constraints first (capacity, operational status).
  - Scores feasible candidates with a deterministic formula.
  - Returns an explainable RoutingResult.
  - When no feasible rider exists, returns an explicit "unassigned" result.
  - Never calls an LLM or any external service.
  - Same inputs always produce the same output (deterministic).

Score formula (lower is better):
  score = pickup_dist_km * COEFF_PICKUP * priority_distance_factor
        + known_pickup_to_delivery_km * COEFF_DELIVERY
        + capacity_util_after * COEFF_CAPACITY * priority_capacity_factor
        + active_order_count * COEFF_WORKLOAD * priority_workload_factor
        - priority_bonus

Where:
  pickup_dist_km  = Haversine(rider, pickup_location)
  known_pickup_to_delivery_km = Haversine(pickup_location, delivery_address)
                                (omitted if delivery coords are unknown)
  capacity_util_after = (current_load + order_weight) / capacity  [0..1]
  active_order_count = existing ASSIGNED and IN_TRANSIT orders for the rider
  priority_bonus  = HIGH=3.0, NORMAL=1.0, LOW=0.0 (configurable via Settings)

Priority distance/capacity/workload factors are HIGH=(1.5, 0.65, 0.5),
NORMAL=(1, 1, 1), and LOW=(0.8, 1.25, 1.5). Equal scores are broken by rider ID.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class RoutingResult:
    """
    The result of a routing decision.

    assigned:       True iff a rider was selected.
    rider_id:       The selected rider's ID, or None.
    score:          The winning score (lower = better), or None.
    pickup_dist_km: Distance from winner to pickup location.
    delivery_dist_km: Distance from pickup location to delivery address.
    capacity_util_after: Utilisation after assignment [0..1], or None.
    reason:         Human-readable explanation of the decision.
    rejected:       List of (rider_id, reason_str) for feasibility rejects.
    candidates:     Feasible candidates in deterministic score order.
    """
    assigned: bool
    rider_id: Optional[str]
    score: Optional[float]
    pickup_dist_km: Optional[float]
    delivery_dist_km: Optional[float]
    capacity_util_after: Optional[float]
    reason: str
    rejected: list[tuple[str, str]] = field(default_factory=list)
    candidates: list["RoutingCandidate"] = field(default_factory=list)


@dataclass(frozen=True)
class RoutingCandidate:
    rider_id: str
    rider_name: str
    rider_status: str
    score: float
    pickup_dist_km: float
    delivery_dist_km: Optional[float]
    active_order_count: int
    capacity_util_after: float
    explanation: str
    current_load_g: int | None = None
    capacity_g: int | None = None
    remaining_capacity_g: int | None = None
    priority: str | None = None
    priority_bonus: float = 0.0
    priority_distance_factor: float = 1.0
    priority_capacity_factor: float = 1.0
    priority_workload_factor: float = 1.0
    score_components: dict[str, float | None] = field(default_factory=dict)
    score_coefficients: dict[str, float] = field(default_factory=dict)


# Priority changes the balance between proximity and competing work. High
# priority favors proximity; lower priority gives more weight to capacity and
# active assignments. Factors are intentionally small and deterministic.
_PRIORITY_FACTORS = {
    "HIGH": (1.5, 0.65, 0.5),
    "NORMAL": (1.0, 1.0, 1.0),
    "LOW": (0.8, 1.25, 1.5),
}


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """
    Compute the great-circle distance between two points on Earth (km).
    Uses the Haversine formula.
    """
    R = 6371.0  # Earth radius in km
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lam = math.radians(lng2 - lng1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lam / 2) ** 2
    return R * 2 * math.asin(math.sqrt(a))


def order_distance_summary(order, pickup_location, rider=None) -> dict[str, float | None]:
    """Return verified straight-line legs for the order details view."""
    summary: dict[str, float | None] = {
        "rider_to_pickup_km": None,
        "pickup_to_delivery_km": None,
    }
    if (order.latitude is not None and order.longitude is not None
            and all(math.isfinite(float(value)) for value in (order.latitude, order.longitude))):
        summary["pickup_to_delivery_km"] = round(
            _haversine_km(pickup_location.lat, pickup_location.lng, order.latitude, order.longitude), 3
        )
    if (rider is not None and rider.lat is not None and rider.lng is not None
            and all(math.isfinite(float(value)) for value in (rider.lat, rider.lng))):
        summary["rider_to_pickup_km"] = round(
            _haversine_km(rider.lat, rider.lng, pickup_location.lat, pickup_location.lng), 3
        )
    return summary


def _priority_bonus(priority_value: str, settings) -> float:
    from app.models.enums import Priority
    if priority_value == Priority.HIGH.value:
        return settings.ROUTING_PRIORITY_BONUS_HIGH
    if priority_value == Priority.NORMAL.value:
        return settings.ROUTING_PRIORITY_BONUS_NORMAL
    return settings.ROUTING_PRIORITY_BONUS_LOW  # LOW


def find_best_rider(
    order,
    pickup_location,
    riders: list,
    settings=None,
    active_workloads: dict[str, int] | None = None,
) -> RoutingResult:
    """
    Select the best rider for `order` coming from `pickup_location`.

    Parameters
    ----------
    order          : ORM Order instance (needs .weight_g, .priority, .latitude, .longitude)
    pickup_location: ORM PickupLocation instance (needs .lat, .lng)
    riders         : list of ORM Rider instances to consider
    settings       : app.core.config.Settings or compatible object; uses defaults if None.

    Returns
    -------
    RoutingResult  : always returned, never raises.
    """
    if settings is None:
        from app.core.config import get_settings
        settings = get_settings()

    from app.models.enums import RiderStatus
    from app.services.capacity import can_accept

    p_lat = pickup_location.lat
    p_lng = pickup_location.lng

    # Delivery coords (may be None before geocoding)
    d_lat = getattr(order, "latitude", None)
    d_lng = getattr(order, "longitude", None)

    # The pickup-to-destination leg is included when the destination has
    # verified coordinates. When it does not, the system uses only the
    # measured rider-to-pickup leg; no destination point is guessed.
    delivery_dist_km = None
    if d_lat is not None and d_lng is not None:
        if all(math.isfinite(float(value)) for value in (d_lat, d_lng)):
            delivery_dist_km = _haversine_km(p_lat, p_lng, d_lat, d_lng)

    bonus = _priority_bonus(order.priority if isinstance(order.priority, str) else order.priority.value, settings)
    priority_value = order.priority if isinstance(order.priority, str) else order.priority.value
    distance_factor, capacity_factor, workload_factor = _PRIORITY_FACTORS.get(
        priority_value, _PRIORITY_FACTORS["NORMAL"]
    )

    best_score: Optional[float] = None
    best_rider_id: Optional[str] = None
    best_pickup_dist: Optional[float] = None
    best_cap_util: Optional[float] = None
    rejected: list[tuple[str, str]] = []
    candidates: list[RoutingCandidate] = []
    active_workloads = active_workloads or {}

    for rider in riders:
        # Hard constraint 1: rider must be operationally available
        if rider.status not in (RiderStatus.AVAILABLE, RiderStatus.BUSY):
            rejected.append((rider.id, f"status={rider.status.value} (not operational)"))
            continue

        # Hard constraint 2: capacity
        if not can_accept(rider, order.weight_g):
            remaining = rider.capacity_g - rider.current_load_g
            rejected.append((
                rider.id,
                f"capacity insufficient (remaining={remaining}g, need={order.weight_g}g)",
            ))
            continue

        coordinates = (getattr(rider, "lat", None), getattr(rider, "lng", None), p_lat, p_lng)
        if any(value is None or not math.isfinite(float(value)) for value in coordinates):
            rejected.append((rider.id, "location coordinates unavailable; geographic score cannot be verified"))
            continue

        # Score
        pickup_dist_km = _haversine_km(rider.lat, rider.lng, p_lat, p_lng)
        cap_util_after = (rider.current_load_g + order.weight_g) / rider.capacity_g

        active_order_count = max(0, int(active_workloads.get(rider.id, 0)))
        score_components = {
            "pickup_distance": pickup_dist_km * settings.ROUTING_COEFF_PICKUP * distance_factor,
            "delivery_distance": (
                delivery_dist_km * settings.ROUTING_COEFF_DELIVERY
                if delivery_dist_km is not None else None
            ),
            "capacity_utilization": cap_util_after * settings.ROUTING_COEFF_CAPACITY * capacity_factor,
            "active_workload": active_order_count * settings.ROUTING_COEFF_WORKLOAD * workload_factor,
            "priority_adjustment": -bonus,
        }
        score_coefficients = {
            "pickup_distance": settings.ROUTING_COEFF_PICKUP,
            "delivery_distance": settings.ROUTING_COEFF_DELIVERY,
            "capacity_utilization": settings.ROUTING_COEFF_CAPACITY,
            "active_workload": settings.ROUTING_COEFF_WORKLOAD,
        }
        score = sum(component for component in score_components.values() if component is not None)

        destination_text = (
            f"pickup-to-delivery leg {delivery_dist_km:.2f} km"
            if delivery_dist_km is not None
            else "destination coordinates not verified; only rider-to-pickup distance used"
        )
        explanation = (
            f"{rider.status.value} and capacity-feasible; {pickup_dist_km:.2f} km to pickup; "
            f"{active_order_count} active order(s); bag would be {cap_util_after * 100:.1f}% full; "
            f"{destination_text}; {priority_value} priority weights distance/capacity/workload "
            f"at {distance_factor:g}/{capacity_factor:g}/{workload_factor:g} with a {bonus:g}-point bonus."
        )
        candidates.append(RoutingCandidate(
            rider_id=rider.id,
            rider_name=rider.name,
            rider_status=rider.status.value,
            score=score,
            # Keep full precision in persisted explanation inputs so the
            # displayed score can be reproduced from its factors.
            pickup_dist_km=pickup_dist_km,
            delivery_dist_km=delivery_dist_km,
            active_order_count=active_order_count,
            capacity_util_after=round(cap_util_after, 4),
            explanation=explanation,
            current_load_g=rider.current_load_g,
            capacity_g=rider.capacity_g,
            remaining_capacity_g=rider.capacity_g - rider.current_load_g,
            priority=priority_value,
            priority_bonus=bonus,
            priority_distance_factor=distance_factor,
            priority_capacity_factor=capacity_factor,
            priority_workload_factor=workload_factor,
            score_components=score_components,
            score_coefficients=score_coefficients,
        ))

        # Deterministic tie-breaking: prefer smaller rider.id lexicographically
        if best_score is None or score < best_score or (
            score == best_score and rider.id < best_rider_id
        ):
            best_score = score
            best_rider_id = rider.id
            best_pickup_dist = pickup_dist_km
            best_cap_util = cap_util_after

    if best_rider_id is None:
        return RoutingResult(
            assigned=False,
            rider_id=None,
            score=None,
            pickup_dist_km=None,
            delivery_dist_km=None,
            capacity_util_after=None,
            reason=(
                "No feasible rider found. "
                f"Rejections: {rejected or 'no riders provided'}"
            ),
            rejected=rejected,
            candidates=[],
        )

    candidates.sort(key=lambda candidate: (candidate.score, candidate.rider_id))
    winner = candidates[0]

    return RoutingResult(
        assigned=True,
        rider_id=best_rider_id,
        score=round(best_score, 6),
        pickup_dist_km=round(best_pickup_dist, 4),
        delivery_dist_km=round(delivery_dist_km, 4) if delivery_dist_km is not None else None,
        capacity_util_after=round(best_cap_util, 4),
        reason=(
            f"Selected {winner.rider_name} by the lowest deterministic score "
            f"({winner.score:.4f}); {winner.explanation}"
        ),
        rejected=rejected,
        candidates=candidates,
    )
