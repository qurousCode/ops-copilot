"""
Rider capacity enforcement.

All capacity checks MUST go through the functions here.
LLMs and route handlers must NEVER bypass these functions.

Invariants enforced:
  - current_load_g >= 0 at all times
  - current_load_g <= capacity_g at all times
  - An assignment that would exceed capacity is REJECTED before any DB write
"""
from __future__ import annotations


class CapacityExceededError(ValueError):
    """Raised when an assignment would exceed a rider's bag capacity."""

    def __init__(
        self,
        rider_id: str,
        rider_name: str,
        current_load_g: int,
        capacity_g: int,
        order_weight_g: int,
    ) -> None:
        self.rider_id = rider_id
        self.rider_name = rider_name
        self.current_load_g = current_load_g
        self.capacity_g = capacity_g
        self.order_weight_g = order_weight_g
        would_be = current_load_g + order_weight_g
        super().__init__(
            f"Rider {rider_name!r} ({rider_id}) cannot accept order of "
            f"{order_weight_g}g. "
            f"Current load: {current_load_g}g / {capacity_g}g. "
            f"Would-be load: {would_be}g (exceeds capacity by {would_be - capacity_g}g)."
        )


class CapacityStateError(ValueError):
    """Raised when the recorded rider load cannot account for an existing order."""


def validate_load_replacement(rider, current_order_weight_g: int, new_order_weight_g: int) -> int:
    """Validate and return the rider load after replacing one active order's weight."""
    if rider.current_load_g < current_order_weight_g:
        raise CapacityStateError(
            f"Rider {rider.name!r} load ({rider.current_load_g}g) is lower than "
            f"the assigned order ({current_order_weight_g}g)."
        )
    retained_load_g = rider.current_load_g - current_order_weight_g
    if retained_load_g + new_order_weight_g > rider.capacity_g:
        raise CapacityExceededError(
            rider_id=rider.id,
            rider_name=rider.name,
            current_load_g=retained_load_g,
            capacity_g=rider.capacity_g,
            order_weight_g=new_order_weight_g,
        )
    return retained_load_g + new_order_weight_g


def remaining_capacity_g(rider) -> int:
    """Return how many grams the rider can still carry."""
    return rider.capacity_g - rider.current_load_g


def can_accept(rider, weight_g: int) -> bool:
    """Return True iff the rider has enough remaining capacity for weight_g."""
    return remaining_capacity_g(rider) >= weight_g


def validate_capacity(rider, weight_g: int) -> None:
    """
    Raise CapacityExceededError if the rider cannot accept weight_g more grams.
    Call this BEFORE modifying any ORM object.
    """
    if not can_accept(rider, weight_g):
        raise CapacityExceededError(
            rider_id=rider.id,
            rider_name=rider.name,
            current_load_g=rider.current_load_g,
            capacity_g=rider.capacity_g,
            order_weight_g=weight_g,
        )


def add_load(rider, weight_g: int) -> None:
    """
    Increase rider's current_load_g after capacity has been validated.
    Caller must have already called validate_capacity() in the same transaction.
    """
    rider.current_load_g += weight_g


def remove_load(rider, weight_g: int) -> None:
    """
    Decrease rider's current_load_g when an order is unassigned/failed/delivered.
    Clamps to 0 to guard against stale data inconsistencies.
    """
    rider.current_load_g = max(0, rider.current_load_g - weight_g)


def recalculate_load(rider, active_orders: list) -> None:
    """
    Recompute rider.current_load_g from the list of active orders.
    Use when recovering from potential inconsistency or after bulk changes.
    active_orders: iterable of Order objects currently ASSIGNED or IN_TRANSIT to this rider.
    """
    rider.current_load_g = sum(o.weight_g for o in active_orders)
