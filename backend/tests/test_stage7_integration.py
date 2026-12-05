"""
Stage 7 — Integration Tests against real PostgreSQL database.
Covers Phase 2 requirements:
1. order creation
2. assignment
3. capacity enforcement
4. OCR image upload
5. OCR success
6. OCR failure/retry
7. manual address fallback
8. rider disruption
9. proposal generation
10. proposal edit
11. proposal rejection
12. proposal approval
13. audit records
14. SSE events
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.db.session import SessionLocal
from app.main import app
from app.models.domain import AuditLog, Disruption, Order, PickupLocation, Proposal, Rider
from app.models.enums import OCRStatus, OrderStatus, Priority, ProposalStatus, RiderStatus
from app.services.events import event_bus


@pytest.fixture(scope="module")
def client():
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture(autouse=True)
def reset_db_state(client):
    res = client.post("/api/v1/demo/reset")
    assert res.status_code == 200


def test_order_creation_and_db_state(client):
    """1. Order creation & HTTP/PostgreSQL state."""
    with SessionLocal() as db:
        pl = db.query(PickupLocation).first()
        assert pl is not None
        pl_id = pl.id

    res = client.post(
        "/api/v1/orders",
        json={
            "pickup_location_id": pl_id,
            "weight_g": 1200,
            "priority": "HIGH",
            "raw_address": "Indiranagar 100ft Rd, Bangalore",
            "latitude": 12.9784,
            "longitude": 77.6408,
        },
    )
    assert res.status_code == 201
    data = res.json()
    order_id = data["id"]
    assert data["status"] == "UNASSIGNED"
    assert data["weight_g"] == 1200
    assert data["priority"] == "HIGH"

    # Verify PostgreSQL state
    with SessionLocal() as db:
        order = db.get(Order, order_id)
        assert order is not None
        assert order.weight_g == 1200
        assert order.status == OrderStatus.UNASSIGNED
        assert order.priority == Priority.HIGH
        assert order.latitude == 12.9784
        assert order.longitude == 77.6408

        # Check audit record
        audit = db.query(AuditLog).filter(AuditLog.entity_id == order_id, AuditLog.action == "order.created").first()
        assert audit is not None


def test_order_assignment_and_capacity_enforcement(client):
    """2 & 3. Assignment and capacity enforcement."""
    with SessionLocal() as db:
        rider = db.query(Rider).filter(Rider.status.in_([RiderStatus.AVAILABLE, RiderStatus.BUSY])).first()
        assert rider is not None
        r_id = rider.id
        cap = rider.capacity_g
        initial_load = rider.current_load_g
        pl = db.query(PickupLocation).first()

    remaining = cap - initial_load
    assert remaining >= 500

    res_create = client.post(
        "/api/v1/orders",
        json={
            "pickup_location_id": pl.id,
            "weight_g": 500,
            "priority": "NORMAL",
            "latitude": 12.9784,
            "longitude": 77.6408,
        },
    )
    order1_id = res_create.json()["id"]

    res_assign = client.post(f"/api/v1/orders/{order1_id}/assign", json={"rider_id": r_id})
    assert res_assign.status_code == 200
    assert res_assign.json()["assigned_rider_id"] == r_id
    assert res_assign.json()["status"] == "ASSIGNED"

    with SessionLocal() as db:
        r = db.get(Rider, r_id)
        assert r.current_load_g == initial_load + 500
        o = db.get(Order, order1_id)
        assert o.assigned_rider_id == r_id
        assert o.status == OrderStatus.ASSIGNED

    # Try to assign order that exceeds capacity
    exceeded_weight = cap - r.current_load_g + 1
    res_big = client.post(
        "/api/v1/orders",
        json={
            "pickup_location_id": pl.id,
            "weight_g": exceeded_weight,
            "priority": "NORMAL",
            "latitude": 12.9784,
            "longitude": 77.6408,
        },
    )
    big_order_id = res_big.json()["id"]

    res_fail = client.post(f"/api/v1/orders/{big_order_id}/assign", json={"rider_id": r_id})
    assert res_fail.status_code == 409
    err = res_fail.json()
    assert err["error"]["code"] == "CAPACITY_EXCEEDED"

    with SessionLocal() as db:
        r = db.get(Rider, r_id)
        assert r.current_load_g == initial_load + 500
        big_o = db.get(Order, big_order_id)
        assert big_o.status == OrderStatus.UNASSIGNED
        assert big_o.assigned_rider_id is None


def test_ocr_lifecycle_and_manual_address_fallback(client):
    """4, 5, 6, 7. OCR image upload, failure/retry, manual fallback."""
    with SessionLocal() as db:
        pl = db.query(PickupLocation).first()

    # Create unplaced order
    res_create = client.post(
        "/api/v1/orders",
        json={
            "pickup_location_id": pl.id,
            "weight_g": 300,
            "priority": "NORMAL",
        },
    )
    order_id = res_create.json()["id"]
    assert res_create.json()["status"] == "UNPLACED"

    # Inject OCR failure toggle
    client.post("/api/v1/demo/failure/ocr")

    # Upload dummy image
    image_content = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    res_upload = client.post(
        f"/api/v1/orders/{order_id}/address-image",
        files={"file": ("label.png", image_content, "image/png")},
    )
    assert res_upload.status_code == 502
    assert res_upload.json()["error"]["code"] == "OCR_FAILED"

    # Verify DB state preserves original image path
    with SessionLocal() as db:
        o = db.get(Order, order_id)
        assert o.source_image_path is not None
        assert o.ocr_status == OCRStatus.FAILED
        assert o.status == OrderStatus.UNPLACED
        audit = db.query(AuditLog).filter(
            AuditLog.entity_id == order_id,
            AuditLog.action == "ocr.failed",
        ).first()
        assert audit is not None

    # Retry remains available after the one-shot failure is consumed.
    res_retry = client.post(f"/api/v1/orders/{order_id}/ocr/retry")
    assert res_retry.status_code == 200
    assert res_retry.json()["order"]["ocr_status"] == "SUCCEEDED"
    assert res_retry.json()["order"]["structured_address"] is not None
    assert res_retry.json()["order"]["latitude"] is not None

    # Test manual address correction fallback (POST endpoint per API spec)
    res_manual = client.post(
        f"/api/v1/orders/{order_id}/manual-address",
        json={
            "raw_address": "Koramangala 4th Block, Bangalore",
            "latitude": 12.9352,
            "longitude": 77.6245,
        },
    )
    assert res_manual.status_code == 200
    assert res_manual.json()["status"] == "UNASSIGNED"
    assert res_manual.json()["raw_address"] == "Koramangala 4th Block, Bangalore"
    assert res_manual.json()["latitude"] == 12.9352
    assert res_manual.json()["longitude"] == 77.6245

    with SessionLocal() as db:
        o = db.get(Order, order_id)
        assert o.status == OrderStatus.UNASSIGNED
        assert o.latitude == 12.9352
        assert o.longitude == 77.6245
        audit = db.query(AuditLog).filter(
            AuditLog.entity_id == order_id,
            AuditLog.action == "order.manual_address",
        ).first()
        assert audit is not None


def test_disruption_lifecycle_proposal_edit_reject_approve(client):
    """8, 9, 10, 11, 12, 13, 14. Full proposal lifecycle, DB persistence, and SSE events."""
    received_events = []
    original_broadcast = event_bus.broadcast_sync

    def capture_broadcast(event_type: str, data: dict):
        received_events.append((event_type, data))
        original_broadcast(event_type, data)

    event_bus.broadcast_sync = capture_broadcast

    try:
        res_riders = client.get("/api/v1/riders").json()["items"]
        anna = next(r for r in res_riders if r["name"] == "[DEMO] Anna")

        # 8. Report disruption on Anna
        res_disrupt = client.post(
            f"/api/v1/riders/{anna['id']}/simulate-breakdown",
            json={"reason": "VEHICLE_BREAKDOWN"},
        )
        assert res_disrupt.status_code == 200
        disruption_id = res_disrupt.json()["disruption"]["id"]

        with SessionLocal() as db:
            r = db.get(Rider, anna["id"])
            assert r.status == RiderStatus.BROKEN
            dis = db.get(Disruption, disruption_id)
            assert dis is not None
            assert dis.rider_id == anna["id"]

        # 9. Generate proposal
        res_prop = client.post(f"/api/v1/disruptions/{disruption_id}/proposal")
        assert res_prop.status_code == 200
        prop_data = res_prop.json()["proposal"]
        proposal_id = prop_data["id"]
        assert prop_data["status"] == "PENDING"
        assert prop_data["source_rider_id"] == anna["id"]
        assert len(prop_data["proposed_changes"]) > 0

        with SessionLocal() as db:
            p = db.get(Proposal, proposal_id)
            assert p is not None
            assert p.status == ProposalStatus.PENDING

        # 10. Edit proposal (Dispatcher changes target or notes)
        current_changes = prop_data["proposed_changes"]
        carla = next(r for r in res_riders if r["name"] == "[DEMO] Carla")
        edited_changes = []
        for c in current_changes:
            edited_changes.append({
                "order_id": c["order_id"],
                "from_rider_id": anna["id"],
                "to_rider_id": carla["id"],
            })

        res_patch = client.patch(
            f"/api/v1/proposals/{proposal_id}",
            json={
                "proposed_changes": edited_changes,
                "dispatcher_note": "Reassigned everything to Carla manually",
            },
        )
        assert res_patch.status_code == 200
        assert "Dispatcher note: Reassigned everything to Carla manually" in res_patch.json()["reasoning"]

        with SessionLocal() as db:
            p = db.get(Proposal, proposal_id)
            persisted_changes = p.proposed_changes
            assert [
                {key: change[key] for key in ("order_id", "from_rider_id", "to_rider_id")}
                for change in persisted_changes
            ] == edited_changes
            assert all(
                change["reasoning"]["decision_source"] == "dispatcher_selected"
                for change in persisted_changes
            )
            audit = db.query(AuditLog).filter(
                AuditLog.entity_id == proposal_id,
                AuditLog.action == "proposal.edited",
            ).first()
            assert audit is not None

        # 11. Test Rejection flow on a newly generated proposal
        client.post("/api/v1/demo/reset")
        res_riders2 = client.get("/api/v1/riders").json()["items"]
        anna2 = next(r for r in res_riders2 if r["name"] == "[DEMO] Anna")
        res_disrupt2 = client.post(
            f"/api/v1/riders/{anna2['id']}/simulate-breakdown",
            json={"reason": "VEHICLE_BREAKDOWN"},
        )
        prop2 = client.post(f"/api/v1/disruptions/{res_disrupt2.json()['disruption']['id']}/proposal").json()["proposal"]
        prop2_id = prop2["id"]

        res_reject = client.post(
            f"/api/v1/proposals/{prop2_id}/reject",
            json={"dispatcher_note": "Rejecting AI proposal, will handle manually"},
        )
        assert res_reject.status_code == 200
        assert res_reject.json()["status"] == "REJECTED"

        with SessionLocal() as db:
            p2 = db.get(Proposal, prop2_id)
            assert p2.status == ProposalStatus.REJECTED
            audit_rej = db.query(AuditLog).filter(
                AuditLog.entity_id == prop2_id,
                AuditLog.action == "proposal.rejected",
            ).first()
            assert audit_rej is not None

        # 12. Test Approval on a clean disruption & proposal
        client.post("/api/v1/demo/reset")
        riders_clean = client.get("/api/v1/riders").json()["items"]
        anna3 = next(r for r in riders_clean if r["name"] == "[DEMO] Anna")
        dis3 = client.post(
            f"/api/v1/riders/{anna3['id']}/simulate-breakdown",
            json={"reason": "VEHICLE_BREAKDOWN"},
        ).json()["disruption"]
        prop3 = client.post(f"/api/v1/disruptions/{dis3['id']}/proposal").json()["proposal"]
        prop3_id = prop3["id"]
        changes3 = prop3["proposed_changes"]

        # Approve proposal
        res_approve = client.post(
            f"/api/v1/proposals/{prop3_id}/approve",
            json={"dispatcher_note": "Approved reassignments"},
        )
        assert res_approve.status_code == 200
        appr_data = res_approve.json()
        assert appr_data["proposal"]["status"] == "APPROVED"
        assert len(appr_data["updated_orders"]) == len(changes3)

        # 13. Verify PostgreSQL state after approval
        with SessionLocal() as db:
            p_final = db.get(Proposal, prop3_id)
            assert p_final.status == ProposalStatus.APPROVED
            assert p_final.reviewed_by == "DISPATCHER"

            for c in changes3:
                order = db.get(Order, c["order_id"])
                assert order.assigned_rider_id == c["to_rider_id"]

            anna_db = db.get(Rider, anna3["id"])
            assert anna_db.current_load_g == 0

            # Audit trail
            appr_audit = db.query(AuditLog).filter(
                AuditLog.entity_id == prop3_id,
                AuditLog.action == "proposal.approved",
            ).first()
            assert appr_audit is not None

            commit_audit = db.query(AuditLog).filter(
                AuditLog.entity_id == prop3_id,
                AuditLog.action == "reassignment.committed",
            ).first()
            assert commit_audit is not None

        # 14. Verify SSE events were emitted to the event bus
        emitted_types = [t for t, d in received_events]
        assert "DISRUPTION_CREATED" in emitted_types
        assert "PROPOSAL_CREATED" in emitted_types
        assert "PROPOSAL_REJECTED" in emitted_types
        assert "PROPOSAL_APPROVED" in emitted_types
        assert "REASSIGNMENT_COMMITTED" in emitted_types

    finally:
        event_bus.broadcast_sync = original_broadcast
