"""
Stage 7 — Unit Tests: Proposal Validation, OCR, LLM Provider.
Phase 1D, 1E, 1F of the Stage 7 acceptance criteria.
"""
from __future__ import annotations

import io
import os
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_stage7_unit2.db")
os.environ.setdefault("DEMO_MODE", "true")

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.session import Base, get_db
from app.db.seed import load_seed_data
from app.main import app
from app.models.domain import Order
from app.models.enums import OCRStatus

TEST_SQLITE_URL = "sqlite:///:memory:"
test_engine = create_engine(
    TEST_SQLITE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.create_all(test_engine)
    with Session(test_engine) as session:
        load_seed_data(session, skip_if_exists=False)
        session.commit()
    yield
    Base.metadata.drop_all(test_engine)


@pytest.fixture()
def client():
    def override_get_db():
        with Session(test_engine) as session:
            yield session
    app.dependency_overrides[get_db] = override_get_db
    from fastapi.testclient import TestClient
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.clear()


def _anna(client):
    return next(r for r in client.get("/api/v1/riders").json()["items"] if r["name"] == "[DEMO] Anna")

def _ben(client):
    return next(r for r in client.get("/api/v1/riders").json()["items"] if r["name"] == "[DEMO] Ben")

def _breakdown(client, rider_id):
    res = client.post(f"/api/v1/riders/{rider_id}/simulate-breakdown", json={"reason": "VEHICLE_BREAKDOWN"})
    assert res.status_code == 200
    return res.json()["disruption"]

def _proposal(client, disruption_id):
    res = client.post(f"/api/v1/disruptions/{disruption_id}/proposal")
    assert res.status_code == 200
    return res.json()["proposal"]

def _first_pickup_id(client):
    return client.get("/api/v1/pickup-locations").json()["items"][0]["id"]


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 1D — PROPOSAL VALIDATION UNIT TESTS
# ══════════════════════════════════════════════════════════════════════════════

class TestProposalValidationUnit:

    def test_pending_only_can_be_approved(self, client):
        anna = _anna(client)
        d = _breakdown(client, anna["id"])
        prop = _proposal(client, d["id"])
        client.post(f"/api/v1/proposals/{prop['id']}/reject")
        res = client.post(f"/api/v1/proposals/{prop['id']}/approve")
        assert res.status_code == 409

    def test_pending_only_can_be_rejected(self, client):
        anna = _anna(client)
        d = _breakdown(client, anna["id"])
        prop = _proposal(client, d["id"])
        client.post(f"/api/v1/proposals/{prop['id']}/approve")
        res = client.post(f"/api/v1/proposals/{prop['id']}/reject")
        assert res.status_code == 409

    def test_duplicate_approval_returns_409(self, client):
        anna = _anna(client)
        d = _breakdown(client, anna["id"])
        prop = _proposal(client, d["id"])
        res1 = client.post(f"/api/v1/proposals/{prop['id']}/approve")
        assert res1.status_code == 200
        res2 = client.post(f"/api/v1/proposals/{prop['id']}/approve")
        assert res2.status_code == 409
        assert res2.json()["error"]["code"] == "INVALID_STATE"

    def test_invalid_dispatcher_edit_unknown_rider(self, client):
        anna = _anna(client)
        d = _breakdown(client, anna["id"])
        prop = _proposal(client, d["id"])
        if not prop["proposed_changes"]:
            pytest.skip("No proposed changes")
        change = prop["proposed_changes"][0]
        invalid = dict(change, to_rider_id="does-not-exist")
        res = client.patch(f"/api/v1/proposals/{prop['id']}", json={"proposed_changes": [invalid]})
        assert res.status_code == 422
        assert res.json()["error"]["code"] == "INVALID_CANDIDATE"

    def test_proposal_generation_while_pending_returns_existing(self, client):
        anna = _anna(client)
        d = _breakdown(client, anna["id"])
        p1 = _proposal(client, d["id"])
        p2 = _proposal(client, d["id"])
        assert p1["id"] == p2["id"]

    def test_proposal_rejected_cannot_be_edited(self, client):
        anna = _anna(client)
        d = _breakdown(client, anna["id"])
        prop = _proposal(client, d["id"])
        client.post(f"/api/v1/proposals/{prop['id']}/reject")
        res = client.patch(f"/api/v1/proposals/{prop['id']}",
                           json={"proposed_changes": prop["proposed_changes"]})
        assert res.status_code == 409
        assert res.json()["error"]["code"] == "PROPOSAL_NOT_PENDING"

    def test_proposal_for_nonexistent_disruption_returns_404(self, client):
        res = client.post("/api/v1/disruptions/does-not-exist/proposal")
        assert res.status_code == 404


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 1E — OCR / ADDRESS UNIT TESTS
# ══════════════════════════════════════════════════════════════════════════════

class TestOCRUnit:

    def test_upload_runs_address_pipeline(self, client):
        pickup_id = _first_pickup_id(client)
        order_res = client.post("/api/v1/orders",
            json={"pickup_location_id": pickup_id, "weight_g": 500})
        oid = order_res.json()["id"]
        res = client.post(f"/api/v1/orders/{oid}/address-image",
            files={"file": ("label.jpg", io.BytesIO(b"fake"), "image/jpeg")})
        assert res.status_code == 200
        assert res.json()["order"]["ocr_status"] == "SUCCEEDED"
        assert res.json()["order"]["ocr_text"]
        assert res.json()["order"]["structured_address"] is not None
        assert res.json()["order"]["latitude"] is not None

    def test_upload_preserves_original_image_path(self, client):
        pickup_id = _first_pickup_id(client)
        order_res = client.post("/api/v1/orders",
            json={"pickup_location_id": pickup_id, "weight_g": 500})
        oid = order_res.json()["id"]
        res = client.post(f"/api/v1/orders/{oid}/address-image",
            files={"file": ("photo.jpg", io.BytesIO(b"img"), "image/jpeg")})
        assert res.json()["order"]["source_image_path"] is not None

    def test_retry_requires_existing_image(self, client):
        pickup_id = _first_pickup_id(client)
        order_res = client.post("/api/v1/orders",
            json={"pickup_location_id": pickup_id, "weight_g": 500})
        oid = order_res.json()["id"]
        res = client.post(f"/api/v1/orders/{oid}/ocr/retry")
        assert res.status_code == 400
        assert res.json()["error"]["code"] == "INVALID_STATE"

    def test_retry_after_upload_runs_address_pipeline(self, client):
        pickup_id = _first_pickup_id(client)
        order_res = client.post("/api/v1/orders",
            json={"pickup_location_id": pickup_id, "weight_g": 500})
        oid = order_res.json()["id"]
        client.post(f"/api/v1/orders/{oid}/address-image",
            files={"file": ("label.jpg", io.BytesIO(b"img"), "image/jpeg")})
        res = client.post(f"/api/v1/orders/{oid}/ocr/retry")
        assert res.status_code == 200
        assert res.json()["order"]["ocr_status"] == "SUCCEEDED"
        assert res.json()["order"]["structured_address"] is not None
        assert res.json()["order"]["latitude"] is not None

    def test_no_fabricated_coordinates_on_unplaced_order(self, client):
        pickup_id = _first_pickup_id(client)
        res = client.post("/api/v1/orders",
            json={"pickup_location_id": pickup_id, "weight_g": 300})
        o = res.json()
        assert o["status"] == "UNPLACED"
        assert o["latitude"] is None
        assert o["longitude"] is None

    def test_manual_correction_transitions_to_unassigned(self, client):
        pickup_id = _first_pickup_id(client)
        order_res = client.post("/api/v1/orders",
            json={"pickup_location_id": pickup_id, "weight_g": 500})
        oid = order_res.json()["id"]
        res = client.post(f"/api/v1/orders/{oid}/manual-address", json={
            "raw_address": "25 Main St",
            "latitude": 12.95,
            "longitude": 77.60,
        })
        assert res.status_code == 200
        assert res.json()["status"] == "UNASSIGNED"
        assert res.json()["ocr_status"] == "MANUAL"
        assert res.json()["latitude"] == 12.95

    def test_manual_correction_without_coords_stays_unplaced(self, client):
        pickup_id = _first_pickup_id(client)
        order_res = client.post("/api/v1/orders",
            json={"pickup_location_id": pickup_id, "weight_g": 500})
        oid = order_res.json()["id"]
        res = client.post(f"/api/v1/orders/{oid}/manual-address", json={
            "raw_address": "Unknown street",
        })
        assert res.status_code == 200
        assert res.json()["status"] == "UNPLACED"
        assert res.json()["latitude"] is None

    def test_ocr_audit_trail_recorded(self, client):
        pickup_id = _first_pickup_id(client)
        order_res = client.post("/api/v1/orders",
            json={"pickup_location_id": pickup_id, "weight_g": 500})
        oid = order_res.json()["id"]
        client.post(f"/api/v1/orders/{oid}/address-image",
            files={"file": ("label.jpg", io.BytesIO(b"img"), "image/jpeg")})
        audits = client.get("/api/v1/audit?limit=200").json()["items"]
        assert any(a["action"] == "ocr.image_uploaded" and a["entity_id"] == oid for a in audits)

    def test_unsupported_image_extension_rejected(self, client):
        pickup_id = _first_pickup_id(client)
        order_res = client.post("/api/v1/orders",
            json={"pickup_location_id": pickup_id, "weight_g": 500})
        oid = order_res.json()["id"]
        res = client.post(f"/api/v1/orders/{oid}/address-image",
            files={"file": ("label.exe", io.BytesIO(b"exe"), "application/octet-stream")})
        assert res.status_code == 400

    def test_ocr_failed_no_partial_address_mutation(self, client):
        pickup_id = _first_pickup_id(client)
        order_res = client.post("/api/v1/orders",
            json={"pickup_location_id": pickup_id, "weight_g": 400})
        oid = order_res.json()["id"]
        with Session(test_engine) as session:
            order = session.get(Order, oid)
            order.ocr_status = OCRStatus.FAILED
            session.commit()
        check = client.get(f"/api/v1/orders/{oid}").json()
        assert check["structured_address"] is None

    def test_low_confidence_no_guessed_coords(self, client):
        pickup_id = _first_pickup_id(client)
        order_res = client.post("/api/v1/orders",
            json={"pickup_location_id": pickup_id, "weight_g": 400})
        oid = order_res.json()["id"]
        with Session(test_engine) as session:
            order = session.get(Order, oid)
            order.ocr_status = OCRStatus.LOW_CONFIDENCE
            order.ocr_text = "12 somwhere st"
            order.ocr_confidence = 0.4
            session.commit()
        check = client.get(f"/api/v1/orders/{oid}").json()
        assert check["ocr_status"] == "LOW_CONFIDENCE"
        assert check["status"] == "UNPLACED"
        assert check["latitude"] is None
        assert check["longitude"] is None

    def test_manual_correction_after_low_confidence(self, client):
        pickup_id = _first_pickup_id(client)
        order_res = client.post("/api/v1/orders",
            json={"pickup_location_id": pickup_id, "weight_g": 400})
        oid = order_res.json()["id"]
        with Session(test_engine) as session:
            order = session.get(Order, oid)
            order.ocr_status = OCRStatus.LOW_CONFIDENCE
            order.ocr_text = "12 somewhere"
            session.commit()
        res = client.post(f"/api/v1/orders/{oid}/manual-address", json={
            "raw_address": "12 Somewhere St",
            "latitude": 12.97,
            "longitude": 77.59,
        })
        assert res.status_code == 200
        assert res.json()["status"] == "UNASSIGNED"


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 1F — LLM / PROVIDER UNIT TESTS
# ══════════════════════════════════════════════════════════════════════════════

class TestLLMProviderUnit:

    def test_reassignment_proposal_schema_valid(self):
        from app.services.ai.reassignment import ReassignmentProposal, ReassignmentChange
        p = ReassignmentProposal(
            proposed_changes=[ReassignmentChange(
                order_id="ord-1", from_rider_id="r-source", to_rider_id="r-target"
            )],
            reasoning="Closest available rider with spare capacity.",
            confidence=0.85,
        )
        assert p.confidence == 0.85
        assert len(p.proposed_changes) == 1

    def test_schema_rejects_missing_confidence(self):
        from app.services.ai.reassignment import ReassignmentProposal
        with pytest.raises(ValidationError):
            ReassignmentProposal.model_validate({
                "proposed_changes": [],
                "reasoning": "No confidence field",
            })

    def test_schema_rejects_out_of_range_confidence(self):
        from app.services.ai.reassignment import ReassignmentProposal
        with pytest.raises(ValidationError):
            ReassignmentProposal(
                proposed_changes=[], reasoning="Bad confidence", confidence=1.5,
            )

    def test_schema_rejects_extra_fields(self):
        from app.services.ai.reassignment import ReassignmentProposal
        with pytest.raises(ValidationError):
            ReassignmentProposal.model_validate({
                "proposed_changes": [], "reasoning": "Extra field",
                "confidence": 0.5, "invented_field": "rejected",
            })

    def test_schema_rejects_too_short_reasoning(self):
        from app.services.ai.reassignment import ReassignmentProposal
        with pytest.raises(ValidationError):
            ReassignmentProposal(proposed_changes=[], reasoning="Short", confidence=0.5)

    def test_schema_accepts_exactly_8_char_reasoning(self):
        from app.services.ai.reassignment import ReassignmentProposal
        p = ReassignmentProposal(proposed_changes=[], reasoning="12345678", confidence=0.5)
        assert p.reasoning == "12345678"

    def test_malformed_json_raises(self):
        from app.services.ai.reassignment import ReassignmentProposal
        with pytest.raises(Exception):
            ReassignmentProposal.model_validate_json("{invalid json}")

    def test_unsupported_llm_provider_raises(self):
        from app.core.config import Settings
        with pytest.raises(Exception):
            Settings(LLM_PROVIDER="anthropic")

    def test_demo_llm_failure_produces_502(self, client):
        anna = _anna(client)
        d = _breakdown(client, anna["id"])
        assert client.post("/api/v1/demo/failure/llm").status_code == 200
        res = client.post(f"/api/v1/disruptions/{d['id']}/proposal")
        assert res.status_code == 502
        assert res.json()["error"]["code"] == "PROVIDER_FAILED"

    def test_demo_llm_failure_no_operational_mutation(self, client):
        riders_before = {r["id"]: r["current_load_g"] for r in client.get("/api/v1/riders").json()["items"]}
        anna = _anna(client)
        d = _breakdown(client, anna["id"])
        client.post("/api/v1/demo/failure/llm")
        client.post(f"/api/v1/disruptions/{d['id']}/proposal")
        riders_after = {r["id"]: r["current_load_g"] for r in client.get("/api/v1/riders").json()["items"]}
        for rid, load in riders_before.items():
            if rid != anna["id"]:
                assert riders_after[rid] == load

    def test_demo_llm_failure_auto_resets(self, client):
        anna = _anna(client)
        ben = _ben(client)
        client.post("/api/v1/demo/failure/llm")
        d_anna = _breakdown(client, anna["id"])
        client.post(f"/api/v1/disruptions/{d_anna['id']}/proposal")
        assert client.get("/api/v1/demo/state").json()["mock_llm_failure"] is False
        d_ben = _breakdown(client, ben["id"])
        res = client.post(f"/api/v1/disruptions/{d_ben['id']}/proposal")
        assert res.status_code == 200

    def test_malformed_provider_response_not_persisted(self, client, monkeypatch):
        from app.services import proposals as proposal_service

        class MalformedProvider:
            def propose(self, context):
                return {"proposed_changes": [], "reasoning": "missing confidence field"}

        monkeypatch.setattr(proposal_service, "get_reassignment_provider", lambda: MalformedProvider())
        anna = _anna(client)
        d = _breakdown(client, anna["id"])
        res = client.post(f"/api/v1/disruptions/{d['id']}/proposal")
        assert res.status_code == 502
        assert res.json()["error"]["code"] == "PROVIDER_FAILED"
        assert client.get("/api/v1/proposals").json()["total"] == 0

    def test_invalid_order_ids_from_provider_not_persisted(self, client, monkeypatch):
        from app.services import proposals as proposal_service
        from app.services.ai.reassignment import ReassignmentProposal, ReassignmentChange

        class BadIdsProvider:
            def propose(self, context):
                return ReassignmentProposal(
                    proposed_changes=[ReassignmentChange(
                        order_id="non-existent-order",
                        from_rider_id=context["source_rider_id"],
                        to_rider_id="non-existent-target",
                    )],
                    reasoning="Provider invented IDs for test rejection.",
                    confidence=0.3,
                )

        monkeypatch.setattr(proposal_service, "get_reassignment_provider", lambda: BadIdsProvider())
        anna = _anna(client)
        d = _breakdown(client, anna["id"])
        res = client.post(f"/api/v1/disruptions/{d['id']}/proposal")
        assert res.status_code == 502
        assert client.get("/api/v1/proposals").json()["total"] == 0
        audits = client.get("/api/v1/audit?limit=200").json()["items"]
        assert any(a["action"] == "reassignment.provider_failed" for a in audits)

    def test_provider_timeout_raises_provider_error(self, client, monkeypatch):
        from app.services import proposals as proposal_service

        class TimeoutProvider:
            def propose(self, context):
                raise RuntimeError("Connection timeout")

        monkeypatch.setattr(proposal_service, "get_reassignment_provider", lambda: TimeoutProvider())
        anna = _anna(client)
        d = _breakdown(client, anna["id"])
        res = client.post(f"/api/v1/disruptions/{d['id']}/proposal")
        assert res.status_code == 502
        assert res.json()["error"]["code"] == "PROVIDER_FAILED"
        assert client.get("/api/v1/proposals").json()["total"] == 0
