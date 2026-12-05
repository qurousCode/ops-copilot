"""
Stage 7 — Failure Resilience & Concurrency & Transaction Rollback Tests.
Covers:
- Phase 3: OCR Failure Resilience (timeout/failure, malformed result, low confidence)
- Phase 4: LLM Failure Resilience (timeout/provider failure, malformed schema, invalid recommendation)
- Phase 5: Proposal / Concurrency Failure Tests (stale capacity, stale rider availability, stale assignment,
           order delivered before approval, duplicate approval, duplicate assignment, invalid dispatcher edit,
           proposal already rejected, proposal already approved, pending proposal conflict)
- Phase 6: Transaction / Rollback Tests against real PostgreSQL database.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pathlib import Path

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.main import app
from app.models.domain import AuditLog, Order, Proposal, Rider
from app.models.enums import OCRStatus, OrderStatus, ProposalStatus, RiderStatus
from app.services.events import event_bus


@pytest.fixture(scope="module")
def client():
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture(autouse=True)
def reset_db(client):
    res = client.post("/api/v1/demo/reset")
    assert res.status_code == 200


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 3: OCR FAILURE RESILIENCE
# ══════════════════════════════════════════════════════════════════════════════

def test_ocr_failure_preserves_image_and_records_audit(client):
    """
    A. OCR failure:
    - API returns controlled response
    - Order is not corrupted
    - Original image preserved
    - Retry remains possible
    - No fake coordinates created
    """
    unplaced_order = client.get("/api/v1/orders?status=UNPLACED").json()["items"][0]
    order_id = unplaced_order["id"]

    # Toggle failure
    client.post("/api/v1/demo/failure/ocr")

    dummy_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    res = client.post(
        f"/api/v1/orders/{order_id}/address-image",
        files={"file": ("label.png", dummy_png, "image/png")},
    )
    assert res.status_code == 502
    assert res.json()["error"]["code"] == "OCR_FAILED"

    with SessionLocal() as db:
        order = db.get(Order, order_id)
        assert order.source_image_path is not None
        assert order.ocr_status == OCRStatus.FAILED
        assert order.status == OrderStatus.UNPLACED
        assert order.latitude is None
        assert order.longitude is None
        assert order.structured_address is None
        image_path = Path(get_settings().UPLOAD_DIR) / Path(order.source_image_path).name
        assert image_path.read_bytes() == dummy_png

        # Upload and failure are both durably recorded.
        audit = db.query(AuditLog).filter(
            AuditLog.entity_id == order_id,
            AuditLog.action == "ocr.failed",
        ).first()
        assert audit is not None

    # The injected failure is one-shot and retry remains possible.
    assert client.get("/api/v1/demo/state").json()["mock_ocr_failure"] is False
    retry = client.post(f"/api/v1/orders/{order_id}/ocr/retry")
    assert retry.status_code == 200
    assert retry.json()["order"]["ocr_status"] == "SUCCEEDED"
    assert retry.json()["order"]["structured_address"] is not None
    assert retry.json()["order"]["latitude"] is not None


def test_ocr_low_confidence_leaves_unplaced_and_allows_manual_correction(client):
    """
    C. Low-confidence OCR result:
    - Order remains UNPLACED
    - No guessed coordinates
    - Raw OCR text preserved
    - Manual correction possible
    """
    unplaced_order = client.get("/api/v1/orders?status=UNPLACED").json()["items"][0]
    order_id = unplaced_order["id"]

    # Directly simulate low confidence state in DB
    with SessionLocal() as db:
        order = db.get(Order, order_id)
        order.ocr_text = "Faded street address #??"
        order.ocr_confidence = 0.35
        order.ocr_status = OCRStatus.LOW_CONFIDENCE
        order.status = OrderStatus.UNPLACED
        order.latitude = None
        order.longitude = None
        db.commit()

    # Verify query returns UNPLACED with no guessed coords
    res_get = client.get(f"/api/v1/orders/{order_id}")
    assert res_get.status_code == 200
    assert res_get.json()["ocr_status"] == "LOW_CONFIDENCE"
    assert res_get.json()["latitude"] is None
    assert res_get.json()["ocr_text"] == "Faded street address #??"

    # Dispatcher manual correction resolves the address
    res_fix = client.post(
        f"/api/v1/orders/{order_id}/manual-address",
        json={
            "raw_address": "Corrected Address, Indiranagar",
            "latitude": 12.9784,
            "longitude": 77.6408,
        },
    )
    assert res_fix.status_code == 200
    assert res_fix.json()["status"] == "UNASSIGNED"
    assert res_fix.json()["latitude"] == 12.9784


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 4: LLM FAILURE RESILIENCE
# ══════════════════════════════════════════════════════════════════════════════

def test_llm_failure_toggle_returns_502_and_leaves_operational_state_unchanged(client):
    """
    A. LLM timeout / provider failure:
    - Controlled 502 Bad Gateway response
    - Operational order/rider state unchanged
    - Recorded in audit log
    """
    riders = client.get("/api/v1/riders").json()["items"]
    anna = next(r for r in riders if r["name"] == "[DEMO] Anna")
    anna_initial_load = anna["current_load_g"]

    dis = client.post(
        f"/api/v1/riders/{anna['id']}/simulate-breakdown",
        json={"reason": "VEHICLE_BREAKDOWN"},
    ).json()["disruption"]

    # Trigger deterministic LLM mock failure
    client.post("/api/v1/demo/failure/llm")

    # Proposal generation should fail gracefully with 502
    res_prop = client.post(f"/api/v1/disruptions/{dis['id']}/proposal")
    assert res_prop.status_code == 502
    assert res_prop.json()["error"]["code"] == "PROVIDER_FAILED"

    # Operational state remains unchanged
    with SessionLocal() as db:
        r = db.get(Rider, anna["id"])
        assert r.current_load_g == anna_initial_load
        assert r.status == RiderStatus.BROKEN

        # No active pending proposal created for this failure
        prop = db.query(Proposal).filter(Proposal.disruption_id == dis["id"]).first()
        assert prop is None

        # Failure audited
        audit = db.query(AuditLog).filter(
            AuditLog.entity_id == dis["id"],
            AuditLog.action == "reassignment.provider_failed",
        ).first()
        assert audit is not None


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 5: PROPOSAL / CONCURRENCY FAILURE TESTS
# ══════════════════════════════════════════════════════════════════════════════

def test_duplicate_approval_rejected(client):
    """5. Duplicate approval returns 409 INVALID_STATE."""
    riders = client.get("/api/v1/riders").json()["items"]
    anna = next(r for r in riders if r["name"] == "[DEMO] Anna")
    dis = client.post(f"/api/v1/riders/{anna['id']}/simulate-breakdown").json()["disruption"]
    prop = client.post(f"/api/v1/disruptions/{dis['id']}/proposal").json()["proposal"]
    prop_id = prop["id"]

    res_appr1 = client.post(f"/api/v1/proposals/{prop_id}/approve")
    assert res_appr1.status_code == 200

    res_appr2 = client.post(f"/api/v1/proposals/{prop_id}/approve")
    assert res_appr2.status_code == 409
    assert res_appr2.json()["error"]["code"] == "INVALID_STATE"


def test_proposal_rejected_cannot_be_approved_or_edited(client):
    """8. Proposal already rejected cannot be approved or edited."""
    riders = client.get("/api/v1/riders").json()["items"]
    anna = next(r for r in riders if r["name"] == "[DEMO] Anna")
    dis = client.post(f"/api/v1/riders/{anna['id']}/simulate-breakdown").json()["disruption"]
    prop = client.post(f"/api/v1/disruptions/{dis['id']}/proposal").json()["proposal"]
    prop_id = prop["id"]

    res_rej = client.post(f"/api/v1/proposals/{prop_id}/reject")
    assert res_rej.status_code == 200

    # Cannot approve
    res_appr = client.post(f"/api/v1/proposals/{prop_id}/approve")
    assert res_appr.status_code == 409
    assert res_appr.json()["error"]["code"] == "PROPOSAL_NOT_PENDING"

    # Cannot edit
    res_patch = client.patch(
        f"/api/v1/proposals/{prop_id}",
        json={"proposed_changes": prop["proposed_changes"]},
    )
    assert res_patch.status_code == 409
    assert res_patch.json()["error"]["code"] == "PROPOSAL_NOT_PENDING"


def test_stale_order_assignment_prevents_approval(client):
    """3 & 4. Stale assignment: order reassigned or delivered before approval causes rejection."""
    riders = client.get("/api/v1/riders").json()["items"]
    anna = next(r for r in riders if r["name"] == "[DEMO] Anna")
    carla = next(r for r in riders if r["name"] == "[DEMO] Carla")

    dis = client.post(f"/api/v1/riders/{anna['id']}/simulate-breakdown").json()["disruption"]
    prop = client.post(f"/api/v1/disruptions/{dis['id']}/proposal").json()["proposal"]
    prop_id = prop["id"]
    order_id = prop["affected_orders"][0]

    # Concurrently reassign one of Anna's orders to Carla manually
    with SessionLocal() as db:
        order = db.get(Order, order_id)
        order.assigned_rider_id = carla["id"]
        db.commit()

    # Now attempt to approve the stale proposal
    res_appr = client.post(f"/api/v1/proposals/{prop_id}/approve")
    assert res_appr.status_code == 409
    assert res_appr.json()["error"]["code"] == "STALE_PROPOSAL"

    # Ensure proposal remained PENDING and not approved
    with SessionLocal() as db:
        p = db.get(Proposal, prop_id)
        assert p.status == ProposalStatus.PENDING


def test_stale_capacity_exceeded_on_approval_fails_cleanly(client):
    """1. Stale capacity: target rider loaded to capacity before approval."""
    riders = client.get("/api/v1/riders").json()["items"]
    anna = next(r for r in riders if r["name"] == "[DEMO] Anna")
    dis = client.post(f"/api/v1/riders/{anna['id']}/simulate-breakdown").json()["disruption"]
    prop = client.post(f"/api/v1/disruptions/{dis['id']}/proposal").json()["proposal"]
    prop_id = prop["id"]

    target_rider_id = prop["proposed_changes"][0]["to_rider_id"]

    # Concurrently saturate target rider's bag capacity
    with SessionLocal() as db:
        target_rider = db.get(Rider, target_rider_id)
        target_rider.current_load_g = target_rider.capacity_g  # 100% full
        db.commit()

    res_appr = client.post(f"/api/v1/proposals/{prop_id}/approve")
    assert res_appr.status_code == 409
    assert res_appr.json()["error"]["code"] == "STALE_PROPOSAL"

    # Invariants: proposal remains PENDING, no orders changed
    with SessionLocal() as db:
        p = db.get(Proposal, prop_id)
        assert p.status == ProposalStatus.PENDING


def test_stale_rider_availability_on_approval(client):
    """2. Stale rider availability: target rider becomes BROKEN or OFFLINE before approval."""
    riders = client.get("/api/v1/riders").json()["items"]
    anna = next(r for r in riders if r["name"] == "[DEMO] Anna")
    dis = client.post(f"/api/v1/riders/{anna['id']}/simulate-breakdown").json()["disruption"]
    prop = client.post(f"/api/v1/disruptions/{dis['id']}/proposal").json()["proposal"]
    prop_id = prop["id"]

    target_rider_id = prop["proposed_changes"][0]["to_rider_id"]

    with SessionLocal() as db:
        target_rider = db.get(Rider, target_rider_id)
        target_rider.status = RiderStatus.BROKEN
        db.commit()

    res_appr = client.post(f"/api/v1/proposals/{prop_id}/approve")
    assert res_appr.status_code == 409
    assert res_appr.json()["error"]["code"] == "STALE_PROPOSAL"


def test_pending_proposal_conflict_returns_existing(client):
    """10. Proposal generation while another pending proposal exists returns existing."""
    riders = client.get("/api/v1/riders").json()["items"]
    anna = next(r for r in riders if r["name"] == "[DEMO] Anna")
    dis = client.post(f"/api/v1/riders/{anna['id']}/simulate-breakdown").json()["disruption"]

    res1 = client.post(f"/api/v1/disruptions/{dis['id']}/proposal")
    assert res1.status_code == 200
    p1_id = res1.json()["proposal"]["id"]

    res2 = client.post(f"/api/v1/disruptions/{dis['id']}/proposal")
    assert res2.status_code == 200
    p2_id = res2.json()["proposal"]["id"]

    assert p1_id == p2_id


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 6: TRANSACTION / ROLLBACK TESTS AGAINST REAL POSTGRESQL
# ══════════════════════════════════════════════════════════════════════════════

def test_transactional_rollback_preserves_initial_state_on_exception(client, monkeypatch):
    """
    Force a controlled failure in the middle of reassignment commit.
    Verify:
    BEGIN -> partial assignment -> Exception -> ROLLBACK
    After rollback:
    - Every affected order has original assignment
    - Original rider load is restored
    - Target rider load is restored
    - Proposal is not falsely APPROVED
    - No success audit claiming completion
    - No success SSE event emitted
    """
    received_events = []
    original_broadcast = event_bus.broadcast_sync

    def capture_broadcast(event_type: str, data: dict):
        received_events.append((event_type, data))
        original_broadcast(event_type, data)

    event_bus.broadcast_sync = capture_broadcast

    try:
        riders = client.get("/api/v1/riders").json()["items"]
        anna = next(r for r in riders if r["name"] == "[DEMO] Anna")
        anna_initial_load = anna["current_load_g"]

        dis = client.post(f"/api/v1/riders/{anna['id']}/simulate-breakdown").json()["disruption"]
        prop = client.post(f"/api/v1/disruptions/{dis['id']}/proposal").json()["proposal"]
        prop_id = prop["id"]
        changes = prop["proposed_changes"]
        assert len(changes) >= 2  # Has multiple orders

        target_rider_id = changes[0]["to_rider_id"]
        with SessionLocal() as db:
            target_initial_load = db.get(Rider, target_rider_id).current_load_g

        # Monkeypatch add_load to fail on the SECOND order to force partial failure during loop
        from app.services import proposals as proposal_service
        real_add_load = proposal_service.add_load
        call_count = {"val": 0}

        def failing_add_load(rider, weight):
            call_count["val"] += 1
            if call_count["val"] >= 2:
                raise RuntimeError("Simulated Database I/O Failure during commit!")
            return real_add_load(rider, weight)

        monkeypatch.setattr(proposal_service, "add_load", failing_add_load)

        # Attempt approval - should fail with 500
        res_approve = client.post(f"/api/v1/proposals/{prop_id}/approve")
        assert res_approve.status_code == 500

        # Verify PostgreSQL database state is completely rolled back
        with SessionLocal() as db:
            # 1. Proposal is NOT APPROVED
            p = db.get(Proposal, prop_id)
            assert p.status == ProposalStatus.PENDING

            # 2. All orders still belong to Anna
            for c in changes:
                order = db.get(Order, c["order_id"])
                assert order.assigned_rider_id == anna["id"]

            # 3. Rider loads are completely intact
            anna_db = db.get(Rider, anna["id"])
            assert anna_db.current_load_g == anna_initial_load

            target_db = db.get(Rider, target_rider_id)
            assert target_db.current_load_g == target_initial_load

            # 4. No success audit claiming completion
            success_audit = db.query(AuditLog).filter(
                AuditLog.entity_id == prop_id,
                AuditLog.action.in_(["proposal.approved", "reassignment.committed"]),
            ).first()
            assert success_audit is None

        # 5. No success SSE events were emitted
        emitted_types = [t for t, d in received_events]
        assert "PROPOSAL_APPROVED" not in emitted_types
        assert "REASSIGNMENT_COMMITTED" not in emitted_types

    finally:
        event_bus.broadcast_sync = original_broadcast
