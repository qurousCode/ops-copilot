"""
Phase 4 tests — Backend OCR + AI Address-Intelligence Pipeline.

Tests:
1. Provider unit tests:
   - deterministic mock OCR output
   - OCR failure injection & single-use consumption
   - OCR confidence behavior & LOW_CONFIDENCE flag
   - structured-address validation & strict schema
   - deterministic mock LLM
   - malformed LLM output rejection
   - deterministic mock geocoder
   - unresolved geocoder result handling
2. OCR API tests:
   - image upload persists original image
   - source_image_path persisted
   - raw OCR text persisted
   - OCR confidence persisted
   - OCR status transitions correctly (PROCESSING -> SUCCEEDED or LOW_CONFIDENCE or FAILED)
   - successful pipeline reaches valid placement (UNPLACED -> UNASSIGNED)
   - low confidence produces UNPLACED and no invented coordinates
   - OCR failure preserves image
   - OCR failure preserves trusted existing location/address
   - retry reuses same order/image without duplicating orders
3. LLM tests:
   - valid structured output accepted
   - malformed output rejected cleanly
   - timeout/provider failure handled as controlled domain outcome
   - no operational assignment mutation
4. Geocoding tests:
   - successful resolution creates coordinates
   - unresolved result creates no guessed coordinates
   - geocoder failure leaves order safely UNPLACED
5. Manual correction tests:
   - manual correction bypasses OCR/LLM
   - manual coordinates validated (-90..90, -180..180)
   - status becomes MANUAL
   - order becomes UNASSIGNED when placeable
   - prior OCR/image preserved
6. Invariant guards:
   - no duplicate orders created
   - no orders deleted
   - no rider load changes during OCR
   - no rider reassignment
   - no proposal generation
   - no Stage 5 proposal logic introduced
7. SSE & Audit tests:
   - OCR_UPDATED emitted after committed result
   - audit events recorded
   - failure event/state is observable
"""
from __future__ import annotations

import io
import os
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.demo import MOCK_FAILURE_STATE
from app.db.seed import load_seed_data
from app.db.session import Base, get_db
from app.main import app
from app.schemas.order import StructuredAddress
from app.services.ai.geocoding import MockGeocoderProvider
from app.services.ai.llm import MockAddressLLMProvider
from app.services.ai.ocr import MockOCRProvider

# In-memory SQLite for high-speed, isolated test execution
TEST_SQLITE_URL = "sqlite:///:memory:"


test_engine = create_engine(
    TEST_SQLITE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)


@pytest.fixture(autouse=True)
def setup_database():
    """Create fresh database schema and reset mock failure toggles before each test."""
    Base.metadata.create_all(test_engine)
    with Session(test_engine) as session:
        load_seed_data(session, skip_if_exists=False)
        session.commit()

    MOCK_FAILURE_STATE["ocr_failure"] = False
    MOCK_FAILURE_STATE["llm_failure"] = False

    yield
    Base.metadata.drop_all(test_engine)


@pytest.fixture()
def client():
    """TestClient overriding get_db to point to test_engine."""
    from app.db.session import get_session_factory, set_session_factory
    from sqlalchemy.orm import sessionmaker

    test_session_maker = sessionmaker(bind=test_engine, autocommit=False, autoflush=False, expire_on_commit=False)
    previous_session_factory = get_session_factory()
    set_session_factory(test_session_maker)

    def override_get_db():
        with Session(test_engine) as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.clear()
    set_session_factory(previous_session_factory)


# ══════════════════════════════════════════════════════════════════════════════
# 1. UNIT TESTS: PROVIDER ABSTRACTIONS
# ══════════════════════════════════════════════════════════════════════════════

def test_mock_ocr_provider_output():
    provider = MockOCRProvider(default_confidence=0.95)
    res = provider.extract("/uploads/label123.jpg")
    assert res.confidence == 0.95
    assert "12 Ramakrishna Road" in res.raw_text
    assert res.provider == "mock_ocr"


def test_mock_ocr_failure_injection_single_use():
    provider = MockOCRProvider()
    MOCK_FAILURE_STATE["ocr_failure"] = True

    # 1st call fails
    with pytest.raises(RuntimeError, match="Injected demo failure"):
        provider.extract("/uploads/sample.jpg")

    # Flag was consumed
    assert MOCK_FAILURE_STATE["ocr_failure"] is False

    # 2nd call succeeds
    res = provider.extract("/uploads/sample.jpg")
    assert res.confidence > 0.5


def test_mock_ocr_low_confidence_hint():
    provider = MockOCRProvider()
    res = provider.extract("/uploads/blurry_image.jpg")
    assert res.confidence == 0.42
    assert "unclear" in res.raw_text


def test_mock_llm_provider_structuring():
    provider = MockAddressLLMProvider()
    structured = provider.structure_address("12 Ramakrishna Road, Dhanbad, Jharkhand")
    assert isinstance(structured, StructuredAddress)
    assert structured.house_number == "12"
    assert structured.street == "Ramakrishna Road"
    assert structured.city == "Dhanbad"
    assert structured.state == "Jharkhand"


def test_mock_llm_failure_injection_single_use():
    provider = MockAddressLLMProvider()
    MOCK_FAILURE_STATE["llm_failure"] = True

    with pytest.raises(RuntimeError, match="Injected demo failure"):
        provider.structure_address("Any text")

    assert MOCK_FAILURE_STATE["llm_failure"] is False

    structured = provider.structure_address("Any text")
    assert structured.model_dump() == {
        "house_number": None,
        "street": None,
        "locality": None,
        "city": None,
        "state": None,
        "postal_code": None,
    }


def test_mock_llm_malformed_rejection():
    provider = MockAddressLLMProvider()
    with pytest.raises(ValueError, match="Malformed LLM response"):
        provider.structure_address("malformed bad response")


def test_mock_geocoder_provider_resolution():
    geocoder = MockGeocoderProvider()
    addr = StructuredAddress(house_number="12", street="Ramakrishna Road", city="Dhanbad")
    res = geocoder.resolve(addr)
    assert res is not None
    assert res.latitude == 23.8000
    assert res.longitude == 86.4400


def test_mock_geocoder_unresolved_address():
    geocoder = MockGeocoderProvider()
    addr = StructuredAddress(street="Unknown Forest Route", city="Nonexistent City")
    res = geocoder.resolve(addr)
    assert res is None


def test_mock_geocoder_never_guesses_for_an_unknown_address():
    geocoder = MockGeocoderProvider()
    addr = StructuredAddress(street="Imaginary Road", city="No Such City")
    assert geocoder.resolve(addr) is None


def test_structured_address_rejects_coordinates():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        StructuredAddress.model_validate({"street": "Market St", "latitude": 12.9})


def test_trocr_timeout_is_enforced(monkeypatch):
    import time
    from app.services.ai.ocr import TrOCROCRProvider

    provider = TrOCROCRProvider(timeout_seconds=0.01)
    monkeypatch.setattr(provider, "_extract_with_model", lambda path: time.sleep(0.1))
    with pytest.raises(TimeoutError, match="OCR timeout"):
        provider.extract("unused.png")


@pytest.mark.parametrize(
    "model_name",
    ["microsoft/trocr-base-printed", "microsoft/trocr-base-handwritten"],
)
def test_trocr_model_loading_uses_installed_transformers_api(monkeypatch, model_name):
    from transformers import TrOCRProcessor, VisionEncoderDecoderModel
    from app.services.ai.ocr import TrOCROCRProvider

    calls = []

    class FakeModel:
        def eval(self):
            calls.append(("eval",))

    processor = object()
    model = FakeModel()
    monkeypatch.setattr(
        TrOCRProcessor,
        "from_pretrained",
        lambda model_name: calls.append(("processor", model_name)) or processor,
    )
    monkeypatch.setattr(
        VisionEncoderDecoderModel,
        "from_pretrained",
        lambda model_name: calls.append(("model", model_name)) or model,
    )

    provider = TrOCROCRProvider(model_name)
    provider._ensure_loaded()
    provider._executor.shutdown(wait=False)

    assert calls == [
        ("processor", model_name),
        ("model", model_name),
        ("eval",),
    ]
    assert provider.model_load_seconds is not None


def test_pytest_uses_deterministic_provider_configuration():
    from app.core.config import get_settings

    settings = get_settings()
    assert settings.OCR_PROVIDER == "mock"
    assert settings.GEOCODER_PROVIDER == "mock"


@pytest.mark.skipif(
    not os.getenv("RUN_TROCR_INTEGRATION")
    or not os.path.isfile(os.getenv("TROCR_INTEGRATION_IMAGE", "")),
    reason="Set RUN_TROCR_INTEGRATION=1 and TROCR_INTEGRATION_IMAGE to run real TrOCR.",
)
def test_real_handwritten_trocr_integration_on_supplied_image():
    from PIL import Image
    from app.services.ai.ocr import TrOCROCRProvider

    image_path = os.environ["TROCR_INTEGRATION_IMAGE"]
    original_bytes = Path(image_path).read_bytes()
    with Image.open(image_path) as original:
        original_size = original.size
        processed = TrOCROCRProvider._prepare_handwritten_image(original.convert("RGB"))
    assert processed.size[0] <= original_size[0]
    assert processed.size[1] <= original_size[1]

    provider = TrOCROCRProvider(
        "microsoft/trocr-base-handwritten",
        timeout_seconds=180,
    )
    try:
        result = provider.extract(image_path)
    finally:
        provider._executor.shutdown(wait=False)
    assert result.provider == "trocr"
    assert result.metadata["model"] == "microsoft/trocr-base-handwritten"
    assert result.metadata["preprocessing"] == "autocontrast_ink_crop_rgb"
    assert result.metadata["model_load_seconds"] > 0
    assert result.raw_text.strip()
    assert 0.0 <= result.confidence <= 1.0
    assert Path(image_path).read_bytes() == original_bytes


def test_low_confidence_handwritten_result_stays_unplaced(client, monkeypatch):
    from app.services import address_pipeline
    from app.services.ai.protocols import OCRResult

    class TrackingLLM:
        called = False

        def structure_address(self, raw_text):
            self.called = True
            raise AssertionError("low-confidence OCR must not be structured")

    llm = TrackingLLM()

    class LowConfidenceHandwrittenOCR:
        def extract(self, image_path):
            return OCRResult(
                raw_text="",
                confidence=0.42,
                provider="trocr",
                metadata={"model": "microsoft/trocr-base-handwritten"},
            )

    monkeypatch.setattr(
        address_pipeline,
        "get_ocr_provider",
        lambda: LowConfidenceHandwrittenOCR(),
    )
    monkeypatch.setattr(
        address_pipeline,
        "get_address_llm_provider",
        lambda: llm,
    )
    pickups = client.get("/api/v1/pickup-locations").json()["items"]
    order_id = client.post(
        "/api/v1/orders",
        json={"pickup_location_id": pickups[0]["id"], "weight_g": 500},
    ).json()["id"]
    response = client.post(
        f"/api/v1/orders/{order_id}/address-image",
        files={"file": ("handwritten_label.jpg", io.BytesIO(b"test bytes"), "image/jpeg")},
    )
    assert response.status_code == 200
    order = response.json()["order"]
    assert order["ocr_status"] == "LOW_CONFIDENCE"
    assert order["status"] == "UNPLACED"
    assert order["latitude"] is None
    assert order["longitude"] is None
    assert llm.called is False


def test_provider_configuration_selection():
    """Verify provider selection logic honors configuration and raises clear errors without silent fallback."""
    from unittest.mock import patch
    from app.services.address_pipeline import (
        get_ocr_provider,
        get_address_llm_provider,
        get_geocoder_provider,
        TrOCROCRProvider,
        GeminiAddressLLMProvider,
        NominatimGeocoderProvider,
    )

    # 1. OCR selection
    with patch("app.services.address_pipeline.get_settings") as mock_settings:
        mock_settings.return_value.OCR_PROVIDER = "trocr"
        mock_settings.return_value.OCR_MODEL = "microsoft/trocr-base-printed"
        mock_settings.return_value.OCR_TIMEOUT_SECONDS = 30.0
        provider = get_ocr_provider()
        assert isinstance(provider, TrOCROCRProvider)

    # Handwriting remains a configuration choice on the same provider.
    with patch("app.services.address_pipeline.get_settings") as mock_settings:
        mock_settings.return_value.OCR_PROVIDER = "trocr"
        mock_settings.return_value.OCR_MODEL = "microsoft/trocr-base-handwritten"
        mock_settings.return_value.OCR_TIMEOUT_SECONDS = 30.0
        provider = get_ocr_provider()
        assert isinstance(provider, TrOCROCRProvider)
        assert provider.model_name == "microsoft/trocr-base-handwritten"

    # 2. LLM selection with valid key
    with patch("app.services.address_pipeline.get_settings") as mock_settings:
        mock_settings.return_value.LLM_PROVIDER = "gemini"
        mock_settings.return_value.GEMINI_API_KEY = "test_key_123"
        mock_settings.return_value.LLM_TIMEOUT_SECONDS = 30.0
        provider = get_address_llm_provider()
        assert isinstance(provider, GeminiAddressLLMProvider)

    # 3. LLM selection with missing key raises ValueError (no silent fallback)
    with patch("app.services.address_pipeline.get_settings") as mock_settings:
        mock_settings.return_value.LLM_PROVIDER = "gemini"
        mock_settings.return_value.GEMINI_API_KEY = ""
        with pytest.raises(ValueError, match="GEMINI_API_KEY is required"):
            get_address_llm_provider()

    # 4. Geocoder selection
    with patch("app.services.address_pipeline.get_settings") as mock_settings:
        mock_settings.return_value.GEOCODER_PROVIDER = "nominatim"
        mock_settings.return_value.GEOCODER_TIMEOUT_SECONDS = 10.0
        provider = get_geocoder_provider()
        assert isinstance(provider, NominatimGeocoderProvider)


# ══════════════════════════════════════════════════════════════════════════════
# 2. OCR API PIPELINE TESTS
# ══════════════════════════════════════════════════════════════════════════════

def test_address_image_upload_success_pipeline(client):
    """Full successful pipeline: upload -> OCR -> LLM -> geocode -> UNASSIGNED."""
    # 1. Create unplaced order
    pickups = client.get("/api/v1/pickup-locations").json()["items"]
    pickup_id = pickups[0]["id"]
    order_res = client.post("/api/v1/orders", json={"pickup_location_id": pickup_id, "weight_g": 850})
    order_id = order_res.json()["id"]
    assert order_res.json()["status"] == "UNPLACED"

    # 2. Upload image
    fake_img = io.BytesIO(b"\xff\xd8\xff\xe0" + b"standard_label_binary_content")
    res_upload = client.post(
        f"/api/v1/orders/{order_id}/address-image",
        files={"file": ("label.jpg", fake_img, "image/jpeg")},
    )
    assert res_upload.status_code == 200
    data = res_upload.json()

    # Verify order fields
    order = data["order"]
    assert order["id"] == order_id
    assert order["ocr_status"] == "SUCCEEDED"
    assert order["status"] == "UNASSIGNED"
    assert order["source_image_path"] is not None
    assert "Ramakrishna Road" in order["ocr_text"]
    assert order["ocr_confidence"] >= 0.6
    assert order["latitude"] == 23.8000
    assert order["longitude"] == 86.4400

    # Verify structured address returned
    structured = data["structured_address"]
    assert structured["house_number"] == "12"
    assert structured["street"] == "Ramakrishna Road"
    assert structured["city"] == "Dhanbad"

    # Verify audit entries created
    audits = client.get(f"/api/v1/audit?entity_id={order_id}").json()["items"]
    actions = [a["action"] for a in audits]
    assert "ocr.image_uploaded" in actions
    assert "ocr.completed" in actions
    assert "address.structuring_completed" in actions
    assert "geocoding.completed" in actions


def test_unrelated_ocr_text_cannot_become_dhanbad_fixture(client, monkeypatch):
    """Unrecognized OCR text remains unplaced instead of inheriting demo coordinates."""
    from app.services import address_pipeline
    from app.services.ai.protocols import OCRResult

    raw_text = "Darshan Nagar, Salempur, Chapra, Bihar"

    class FixedOCRProvider:
        def extract(self, image_path):
            return OCRResult(raw_text=raw_text, confidence=0.99, provider="test_ocr")

    monkeypatch.setattr(address_pipeline, "get_ocr_provider", FixedOCRProvider)

    pickups = client.get("/api/v1/pickup-locations").json()["items"]
    order_id = client.post(
        "/api/v1/orders",
        json={"pickup_location_id": pickups[0]["id"], "weight_g": 500},
    ).json()["id"]
    result = client.post(
        f"/api/v1/orders/{order_id}/address-image",
        files={"file": ("chapra-label.jpg", io.BytesIO(b"test image"), "image/jpeg")},
    )

    assert result.status_code == 200
    order = result.json()["order"]
    assert order["ocr_text"] == raw_text
    assert order["structured_address"] == {
        "house_number": None,
        "street": None,
        "locality": None,
        "city": None,
        "state": None,
        "postal_code": None,
    }
    assert order["status"] == "UNPLACED"
    assert order["latitude"] is None
    assert order["longitude"] is None


def test_address_image_upload_low_confidence_produces_unplaced(client):
    """Low confidence OCR (< threshold) stops pipeline, keeps order UNPLACED, no coordinates."""
    pickups = client.get("/api/v1/pickup-locations").json()["items"]
    order_res = client.post("/api/v1/orders", json={"pickup_location_id": pickups[0]["id"], "weight_g": 700})
    order_id = order_res.json()["id"]

    # Image with 'blurry' hint triggers mock low confidence (0.42 < 0.6)
    fake_img = io.BytesIO(b"blurry label content")
    res_upload = client.post(
        f"/api/v1/orders/{order_id}/address-image",
        files={"file": ("blurry_label.jpg", fake_img, "image/jpeg")},
    )
    assert res_upload.status_code == 200
    order = res_upload.json()["order"]

    assert order["ocr_status"] == "LOW_CONFIDENCE"
    assert order["status"] == "UNPLACED"
    assert order["latitude"] is None
    assert order["longitude"] is None
    assert order["ocr_confidence"] == 0.42

    # Check audit log for low confidence event
    audits = client.get(f"/api/v1/audit?entity_id={order_id}").json()["items"]
    actions = [a["action"] for a in audits]
    assert "ocr.low_confidence" in actions


def test_address_image_ocr_failure_injection_preserves_image_and_order(client):
    """OCR failure marks status FAILED, preserves image & order, allows retry."""
    pickups = client.get("/api/v1/pickup-locations").json()["items"]
    order_res = client.post("/api/v1/orders", json={"pickup_location_id": pickups[0]["id"], "weight_g": 900})
    order_id = order_res.json()["id"]

    # Inject failure via demo endpoint
    fail_res = client.post("/api/v1/demo/failure/ocr")
    assert fail_res.status_code == 200

    fake_img = io.BytesIO(b"valid image bytes")
    res_upload = client.post(
        f"/api/v1/orders/{order_id}/address-image",
        files={"file": ("fail_label.jpg", fake_img, "image/jpeg")},
    )
    assert res_upload.status_code == 502
    assert res_upload.json()["error"]["code"] == "OCR_FAILED"
    order = client.get(f"/api/v1/orders/{order_id}").json()
    assert order["ocr_status"] == "FAILED"
    assert order["status"] == "UNPLACED"
    assert order["source_image_path"] is not None

    # Retry pipeline without failure: should succeed
    res_retry = client.post(f"/api/v1/orders/{order_id}/ocr/retry")
    assert res_retry.status_code == 200
    retried_order = res_retry.json()["order"]
    assert retried_order["ocr_status"] == "SUCCEEDED"
    assert retried_order["status"] == "UNASSIGNED"
    assert retried_order["latitude"] is not None


def test_ocr_failure_preserves_previously_trusted_address_and_coordinates(client):
    pickups = client.get("/api/v1/pickup-locations").json()["items"]
    created = client.post("/api/v1/orders", json={
        "pickup_location_id": pickups[0]["id"],
        "raw_address": "25 Verified Market St",
        "weight_g": 500,
        "latitude": 12.95,
        "longitude": 77.60,
    }).json()
    order_id = created["id"]
    corrected = client.post(f"/api/v1/orders/{order_id}/manual-address", json={
        "raw_address": "25 Verified Market St, Demo City",
        "structured_address": {"house_number": "25", "street": "Market St", "city": "Demo City"},
        "latitude": 12.95,
        "longitude": 77.60,
    })
    assert corrected.status_code == 200

    client.post("/api/v1/demo/failure/ocr")
    failed = client.post(
        f"/api/v1/orders/{order_id}/address-image",
        files={"file": ("label.jpg", io.BytesIO(b"image bytes"), "image/jpeg")},
    )
    assert failed.status_code == 502
    assert failed.json()["error"]["code"] == "OCR_FAILED"

    preserved = client.get(f"/api/v1/orders/{order_id}").json()
    assert preserved["ocr_status"] == "FAILED"
    assert preserved["status"] == "UNASSIGNED"
    assert preserved["raw_address"] == "25 Verified Market St, Demo City"
    assert preserved["structured_address"]["street"] == "Market St"
    assert preserved["latitude"] == 12.95
    assert preserved["longitude"] == 77.60


def test_address_image_llm_failure_injection_preserves_ocr_text(client):
    """LLM failure marks status FAILED, but preserves raw OCR text."""
    pickups = client.get("/api/v1/pickup-locations").json()["items"]
    order_res = client.post("/api/v1/orders", json={"pickup_location_id": pickups[0]["id"], "weight_g": 600})
    order_id = order_res.json()["id"]

    # Inject LLM failure
    client.post("/api/v1/demo/failure/llm")

    fake_img = io.BytesIO(b"label image bytes")
    res_upload = client.post(
        f"/api/v1/orders/{order_id}/address-image",
        files={"file": ("label.jpg", fake_img, "image/jpeg")},
    )
    assert res_upload.status_code == 502
    assert res_upload.json()["error"]["code"] == "ADDRESS_STRUCTURING_FAILED"
    order = client.get(f"/api/v1/orders/{order_id}").json()
    assert order["ocr_status"] == "FAILED"
    assert order["ocr_text"] is not None  # Preserved OCR text
    assert order["status"] == "UNPLACED"


def test_malformed_llm_address_is_controlled_and_not_persisted(client, monkeypatch):
    from app.services import address_pipeline

    class MalformedAddressLLM:
        def structure_address(self, raw_text):
            return {"street": "Market St", "latitude": 12.9, "longitude": 77.6}

    monkeypatch.setattr(address_pipeline, "get_address_llm_provider", lambda: MalformedAddressLLM())
    pickups = client.get("/api/v1/pickup-locations").json()["items"]
    created = client.post("/api/v1/orders", json={
        "pickup_location_id": pickups[0]["id"], "weight_g": 500,
    }).json()

    res = client.post(
        f"/api/v1/orders/{created['id']}/address-image",
        files={"file": ("label.jpg", io.BytesIO(b"label bytes"), "image/jpeg")},
    )
    assert res.status_code == 502
    assert res.json()["error"]["code"] == "ADDRESS_STRUCTURING_FAILED"
    order = client.get(f"/api/v1/orders/{created['id']}").json()
    assert order["ocr_status"] == "FAILED"
    assert order["ocr_text"] == "12 Ramakrishna Road, Dhanbad, Jharkhand"
    assert order["structured_address"] is None
    assert order["latitude"] is None and order["longitude"] is None


def test_malformed_ocr_result_is_controlled_and_preserves_image(client, monkeypatch):
    from app.services import address_pipeline
    from app.services.ai.protocols import OCRResult

    class MalformedOCR:
        def extract(self, image_path):
            return OCRResult("12 Market St", 1.2, "test_provider")

    monkeypatch.setattr(address_pipeline, "get_ocr_provider", lambda: MalformedOCR())
    pickups = client.get("/api/v1/pickup-locations").json()["items"]
    created = client.post("/api/v1/orders", json={
        "pickup_location_id": pickups[0]["id"], "weight_g": 500,
    }).json()

    res = client.post(
        f"/api/v1/orders/{created['id']}/address-image",
        files={"file": ("label.jpg", io.BytesIO(b"label bytes"), "image/jpeg")},
    )
    assert res.status_code == 502
    assert res.json()["error"]["code"] == "OCR_FAILED"
    order = client.get(f"/api/v1/orders/{created['id']}").json()
    assert order["ocr_status"] == "FAILED"
    assert order["source_image_path"] is not None
    assert order["ocr_text"] is None


def test_invalid_geocoder_coordinates_never_place_an_order(client, monkeypatch):
    from app.services import address_pipeline
    from app.services.ai.protocols import GeocodeResult

    class InvalidGeocoder:
        def resolve(self, address):
            return GeocodeResult(95.0, 200.0, provider="invalid_test_geocoder")

    monkeypatch.setattr(address_pipeline, "get_geocoder_provider", lambda: InvalidGeocoder())
    pickups = client.get("/api/v1/pickup-locations").json()["items"]
    created = client.post("/api/v1/orders", json={
        "pickup_location_id": pickups[0]["id"], "weight_g": 500,
    }).json()

    res = client.post(
        f"/api/v1/orders/{created['id']}/address-image",
        files={"file": ("label.jpg", io.BytesIO(b"label bytes"), "image/jpeg")},
    )
    assert res.status_code == 200
    order = res.json()["order"]
    assert order["ocr_status"] == "SUCCEEDED"
    assert order["status"] == "UNPLACED"
    assert order["latitude"] is None and order["longitude"] is None
    audits = client.get(f"/api/v1/audit?entity_id={created['id']}").json()["items"]
    assert any(a["action"] == "geocoding.failed" for a in audits)


def test_geocoder_unresolved_address_leaves_order_unplaced(client):
    """Unresolved geocoding preserves structured address, leaves order UNPLACED with no coordinates."""
    pickups = client.get("/api/v1/pickup-locations").json()["items"]
    order_res = client.post("/api/v1/orders", json={"pickup_location_id": pickups[0]["id"], "weight_g": 1100})
    order_id = order_res.json()["id"]

    # Image with 'unresolved' hint
    fake_img = io.BytesIO(b"unresolved address content")
    res_upload = client.post(
        f"/api/v1/orders/{order_id}/address-image",
        files={"file": ("unresolved_location.jpg", fake_img, "image/jpeg")},
    )
    assert res_upload.status_code == 200
    data = res_upload.json()
    order = data["order"]

    assert order["ocr_status"] == "SUCCEEDED"
    assert order["status"] == "UNPLACED"
    assert order["latitude"] is None
    assert order["longitude"] is None
    assert data["structured_address"] is not None


# ══════════════════════════════════════════════════════════════════════════════
# 3. MANUAL CORRECTION TESTS
# ══════════════════════════════════════════════════════════════════════════════

def test_manual_address_bypasses_ai_and_validates_coordinates(client):
    """Dispatcher manual correction validates bounds, marks MANUAL, and sets UNASSIGNED."""
    pickups = client.get("/api/v1/pickup-locations").json()["items"]
    order_res = client.post("/api/v1/orders", json={"pickup_location_id": pickups[0]["id"], "weight_g": 400})
    order_id = order_res.json()["id"]

    # 1. Invalid latitude (> 90) -> 422 VALIDATION_ERROR
    invalid_res = client.post(
        f"/api/v1/orders/{order_id}/manual-address",
        json={"latitude": 105.0, "longitude": 77.0},
    )
    assert invalid_res.status_code == 422
    assert invalid_res.json()["error"]["code"] == "VALIDATION_ERROR"

    # 2. Valid coordinates
    manual_data = {
        "raw_address": "42 Verified Street, Tech Corridor",
        "structured_address": {
            "house_number": "42",
            "street": "Verified Street",
            "city": "Demo City",
        },
        "latitude": 12.9300,
        "longitude": 77.6200,
    }
    valid_res = client.post(f"/api/v1/orders/{order_id}/manual-address", json=manual_data)
    assert valid_res.status_code == 200
    updated = valid_res.json()
    assert updated["ocr_status"] == "MANUAL"
    assert updated["status"] == "UNASSIGNED"
    assert updated["latitude"] == 12.9300
    assert updated["longitude"] == 77.6200

    # 3. Check audit log
    audits = client.get(f"/api/v1/audit?entity_id={order_id}").json()["items"]
    actions = [a["action"] for a in audits]
    assert "order.manual_address" in actions


# ══════════════════════════════════════════════════════════════════════════════
# 4. INVARIANTS & STAGE 5 GUARD TESTS
# ══════════════════════════════════════════════════════════════════════════════

def test_ai_pipeline_preserves_operational_invariants(client):
    """Address pipeline never alters rider load, assignments, order count, or proposal states."""
    # Capture initial state
    initial_orders = client.get("/api/v1/orders").json()
    initial_riders = client.get("/api/v1/riders").json()
    initial_proposals = client.get("/api/v1/proposals").json()

    # Upload and process an address image
    pickups = client.get("/api/v1/pickup-locations").json()["items"]
    order_res = client.post("/api/v1/orders", json={"pickup_location_id": pickups[0]["id"], "weight_g": 500})
    order_id = order_res.json()["id"]

    fake_img = io.BytesIO(b"label content")
    client.post(
        f"/api/v1/orders/{order_id}/address-image",
        files={"file": ("label.jpg", fake_img, "image/jpeg")},
    )

    # Re-fetch state
    final_orders = client.get("/api/v1/orders").json()
    final_riders = client.get("/api/v1/riders").json()
    final_proposals = client.get("/api/v1/proposals").json()

    # Total order count increased by exactly 1 (the new order created)
    assert final_orders["total"] == initial_orders["total"] + 1

    # Rider loads, capacities, and statuses are completely unchanged
    for init_r, final_r in zip(initial_riders["items"], final_riders["items"]):
        assert init_r["current_load_g"] == final_r["current_load_g"]
        assert init_r["status"] == final_r["status"]
        assert init_r["remaining_capacity_g"] == final_r["remaining_capacity_g"]

    # Proposals list is completely untouched (no Stage 5 generation)
    assert len(final_proposals["items"]) == len(initial_proposals["items"])
