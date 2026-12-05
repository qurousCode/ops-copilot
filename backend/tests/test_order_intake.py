"""New-order intake routing, persistence, and safe retry coverage."""
from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import pytest

from app.db.seed import PICKUP_IDS, RIDER_IDS, load_seed_data
from app.db.session import Base, get_db
from app.main import app
from app.models.domain import AuditLog, Order, Rider
from app.models.enums import OrderStatus, RiderStatus
from app.services.authentication import get_current_identity

engine = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)


@pytest.fixture
def dispatcher_client():
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        load_seed_data(db, skip_if_exists=False)
        # Start from a clean operational fixture while preserving the real,
        # configured demo pickup and rider records.
        db.query(Order).delete()
        for rider in db.query(Rider).all():
            rider.current_load_g = 0
            rider.capacity_g = 10_000
            rider.status = RiderStatus.AVAILABLE
        db.flush()
        anna = db.get(Rider, RIDER_IDS["rider_anna"])
        anna.lat, anna.lng = 12.9716, 77.5946
        ben = db.get(Rider, RIDER_IDS["rider_ben"])
        ben.lat, ben.lng = 12.9900, 77.6400
        carla = db.get(Rider, RIDER_IDS["rider_carla"])
        carla.lat, carla.lng = 12.9716, 77.5946
        carla.status = RiderStatus.OFFLINE
        derek = db.get(Rider, RIDER_IDS["rider_derek"])
        derek.status = RiderStatus.BROKEN
        db.commit()

    def override_get_db():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_current_identity, None)
    Base.metadata.drop_all(engine)


def valid_payload(**changes):
    return {
        "customer_name": "Riya Das",
        "raw_address": "22 Example Road, Demo City",
        "pickup_location_id": PICKUP_IDS["alpha_store"],
        "weight_g": 700,
        "priority": "NORMAL",
        "latitude": 12.9800,
        "longitude": 77.6000,
        **changes,
    }


def test_preview_uses_configured_pickup_and_excludes_ineligible_riders(dispatcher_client):
    preview = dispatcher_client.post(
        "/api/v1/orders/assignment-preview", json={
            "pickup_location_id": PICKUP_IDS["alpha_store"],
            "weight_g": 700,
            "priority": "NORMAL",
            "latitude": 12.9800,
            "longitude": 77.6000,
        }
    )
    assert preview.status_code == 200
    result = preview.json()
    assert result["recommended_rider_id"] == RIDER_IDS["rider_anna"]
    assert {item["rider_id"] for item in result["candidates"]} == {
        RIDER_IDS["rider_anna"], RIDER_IDS["rider_ben"]
    }
    assert {item["rider_id"] for item in result["rejected"]} == {
        RIDER_IDS["rider_carla"], RIDER_IDS["rider_derek"]
    }
    assert result["candidates"][0]["pickup_distance_km"] == 0
    assert "active order(s)" in result["candidates"][0]["explanation"]

    with Session(engine) as db:
        assert db.query(Order).count() == 0
        assert all(rider.current_load_g == 0 for rider in db.query(Rider).all())


def test_intake_assigns_transactionally_records_audit_and_replays_idempotently(dispatcher_client):
    headers = {"Idempotency-Key": "intake-order-0000000001"}
    created = dispatcher_client.post(
        "/api/v1/orders/intake", json=valid_payload(), headers=headers
    )
    assert created.status_code == 201
    data = created.json()
    assert data["order"]["status"] == "ASSIGNED"
    assert data["order"]["customer_name"] == "Riya Das"
    assert data["order"]["assigned_rider_id"] == RIDER_IDS["rider_anna"]
    assert data["assignment"]["selected_rider_name"] == "[DEMO] Anna"
    assert "lowest deterministic score" in data["assignment"]["explanation"]

    with Session(engine) as db:
        rider = db.get(Rider, RIDER_IDS["rider_anna"])
        order = db.get(Order, data["order"]["id"])
        assert rider.current_load_g == 700
        assert order.status == OrderStatus.ASSIGNED
        assert order.assigned_rider_id == rider.id
        actions = {
            row.action: row.details
            for row in db.query(AuditLog).filter(AuditLog.entity_id == order.id).all()
        }
        assert "order.created" in actions
        assert "order.assigned" in actions
        assert actions["order.assigned"]["selection_method"] == "automatic"
        assert actions["order.assigned"]["active_order_count"] == 0

    replay = dispatcher_client.post(
        "/api/v1/orders/intake", json=valid_payload(), headers=headers
    )
    assert replay.status_code == 201
    assert replay.json()["replayed"] is True
    assert replay.json()["order"]["id"] == data["order"]["id"]
    with Session(engine) as db:
        assert db.query(Order).count() == 1
        assert db.get(Rider, RIDER_IDS["rider_anna"]).current_load_g == 700

    mismatched_replay = dispatcher_client.post(
        "/api/v1/orders/intake",
        json=valid_payload(weight_g=900),
        headers=headers,
    )
    assert mismatched_replay.status_code == 409
    assert mismatched_replay.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_intake_emits_authoritative_sse_events_after_persisting(dispatcher_client, monkeypatch):
    from app.services.events import event_bus

    events = []
    monkeypatch.setattr(event_bus, "broadcast_sync", lambda name, data: events.append((name, data)))
    response = dispatcher_client.post(
        "/api/v1/orders/intake",
        json=valid_payload(),
        headers={"Idempotency-Key": "intake-order-events-0001"},
    )
    assert response.status_code == 201
    order_id = response.json()["order"]["id"]
    names = [name for name, _data in events]
    assert "ORDER_UPDATED" in names
    assert "ORDER_ASSIGNED" in names
    assert "RIDER_UPDATED" in names
    assert names.count("AUDIT_CREATED") == 3
    assert next(data for name, data in events if name == "ORDER_ASSIGNED") == {
        "order_id": order_id, "rider_id": RIDER_IDS["rider_anna"],
    }

def test_dispatcher_override_must_be_eligible_and_is_audited(dispatcher_client):
    payload = valid_payload(selected_rider_id=RIDER_IDS["rider_ben"])
    response = dispatcher_client.post(
        "/api/v1/orders/intake",
        json=payload,
        headers={"Idempotency-Key": "intake-order-override-0001"},
    )
    assert response.status_code == 201
    result = response.json()
    assert result["assignment"]["recommended_rider_id"] == RIDER_IDS["rider_anna"]
    assert result["assignment"]["selected_rider_id"] == RIDER_IDS["rider_ben"]
    assert result["assignment"]["selection_method"] == "dispatcher_override"
    with Session(engine) as db:
        order = db.get(Order, result["order"]["id"])
        assert order.assigned_rider_id == RIDER_IDS["rider_ben"]
        details = db.query(AuditLog).filter_by(entity_id=order.id, action="order.assigned").one().details
        assert details["selection_method"] == "dispatcher_override"
        assert db.get(Rider, RIDER_IDS["rider_ben"]).current_load_g == 700

    unavailable_override = dispatcher_client.post(
        "/api/v1/orders/intake",
        json=valid_payload(selected_rider_id=RIDER_IDS["rider_derek"]),
        headers={"Idempotency-Key": "intake-order-override-0002"},
    )
    assert unavailable_override.status_code == 409
    assert unavailable_override.json()["error"]["code"] == "RIDER_NOT_ELIGIBLE"
    with Session(engine) as db:
        assert db.query(Order).count() == 1


def test_unverified_location_and_no_feasible_capacity_keep_explicit_unassigned_states(dispatcher_client):
    unresolved = dispatcher_client.post(
        "/api/v1/orders/intake",
        json=valid_payload(latitude=None, longitude=None),
        headers={"Idempotency-Key": "intake-order-unplaced-001"},
    )
    assert unresolved.status_code == 201
    assert unresolved.json()["order"]["status"] == "UNPLACED"
    assert unresolved.json()["order"]["latitude"] is None
    assert unresolved.json()["assignment"]["assigned"] is False

    too_heavy = dispatcher_client.post(
        "/api/v1/orders/intake",
        json=valid_payload(weight_g=10_001),
        headers={"Idempotency-Key": "intake-order-heavy-00001"},
    )
    assert too_heavy.status_code == 201
    assert too_heavy.json()["order"]["status"] == "UNASSIGNED"
    assert too_heavy.json()["order"]["assigned_rider_id"] is None
    assert too_heavy.json()["assignment"]["assigned"] is False
    assert "capacity insufficient" in too_heavy.json()["assignment"]["explanation"]


def test_invalid_intake_fields_and_pickup_source_are_rejected(dispatcher_client):
    bad_weight = dispatcher_client.post(
        "/api/v1/orders/intake",
        json=valid_payload(weight_g=0),
        headers={"Idempotency-Key": "intake-order-invalid-weight"},
    )
    assert bad_weight.status_code == 422

    partial_coords = dispatcher_client.post(
        "/api/v1/orders/intake",
        json=valid_payload(longitude=None),
        headers={"Idempotency-Key": "intake-order-partial-coords"},
    )
    assert partial_coords.status_code == 422

    invalid_pickup = dispatcher_client.post(
        "/api/v1/orders/intake",
        json=valid_payload(pickup_location_id="missing-pickup"),
        headers={"Idempotency-Key": "intake-order-invalid-pickup"},
    )
    assert invalid_pickup.status_code == 404
    with Session(engine) as db:
        assert db.query(Order).count() == 0
