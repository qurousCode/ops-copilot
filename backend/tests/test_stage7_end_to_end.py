"""
Stage 7 — Phase 9: Complete End-to-End Scenario Test.

Exact required path:
seed
-> order visible
-> assign
-> upload address image
-> OCR
-> structured address
-> map marker
-> rider breakdown
-> proposal
-> dispatcher edit
-> approval
-> order/rider state update
-> audit trail.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.db.session import SessionLocal
from app.main import app
from app.models.domain import AuditLog, Order, Rider
from app.models.enums import OrderStatus, RiderStatus
from app.services.events import event_bus


@pytest.fixture(scope="module")
def client():
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def test_complete_end_to_end_scenario(client):
    """Executes the exact end-to-end path required by Stage 7 specification."""
    # 0. SSE event capture
    emitted_events = []
    original_broadcast = event_bus.broadcast_sync

    def capture_broadcast(event_type: str, data: dict):
        emitted_events.append((event_type, data))
        original_broadcast(event_type, data)

    event_bus.broadcast_sync = capture_broadcast

    try:
        # Step 1: SEED
        res_reset = client.post("/api/v1/demo/reset")
        assert res_reset.status_code == 200
        seed_data = res_reset.json()
        assert seed_data["riders"] == 4
        assert seed_data["pickup_locations"] == 3
        assert seed_data["orders"] == 24

        # Step 2: ORDER VISIBLE
        # Verify initial orders in PostgreSQL
        with SessionLocal() as db:
            orders_count = db.query(Order).count()
            assert orders_count == 24

        # Create a new delivery order to trace end-to-end
        pickups = client.get("/api/v1/pickup-locations").json()["items"]
        alpha_store = pickups[0]

        res_order = client.post(
            "/api/v1/orders",
            json={
                "pickup_location_id": alpha_store["id"],
                "weight_g": 650,
                "priority": "HIGH",
                "latitude": 23.8,
                "longitude": 86.44,
            },
        )
        assert res_order.status_code == 201
        order_data = res_order.json()
        e2e_order_id = order_data["id"]
        assert order_data["status"] == "UNASSIGNED"

        # Verify order is queryable / visible
        res_get_order = client.get(f"/api/v1/orders/{e2e_order_id}")
        assert res_get_order.status_code == 200
        assert res_get_order.json()["id"] == e2e_order_id

        # Step 3: ASSIGN before image intake, as the operational path requires.
        riders = client.get("/api/v1/riders").json()["items"]
        anna = next(r for r in riders if r["name"] == "[DEMO] Anna")
        res_assign = client.post(
            f"/api/v1/orders/{e2e_order_id}/assign",
            json={"rider_id": anna["id"]},
        )
        assert res_assign.status_code == 200
        assert res_assign.json()["status"] == "ASSIGNED"

        # Step 4: UPLOAD ADDRESS IMAGE -> explicitly-labelled mock OCR -> address -> map
        # Create dummy PNG image bytes
        image_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        res_upload = client.post(
            f"/api/v1/orders/{e2e_order_id}/address-image",
            files={"file": ("label.png", image_bytes, "image/png")},
        )
        assert res_upload.status_code == 200
        upload_json = res_upload.json()
        assert upload_json["order"]["source_image_path"] is not None

        placed_order = upload_json["order"]
        assert placed_order["ocr_status"] == "SUCCEEDED"
        assert placed_order["status"] == "ASSIGNED"
        assert placed_order["ocr_text"] == "12 Ramakrishna Road, Dhanbad, Jharkhand"
        assert placed_order["structured_address"]["street"] == "Ramakrishna Road"
        assert placed_order["latitude"] == 23.8
        assert placed_order["longitude"] == 86.44

        # Verify Map Marker data in Dashboard
        dash = client.get("/api/v1/dashboard").json()
        dash_order = next(o for o in dash["orders"] if o["id"] == e2e_order_id)
        assert dash_order["latitude"] == 23.8
        assert dash_order["longitude"] == 86.44
        assert dash_order["assigned_rider_id"] == anna["id"]

        with SessionLocal() as db:
            o_db = db.get(Order, e2e_order_id)
            assert o_db.status == OrderStatus.ASSIGNED
            assert o_db.assigned_rider_id == anna["id"]

        # Step 5: RIDER BREAKDOWN
        res_disrupt = client.post(
            f"/api/v1/riders/{anna['id']}/simulate-breakdown",
            json={"reason": "VEHICLE_BREAKDOWN"},
        )
        assert res_disrupt.status_code == 200
        disruption_id = res_disrupt.json()["disruption"]["id"]

        with SessionLocal() as db:
            r_db = db.get(Rider, anna["id"])
            assert r_db.status == RiderStatus.BROKEN

        # Step 6: PROPOSAL
        res_prop = client.post(f"/api/v1/disruptions/{disruption_id}/proposal")
        assert res_prop.status_code == 200
        prop = res_prop.json()["proposal"]
        prop_id = prop["id"]
        assert prop["status"] == "PENDING"
        assert prop["source_rider_id"] == anna["id"]
        assert e2e_order_id in prop["affected_orders"]

        # Step 7: DISPATCHER EDIT
        # Explicitly assign e2e_order_id to Carla
        carla = next(r for r in riders if r["name"] == "[DEMO] Carla")
        edited_changes = []
        for c in prop["proposed_changes"]:
            target_rider = carla["id"] if c["order_id"] == e2e_order_id else c["to_rider_id"]
            edited_changes.append({
                "order_id": c["order_id"],
                "from_rider_id": anna["id"],
                "to_rider_id": target_rider,
            })

        res_patch = client.patch(
            f"/api/v1/proposals/{prop_id}",
            json={
                "proposed_changes": edited_changes,
                "dispatcher_note": "Reassigned e2e order specifically to Carla",
            },
        )
        assert res_patch.status_code == 200
        assert "Dispatcher note: Reassigned e2e order specifically to Carla" in res_patch.json()["reasoning"]

        # Step 8: APPROVAL
        res_appr = client.post(
            f"/api/v1/proposals/{prop_id}/approve",
            json={"dispatcher_note": "Approved dispatcher-edited reassignments"},
        )
        assert res_appr.status_code == 200
        assert res_appr.json()["proposal"]["status"] == "APPROVED"

        # Step 9: ORDER/RIDER STATE UPDATE
        with SessionLocal() as db:
            final_order = db.get(Order, e2e_order_id)
            assert final_order.assigned_rider_id == carla["id"]
            assert final_order.status == OrderStatus.ASSIGNED

            anna_final = db.get(Rider, anna["id"])
            assert anna_final.current_load_g == 0  # Offloaded

            carla_final = db.get(Rider, carla["id"])
            assert carla_final.current_load_g > carla["current_load_g"]

        # Step 10: AUDIT TRAIL
        with SessionLocal() as db:
            audits = db.query(AuditLog).all()
            actions = [a.action for a in audits]

            # Verify complete audit lineage
            assert "order.created" in actions
            assert "ocr.image_uploaded" in actions
            assert "ocr.completed" in actions
            assert "address.structuring_completed" in actions
            assert "geocoding.completed" in actions
            assert "order.assigned" in actions
            ocr_audit = next(a for a in audits if a.entity_id == e2e_order_id and a.action == "ocr.completed")
            assert ocr_audit.details["provider"] == "mock_ocr"
            assert "disruption.created" in actions
            assert "proposal.created" in actions
            assert "proposal.edited" in actions
            assert "proposal.approved" in actions
            assert "reassignment.committed" in actions

        # Step 11: REALTIME SSE EVENTS EMITTED
        emitted_types = [t for t, d in emitted_events]
        assert "DISRUPTION_CREATED" in emitted_types
        assert "RIDER_UPDATED" in emitted_types
        assert "ORDER_ASSIGNED" in emitted_types
        assert "OCR_UPDATED" in emitted_types
        assert "ORDER_UPDATED" in emitted_types
        assert "AUDIT_CREATED" in emitted_types
        assert "PROPOSAL_CREATED" in emitted_types
        assert "PROPOSAL_UPDATED" in emitted_types
        assert "PROPOSAL_APPROVED" in emitted_types
        assert "REASSIGNMENT_COMMITTED" in emitted_types

    finally:
        event_bus.broadcast_sync = original_broadcast
