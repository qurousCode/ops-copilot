"""Dispatcher order search, safe edit, audit, and optimistic concurrency tests."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import pytest

from app.db.seed import PICKUP_IDS, RIDER_IDS, load_seed_data
from app.db.session import Base, get_db
from app.main import app
from app.models.domain import AuditLog, Order, Rider
from app.models.enums import ActorType, OCRStatus, OrderStatus, Priority, RiderStatus, UserRole
from app.services.authentication import AuthIdentity, get_current_identity


engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)


@pytest.fixture
def client():
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as db:
        load_seed_data(db, skip_if_exists=False)
        db.query(Order).delete()
        for rider in db.query(Rider).all():
            rider.current_load_g = 0
            rider.capacity_g = 10_000
            rider.status = RiderStatus.AVAILABLE
        anna = db.get(Rider, RIDER_IDS["rider_anna"])
        anna.name = "Anna Example"
        db.commit()

    def override_get_db():
        with Session(engine, expire_on_commit=False) as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_current_identity, None)
    Base.metadata.drop_all(engine)


def make_order(db: Session, *, status=OrderStatus.UNASSIGNED, weight=700, priority=Priority.NORMAL,
               rider_id=None, pickup_id=None, name="Riya Das", address="22 Example Road"):
    order = Order(
        pickup_location_id=pickup_id or PICKUP_IDS["alpha_store"],
        customer_name=name, raw_address=address, latitude=12.98, longitude=77.60,
        weight_g=weight, priority=priority, status=status, assigned_rider_id=rider_id,
        ocr_status=OCRStatus.NOT_PROCESSED,
    )
    db.add(order)
    if rider_id:
        rider = db.get(Rider, rider_id)
        rider.current_load_g += weight
    db.commit()
    db.refresh(order)
    return order


def edit_payload(order: Order, **changes):
    return {
        "expected_updated_at": order.updated_at.isoformat(),
        "customer_name": order.customer_name,
        "raw_address": order.raw_address,
        "latitude": order.latitude,
        "longitude": order.longitude,
        "weight_g": order.weight_g,
        "priority": order.priority.value,
        "pickup_location_id": order.pickup_location_id,
        "confirm_location": False,
        **changes,
    }


def test_list_combines_search_rider_status_weight_priority_and_pickup_filters(client):
    with Session(engine, expire_on_commit=False) as db:
        anna = db.get(Rider, RIDER_IDS["rider_anna"])
        anna.status = RiderStatus.BUSY
        assigned = make_order(db, status=OrderStatus.ASSIGNED, weight=1300, priority=Priority.HIGH,
                              rider_id=anna.id, name="Maya Sen", address="Park Lane")
        make_order(db, status=OrderStatus.UNASSIGNED, weight=600, priority=Priority.LOW,
                   name="Riya Das", address="Other Road")
        pickup_id = PICKUP_IDS["beta_warehouse"]
        make_order(db, status=OrderStatus.ASSIGNED, weight=1600, priority=Priority.NORMAL,
                   rider_id=RIDER_IDS["rider_ben"], pickup_id=pickup_id, name="Maya Sen", address="Park Lane")

    response = client.get("/api/v1/orders", params={
        "q": "Maya", "rider_id": RIDER_IDS["rider_anna"], "rider_status": "BUSY",
        "status": "ASSIGNED", "priority": "HIGH", "pickup_location_id": PICKUP_IDS["alpha_store"],
        "assignment_state": "ASSIGNED", "min_weight_g": 1000, "max_weight_g": 1500,
    })
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    assert data["items"][0]["id"] == assigned.id
    assert data["limit"] == 50 and data["offset"] == 0


def test_search_matches_order_id_address_and_rider_name_and_no_match_is_empty(client):
    with Session(engine, expire_on_commit=False) as db:
        order = make_order(db, status=OrderStatus.ASSIGNED, rider_id=RIDER_IDS["rider_anna"], address="Willow Street")
    for term in (order.id[-8:], "Willow", "Anna Example"):
        response = client.get("/api/v1/orders", params={"q": term})
        assert response.status_code == 200
        assert [item["id"] for item in response.json()["items"]] == [order.id]
    none = client.get("/api/v1/orders", params={"q": "no such order"})
    assert none.json()["total"] == 0 and none.json()["items"] == []


def test_sorting_and_pagination_are_stable_and_return_counts(client):
    with Session(engine, expire_on_commit=False) as db:
        low = make_order(db, weight=300, priority=Priority.LOW)
        high = make_order(db, weight=900, priority=Priority.HIGH)
        normal = make_order(db, weight=500, priority=Priority.NORMAL)
    first = client.get("/api/v1/orders", params={"sort_by": "priority_high", "limit": 2, "offset": 0}).json()
    second = client.get("/api/v1/orders", params={"sort_by": "priority_high", "limit": 2, "offset": 2}).json()
    assert first["total"] == 3
    assert [item["id"] for item in first["items"]] == [high.id, normal.id]
    assert [item["id"] for item in second["items"]] == [low.id]
    heavy = client.get("/api/v1/orders", params={"sort_by": "weight_high"}).json()
    assert [item["id"] for item in heavy["items"]] == [high.id, normal.id, low.id]
    assert client.get("/api/v1/orders", params={"sort_by": "arbitrary_sql"}).status_code == 422
    assert client.get("/api/v1/orders", params={"min_weight_g": 800, "max_weight_g": 400}).status_code == 422


def test_date_range_and_assignment_state_filters(client):
    with Session(engine, expire_on_commit=False) as db:
        rider = db.get(Rider, RIDER_IDS["rider_anna"])
        assigned = make_order(db, status=OrderStatus.ASSIGNED, rider_id=rider.id)
        make_order(db)
    lower = datetime(2020, 1, 1, tzinfo=timezone.utc).isoformat()
    upper = datetime.now(timezone.utc).isoformat()
    result = client.get("/api/v1/orders", params={"assignment_state": "ASSIGNED", "created_from": lower, "created_to": upper})
    assert [item["id"] for item in result.json()["items"]] == [assigned.id]
    assert client.get("/api/v1/orders", params={"created_from": "2030-01-01T00:00:00Z", "created_to": lower}).status_code == 422


def test_edit_updates_assigned_load_emits_audit_and_details(client):
    with Session(engine, expire_on_commit=False) as db:
        order = make_order(db, status=OrderStatus.ASSIGNED, weight=1000, rider_id=RIDER_IDS["rider_anna"])
    response = client.patch(f"/api/v1/orders/{order.id}", json=edit_payload(order, weight_g=1400, priority="HIGH"))
    assert response.status_code == 200, response.text
    assert response.json()["weight_g"] == 1400
    assert response.json()["priority"] == "HIGH"
    with Session(engine, expire_on_commit=False) as db:
        rider = db.get(Rider, RIDER_IDS["rider_anna"])
        event = db.query(AuditLog).filter(AuditLog.entity_id == order.id, AuditLog.action == "order.edited").one()
        assert rider.current_load_g == 1400
        assert event.actor_type == ActorType.DISPATCHER
        assert event.details["actor_id"] == "test-dispatcher"
        assert event.details["changes"]["weight_g"] == {"old": 1000, "new": 1400}
    detail = client.get(f"/api/v1/orders/{order.id}/details")
    assert detail.status_code == 200
    assert detail.json()["assigned_rider"]["name"] == "Anna Example"
    assert detail.json()["audit_history"][0]["action"] == "order.edited"


def test_edit_rejects_invalid_values_missing_pickup_and_in_transit_state(client):
    with Session(engine, expire_on_commit=False) as db:
        order = make_order(db)
        moving = make_order(db, status=OrderStatus.IN_TRANSIT, rider_id=RIDER_IDS["rider_ben"])
    assert client.patch(f"/api/v1/orders/{order.id}", json=edit_payload(order, weight_g=0)).status_code == 422
    assert client.patch(f"/api/v1/orders/{order.id}", json=edit_payload(order, pickup_location_id="missing-pickup")).status_code == 404
    assert client.patch(f"/api/v1/orders/{moving.id}", json=edit_payload(moving, priority="HIGH")).status_code == 409


def test_address_edit_requires_location_confirmation_or_new_verified_coordinates(client):
    with Session(engine, expire_on_commit=False) as db:
        order = make_order(db)
    payload = edit_payload(order, raw_address="New confirmed road")
    blocked = client.patch(f"/api/v1/orders/{order.id}", json=payload)
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "LOCATION_CONFIRMATION_REQUIRED"

    confirmed = client.patch(f"/api/v1/orders/{order.id}", json=edit_payload(
        order, raw_address="New confirmed road", confirm_location=True,
    ))
    assert confirmed.status_code == 200
    details = client.get(f"/api/v1/orders/{order.id}/details").json()
    assert details["routing_distances"]["pickup_to_delivery_km"] is not None


def test_assigned_order_capacity_and_stale_version_are_enforced(client):
    with Session(engine, expire_on_commit=False) as db:
        rider = db.get(Rider, RIDER_IDS["rider_anna"])
        rider.capacity_g = 1500
        order = make_order(db, status=OrderStatus.ASSIGNED, weight=1200, rider_id=rider.id)
    too_heavy = client.patch(f"/api/v1/orders/{order.id}", json=edit_payload(order, weight_g=1600))
    assert too_heavy.status_code == 409
    assert too_heavy.json()["error"]["code"] == "CAPACITY_EXCEEDED"
    good = client.patch(f"/api/v1/orders/{order.id}", json=edit_payload(order, priority="HIGH"))
    assert good.status_code == 200
    stale = client.patch(f"/api/v1/orders/{order.id}", json=edit_payload(order, priority="LOW"))
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "STALE_ORDER"


def test_unplaced_coordinates_transition_only_through_valid_state_machine(client):
    with Session(engine, expire_on_commit=False) as db:
        order = make_order(db, status=OrderStatus.UNPLACED)
        order.latitude = None
        order.longitude = None
        db.commit()
        db.refresh(order)
    response = client.patch(f"/api/v1/orders/{order.id}", json=edit_payload(order, latitude=12.99, longitude=77.61))
    assert response.status_code == 200
    assert response.json()["status"] == "UNASSIGNED"
    assert response.json()["latitude"] == 12.99


def test_rider_identity_cannot_use_dispatcher_order_edit_endpoint(client):
    rider = AuthIdentity(id="rider-user", username="anna", role=UserRole.RIDER,
                         rider_id=RIDER_IDS["rider_anna"], name="Anna Example")
    with Session(engine, expire_on_commit=False) as db:
        order = make_order(db)
    app.dependency_overrides[get_current_identity] = lambda: rider
    response = client.patch(f"/api/v1/orders/{order.id}", json=edit_payload(order, priority="HIGH"))
    assert response.status_code == 403
