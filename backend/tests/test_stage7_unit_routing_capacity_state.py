"""
Stage 7 — Unit Tests: Routing, Haversine, Capacity, State Machine.
Phase 1A, 1B, 1C of the Stage 7 acceptance criteria.
"""
from __future__ import annotations

import pytest

from app.models.enums import OrderStatus, RiderStatus


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 1A — ROUTING UNIT TESTS
# ══════════════════════════════════════════════════════════════════════════════

class TestRoutingUnit:
    """Deterministic routing score, Haversine, tie-breaking, exclusions, capacity."""

    def setup_method(self):
        from app.services.routing import _haversine_km, find_best_rider
        from app.core.config import get_settings
        self.haversine = _haversine_km
        self.find_best = find_best_rider
        self.settings = get_settings()

    def _pl(self, lat=0.0, lng=0.0):
        from app.models.domain import PickupLocation
        return PickupLocation(name="P", address="A", lat=lat, lng=lng)

    def _rider(self, name="R", cap=10_000, load=0, status=RiderStatus.AVAILABLE, lat=0.0, lng=0.0, rid=None):
        from app.models.domain import Rider
        r = Rider(name=name, capacity_g=cap, current_load_g=load, status=status, lat=lat, lng=lng)
        r.id = rid or name
        return r

    def _order(self, weight=500, lat=None, lng=None):
        from app.models.domain import Order
        from app.models.enums import Priority
        return Order(pickup_location_id="x", weight_g=weight, status=OrderStatus.UNASSIGNED,
                     priority=Priority.NORMAL, latitude=lat, longitude=lng)

    def test_haversine_same_point_is_zero(self):
        assert self.haversine(0.0, 0.0, 0.0, 0.0) == 0.0

    def test_haversine_equator_90deg_is_quarter_circumference(self):
        dist = self.haversine(0.0, 0.0, 0.0, 90.0)
        assert 9_900 < dist < 10_100

    def test_haversine_bangalore_north_1km(self):
        dist = self.haversine(12.9716, 77.5946, 12.9806, 77.5946)
        assert 0.9 < dist < 1.1

    def test_haversine_symmetric(self):
        d1 = self.haversine(12.0, 77.0, 13.0, 78.0)
        d2 = self.haversine(13.0, 78.0, 12.0, 77.0)
        assert abs(d1 - d2) < 1e-6

    def test_routing_determinism_same_inputs(self):
        pl = self._pl()
        r1 = self._rider("R1", rid="r1", lat=0.01, lng=0.01)
        r2 = self._rider("R2", rid="r2", lat=0.02, lng=0.02)
        o = self._order(lat=0.015, lng=0.015)
        res1 = self.find_best(o, pl, [r1, r2], settings=self.settings)
        res2 = self.find_best(o, pl, [r1, r2], settings=self.settings)
        assert res1.rider_id == res2.rider_id
        assert res1.score == res2.score

    def test_routing_list_order_does_not_change_winner(self):
        pl = self._pl()
        r1 = self._rider("Near", rid="aaa", lat=0.001, lng=0.001)
        r2 = self._rider("Far", rid="zzz", lat=1.0, lng=1.0)
        o = self._order()
        res_fwd = self.find_best(o, pl, [r1, r2], settings=self.settings)
        res_rev = self.find_best(o, pl, [r2, r1], settings=self.settings)
        assert res_fwd.rider_id == res_rev.rider_id

    def test_routing_tiebreak_lower_id_wins(self):
        pl = self._pl()
        r_a = self._rider("A", rid="aaa-rider")
        r_z = self._rider("Z", rid="zzz-rider")
        o = self._order()
        result = self.find_best(o, pl, [r_z, r_a], settings=self.settings)
        assert result.rider_id == "aaa-rider"

    def test_broken_rider_excluded(self):
        pl = self._pl()
        r = self._rider("Broken", status=RiderStatus.BROKEN, rid="broken-r")
        o = self._order()
        result = self.find_best(o, pl, [r], settings=self.settings)
        assert result.assigned is False
        assert any("BROKEN" in reason for _, reason in result.rejected)

    def test_offline_rider_excluded(self):
        pl = self._pl()
        r = self._rider("Offline", status=RiderStatus.OFFLINE, rid="offline-r")
        o = self._order()
        result = self.find_best(o, pl, [r], settings=self.settings)
        assert result.assigned is False

    def test_capacity_constrained_rider_excluded(self):
        pl = self._pl()
        r = self._rider("Full", cap=1_000, load=1_000, status=RiderStatus.BUSY, rid="full-r")
        o = self._order(weight=1)
        result = self.find_best(o, pl, [r], settings=self.settings)
        assert result.assigned is False
        assert any("capacity" in reason for _, reason in result.rejected)

    def test_no_riders_returns_unassigned(self):
        pl = self._pl()
        o = self._order()
        result = self.find_best(o, pl, [], settings=self.settings)
        assert result.assigned is False
        assert result.rider_id is None

    def test_closest_rider_wins(self):
        pl = self._pl(lat=0.0, lng=0.0)
        close = self._rider("Close", rid="close", lat=0.001, lng=0.001)
        far = self._rider("Far", rid="far", lat=1.0, lng=1.0)
        o = self._order()
        result = self.find_best(o, pl, [close, far], settings=self.settings)
        assert result.rider_id == "close"

    def test_high_priority_bonus_reduces_score(self):
        from app.models.domain import Order
        from app.models.enums import Priority
        pl = self._pl()
        r = self._rider("R1", rid="r1")
        normal_o = Order(pickup_location_id="x", weight_g=500, status=OrderStatus.UNASSIGNED,
                         priority=Priority.NORMAL, latitude=0.0, longitude=0.0)
        high_o = Order(pickup_location_id="x", weight_g=500, status=OrderStatus.UNASSIGNED,
                       priority=Priority.HIGH, latitude=0.0, longitude=0.0)
        r_normal = self.find_best(normal_o, pl, [r], settings=self.settings)
        r_high = self.find_best(high_o, pl, [r], settings=self.settings)
        assert r_high.score < r_normal.score

    def test_active_workload_is_scored_and_priority_favors_proximity(self):
        from app.models.enums import Priority

        pl = self._pl()
        near = self._rider("Near, busy", rid="near", lat=0.009, lng=0.0)
        far = self._rider("Far, free", rid="far", lat=0.01125, lng=0.0)
        normal = self._order(lat=0.0, lng=0.0)
        normal.priority = Priority.NORMAL
        normal_result = self.find_best(
            normal, pl, [near, far], settings=self.settings,
            active_workloads={"near": 2, "far": 0},
        )
        assert normal_result.rider_id == "far"
        assert {candidate.active_order_count for candidate in normal_result.candidates} == {0, 2}

        high = self._order(lat=0.0, lng=0.0)
        high.priority = Priority.HIGH
        high_result = self.find_best(
            high, pl, [near, far], settings=self.settings,
            active_workloads={"near": 2, "far": 0},
        )
        assert high_result.rider_id == "near"
        assert high_result.candidates[0].pickup_dist_km < high_result.candidates[1].pickup_dist_km


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 1B — CAPACITY UNIT TESTS
# ══════════════════════════════════════════════════════════════════════════════

class TestCapacityUnit:
    """Exact capacity, over-capacity, add/remove, reassignment accounting."""

    def _rider(self, cap, load):
        from app.models.domain import Rider
        r = Rider(name="T", capacity_g=cap, current_load_g=load,
                  status=RiderStatus.AVAILABLE, lat=0.0, lng=0.0)
        r.id = "test-r"
        return r

    def test_exact_capacity_accepted(self):
        from app.services.capacity import can_accept
        r = self._rider(5_000, 2_000)
        assert can_accept(r, 3_000) is True

    def test_one_gram_over_rejected(self):
        from app.services.capacity import can_accept
        r = self._rider(5_000, 3_000)
        assert can_accept(r, 2_001) is False

    def test_add_load_correct(self):
        from app.services.capacity import add_load
        r = self._rider(10_000, 0)
        add_load(r, 3_500)
        assert r.current_load_g == 3_500

    def test_remove_load_correct(self):
        from app.services.capacity import remove_load
        r = self._rider(10_000, 5_000)
        remove_load(r, 2_000)
        assert r.current_load_g == 3_000

    def test_remove_load_clamps_to_zero(self):
        from app.services.capacity import remove_load
        r = self._rider(10_000, 100)
        remove_load(r, 9_999)
        assert r.current_load_g == 0

    def test_remaining_capacity_calculation(self):
        from app.services.capacity import remaining_capacity_g
        r = self._rider(8_000, 3_000)
        assert remaining_capacity_g(r) == 5_000

    def test_validate_capacity_raises_on_exceeded(self):
        from app.services.capacity import validate_capacity, CapacityExceededError
        r = self._rider(1_000, 1_000)
        with pytest.raises(CapacityExceededError):
            validate_capacity(r, 1)

    def test_multi_order_aggregate_capacity(self):
        from app.services.capacity import add_load, can_accept
        r = self._rider(10_000, 0)
        for _ in range(4):
            add_load(r, 2_000)
        assert r.current_load_g == 8_000
        assert can_accept(r, 2_001) is False
        assert can_accept(r, 2_000) is True

    def test_reassignment_accounting(self):
        from app.services.capacity import add_load, remove_load
        r_source = self._rider(10_000, 5_000)
        r_target = self._rider(10_000, 0)
        r_source.id, r_target.id = "src", "tgt"
        remove_load(r_source, 2_000)
        add_load(r_target, 2_000)
        assert r_source.current_load_g == 3_000
        assert r_target.current_load_g == 2_000

    def test_recalculate_load(self):
        from app.services.capacity import recalculate_load
        from app.models.domain import Order
        from app.models.enums import Priority
        r = self._rider(10_000, 9_999)  # wrong load
        orders = [
            Order(pickup_location_id="x", weight_g=2_000, status=OrderStatus.ASSIGNED, priority=Priority.NORMAL),
            Order(pickup_location_id="x", weight_g=3_000, status=OrderStatus.ASSIGNED, priority=Priority.NORMAL),
        ]
        recalculate_load(r, orders)
        assert r.current_load_g == 5_000


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 1C — STATE MACHINE UNIT TESTS
# ══════════════════════════════════════════════════════════════════════════════

class TestStateMachineUnit:
    """All valid transitions, invalid transitions, terminal states."""

    def test_all_valid_transitions_pass(self):
        from app.models.enums import VALID_ORDER_TRANSITIONS
        from app.services.state_machine import validate_transition
        for current, nexts in VALID_ORDER_TRANSITIONS.items():
            for nxt in nexts:
                validate_transition(current, nxt)  # must not raise

    def test_delivered_is_terminal(self):
        from app.services.state_machine import is_valid_transition
        for s in OrderStatus:
            if s != OrderStatus.DELIVERED:
                assert not is_valid_transition(OrderStatus.DELIVERED, s)

    def test_failed_is_terminal(self):
        from app.services.state_machine import is_valid_transition
        for s in OrderStatus:
            if s != OrderStatus.FAILED:
                assert not is_valid_transition(OrderStatus.FAILED, s)

    def test_unplaced_only_to_unassigned(self):
        from app.models.enums import VALID_ORDER_TRANSITIONS
        assert VALID_ORDER_TRANSITIONS[OrderStatus.UNPLACED] == frozenset({OrderStatus.UNASSIGNED})

    def test_invalid_transition_raises_with_context(self):
        from app.services.state_machine import InvalidTransitionError, validate_transition
        with pytest.raises(InvalidTransitionError) as exc_info:
            validate_transition(OrderStatus.DELIVERED, OrderStatus.ASSIGNED)
        assert "DELIVERED" in str(exc_info.value)
        assert "ASSIGNED" in str(exc_info.value)

    def test_is_order_assignable_truth_table(self):
        from app.services.state_machine import is_order_assignable
        from app.models.domain import Order
        from app.models.enums import Priority
        for status, expected in [
            (OrderStatus.UNASSIGNED, True),
            (OrderStatus.UNPLACED, False),
            (OrderStatus.ASSIGNED, False),
            (OrderStatus.IN_TRANSIT, False),
            (OrderStatus.DELIVERED, False),
            (OrderStatus.FAILED, False),
        ]:
            o = Order(pickup_location_id="x", weight_g=100, status=status, priority=Priority.NORMAL)
            assert is_order_assignable(o) is expected

    def test_apply_transition_mutates_order(self):
        from app.services.state_machine import apply_order_transition
        from app.models.domain import Order
        from app.models.enums import Priority
        o = Order(pickup_location_id="x", weight_g=100,
                  status=OrderStatus.UNASSIGNED, priority=Priority.NORMAL)
        apply_order_transition(o, OrderStatus.ASSIGNED)
        assert o.status == OrderStatus.ASSIGNED

    def test_is_order_active(self):
        from app.services.state_machine import is_order_active
        from app.models.domain import Order
        from app.models.enums import Priority
        for status, expected in [
            (OrderStatus.ASSIGNED, True),
            (OrderStatus.IN_TRANSIT, True),
            (OrderStatus.UNASSIGNED, False),
            (OrderStatus.DELIVERED, False),
            (OrderStatus.FAILED, False),
        ]:
            o = Order(pickup_location_id="x", weight_g=100, status=status, priority=Priority.NORMAL)
            assert is_order_active(o) is expected
