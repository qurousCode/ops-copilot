"""
Order state machine.

All order state transitions MUST go through apply_order_transition().
This is the only function authorised to change an order's status field.

Rules (from IMPLEMENTATION.md §6):
  UNPLACED   → UNASSIGNED
  UNASSIGNED → ASSIGNED
  ASSIGNED   → IN_TRANSIT | UNASSIGNED | FAILED
  IN_TRANSIT → DELIVERED  | FAILED
  DELIVERED  → (terminal)
  FAILED     → (terminal)

Any other transition raises InvalidTransitionError.
"""
from __future__ import annotations


from app.models.enums import OrderStatus, VALID_ORDER_TRANSITIONS


class InvalidTransitionError(ValueError):
    """Raised when an order state transition is not permitted."""

    def __init__(self, current: OrderStatus, requested: OrderStatus) -> None:
        self.current = current
        self.requested = requested
        super().__init__(
            f"Cannot transition order from {current.value!r} to {requested.value!r}. "
            f"Valid next states: "
            f"{[s.value for s in sorted(VALID_ORDER_TRANSITIONS[current], key=lambda x: x.value)]}"
        )


def is_valid_transition(current: OrderStatus, next_status: OrderStatus) -> bool:
    """Return True iff the transition is permitted."""
    return next_status in VALID_ORDER_TRANSITIONS[current]


def validate_transition(current: OrderStatus, next_status: OrderStatus) -> None:
    """
    Raise InvalidTransitionError if the transition is not permitted.
    Callers should call this BEFORE mutating any ORM object.
    """
    if not is_valid_transition(current, next_status):
        raise InvalidTransitionError(current, next_status)


def apply_order_transition(order, next_status: OrderStatus) -> None:
    """
    Apply a validated state transition to an ORM Order object in-place.

    Does NOT flush/commit; the caller owns the session transaction.
    Raises InvalidTransitionError if the transition is not permitted.
    """
    validate_transition(order.status, next_status)
    order.status = next_status


def assignable_statuses() -> frozenset[OrderStatus]:
    """Return the set of statuses from which an order can be assigned."""
    return frozenset(
        s for s, nexts in VALID_ORDER_TRANSITIONS.items()
        if OrderStatus.ASSIGNED in nexts
    )


def is_order_assignable(order) -> bool:
    """Return True iff the order can currently be assigned to a rider."""
    return order.status in assignable_statuses()


def is_order_active(order) -> bool:
    """Return True iff the order is in an active operational state."""
    return order.status in (OrderStatus.ASSIGNED, OrderStatus.IN_TRANSIT)
