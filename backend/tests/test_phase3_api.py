"""
Phase 3 tests — REST API Layer per OPS_COPILOT_API_SPEC.md.

Tests all endpoints, request validation, error formatting,
domain exception mapping, capacity violations, order state transitions,
proposal flows, audit records, and demo resets.
"""
from __future__ import annotations

import io
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.session import Base, get_db
from app.db.seed import load_seed_data
from app.main import app
from app.models.domain import Order, Rider
from app.models.enums import OrderStatus, RiderStatus

# Use in-memory SQLite for high-speed, isolated test execution
TEST_SQLITE_URL = "sqlite:///:memory:"

test_engine = create_engine(
    TEST_SQLITE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)


@pytest.fixture(autouse=True)
def setup_database():
    """Create a fresh database schema and populate seed data before each test."""
    Base.metadata.create_all(test_engine)
    with Session(test_engine) as session:
        load_seed_data(session, skip_if_exists=False)
        session.commit()
    yield
    Base.metadata.drop_all(test_engine)


@pytest.fixture()
def client():
    """TestClient overriding get_db to point to the in-memory SQLite database."""
    def override_get_db():
        with Session(test_engine) as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.clear()


# ── Health Endpoint ───────────────────────────────────────────────────────────

def test_health_endpoint(client):
    res = client.get("/health")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "ok"
    assert "database" in data
    assert "ocr" in data
    assert "llm" in data
    assert "demo_mode" in data

    # Check v1 alias
    res_v1 = client.get("/api/v1/health")
    assert res_v1.status_code == 200


# ── Standard Error Format ────────────────────────────────────────────────────

def test_standard_error_format_not_found(client):
    res = client.get("/api/v1/orders/non-existent-order-id")
    assert res.status_code == 404
    data = res.json()
    assert "error" in data
    assert data["error"]["code"] == "NOT_FOUND"
    assert isinstance(data["error"]["message"], str)
    assert isinstance(data["error"]["details"], dict)


def test_standard_error_format_validation(client):
    # Invalid order creation payload (missing required pickup_location_id and weight_g)
    res = client.post("/api/v1/orders", json={})
    assert res.status_code == 422
    data = res.json()
    assert "error" in data
    assert data["error"]["code"] == "VALIDATION_ERROR"
    assert "details" in data["error"]


# ── Rider Endpoints ───────────────────────────────────────────────────────────

def test_list_riders(client):
    res = client.get("/api/v1/riders")
    assert res.status_code == 200
    data = res.json()
    assert "items" in data
    assert len(data["items"]) == 4

    rider = data["items"][0]
    assert "id" in rider
    assert "name" in rider
    assert "capacity_g" in rider
    assert "current_load_g" in rider
    assert "remaining_capacity_g" in rider
    assert "status" in rider
    assert "lat" in rider
    assert "lng" in rider
    assert rider["remaining_capacity_g"] == rider["capacity_g"] - rider["current_load_g"]


def test_get_rider_detail(client):
    res = client.get("/api/v1/riders")
    rider_id = res.json()["items"][0]["id"]

    res_detail = client.get(f"/api/v1/riders/{rider_id}")
    assert res_detail.status_code == 200
    data = res_detail.json()
    assert data["id"] == rider_id
    assert "active_orders" in data
    assert "active_order_count" in data


def test_simulate_breakdown(client):
    res = client.get("/api/v1/riders")
    rider_id = res.json()["items"][0]["id"]

    res_breakdown = client.post(
        f"/api/v1/riders/{rider_id}/simulate-breakdown",
        json={"reason": "VEHICLE_BREAKDOWN"},
    )
    assert res_breakdown.status_code == 200
    data = res_breakdown.json()
    assert data["rider"]["status"] == "BROKEN"
    assert data["disruption"]["rider_id"] == rider_id
    assert data["disruption"]["type"] == "VEHICLE_BREAKDOWN"
    assert data["disruption"]["status"] == "OPEN"

    # Verify orders were not automatically reassigned
    rider_check = client.get(f"/api/v1/riders/{rider_id}").json()
    assert rider_check["status"] == "BROKEN"


# ── Pickup Location Endpoints ────────────────────────────────────────────────

def test_list_and_create_pickup_locations(client):
    res = client.get("/api/v1/pickup-locations")
    assert res.status_code == 200
    data = res.json()
    assert "items" in data
    initial_count = len(data["items"])
    assert initial_count >= 3  # Seed data has 3 pickup locations

    # Create new pickup location
    new_loc = {
        "name": "[DEMO] Delta Hub",
        "address": "404 Industrial Way, Demo City",
        "lat": 12.95,
        "lng": 77.61,
    }
    create_res = client.post("/api/v1/pickup-locations", json=new_loc)
    assert create_res.status_code == 201
    created = create_res.json()
    assert created["name"] == new_loc["name"]
    assert "id" in created

    # Verify count increased
    res_after = client.get("/api/v1/pickup-locations").json()
    assert len(res_after["items"]) == initial_count + 1


# ── Order Endpoints ───────────────────────────────────────────────────────────

def test_list_orders_filtering_and_pagination(client):
    res = client.get("/api/v1/orders")
    assert res.status_code == 200
    data = res.json()
    assert "items" in data
    assert "total" in data
    assert data["total"] == 24

    # Filter by status UNASSIGNED
    res_unassigned = client.get("/api/v1/orders?status=UNASSIGNED")
    assert res_unassigned.status_code == 200
    for order in res_unassigned.json()["items"]:
        assert order["status"] == "UNASSIGNED"

    # Pagination
    res_page = client.get("/api/v1/orders?limit=3&offset=0")
    assert res_page.status_code == 200
    assert len(res_page.json()["items"]) == 3
    assert res_page.json()["total"] == 24


def test_create_order_placed_and_unplaced(client):
    pickups = client.get("/api/v1/pickup-locations").json()["items"]
    pickup_id = pickups[0]["id"]

    # 1. Order with coordinates -> UNASSIGNED
    placed_payload = {
        "pickup_location_id": pickup_id,
        "raw_address": "100 Innovation Blvd, Tech Park",
        "weight_g": 1200,
        "priority": "HIGH",
        "latitude": 12.96,
        "longitude": 77.58,
    }
    res_placed = client.post("/api/v1/orders", json=placed_payload)
    assert res_placed.status_code == 201
    order_placed = res_placed.json()
    assert order_placed["status"] == "UNASSIGNED"
    assert order_placed["weight_g"] == 1200
    assert order_placed["priority"] == "HIGH"

    # 2. Order without coordinates -> UNPLACED (coordinates never invented)
    unplaced_payload = {
        "pickup_location_id": pickup_id,
        "raw_address": "Photographed label - address unknown",
        "weight_g": 800,
        "priority": "NORMAL",
    }
    res_unplaced = client.post("/api/v1/orders", json=unplaced_payload)
    assert res_unplaced.status_code == 201
    order_unplaced = res_unplaced.json()
    assert order_unplaced["status"] == "UNPLACED"
    assert order_unplaced["latitude"] is None
    assert order_unplaced["longitude"] is None


def test_order_assign_success_and_capacity_exceeded(client):
    # Find an UNASSIGNED order
    orders = client.get("/api/v1/orders?status=UNASSIGNED").json()["items"]
    # Pick a light order (e.g. 2000g)
    light_order = [o for o in orders if o["weight_g"] <= 2000][0]
    riders = client.get("/api/v1/riders").json()["items"]
    available_rider = [r for r in riders if r["status"] in ("AVAILABLE", "BUSY") and r["remaining_capacity_g"] >= light_order["weight_g"]][0]

    # Valid assignment
    res_assign = client.post(
        f"/api/v1/orders/{light_order['id']}/assign",
        json={"rider_id": available_rider["id"]},
    )
    assert res_assign.status_code == 200
    assigned = res_assign.json()
    assert assigned["status"] == "ASSIGNED"
    assert assigned["assigned_rider_id"] == available_rider["id"]

    # Verify rider load increased
    rider_after = client.get(f"/api/v1/riders/{available_rider['id']}").json()
    assert rider_after["current_load_g"] == available_rider["current_load_g"] + light_order["weight_g"]

    # Attempt to assign the overweight impossible order (order_06 = 999,999g) -> CAPACITY_EXCEEDED
    heavy_order = [o for o in orders if o["weight_g"] > 50000][0]
    res_heavy = client.post(
        f"/api/v1/orders/{heavy_order['id']}/assign",
        json={"rider_id": available_rider["id"]},
    )
    assert res_heavy.status_code == 409
    heavy_err = res_heavy.json()["error"]
    assert heavy_err["code"] == "CAPACITY_EXCEEDED"

    # Confirm heavy order is STILL visible in database as UNASSIGNED (never deleted)
    heavy_check = client.get(f"/api/v1/orders/{heavy_order['id']}").json()
    assert heavy_check["status"] == "UNASSIGNED"


def test_order_state_transitions(client):
    # Get an assigned order
    assigned_orders = client.get("/api/v1/orders?status=ASSIGNED").json()["items"]
    order_id = assigned_orders[0]["id"]

    # ASSIGNED -> IN_TRANSIT
    res_transit = client.post(f"/api/v1/orders/{order_id}/status", json={"status": "IN_TRANSIT"})
    assert res_transit.status_code == 200
    assert res_transit.json()["status"] == "IN_TRANSIT"

    # IN_TRANSIT -> DELIVERED
    res_delivered = client.post(f"/api/v1/orders/{order_id}/status", json={"status": "DELIVERED"})
    assert res_delivered.status_code == 200
    assert res_delivered.json()["status"] == "DELIVERED"

    # DELIVERED -> ASSIGNED (Invalid transition: DELIVERED is terminal)
    res_invalid = client.post(f"/api/v1/orders/{order_id}/status", json={"status": "ASSIGNED"})
    assert res_invalid.status_code == 409
    err = res_invalid.json()["error"]
    assert err["code"] == "INVALID_STATE"


def test_order_fail_endpoint(client):
    assigned_orders = client.get("/api/v1/orders?status=ASSIGNED").json()["items"]
    order_id = assigned_orders[0]["id"]

    res_fail = client.post(f"/api/v1/orders/{order_id}/fail", json={"reason": "CUSTOMER_NOT_FOUND"})
    assert res_fail.status_code == 200
    assert res_fail.json()["status"] == "FAILED"

    # Check order still queryable
    order_check = client.get(f"/api/v1/orders/{order_id}").json()
    assert order_check["status"] == "FAILED"


# ── OCR & Manual Address Endpoints ───────────────────────────────────────────

def test_order_image_upload_and_retry(client, tmp_path):
    pickups = client.get("/api/v1/pickup-locations").json()["items"]
    pickup_id = pickups[0]["id"]

    # Create unplaced order
    order_res = client.post(
        "/api/v1/orders",
        json={"pickup_location_id": pickup_id, "raw_address": "Photo intake", "weight_g": 500},
    )
    order_id = order_res.json()["id"]

    # Upload mock image
    fake_img = io.BytesIO(b"fake image binary content")
    res_upload = client.post(
        f"/api/v1/orders/{order_id}/address-image",
        files={"file": ("label.jpg", fake_img, "image/jpeg")},
    )
    assert res_upload.status_code == 200
    data = res_upload.json()
    assert data["order"]["ocr_status"] == "SUCCEEDED"
    assert data["order"]["ocr_text"]
    assert data["order"]["structured_address"] is not None
    assert data["order"]["latitude"] is not None
    assert data["order"]["source_image_path"] is not None

    # Retry OCR
    res_retry = client.post(f"/api/v1/orders/{order_id}/ocr/retry")
    assert res_retry.status_code == 200
    assert res_retry.json()["order"]["ocr_status"] == "SUCCEEDED"


def test_manual_address_entry(client):
    pickups = client.get("/api/v1/pickup-locations").json()["items"]
    pickup_id = pickups[0]["id"]

    # Create unplaced order
    order_res = client.post(
        "/api/v1/orders",
        json={"pickup_location_id": pickup_id, "weight_g": 600},
    )
    order_id = order_res.json()["id"]
    assert order_res.json()["status"] == "UNPLACED"

    # Dispatcher supplies manual address with coordinates
    manual_data = {
        "raw_address": "25 Market St, City Center",
        "structured_address": {
            "house_number": "25",
            "street": "Market St",
            "city": "Demo City",
        },
        "latitude": 12.98,
        "longitude": 77.60,
    }
    res_manual = client.post(f"/api/v1/orders/{order_id}/manual-address", json=manual_data)
    assert res_manual.status_code == 200
    updated = res_manual.json()
    assert updated["ocr_status"] == "MANUAL"
    assert updated["status"] == "UNASSIGNED"
    assert updated["latitude"] == 12.98
    assert updated["longitude"] == 77.60


# ── Disruption & Proposal Endpoints ───────────────────────────────────────────

def test_disruption_proposal_lifecycle(client):
    # 1. Break down a rider with assigned orders
    riders = client.get("/api/v1/riders").json()["items"]
    # Find a rider who has assigned orders in seed data (Anna or Ben)
    rider_anna = [r for r in riders if r["name"] == "[DEMO] Anna"][0]
    breakdown_res = client.post(
        f"/api/v1/riders/{rider_anna['id']}/simulate-breakdown",
        json={"reason": "VEHICLE_BREAKDOWN"},
    )
    assert breakdown_res.status_code == 200
    disruption_id = breakdown_res.json()["disruption"]["id"]

    # 2. Generate reassignment proposal
    prop_res = client.post(f"/api/v1/disruptions/{disruption_id}/proposal")
    assert prop_res.status_code == 200
    proposal = prop_res.json()["proposal"]
    assert proposal["status"] == "PENDING"
    assert proposal["source_rider_id"] == rider_anna["id"]
    assert len(proposal["affected_orders"]) > 0
    proposal_id = proposal["id"]

    # Check proposal list
    list_props = client.get("/api/v1/proposals?status=PENDING")
    assert list_props.status_code == 200
    assert any(p["id"] == proposal_id for p in list_props.json()["items"])

    # 3. Dispatcher edits proposal
    new_changes = [
        {
            "order_id": proposal["affected_orders"][0],
            "from_rider_id": rider_anna["id"],
            "to_rider_id": [r for r in riders if r["name"] == "[DEMO] Carla"][0]["id"],
        }
    ]
    patch_res = client.patch(
        f"/api/v1/proposals/{proposal_id}",
        json={"proposed_changes": new_changes, "dispatcher_note": "Reassigned based on proximity"},
    )
    assert patch_res.status_code == 200
    edited_change = patch_res.json()["proposed_changes"][0]
    assert {key: edited_change[key] for key in ("order_id", "from_rider_id", "to_rider_id")} == new_changes[0]
    assert edited_change["reasoning"]["decision_source"] == "dispatcher_selected"
    assert edited_change["reasoning"]["selected_rider_id"] == new_changes[0]["to_rider_id"]

    # 4. Dispatcher approves proposal
    approve_res = client.post(
        f"/api/v1/proposals/{proposal_id}/approve",
        json={"dispatcher_note": "Approved after capacity review"},
    )
    assert approve_res.status_code == 200
    approve_data = approve_res.json()
    assert approve_data["proposal"]["status"] == "APPROVED"
    assert len(approve_data["updated_orders"]) > 0

    # 5. Idempotency: re-approving returns 409 INVALID_STATE
    reapprove_res = client.post(f"/api/v1/proposals/{proposal_id}/approve")
    assert reapprove_res.status_code == 409
    assert reapprove_res.json()["error"]["code"] == "INVALID_STATE"


def test_proposal_rejection(client):
    riders = client.get("/api/v1/riders").json()["items"]
    rider_ben = [r for r in riders if r["name"] == "[DEMO] Ben"][0]
    breakdown_res = client.post(f"/api/v1/riders/{rider_ben['id']}/simulate-breakdown")
    disruption_id = breakdown_res.json()["disruption"]["id"]

    prop_res = client.post(f"/api/v1/disruptions/{disruption_id}/proposal")
    proposal_id = prop_res.json()["proposal"]["id"]

    # Reject proposal
    reject_res = client.post(
        f"/api/v1/proposals/{proposal_id}/reject",
        json={"dispatcher_note": "Do not reassign orders now"},
    )
    assert reject_res.status_code == 200
    assert reject_res.json()["status"] == "REJECTED"


def test_stage5_invalid_provider_output_is_audited_and_not_persisted(client, monkeypatch):
    from app.services import proposals as proposal_service
    from app.services.ai.reassignment import ReassignmentProposal, ReassignmentChange

    class InvalidProvider:
        def propose(self, context):
            return ReassignmentProposal(
                proposed_changes=[ReassignmentChange(order_id="unknown-order", from_rider_id="unknown-source", to_rider_id="unknown-target")],
                reasoning="This is a structurally valid but untrusted response.", confidence=0.8,
            )

    monkeypatch.setattr(proposal_service, "get_reassignment_provider", lambda: InvalidProvider())
    anna = next(r for r in client.get("/api/v1/riders").json()["items"] if r["name"] == "[DEMO] Anna")
    disruption = client.post(f"/api/v1/riders/{anna['id']}/simulate-breakdown").json()["disruption"]
    response = client.post(f"/api/v1/disruptions/{disruption['id']}/proposal")
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "PROVIDER_FAILED"
    assert client.get("/api/v1/proposals").json()["total"] == 0
    audits = client.get("/api/v1/audit?limit=200").json()["items"]
    assert any(a["action"] == "reassignment.provider_failed" for a in audits)


def test_stage5_proposal_generation_does_not_change_live_rider_loads(client):
    riders_before = {r["id"]: r["current_load_g"] for r in client.get("/api/v1/riders").json()["items"]}
    anna = next(r for r in client.get("/api/v1/riders").json()["items"] if r["name"] == "[DEMO] Anna")
    disruption = client.post(f"/api/v1/riders/{anna['id']}/simulate-breakdown").json()["disruption"]
    proposal = client.post(f"/api/v1/disruptions/{disruption['id']}/proposal")
    assert proposal.status_code == 200
    riders_after = {r["id"]: r["current_load_g"] for r in client.get("/api/v1/riders").json()["items"]}
    assert riders_after == riders_before


def test_stage5_demo_provider_failure_is_controlled_and_audited(client):
    anna = next(r for r in client.get("/api/v1/riders").json()["items"] if r["name"] == "[DEMO] Anna")
    disruption = client.post(f"/api/v1/riders/{anna['id']}/simulate-breakdown").json()["disruption"]
    assert client.post("/api/v1/demo/failure/llm").status_code == 200
    failed = client.post(f"/api/v1/disruptions/{disruption['id']}/proposal")
    assert failed.status_code == 502
    assert failed.json()["error"]["code"] == "PROVIDER_FAILED"
    assert client.get("/api/v1/proposals").json()["total"] == 0
    state = client.get("/api/v1/demo/state").json()
    assert state["mock_llm_failure"] is False


def test_stage5_dispatcher_edit_rejects_ineligible_target(client):
    anna = next(r for r in client.get("/api/v1/riders").json()["items"] if r["name"] == "[DEMO] Anna")
    rider_ids = {r["id"] for r in client.get("/api/v1/riders").json()["items"]}
    disruption = client.post(f"/api/v1/riders/{anna['id']}/simulate-breakdown").json()["disruption"]
    proposal = client.post(f"/api/v1/disruptions/{disruption['id']}/proposal").json()["proposal"]
    change = proposal["proposed_changes"][0]
    invalid = {key: change[key] for key in ("order_id", "from_rider_id", "to_rider_id")}
    invalid["to_rider_id"] = "not-a-rider"
    response = client.patch(f"/api/v1/proposals/{proposal['id']}", json={"proposed_changes": [invalid]})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_CANDIDATE"
    current = client.get(f"/api/v1/proposals/{proposal['id']}").json()
    assert current["proposed_changes"] == proposal["proposed_changes"]
    assert change["to_rider_id"] in rider_ids


def test_stage5_proposal_reasoning_matches_backend_score_and_audit(client):
    riders = client.get("/api/v1/riders").json()["items"]
    anna = next(r for r in riders if r["name"] == "[DEMO] Anna")
    before_orders = client.get("/api/v1/orders?limit=200").json()["items"]
    before_active = {
        rider["id"]: sum(
            order["assigned_rider_id"] == rider["id"] and order["status"] in ("ASSIGNED", "IN_TRANSIT")
            for order in before_orders
        )
        for rider in riders
    }
    disruption = client.post(f"/api/v1/riders/{anna['id']}/simulate-breakdown").json()["disruption"]
    response = client.post(f"/api/v1/disruptions/{disruption['id']}/proposal")
    assert response.status_code == 200
    proposal = response.json()["proposal"]
    assert proposal["proposed_changes"]

    change = proposal["proposed_changes"][0]
    explanation = change["reasoning"]
    selected = next(r for r in riders if r["id"] == change["to_rider_id"])
    order = client.get(f"/api/v1/orders/{change['order_id']}").json()
    components = explanation["score_components"]
    coefficients = explanation["score_coefficients"]
    component_sum = sum(value for value in components.values() if value is not None)

    assert explanation["decision_source"] == "system_recommendation"
    assert explanation["selected_rider_id"] == selected["id"]
    assert explanation["rider_status"] == selected["status"]
    assert selected["status"] in ("AVAILABLE", "BUSY")
    assert explanation["order_weight_g"] == order["weight_g"]
    assert explanation["remaining_capacity_g"] == explanation["capacity_g"] - explanation["current_load_g"]
    assert explanation["remaining_capacity_g"] >= order["weight_g"]
    assert explanation["active_order_count"] == before_active[selected["id"]]
    assert explanation["pickup_distance_km"] >= 0
    assert (explanation["delivery_distance_km"] is None) == (order["latitude"] is None or order["longitude"] is None)
    assert explanation["score_direction"] == "lower_is_better"
    assert components["pickup_distance"] == pytest.approx(
        explanation["pickup_distance_km"] * coefficients["pickup_distance"] * explanation["priority_distance_factor"]
    )
    if explanation["delivery_distance_km"] is not None:
        assert components["delivery_distance"] == pytest.approx(
            explanation["delivery_distance_km"] * coefficients["delivery_distance"]
        )
    assert components["capacity_utilization"] == pytest.approx(
        (explanation["current_load_g"] + explanation["order_weight_g"])
        / explanation["capacity_g"]
        * coefficients["capacity_utilization"]
        * explanation["priority_capacity_factor"]
    )
    assert components["active_workload"] == pytest.approx(
        explanation["active_order_count"] * coefficients["active_workload"]
        * explanation["priority_workload_factor"]
    )
    assert components["priority_adjustment"] == pytest.approx(-explanation["priority_bonus"])
    assert component_sum == pytest.approx(explanation["routing_score"], abs=1e-5)
    assert explanation["rank"] == 1
    source_exclusion = next(item for item in explanation["excluded_candidates"] if item["rider_id"] == anna["id"])
    assert source_exclusion["rider_status"] == "BROKEN"
    assert "not operational" in source_exclusion["reason"]

    audits = client.get("/api/v1/audit?limit=200").json()["items"]
    created = next(item for item in audits if item["action"] == "proposal.created" and item["entity_id"] == proposal["id"])
    audited_change = next(item for item in created["details"]["proposed_changes"] if item["order_id"] == change["order_id"])
    assert audited_change["reasoning"]["routing_score"] == explanation["routing_score"]


def test_stage5_proposal_does_not_invent_unknown_delivery_distance(client):
    with Session(test_engine) as session:
        anna = session.query(Rider).filter(Rider.name == "[DEMO] Anna").one()
        order = session.query(Order).filter(Order.assigned_rider_id == anna.id, Order.status.in_((OrderStatus.ASSIGNED, OrderStatus.IN_TRANSIT))).order_by(Order.id).first()
        assert order is not None
        order_id = order.id
        order.latitude = None
        order.longitude = None
        anna_id = anna.id
        session.commit()

    disruption = client.post(f"/api/v1/riders/{anna_id}/simulate-breakdown").json()["disruption"]
    proposal = client.post(f"/api/v1/disruptions/{disruption['id']}/proposal").json()["proposal"]
    matching_change = next(change for change in proposal["proposed_changes"] if change["order_id"] == order_id)
    explanation = matching_change["reasoning"]
    assert explanation["delivery_distance_km"] is None
    assert explanation["score_components"]["delivery_distance"] is None
    assert explanation["score_components"]["pickup_distance"] >= 0


@pytest.mark.parametrize("invalid_kind", ["malformed", "unknown_target", "aggregate_capacity"])
def test_stage5_provider_output_contract_failures_are_not_persisted(client, monkeypatch, invalid_kind):
    from app.services import proposals as proposal_service

    class InvalidProvider:
        def propose(self, context):
            if invalid_kind == "malformed":
                return {"proposed_changes": [], "reasoning": "missing confidence field"}
            if invalid_kind == "unknown_target":
                order = context["orders"][0]
                return {"proposed_changes": [{"order_id": order["id"],
                         "from_rider_id": context["source_rider_id"], "to_rider_id": "unknown-rider"}],
                        "reasoning": "This candidate is not in the backend candidate list.", "confidence": 0.5}
            rider_by_id = {r["rider_id"]: r for r in context["candidate_riders"]}
            for target_id, rider in rider_by_id.items():
                feasible_orders = [o for o in context["orders"] if target_id in {c["rider_id"] for c in o["candidates"]}]
                chosen = []
                total = 0
                for order in sorted(feasible_orders, key=lambda o: o["weight_g"], reverse=True):
                    chosen.append(order)
                    total += order["weight_g"]
                    if total > rider["capacity_g"] - rider["current_load_g"]:
                        return {"proposed_changes": [{"order_id": o["id"], "from_rider_id": context["source_rider_id"], "to_rider_id": target_id} for o in chosen],
                                "reasoning": "This recommendation exceeds combined rider capacity.", "confidence": 0.5}
            raise AssertionError("Seed data did not offer a set of individually feasible candidates that exceeds aggregate capacity.")

    monkeypatch.setattr(proposal_service, "get_reassignment_provider", lambda: InvalidProvider())
    anna = next(r for r in client.get("/api/v1/riders").json()["items"] if r["name"] == "[DEMO] Anna")
    disruption = client.post(f"/api/v1/riders/{anna['id']}/simulate-breakdown").json()["disruption"]
    result = client.post(f"/api/v1/disruptions/{disruption['id']}/proposal")
    assert result.status_code == 502
    assert result.json()["error"]["code"] == "PROVIDER_FAILED"
    assert client.get("/api/v1/proposals").json()["total"] == 0
    logs = client.get("/api/v1/audit?limit=200").json()["items"]
    assert any(a["action"] == "reassignment.provider_failed" for a in logs)


def test_stage5_stale_capacity_keeps_assignments_and_emits_no_success(client, monkeypatch):
    from app.services.events import event_bus
    emitted = []
    monkeypatch.setattr(event_bus, "broadcast_sync", lambda name, data: emitted.append((name, data)))
    riders = client.get("/api/v1/riders").json()["items"]
    anna = next(r for r in riders if r["name"] == "[DEMO] Anna")
    breakdown = client.post(f"/api/v1/riders/{anna['id']}/simulate-breakdown").json()["disruption"]
    proposal = client.post(f"/api/v1/disruptions/{breakdown['id']}/proposal").json()["proposal"]
    change = proposal["proposed_changes"][0]
    original = client.get(f"/api/v1/orders/{change['order_id']}").json()["assigned_rider_id"]
    target = client.get(f"/api/v1/riders/{change['to_rider_id']}").json()
    # Consume all remaining capacity without violating the DB's rider load constraint.
    with Session(test_engine) as session:
        rider = session.get(Rider, target["id"])
        rider.capacity_g = rider.current_load_g
        session.commit()
    emitted.clear()
    response = client.post(f"/api/v1/proposals/{proposal['id']}/approve")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "STALE_PROPOSAL"
    assert client.get(f"/api/v1/orders/{change['order_id']}").json()["assigned_rider_id"] == original
    assert client.get(f"/api/v1/proposals/{proposal['id']}").json()["status"] == "PENDING"
    assert not any(name == "REASSIGNMENT_COMMITTED" for name, _ in emitted)
    audits = client.get("/api/v1/audit?limit=200").json()["items"]
    assert any(a["action"] == "reassignment.validation_failed" for a in audits)


def test_stage5_mid_transaction_failure_rolls_back_without_success_sse(client, monkeypatch):
    from app.services import audit as audit_service
    from app.services.events import event_bus
    emitted = []
    monkeypatch.setattr(event_bus, "broadcast_sync", lambda name, data: emitted.append((name, data)))
    anna = next(r for r in client.get("/api/v1/riders").json()["items"] if r["name"] == "[DEMO] Anna")
    disruption = client.post(f"/api/v1/riders/{anna['id']}/simulate-breakdown").json()["disruption"]
    proposal = client.post(f"/api/v1/disruptions/{disruption['id']}/proposal").json()["proposal"]
    assert len(proposal["proposed_changes"]) >= 2
    order_ids = [c["order_id"] for c in proposal["proposed_changes"]]
    before = {oid: client.get(f"/api/v1/orders/{oid}").json()["assigned_rider_id"] for oid in order_ids}
    original_log = audit_service.log_order_assigned
    calls = {"count": 0}
    def fail_second(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("injected mid-transaction failure")
        return original_log(*args, **kwargs)
    monkeypatch.setattr(audit_service, "log_order_assigned", fail_second)
    emitted.clear()
    response = client.post(f"/api/v1/proposals/{proposal['id']}/approve")
    assert response.status_code == 500
    after = {oid: client.get(f"/api/v1/orders/{oid}").json()["assigned_rider_id"] for oid in order_ids}
    assert after == before
    assert client.get(f"/api/v1/proposals/{proposal['id']}").json()["status"] == "PENDING"
    assert not any(name == "REASSIGNMENT_COMMITTED" for name, _ in emitted)


@pytest.mark.parametrize("stale_kind", ["target_availability", "order_assignment"])
def test_stage5_stale_live_state_is_rejected(client, stale_kind):
    anna = next(r for r in client.get("/api/v1/riders").json()["items"] if r["name"] == "[DEMO] Anna")
    disruption = client.post(f"/api/v1/riders/{anna['id']}/simulate-breakdown").json()["disruption"]
    proposal = client.post(f"/api/v1/disruptions/{disruption['id']}/proposal").json()["proposal"]
    change = proposal["proposed_changes"][0]
    with Session(test_engine) as session:
        if stale_kind == "target_availability":
            target = session.get(Rider, change["to_rider_id"])
            target.status = RiderStatus.OFFLINE
        else:
            order = session.get(Order, change["order_id"])
            other = next(r for r in session.query(Rider).all() if r.id not in (anna["id"], change["to_rider_id"]))
            order.assigned_rider_id = other.id
        session.commit()
    response = client.post(f"/api/v1/proposals/{proposal['id']}/approve")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "STALE_PROPOSAL"
    assert client.get(f"/api/v1/proposals/{proposal['id']}").json()["status"] == "PENDING"


# ── Audit & Dashboard Endpoints ───────────────────────────────────────────────

def test_audit_logs_query(client):
    res = client.get("/api/v1/audit")
    assert res.status_code == 200
    data = res.json()
    assert "items" in data
    assert "total" in data
    assert data["total"] >= 12  # Seed creates at least 12 audit records


def test_dashboard_aggregate(client):
    res = client.get("/api/v1/dashboard")
    assert res.status_code == 200
    data = res.json()
    assert "riders" in data
    assert "pickup_locations" in data
    assert "orders" in data
    assert "pending_proposals" in data
    assert "recent_audit" in data
    assert "system_health" in data
    assert len(data["riders"]) == 4
    assert len(data["pickup_locations"]) == 3
    assert len(data["orders"]) == 24


# ── Demo / Simulation Endpoints ───────────────────────────────────────────────

def test_demo_failure_toggles_and_state(client):
    # Check initial demo state
    state1 = client.get("/api/v1/demo/state").json()
    assert state1["mock_ocr_failure"] is False
    assert state1["mock_llm_failure"] is False

    # Toggle OCR failure
    client.post("/api/v1/demo/failure/ocr")
    # Toggle LLM failure
    client.post("/api/v1/demo/failure/llm")

    state2 = client.get("/api/v1/demo/state").json()
    assert state2["mock_ocr_failure"] is True
    assert state2["mock_llm_failure"] is True


def test_demo_reset_endpoint(client):
    # Alter state by marking an order delivered
    orders = client.get("/api/v1/orders").json()["items"]
    original_ids = {order["id"] for order in orders}
    # Trigger demo reset
    res = client.post("/api/v1/demo/reset")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "reset"
    assert data["riders"] == 4
    assert data["pickup_locations"] == 3
    assert data["orders"] == 24
    reset_orders = client.get("/api/v1/orders").json()["items"]
    assert len(reset_orders) == 24
    assert {order["id"] for order in reset_orders} == original_ids
    assert len({order["id"] for order in reset_orders}) == 24
    reset_riders = client.get("/api/v1/riders").json()["items"]
    assert all(rider["current_load_g"] <= rider["capacity_g"] for rider in reset_riders)
    for rider in reset_riders:
        assigned_load = sum(order["weight_g"] for order in reset_orders
                            if order["assigned_rider_id"] == rider["id"]
                            and order["status"] in ("ASSIGNED", "IN_TRANSIT"))
        assert assigned_load == rider["current_load_g"]

    # Verify failure flags were reset
    state = client.get("/api/v1/demo/state").json()
    assert state["mock_ocr_failure"] is False
    assert state["mock_llm_failure"] is False
