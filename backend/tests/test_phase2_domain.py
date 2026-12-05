"""
Phase 2 tests — domain/core business layer.

All tests use an in-memory SQLite database via SQLAlchemy so they run
without Docker or PostgreSQL.  SQLite lacks native PostgreSQL enum types,
so enums are stored as VARCHAR — the domain logic is identical.

Test matrix covers:
  1.  Valid order state transitions
  2.  Invalid transitions rejected
  3.  Rider capacity respected
  4.  Over-capacity rejected
  5.  Remaining capacity calculated correctly
  6.  Multiple pickup locations supported
  7.  Routing determinism
  8.  Unassigned orders persist
  9.  Audit records created
  10. Seed data loads correctly
  11. Phase 1 /health regression
  12. Edge cases: zero capacity, exact capacity, over-capacity,
      tie-breaking, no feasible rider, invalid transition, duplicate assignment
"""
from __future__ import annotations

import os
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_phase2.db")
os.environ.setdefault("DEMO_MODE", "true")

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

# ── In-memory SQLite engine ───────────────────────────────────────────────────
TEST_DATABASE_URL = "sqlite:///:memory:"

from app.db.session import Base  # noqa: E402
# Import all models so they register on Base
import app.models.domain  # noqa: E402, F401
from app.models.enums import (  # noqa: E402
    OrderStatus,
    RiderStatus,
    Priority,
    ActorType,
)
from app.models.domain import (  # noqa: E402
    Order,
    Rider,
    PickupLocation,
    AuditLog,
)
from app.services.state_machine import (  # noqa: E402
    apply_order_transition,
    is_valid_transition,
    validate_transition,
    InvalidTransitionError,
    is_order_assignable,
)
from app.services.capacity import (  # noqa: E402
    can_accept,
    validate_capacity,
    add_load,
    remove_load,
    remaining_capacity_g,
    CapacityExceededError,
)
from app.services.routing import find_best_rider, _haversine_km  # noqa: E402
from app.services.assignment import assign_order, unassign_order, AssignmentError  # noqa: E402


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def engine():
    eng = create_engine(
        TEST_DATABASE_URL,
        connect_args={"check_same_thread": False},
    )
    # SQLite: enable FK constraints
    @event.listens_for(eng, "connect")
    def set_sqlite_pragma(dbapi_con, _):
        dbapi_con.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    yield eng
    Base.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture()
def db(engine) -> Session:
    """Provide a transactional session that rolls back after each test."""
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection)
    yield session
    session.close()
    transaction.rollback()
    connection.close()


# ── Helpers ───────────────────────────────────────────────────────────────────

def _pickup(db, *, lat=12.97, lng=77.59, name="Store A") -> PickupLocation:
    pl = PickupLocation(
        name=name,
        address=f"[DEMO] {name} Address",
        lat=lat,
        lng=lng,
    )
    db.add(pl)
    db.flush()
    return pl


def _rider(
    db,
    *,
    capacity_g=10_000,
    load_g=0,
    status=RiderStatus.AVAILABLE,
    lat=12.97,
    lng=77.59,
    name="Rider X",
) -> Rider:
    r = Rider(
        name=name,
        capacity_g=capacity_g,
        current_load_g=load_g,
        status=status,
        lat=lat,
        lng=lng,
    )
    db.add(r)
    db.flush()
    return r


def _order(
    db,
    pickup: PickupLocation,
    *,
    weight_g=1_000,
    status=OrderStatus.UNASSIGNED,
    priority=Priority.NORMAL,
    lat=12.96,
    lng=77.57,
) -> Order:
    o = Order(
        pickup_location_id=pickup.id,
        raw_address="[DEMO] 10 Test Lane",
        weight_g=weight_g,
        status=status,
        priority=priority,
        latitude=lat,
        longitude=lng,
    )
    db.add(o)
    db.flush()
    return o


# ══════════════════════════════════════════════════════════════════════════════
# 1. Order state machine — valid transitions
# ══════════════════════════════════════════════════════════════════════════════

class TestStateMachineValidTransitions:
    def test_unplaced_to_unassigned(self, db):
        pl = _pickup(db)
        o = _order(db, pl, status=OrderStatus.UNPLACED)
        apply_order_transition(o, OrderStatus.UNASSIGNED)
        assert o.status == OrderStatus.UNASSIGNED

    def test_unassigned_to_assigned(self, db):
        pl = _pickup(db)
        o = _order(db, pl, status=OrderStatus.UNASSIGNED)
        apply_order_transition(o, OrderStatus.ASSIGNED)
        assert o.status == OrderStatus.ASSIGNED

    def test_assigned_to_in_transit(self, db):
        pl = _pickup(db)
        o = _order(db, pl, status=OrderStatus.ASSIGNED)
        apply_order_transition(o, OrderStatus.IN_TRANSIT)
        assert o.status == OrderStatus.IN_TRANSIT

    def test_in_transit_to_delivered(self, db):
        pl = _pickup(db)
        o = _order(db, pl, status=OrderStatus.IN_TRANSIT)
        apply_order_transition(o, OrderStatus.DELIVERED)
        assert o.status == OrderStatus.DELIVERED

    def test_in_transit_to_failed(self, db):
        pl = _pickup(db)
        o = _order(db, pl, status=OrderStatus.IN_TRANSIT)
        apply_order_transition(o, OrderStatus.FAILED)
        assert o.status == OrderStatus.FAILED

    def test_assigned_to_unassigned(self, db):
        """Reassignment path: assigned → unassigned."""
        pl = _pickup(db)
        o = _order(db, pl, status=OrderStatus.ASSIGNED)
        apply_order_transition(o, OrderStatus.UNASSIGNED)
        assert o.status == OrderStatus.UNASSIGNED

    def test_assigned_to_failed(self, db):
        pl = _pickup(db)
        o = _order(db, pl, status=OrderStatus.ASSIGNED)
        apply_order_transition(o, OrderStatus.FAILED)
        assert o.status == OrderStatus.FAILED


# ══════════════════════════════════════════════════════════════════════════════
# 2. Order state machine — invalid transitions rejected
# ══════════════════════════════════════════════════════════════════════════════

class TestStateMachineInvalidTransitions:
    @pytest.mark.parametrize("current,attempted", [
        (OrderStatus.UNASSIGNED, OrderStatus.IN_TRANSIT),
        (OrderStatus.UNASSIGNED, OrderStatus.DELIVERED),
        (OrderStatus.UNASSIGNED, OrderStatus.FAILED),
        (OrderStatus.ASSIGNED, OrderStatus.UNPLACED),
        (OrderStatus.IN_TRANSIT, OrderStatus.UNASSIGNED),
        (OrderStatus.IN_TRANSIT, OrderStatus.ASSIGNED),
        (OrderStatus.DELIVERED, OrderStatus.ASSIGNED),
        (OrderStatus.DELIVERED, OrderStatus.FAILED),
        (OrderStatus.DELIVERED, OrderStatus.UNASSIGNED),
        (OrderStatus.FAILED, OrderStatus.ASSIGNED),
        (OrderStatus.FAILED, OrderStatus.DELIVERED),
        (OrderStatus.FAILED, OrderStatus.UNASSIGNED),
    ])
    def test_invalid_transition_raises(self, db, current, attempted):
        pl = _pickup(db)
        o = _order(db, pl, status=current)
        with pytest.raises(InvalidTransitionError):
            apply_order_transition(o, attempted)

    def test_terminal_delivered_stays_terminal(self):
        for s in OrderStatus:
            if s != OrderStatus.DELIVERED:
                assert not is_valid_transition(OrderStatus.DELIVERED, s)

    def test_terminal_failed_stays_terminal(self, db):
        for s in OrderStatus:
            if s != OrderStatus.FAILED:
                assert not is_valid_transition(OrderStatus.FAILED, s)

    def test_error_message_contains_current_and_attempted(self, db):
        with pytest.raises(InvalidTransitionError) as exc_info:
            validate_transition(OrderStatus.DELIVERED, OrderStatus.ASSIGNED)
        msg = str(exc_info.value)
        assert "DELIVERED" in msg
        assert "ASSIGNED" in msg


# ══════════════════════════════════════════════════════════════════════════════
# 3 & 4. Capacity enforcement
# ══════════════════════════════════════════════════════════════════════════════

class TestCapacityEnforcement:
    def test_can_accept_within_capacity(self, db):
        r = _rider(db, capacity_g=5_000, load_g=2_000)
        assert can_accept(r, 3_000) is True

    def test_can_accept_exact_capacity(self, db):
        """Exact fit — must succeed (zero remaining after)."""
        r = _rider(db, capacity_g=5_000, load_g=2_000)
        assert can_accept(r, 3_000) is True

    def test_cannot_accept_over_capacity(self, db):
        r = _rider(db, capacity_g=5_000, load_g=3_000)
        assert can_accept(r, 2_001) is False

    def test_validate_capacity_raises_when_exceeded(self, db):
        r = _rider(db, capacity_g=5_000, load_g=5_000)
        with pytest.raises(CapacityExceededError):
            validate_capacity(r, 1)

    def test_validate_capacity_raises_zero_remaining(self, db):
        """Zero remaining capacity — even 1g must fail."""
        r = _rider(db, capacity_g=1_000, load_g=1_000)
        with pytest.raises(CapacityExceededError):
            validate_capacity(r, 1)

    def test_add_load_updates_correctly(self, db):
        r = _rider(db, capacity_g=10_000, load_g=0)
        add_load(r, 3_000)
        assert r.current_load_g == 3_000

    def test_remove_load_updates_correctly(self, db):
        r = _rider(db, capacity_g=10_000, load_g=5_000)
        remove_load(r, 2_000)
        assert r.current_load_g == 3_000

    def test_remove_load_clamps_to_zero(self, db):
        """remove_load must never go below 0 (guard against stale data)."""
        r = _rider(db, capacity_g=10_000, load_g=0)
        remove_load(r, 99_999)
        assert r.current_load_g == 0

    def test_remaining_capacity_correct(self, db):
        r = _rider(db, capacity_g=8_000, load_g=3_000)
        assert remaining_capacity_g(r) == 5_000


# ══════════════════════════════════════════════════════════════════════════════
# 5. Remaining capacity calculated correctly after assignment
# ══════════════════════════════════════════════════════════════════════════════

class TestCapacityAfterAssignment:
    def test_capacity_decrements_after_assign(self, db):
        pl = _pickup(db)
        r = _rider(db, capacity_g=10_000, load_g=0)
        o = _order(db, pl, weight_g=4_000)
        assign_order(db, o, r)
        assert r.current_load_g == 4_000

    def test_capacity_restores_after_unassign(self, db):
        pl = _pickup(db)
        r = _rider(db, capacity_g=10_000, load_g=0)
        o = _order(db, pl, weight_g=4_000)
        assign_order(db, o, r)
        assert r.current_load_g == 4_000
        unassign_order(db, o, reason="test unassign")
        assert r.current_load_g == 0

    def test_exact_capacity_assignment_succeeds(self, db):
        pl = _pickup(db)
        r = _rider(db, capacity_g=5_000, load_g=2_000)
        o = _order(db, pl, weight_g=3_000)
        assign_order(db, o, r)
        assert r.current_load_g == 5_000
        assert remaining_capacity_g(r) == 0

    def test_over_capacity_assignment_rejected(self, db):
        pl = _pickup(db)
        r = _rider(db, capacity_g=5_000, load_g=4_000)
        o = _order(db, pl, weight_g=1_001)
        with pytest.raises(CapacityExceededError):
            assign_order(db, o, r)
        # Load must be unchanged after rejection
        assert r.current_load_g == 4_000
        # Order must still be UNASSIGNED (not lost)
        assert o.status == OrderStatus.UNASSIGNED

    def test_order_not_lost_after_capacity_failure(self, db):
        """Order still exists in DB after a failed assignment attempt."""
        pl = _pickup(db)
        r = _rider(db, capacity_g=1_000, load_g=1_000)
        o = _order(db, pl, weight_g=500)
        with pytest.raises(CapacityExceededError):
            assign_order(db, o, r)
        # Order still in session with original status
        assert o.status == OrderStatus.UNASSIGNED
        assert o.id is not None


# ══════════════════════════════════════════════════════════════════════════════
# 6. Multiple pickup locations
# ══════════════════════════════════════════════════════════════════════════════

class TestMultiplePickupLocations:
    def test_orders_from_different_pickups_coexist(self, db):
        pl_a = _pickup(db, lat=12.97, lng=77.59, name="Store A")
        pl_b = _pickup(db, lat=12.93, lng=77.62, name="Depot B")
        r = _rider(db, capacity_g=10_000)
        o1 = _order(db, pl_a, weight_g=2_000)
        o2 = _order(db, pl_b, weight_g=3_000)
        assign_order(db, o1, r)
        assign_order(db, o2, r)
        assert r.current_load_g == 5_000

    def test_routing_uses_pickup_location_coordinates(self, db):
        """Rider near pickup_b should win when order is at pickup_b."""
        pl_b = _pickup(db, lat=12.93, lng=77.62, name="Depot B")
        rider_near_a = _rider(db, lat=12.97, lng=77.59, name="Rider Near A")
        rider_near_b = _rider(db, lat=12.93, lng=77.62, name="Rider Near B")
        o = _order(db, pl_b, weight_g=1_000)  # order at pickup B

        from app.core.config import get_settings
        result = find_best_rider(o, pl_b, [rider_near_a, rider_near_b], settings=get_settings())
        assert result.assigned
        assert result.rider_id == rider_near_b.id

    def test_routing_score_pickup_distance_matters(self, db):
        """Closer rider to pickup should have lower pickup_dist."""
        pl = _pickup(db, lat=12.97, lng=77.59, name="Store A")
        close_rider = _rider(db, lat=12.97, lng=77.59, name="Close Rider")   # same coords as pickup
        far_rider   = _rider(db, lat=13.50, lng=78.00, name="Far Rider")
        o = _order(db, pl, weight_g=500)

        from app.core.config import get_settings
        result = find_best_rider(o, pl, [close_rider, far_rider], settings=get_settings())
        assert result.assigned
        assert result.rider_id == close_rider.id
        assert result.pickup_dist_km < 1.0  # near zero


# ══════════════════════════════════════════════════════════════════════════════
# 7. Routing determinism
# ══════════════════════════════════════════════════════════════════════════════

class TestRoutingDeterminism:
    def test_same_inputs_same_result(self, db):
        pl = _pickup(db)
        r1 = _rider(db, name="Rider A", lat=12.97, lng=77.59)
        r2 = _rider(db, name="Rider B", lat=12.98, lng=77.60)
        o = _order(db, pl, weight_g=1_000)

        from app.core.config import get_settings
        s = get_settings()
        result1 = find_best_rider(o, pl, [r1, r2], settings=s)
        result2 = find_best_rider(o, pl, [r1, r2], settings=s)
        assert result1.rider_id == result2.rider_id
        assert result1.score == result2.score

    def test_order_of_riders_does_not_change_winner(self, db):
        """Determinism: list order must not affect result."""
        pl = _pickup(db)
        r1 = _rider(db, name="Rider A", lat=12.97, lng=77.59)
        r2 = _rider(db, name="Rider B", lat=12.98, lng=77.60)
        o = _order(db, pl, weight_g=1_000)

        from app.core.config import get_settings
        s = get_settings()
        result_fwd = find_best_rider(o, pl, [r1, r2], settings=s)
        result_rev = find_best_rider(o, pl, [r2, r1], settings=s)
        assert result_fwd.rider_id == result_rev.rider_id

    def test_tiebreak_uses_rider_id_lexicographic(self, db):
        """When two riders have identical scores, lower ID wins."""
        pl = _pickup(db, lat=0.0, lng=0.0)
        # Place both riders at exactly the same coords as pickup
        r_aaa = Rider(id="aaa00000-0000-0000-0000-000000000001",
                      name="Rider AAA", capacity_g=10_000, current_load_g=0,
                      status=RiderStatus.AVAILABLE, lat=0.0, lng=0.0)
        r_zzz = Rider(id="zzz00000-0000-0000-0000-000000000001",
                      name="Rider ZZZ", capacity_g=10_000, current_load_g=0,
                      status=RiderStatus.AVAILABLE, lat=0.0, lng=0.0)
        db.add_all([r_aaa, r_zzz])
        db.flush()
        o = _order(db, pl, weight_g=1_000)

        from app.core.config import get_settings
        result = find_best_rider(o, pl, [r_aaa, r_zzz], settings=get_settings())
        assert result.rider_id == "aaa00000-0000-0000-0000-000000000001"

    def test_no_feasible_rider_returns_unassigned_result(self, db):
        pl = _pickup(db)
        full_rider = _rider(db, capacity_g=1_000, load_g=1_000)  # zero remaining
        o = _order(db, pl, weight_g=500)

        from app.core.config import get_settings
        result = find_best_rider(o, pl, [full_rider], settings=get_settings())
        assert result.assigned is False
        assert result.rider_id is None
        assert result.score is None

    def test_no_riders_returns_unassigned_result(self, db):
        pl = _pickup(db)
        o = _order(db, pl, weight_g=500)
        from app.core.config import get_settings
        result = find_best_rider(o, pl, [], settings=get_settings())
        assert result.assigned is False

    def test_broken_rider_excluded(self, db):
        pl = _pickup(db)
        broken = _rider(db, status=RiderStatus.BROKEN, capacity_g=10_000, load_g=0)
        o = _order(db, pl, weight_g=500)
        from app.core.config import get_settings
        result = find_best_rider(o, pl, [broken], settings=get_settings())
        assert result.assigned is False
        assert any("BROKEN" in r[1] for r in result.rejected)

    def test_offline_rider_excluded(self, db):
        pl = _pickup(db)
        offline = _rider(db, status=RiderStatus.OFFLINE, capacity_g=10_000, load_g=0)
        o = _order(db, pl, weight_g=500)
        from app.core.config import get_settings
        result = find_best_rider(o, pl, [offline], settings=get_settings())
        assert result.assigned is False

    def test_priority_high_bonus_reduces_score(self, db):
        """HIGH priority order should be preferred for the closer rider even more."""
        pl = _pickup(db, lat=0.0, lng=0.0)
        r = _rider(db, lat=0.0, lng=0.0, capacity_g=10_000)
        normal_order = _order(db, pl, weight_g=1_000, priority=Priority.NORMAL)
        high_order   = _order(db, pl, weight_g=1_000, priority=Priority.HIGH)
        from app.core.config import get_settings
        s = get_settings()
        r_normal = find_best_rider(normal_order, pl, [r], settings=s)
        r_high   = find_best_rider(high_order, pl, [r], settings=s)
        # High priority reduces the score (bonus subtracted)
        assert r_high.score < r_normal.score

    def test_haversine_zero_distance(self):
        """Same point → 0 km."""
        assert _haversine_km(0.0, 0.0, 0.0, 0.0) == 0.0

    def test_haversine_known_distance(self):
        """Bangalore city center to about 1km north."""
        dist = _haversine_km(12.9716, 77.5946, 12.9806, 77.5946)
        assert 0.9 < dist < 1.1


# ══════════════════════════════════════════════════════════════════════════════
# 8. Unassigned orders persist — no order loss invariant
# ══════════════════════════════════════════════════════════════════════════════

class TestOrderPersistence:
    def test_unassigned_order_visible_after_failed_assignment(self, db):
        pl = _pickup(db)
        full_rider = _rider(db, capacity_g=100, load_g=100)
        o = _order(db, pl, weight_g=500)
        with pytest.raises(CapacityExceededError):
            assign_order(db, o, full_rider)
        # Order must still be in UNASSIGNED state, not deleted
        assert o.id is not None
        assert o.status == OrderStatus.UNASSIGNED

    def test_order_count_unchanged_after_failed_transition(self, db):
        pl = _pickup(db)
        o = _order(db, pl)
        initial_id = o.id
        with pytest.raises(InvalidTransitionError):
            apply_order_transition(o, OrderStatus.DELIVERED)
        assert o.id == initial_id
        assert o.status == OrderStatus.UNASSIGNED

    def test_unassigned_order_not_deleted_by_auto_assign(self, db):
        """Auto-assign with no feasible rider must leave order as UNASSIGNED."""
        pl = _pickup(db)
        full_rider = _rider(db, capacity_g=100, load_g=100)
        o = _order(db, pl, weight_g=500)
        from app.services.assignment import auto_assign_order
        result = auto_assign_order(db, o, pl, [full_rider])
        assert result.assigned is False
        assert o.status == OrderStatus.UNASSIGNED

    def test_delivered_order_still_queryable(self, db):
        pl = _pickup(db)
        o = _order(db, pl, status=OrderStatus.DELIVERED)
        queried = db.query(Order).filter_by(id=o.id).first()
        assert queried is not None
        assert queried.status == OrderStatus.DELIVERED

    def test_failed_order_still_queryable(self, db):
        pl = _pickup(db)
        o = _order(db, pl, status=OrderStatus.FAILED)
        queried = db.query(Order).filter_by(id=o.id).first()
        assert queried is not None
        assert queried.status == OrderStatus.FAILED


# ══════════════════════════════════════════════════════════════════════════════
# 9. Audit records created for required mutations
# ══════════════════════════════════════════════════════════════════════════════

class TestAuditRecords:
    def test_assign_order_creates_audit_log(self, db):
        pl = _pickup(db)
        r = _rider(db)
        o = _order(db, pl)
        before = db.query(AuditLog).count()
        assign_order(db, o, r)
        after = db.query(AuditLog).count()
        assert after > before

    def test_audit_log_has_correct_action(self, db):
        pl = _pickup(db)
        r = _rider(db)
        o = _order(db, pl)
        assign_order(db, o, r)
        entry = (
            db.query(AuditLog)
            .filter_by(entity_id=o.id, action="order.assigned")
            .first()
        )
        assert entry is not None
        assert entry.entity_type == "order"
        assert entry.actor_type == ActorType.SYSTEM

    def test_unassign_creates_audit_log(self, db):
        pl = _pickup(db)
        r = _rider(db)
        o = _order(db, pl)
        assign_order(db, o, r)
        unassign_order(db, o, reason="disruption")
        entry = (
            db.query(AuditLog)
            .filter_by(entity_id=o.id, action="order.unassigned")
            .first()
        )
        assert entry is not None

    def test_audit_log_details_contain_rider_id(self, db):
        pl = _pickup(db)
        r = _rider(db)
        o = _order(db, pl)
        assign_order(db, o, r)
        entry = (
            db.query(AuditLog)
            .filter_by(entity_id=o.id, action="order.assigned")
            .first()
        )
        assert entry.details["rider_id"] == r.id

    def test_manual_audit_log_functions(self, db):
        from app.services import audit
        pl = _pickup(db)
        r = _rider(db)
        o = _order(db, pl)
        audit.log_order_created(db, o)
        audit.log_rider_created(db, r)
        db.flush()
        assert db.query(AuditLog).filter_by(action="order.created").count() >= 1
        assert db.query(AuditLog).filter_by(action="rider.created").count() >= 1


# ══════════════════════════════════════════════════════════════════════════════
# 10. Seed data loads correctly
# ══════════════════════════════════════════════════════════════════════════════

class TestSeedData:
    def test_seed_loads_without_error(self, db):
        from app.db.seed import load_seed_data
        result = load_seed_data(db, skip_if_exists=False)
        assert result.get("skipped") is not True
        assert result["pickup_locations"] == 3
        assert result["riders"] == 4
        assert result["orders"] == 24

    def test_seed_skip_if_exists(self, db):
        from app.db.seed import load_seed_data
        load_seed_data(db, skip_if_exists=False)
        db.flush()
        result2 = load_seed_data(db, skip_if_exists=True)
        assert result2.get("skipped") is True

    def test_seed_multiple_pickup_locations(self, db):
        from app.db.seed import load_seed_data
        load_seed_data(db, skip_if_exists=False)
        db.flush()
        count = db.query(PickupLocation).count()
        assert count >= 3

    def test_seed_all_order_statuses_present(self, db):
        from app.db.seed import load_seed_data
        load_seed_data(db, skip_if_exists=False)
        db.flush()
        statuses = {o.status for o in db.query(Order).all()}
        assert OrderStatus.ASSIGNED in statuses
        assert OrderStatus.IN_TRANSIT in statuses
        assert OrderStatus.UNASSIGNED in statuses
        assert OrderStatus.DELIVERED in statuses
        assert OrderStatus.FAILED in statuses

    def test_seed_riders_have_correct_loads(self, db):
        from app.db.seed import load_seed_data, RIDER_IDS
        load_seed_data(db, skip_if_exists=False)
        db.flush()
        derek = db.get(Rider, RIDER_IDS["rider_derek"])
        assert derek is not None
        # Derek is full
        assert derek.current_load_g == derek.capacity_g

    def test_seed_unassigned_impossible_order_exists(self, db):
        from app.db.seed import load_seed_data, ORDER_IDS
        load_seed_data(db, skip_if_exists=False)
        db.flush()
        heavy = db.get(Order, ORDER_IDS["order_06"])
        assert heavy is not None
        assert heavy.status == OrderStatus.UNASSIGNED
        assert heavy.weight_g > 100_000  # impossibly heavy


# ══════════════════════════════════════════════════════════════════════════════
# 11. Edge cases
# ══════════════════════════════════════════════════════════════════════════════

class TestEdgeCases:
    def test_already_assigned_order_cannot_be_reassigned_directly(self, db):
        pl = _pickup(db)
        r1 = _rider(db, name="Rider 1")
        r2 = _rider(db, name="Rider 2")
        o = _order(db, pl)
        assign_order(db, o, r1)
        # Order is now ASSIGNED — cannot assign again without unassigning first
        with pytest.raises(AssignmentError):
            assign_order(db, o, r2)

    def test_unassign_non_assigned_order_raises(self, db):
        pl = _pickup(db)
        o = _order(db, pl, status=OrderStatus.UNASSIGNED)
        with pytest.raises(AssignmentError):
            unassign_order(db, o, reason="test")

    def test_reassignment_flow_preserves_order(self, db):
        """assign → unassign → assign to different rider — order never lost."""
        pl = _pickup(db)
        r1 = _rider(db, name="Rider 1", capacity_g=5_000)
        r2 = _rider(db, name="Rider 2", capacity_g=5_000)
        o = _order(db, pl, weight_g=2_000)
        original_id = o.id

        assign_order(db, o, r1)
        assert r1.current_load_g == 2_000

        unassign_order(db, o, reason="disruption")
        assert r1.current_load_g == 0
        assert o.status == OrderStatus.UNASSIGNED

        assign_order(db, o, r2)
        assert r2.current_load_g == 2_000
        assert o.id == original_id  # same order

    def test_multiple_orders_capacity_accumulates(self, db):
        pl = _pickup(db)
        r = _rider(db, capacity_g=10_000)
        orders = [_order(db, pl, weight_g=2_000) for _ in range(4)]
        for o in orders:
            assign_order(db, o, r)
        assert r.current_load_g == 8_000

        # 5th order of 2001g should fail
        o_heavy = _order(db, pl, weight_g=2_001)
        with pytest.raises(CapacityExceededError):
            assign_order(db, o_heavy, r)
        assert r.current_load_g == 8_000

    def test_routing_result_has_rejection_details(self, db):
        pl = _pickup(db)
        full = _rider(db, capacity_g=1_000, load_g=1_000)
        broken = _rider(db, capacity_g=5_000, status=RiderStatus.BROKEN)
        o = _order(db, pl, weight_g=500)
        from app.core.config import get_settings
        result = find_best_rider(o, pl, [full, broken], settings=get_settings())
        assert result.assigned is False
        assert len(result.rejected) == 2

    def test_routing_result_has_explainable_reason(self, db):
        pl = _pickup(db)
        r = _rider(db, capacity_g=5_000)
        o = _order(db, pl, weight_g=1_000)
        from app.core.config import get_settings
        result = find_best_rider(o, pl, [r], settings=get_settings())
        assert result.assigned is True
        assert "score" in result.reason.lower()

    def test_is_order_assignable_returns_false_for_delivered(self, db):
        pl = _pickup(db)
        o = _order(db, pl, status=OrderStatus.DELIVERED)
        assert is_order_assignable(o) is False

    def test_is_order_assignable_returns_true_for_unassigned(self, db):
        pl = _pickup(db)
        o = _order(db, pl, status=OrderStatus.UNASSIGNED)
        assert is_order_assignable(o) is True


# ══════════════════════════════════════════════════════════════════════════════
# 11. Phase 1 /health regression
# ══════════════════════════════════════════════════════════════════════════════

class TestHealthRegression:
    def setup_method(self):
        import app.main as mod
        self._original = mod.check_db_connection
        mod.check_db_connection = lambda: "ok"
        from app.main import app
        from fastapi.testclient import TestClient
        self.client = TestClient(app)

    def teardown_method(self):
        import app.main as mod
        mod.check_db_connection = self._original

    def test_health_still_200(self):
        r = self.client.get("/health")
        assert r.status_code == 200

    def test_health_has_required_keys(self):
        body = self.client.get("/health").json()
        for key in ("status", "database", "ocr", "llm", "demo_mode"):
            assert key in body

    def test_health_status_ok(self):
        assert self.client.get("/health").json()["status"] == "ok"

    def test_health_demo_mode_bool(self):
        assert isinstance(self.client.get("/health").json()["demo_mode"], bool)

    def test_health_still_200_when_db_degraded(self):
        import app.main as mod
        mod.check_db_connection = lambda: "error: refused"
        r = self.client.get("/health")
        assert r.status_code == 200
        assert "error" in r.json()["database"]
        mod.check_db_connection = lambda: "ok"
