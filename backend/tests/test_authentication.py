"""Session authentication and rider-scope API tests."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.seed import load_seed_data
from app.db.session import Base, get_db
from app.main import app
from app.models.domain import AuthUser
from app.models.enums import UserRole
from app.services.authentication import get_current_identity, hash_password

engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
ANNA_ID = "22222222-0000-0000-0000-000000000001"
BEN_ID = "22222222-0000-0000-0000-000000000002"


@pytest.fixture
def client():
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        load_seed_data(db, skip_if_exists=False)
        db.add_all([
            AuthUser(username="anna", password_hash=hash_password("correct-horse-battery"), role=UserRole.RIDER, rider_id=ANNA_ID),
            AuthUser(username="dispatcher", password_hash=hash_password("dispatch-password-123"), role=UserRole.DISPATCHER),
        ])
        db.commit()

    def override_get_db():
        with Session(engine) as db:
            yield db

    # Replace the compatibility override installed for older domain tests.
    app.dependency_overrides.pop(get_current_identity, None)
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_current_identity, None)
    Base.metadata.drop_all(engine)


def login(client: TestClient, username: str = "anna", password: str = "correct-horse-battery"):
    return client.post("/api/v1/auth/login", json={"username": username, "password": password})


def test_login_rejects_bad_password_and_does_not_issue_session(client):
    response = login(client, password="incorrect-password")
    assert response.status_code == 401
    assert "set-cookie" not in response.headers


def test_unsafe_browser_request_from_untrusted_origin_is_rejected(client):
    response = client.post(
        "/api/v1/auth/login",
        json={"username": "anna", "password": "correct-horse-battery"},
        headers={"Origin": "https://untrusted.example"},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ORIGIN_NOT_ALLOWED"


def test_valid_login_returns_current_user_and_cookie_session(client):
    response = login(client)
    assert response.status_code == 200
    assert response.json() == {
        "id": response.json()["id"], "username": "anna", "name": "[DEMO] Anna",
        "role": "RIDER", "rider_id": ANNA_ID,
    }
    assert "httponly" in response.headers["set-cookie"].lower()
    assert "password_hash" not in response.text

    current = client.get("/api/v1/auth/me")
    assert current.status_code == 200
    assert current.json()["rider_id"] == ANNA_ID


def test_https_reverse_proxy_gets_secure_cookie(client):
    response = client.post(
        "/api/v1/auth/login",
        json={"username": "anna", "password": "correct-horse-battery"},
        headers={"X-Forwarded-Proto": "https"},
    )
    assert response.status_code == 200
    assert "secure" in response.headers["set-cookie"].lower()


def test_rider_is_limited_to_own_dashboard_orders_and_actions(client):
    assert login(client).status_code == 200
    dashboard = client.get("/api/v1/rider/me/dashboard")
    assert dashboard.status_code == 200
    own_order_ids = {order["id"] for order in dashboard.json()["active_orders"]}
    assert own_order_ids

    with Session(engine) as db:
        from app.models.domain import Order
        another_rider_order = db.query(Order).filter(Order.assigned_rider_id == BEN_ID).first()
        assert another_rider_order is not None
        other_order_id = another_rider_order.id

    assert other_order_id not in own_order_ids
    forbidden_detail = client.get(f"/api/v1/orders/{other_order_id}")
    assert forbidden_detail.status_code == 403
    forbidden_action = client.post(
        f"/api/v1/rider/me/orders/{other_order_id}/status",
        json={"status": "DELIVERED"},
    )
    assert forbidden_action.status_code == 404


def test_rider_can_start_and_complete_own_order_and_history_remains_scoped(client):
    assert login(client).status_code == 200
    dashboard = client.get("/api/v1/rider/me/dashboard").json()
    order = next(order for order in dashboard["active_orders"] if order["status"] == "ASSIGNED")
    initial_load = dashboard["rider"]["current_load_g"]

    started = client.post(
        f"/api/v1/rider/me/orders/{order['id']}/status", json={"status": "IN_TRANSIT"}
    )
    assert started.status_code == 200
    assert started.json()["status"] == "IN_TRANSIT"
    delivered = client.post(
        f"/api/v1/rider/me/orders/{order['id']}/status", json={"status": "DELIVERED"}
    )
    assert delivered.status_code == 200
    assert delivered.json()["status"] == "DELIVERED"
    assert delivered.json()["assigned_rider_id"] == ANNA_ID
    assert delivered.json()["completed_by_rider_id"] == ANNA_ID
    assert delivered.json()["delivered_at"]
    assert delivered.json()["rider"]["current_load_g"] == initial_load - order["weight_g"]

    duplicate = client.post(
        f"/api/v1/rider/me/orders/{order['id']}/status", json={"status": "DELIVERED"}
    )
    assert duplicate.status_code == 409

    updated_dashboard = client.get("/api/v1/rider/me/dashboard").json()
    assert order["id"] not in {item["id"] for item in updated_dashboard["active_orders"]}
    historical = next(item for item in updated_dashboard["order_history"] if item["id"] == order["id"])
    assert historical["delivered_at"] == delivered.json()["delivered_at"]
    assert updated_dashboard["rider"]["current_load_g"] == initial_load - order["weight_g"]

    with Session(engine) as db:
        from app.models.domain import AuditLog, Order
        stored = db.get(Order, order["id"])
        assert stored.status.value == "DELIVERED"
        assert stored.assigned_rider_id == ANNA_ID
        assert stored.delivered_at is not None
        assert db.query(AuditLog).filter_by(entity_id=order["id"], action="order.delivered").count() == 1


def test_rider_cannot_complete_an_order_before_starting_it(client):
    assert login(client).status_code == 200
    dashboard = client.get("/api/v1/rider/me/dashboard").json()
    assigned = next(order for order in dashboard["active_orders"] if order["status"] == "ASSIGNED")
    response = client.post(
        f"/api/v1/rider/me/orders/{assigned['id']}/status", json={"status": "DELIVERED"}
    )
    assert response.status_code == 409
    with Session(engine) as db:
        from app.models.domain import Order
        assert db.get(Order, assigned["id"]).status.value == "ASSIGNED"


def test_unauthenticated_requests_are_blocked_and_logout_revokes_session(client):
    assert client.get("/api/v1/dashboard").status_code == 401
    assert client.get("/api/v1/rider/me/dashboard").status_code == 401
    assert login(client).status_code == 200
    assert client.post("/api/v1/auth/logout").status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401


def test_dispatcher_role_retains_operations_dashboard(client):
    response = login(client, "dispatcher", "dispatch-password-123")
    assert response.status_code == 200
    assert response.json()["role"] == "DISPATCHER"
    assert client.get("/api/v1/dashboard").status_code == 200
    assert client.get("/api/v1/rider/me/dashboard").status_code == 403


def test_dispatcher_demo_reset_keeps_deterministic_rider_login_link(client):
    assert login(client, "dispatcher", "dispatch-password-123").status_code == 200
    reset = client.post("/api/v1/demo/reset")
    assert reset.status_code == 200
    assert reset.json()["riders"] == 4

    assert login(client).status_code == 200
    dashboard = client.get("/api/v1/rider/me/dashboard")
    assert dashboard.status_code == 200
    assert dashboard.json()["rider"]["id"] == ANNA_ID


def test_rider_sse_filter_drops_other_riders_and_sanitizes_reassignment():
    from app.services.authentication import AuthIdentity
    from app.services.events import _rider_event

    identity = AuthIdentity("user", "anna", UserRole.RIDER, ANNA_ID, "Anna")
    assert _rider_event(identity, "RIDER_UPDATED", {"rider_id": BEN_ID, "status": "BROKEN"}) is None
    assert _rider_event(identity, "ORDER_UPDATED", {
        "order_id": "private-order", "status": "ASSIGNED", "assigned_rider_id": BEN_ID,
    }) is None
    filtered = _rider_event(identity, "ORDER_UPDATED", {
        "order_id": "own-order", "status": "ASSIGNED", "assigned_rider_id": BEN_ID,
        "previous_rider_id": ANNA_ID,
    })
    assert filtered == ("ORDER_UPDATED", {
        "order_id": "own-order", "status": "ASSIGNED", "assigned_to_me": False,
    })
    delivered = _rider_event(identity, "ORDER_UPDATED", {
        "order_id": "delivered-order", "status": "DELIVERED",
        "assigned_rider_id": ANNA_ID, "completed_by_rider_id": ANNA_ID,
        "delivered_at": "2026-10-06T10:30:00+00:00",
    })
    assert delivered == ("ORDER_UPDATED", {
        "order_id": "delivered-order", "status": "DELIVERED", "assigned_to_me": True,
    })
