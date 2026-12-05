"""
Address Processing Pipeline Service (Stage 4).

Orchestrates image intake -> OCR -> Address LLM -> Geocoding with short transactions,
strict confidence checking, operational state safety, audit logging, and post-commit SSE.

AI output is ALWAYS untrusted.
AI providers must NEVER directly mutate rider/order operational state.
"""
from __future__ import annotations

import logging
import math
from functools import lru_cache
from typing import Callable

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.domain import Order
from app.models.enums import ActorType, OCRStatus, OrderStatus
from app.schemas.common import APIError
from app.schemas.order import StructuredAddress
from app.services import audit
from app.services.ai.geocoding import MockGeocoderProvider, NominatimGeocoderProvider
from app.services.ai.llm import GeminiAddressLLMProvider, MockAddressLLMProvider
from app.services.ai.ocr import MockOCRProvider, TrOCROCRProvider
from app.services.ai.protocols import (
    AddressLLMProvider,
    GeocodeResult,
    GeocoderProvider,
    OCRProvider,
    OCRResult,
)
from app.services.events import event_bus
from app.services.state_machine import apply_order_transition

logger = logging.getLogger(__name__)


@lru_cache(maxsize=4)
def _cached_ocr_provider(provider_name: str, model_name: str, timeout_seconds: float) -> OCRProvider:
    if provider_name == "trocr":
        return TrOCROCRProvider(
            model_name=model_name,
            timeout_seconds=timeout_seconds,
        )
    return MockOCRProvider()


def get_ocr_provider() -> OCRProvider:
    settings = get_settings()
    return _cached_ocr_provider(
        settings.OCR_PROVIDER, settings.OCR_MODEL, settings.OCR_TIMEOUT_SECONDS
    )


def get_address_llm_provider() -> AddressLLMProvider:
    settings = get_settings()
    if settings.LLM_PROVIDER == "gemini":
        if not settings.GEMINI_API_KEY:
            raise ValueError("GEMINI_API_KEY is required when LLM_PROVIDER='gemini'.")
        return GeminiAddressLLMProvider(
            api_key=settings.GEMINI_API_KEY,
            timeout_seconds=settings.LLM_TIMEOUT_SECONDS,
        )
    return MockAddressLLMProvider()


def get_geocoder_provider() -> GeocoderProvider:
    settings = get_settings()
    if settings.GEOCODER_PROVIDER == "nominatim":
        return NominatimGeocoderProvider(
            timeout_seconds=settings.GEOCODER_TIMEOUT_SECONDS,
        )
    return MockGeocoderProvider()


def process_address_pipeline(
    session_factory: Callable[[], Session],
    order_id: str,
    image_disk_path: str,
    *,
    ocr_provider: OCRProvider | None = None,
    llm_provider: AddressLLMProvider | None = None,
    geocoder_provider: GeocoderProvider | None = None,
) -> Order:
    """
    Execute the 4-phase OCR + address structuring + geocoding pipeline.
    Uses short transactions: no long DB locks during external AI/network calls.

    Steps:
    TX 1: Verify order exists, update OCR status to PROCESSING (if not already), commit.
    External 1: Run OCRProvider.extract(image_disk_path).
    TX 2: Persist raw OCR text, confidence, and status. If confidence < threshold, mark LOW_CONFIDENCE,
          commit, emit events, and return safely.
    External 2: If adequate confidence, run AddressLLMProvider.structure_address(raw_text).
    TX 3: Persist validated structured address, commit.
    External 3: Run GeocoderProvider.resolve(structured_address).
    TX 4: If resolved, persist coordinates and if otherwise placeable transition UNPLACED -> UNASSIGNED.
          If unresolvable, order remains UNPLACED (no guessed coordinates).
          Commit and emit SSE notifications.
    """
    settings = get_settings()
    ocr = ocr_provider or get_ocr_provider()
    llm = llm_provider or get_address_llm_provider()
    geocoder = geocoder_provider or get_geocoder_provider()

    # ── TX 1: Start Processing ────────────────────────────────────────────────
    with session_factory() as db:
        order = db.get(Order, order_id)
        if order is None:
            raise ValueError(f"Order {order_id} not found.")

        order.ocr_status = OCRStatus.PROCESSING
        audit.log_ocr_processing_started(db, order, actor=ActorType.SYSTEM)
        db.commit()
        db.refresh(order)

    # ── External 1: OCR Extraction ────────────────────────────────────────────
    ocr_result = None
    ocr_error = None
    try:
        ocr_result = ocr.extract(image_disk_path)
        if not isinstance(ocr_result, OCRResult):
            raise ValueError("OCR provider returned an invalid result type.")
        if (not isinstance(ocr_result.raw_text, str)
                or not math.isfinite(float(ocr_result.confidence))
                or not 0.0 <= float(ocr_result.confidence) <= 1.0
                or not isinstance(ocr_result.provider, str)
                or not ocr_result.provider.strip()):
            raise ValueError("OCR provider returned invalid text, confidence, or provider metadata.")
        ocr_result = OCRResult(
            raw_text=ocr_result.raw_text,
            confidence=float(ocr_result.confidence),
            provider=ocr_result.provider,
            metadata=ocr_result.metadata,
        )
    except Exception as exc:
        logger.error("OCR extraction failed for order %s: %s", order_id, exc)
        ocr_error = str(exc)

    # ── TX 2: Persist OCR Result ──────────────────────────────────────────────
    with session_factory() as db:
        order = db.get(Order, order_id)
        if order is None:
            raise ValueError(f"Order {order_id} not found.")

        # Guard: check if manual address was submitted concurrently
        if order.ocr_status == OCRStatus.MANUAL:
            logger.info("Order %s was manually updated. Aborting AI pipeline.", order_id)
            return order

        if ocr_error is not None:
            order.ocr_status = OCRStatus.FAILED
            audit.log_ocr_failed(db, order, reason=ocr_error, actor=ActorType.AI)
            db.commit()
            db.refresh(order)
            event_bus.broadcast_sync(
                "OCR_UPDATED",
                {
                    "order_id": order.id,
                    "ocr_status": order.ocr_status.value,
                    "status": order.status.value,
                },
            )
            raise APIError(
                status_code=502,
                code="OCR_FAILED",
                message="Address OCR failed. The original image is preserved and can be retried.",
            )

        # OCR succeeded
        assert ocr_result is not None
        order.ocr_text = ocr_result.raw_text
        order.ocr_confidence = ocr_result.confidence

        # Confidence check
        if (not ocr_result.raw_text.strip()
                or ocr_result.confidence < settings.OCR_CONFIDENCE_THRESHOLD):
            order.ocr_status = OCRStatus.LOW_CONFIDENCE
            audit.log_ocr_low_confidence(
                db,
                order,
                raw_text=ocr_result.raw_text,
                confidence=ocr_result.confidence,
                threshold=settings.OCR_CONFIDENCE_THRESHOLD,
                actor=ActorType.AI,
            )
            db.commit()
            db.refresh(order)
            event_bus.broadcast_sync(
                "OCR_UPDATED",
                {
                    "order_id": order.id,
                    "ocr_status": order.ocr_status.value,
                    "ocr_text": order.ocr_text,
                    "ocr_confidence": order.ocr_confidence,
                    "status": order.status.value,
                },
            )
            return order

        # Adequate confidence
        order.ocr_status = OCRStatus.PROCESSING
        audit.log_ocr_completed(
            db,
            order,
            raw_text=ocr_result.raw_text,
            confidence=ocr_result.confidence,
            provider=ocr_result.provider,
            actor=ActorType.AI,
        )
        db.commit()
        db.refresh(order)
        raw_text_to_structure = order.ocr_text

    # ── External 2: LLM Address Structuring ───────────────────────────────────
    structured_address = None
    llm_error = None
    try:
        candidate = llm.structure_address(raw_text_to_structure)
        if isinstance(candidate, dict) and set(candidate) != set(StructuredAddress.model_fields):
            raise ValueError("Address provider returned a missing or unexpected field set.")
        structured_address = StructuredAddress.model_validate(
            candidate.model_dump() if isinstance(candidate, StructuredAddress) else candidate
        )
    except Exception as exc:
        logger.error("Address LLM structuring failed for order %s: %s", order_id, exc)
        llm_error = str(exc)

    # ── TX 3: Persist Structured Address ──────────────────────────────────────
    with session_factory() as db:
        order = db.get(Order, order_id)
        if order is None:
            raise ValueError(f"Order {order_id} not found.")

        # Concurrency check
        if order.ocr_status == OCRStatus.MANUAL:
            logger.info("Order %s was manually updated. Aborting AI pipeline.", order_id)
            return order

        if llm_error is not None:
            order.ocr_status = OCRStatus.FAILED
            audit.log_address_structuring_failed(db, order, reason=llm_error, actor=ActorType.AI)
            db.commit()
            db.refresh(order)
            event_bus.broadcast_sync(
                "OCR_UPDATED",
                {
                    "order_id": order.id,
                    "ocr_status": order.ocr_status.value,
                    "status": order.status.value,
                },
            )
            raise APIError(
                status_code=502,
                code="ADDRESS_STRUCTURING_FAILED",
                message="Address structuring failed. OCR text is preserved and can be retried.",
            )

        assert structured_address is not None
        order.structured_address = structured_address.model_dump()
        audit.log_address_structuring_completed(
            db,
            order,
            structured_address=order.structured_address,
            provider=getattr(llm, "provider_name", "mock_llm" if isinstance(llm, MockAddressLLMProvider) else "gemini"),
            actor=ActorType.AI,
        )
        db.commit()
        db.refresh(order)

    # ── External 3: Geocoding ─────────────────────────────────────────────────
    geocode_result = None
    geocoding_error = None
    try:
        geocode_result = geocoder.resolve(structured_address)
        if geocode_result is not None:
            if not isinstance(geocode_result, GeocodeResult):
                raise ValueError("Geocoder returned an invalid result type.")
            latitude = float(geocode_result.latitude)
            longitude = float(geocode_result.longitude)
            if (not math.isfinite(latitude) or not math.isfinite(longitude)
                    or not -90.0 <= latitude <= 90.0
                    or not -180.0 <= longitude <= 180.0):
                raise ValueError("Geocoder returned coordinates outside valid bounds.")
    except Exception as exc:
        logger.error("Geocoding resolution failed for order %s: %s", order_id, exc)
        geocoding_error = str(exc)
        geocode_result = None

    # ── TX 4: Persist Coordinates & Operational Placement ────────────────────
    with session_factory() as db:
        order = db.get(Order, order_id)
        if order is None:
            raise ValueError(f"Order {order_id} not found.")

        # Concurrency check
        if order.ocr_status == OCRStatus.MANUAL:
            logger.info("Order %s was manually updated. Aborting AI pipeline.", order_id)
            return order

        order.ocr_status = OCRStatus.SUCCEEDED

        if geocode_result is not None:
            order.latitude = float(geocode_result.latitude)
            order.longitude = float(geocode_result.longitude)
            audit.log_geocoding_completed(
                db,
                order,
                latitude=geocode_result.latitude,
                longitude=geocode_result.longitude,
                provider=geocode_result.provider,
                actor=ActorType.SYSTEM,
            )
            # If the order was UNPLACED, transition to UNASSIGNED
            if order.status == OrderStatus.UNPLACED:
                apply_order_transition(order, OrderStatus.UNASSIGNED)
                audit.log_order_status_changed(
                    db, order, previous_status=OrderStatus.UNPLACED.value, actor=ActorType.SYSTEM
                )
        else:
            # Unresolvable or geocoding error
            reason = geocoding_error or "Address could not be geocoded to coordinates."
            audit.log_geocoding_failed(db, order, reason=reason, actor=ActorType.SYSTEM)
            # Order remains UNPLACED; never invent coordinates

        db.commit()
        db.refresh(order)

        # Broadcast SSE events after commit
        event_bus.broadcast_sync(
            "OCR_UPDATED",
            {
                "order_id": order.id,
                "ocr_status": order.ocr_status.value,
                "ocr_text": order.ocr_text,
                "ocr_confidence": order.ocr_confidence,
                "status": order.status.value,
            },
        )
        event_bus.broadcast_sync(
            "ORDER_UPDATED",
            {
                "order_id": order.id,
                "status": order.status.value,
                "latitude": order.latitude,
                "longitude": order.longitude,
            },
        )

        return order
