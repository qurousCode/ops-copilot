"""Order API endpoints."""
from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Header, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.db.session import get_db
from app.models.domain import Order, PickupLocation, Rider
from app.models.enums import ActorType, OCRStatus, OrderStatus, Priority, RiderStatus
from app.schemas.common import APIError
from app.schemas.order import (
    AddressImageUploadResponse,
    OrderAssignRequest,
    OrderCreateRequest,
    OrderAssignmentInput,
    OrderIntakeRequest,
    OrderIntakeResponse,
    AssignmentPreviewResponse,
    AssignmentCandidateResponse,
    OrderFailRequest,
    OrderListResponse,
    OrderManualAddressRequest,
    OrderResponse,
    OrderStatusUpdateRequest,
    OrderEditRequest,
    OrderDetailResponse,
    OrderRiderSummary,
)
from app.services import audit
from app.services.assignment import assign_order
from app.services.capacity import remove_load
from app.services.events import event_bus
from app.services.address_pipeline import process_address_pipeline
from app.services.state_machine import apply_order_transition
from app.services.order_intake import (
    OrderIntakeError,
    create_intake_order,
    find_idempotent_order,
    payload_hash_for_request,
    preview_order_assignment,
)
from app.services.order_management import list_orders as query_orders, order_details, edit_order
from app.services.authentication import AuthIdentity, require_dispatcher
from app.services.routing import order_distance_summary

router = APIRouter(prefix="/orders", tags=["Orders"])
settings = get_settings()


@router.get("", response_model=OrderListResponse)
def list_orders(
    q: Optional[str] = Query(default=None, max_length=200),
    status: Optional[OrderStatus] = None,
    rider_id: Optional[str] = None,
    rider_status: Optional[RiderStatus] = None,
    priority: Optional[Priority] = None,
    pickup_location_id: Optional[str] = None,
    assignment_state: Optional[Literal["ASSIGNED", "UNASSIGNED"]] = None,
    min_weight_g: Optional[int] = Query(default=None, ge=1),
    max_weight_g: Optional[int] = Query(default=None, ge=1),
    created_from: Optional[datetime] = None,
    created_to: Optional[datetime] = None,
    sort_by: str = Query(default="newest", max_length=32),
    limit: int = Query(ge=1, le=200, default=50),
    offset: int = Query(ge=0, default=0),
    db: Session = Depends(get_db),
) -> OrderListResponse:
    """Return server-filtered, deterministic, paginated orders for dispatchers."""
    items, total = query_orders(
        db, q=q, status=status, rider_id=rider_id, rider_status=rider_status,
        priority=priority, pickup_location_id=pickup_location_id,
        assignment_state=assignment_state, min_weight_g=min_weight_g,
        max_weight_g=max_weight_g, created_from=created_from, created_to=created_to,
        sort_by=sort_by, limit=limit, offset=offset,
    )
    return OrderListResponse(
        items=[OrderResponse.model_validate(o) for o in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{order_id}", response_model=OrderResponse)
def get_order(order_id: str, db: Session = Depends(get_db)) -> OrderResponse:
    """Return details of a single order."""
    order = db.get(Order, order_id)
    if order is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Order {order_id!r} not found.")
    return OrderResponse.model_validate(order)


@router.get("/{order_id}/details", response_model=OrderDetailResponse)
def get_order_details(order_id: str, db: Session = Depends(get_db)) -> OrderDetailResponse:
    """Return the order, current pickup/rider state, assignment explanation, and history."""
    order, pickup, rider, history, reason = order_details(db, order_id)
    if pickup is None:
        raise APIError(409, "INVALID_ORDER", "The order references a missing pickup location.")
    rider_summary = None
    if rider is not None:
        rider_summary = OrderRiderSummary(
            id=rider.id, name=rider.name, status=rider.status,
            current_load_g=rider.current_load_g, capacity_g=rider.capacity_g,
            remaining_capacity_g=rider.remaining_capacity_g,
        )
    return OrderDetailResponse(
        order=OrderResponse.model_validate(order),
        pickup_location=pickup,
        assigned_rider=rider_summary,
        assignment_reason=reason,
        routing_distances=order_distance_summary(order, pickup, rider),
        audit_history=history,
    )


@router.patch("/{order_id}", response_model=OrderResponse)
def patch_order(
    order_id: str,
    body: OrderEditRequest,
    db: Session = Depends(get_db),
    identity: AuthIdentity = Depends(require_dispatcher),
) -> OrderResponse:
    """Edit mutable fields without changing rider assignment or bypassing approvals."""
    try:
        order, rider, changes = edit_order(
            db, order_id, body, actor_id=identity.id, actor_name=identity.name,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(order)
    if changes:
        event_bus.broadcast_sync("ORDER_UPDATED", {
            "order_id": order.id, "status": order.status.value,
            "assigned_rider_id": order.assigned_rider_id,
            "completed_by_rider_id": order.completed_by_rider_id,
            "latitude": order.latitude, "longitude": order.longitude,
            "updated_at": order.updated_at.isoformat(),
        })
        if rider is not None and "weight_g" in changes:
            db.refresh(rider)
            event_bus.broadcast_sync("RIDER_UPDATED", {
                "rider_id": rider.id, "status": rider.status.value,
                "current_load_g": rider.current_load_g,
            })
        event_bus.broadcast_sync("AUDIT_CREATED", {
            "entity_type": "order", "entity_id": order.id, "action": "order.edited",
        })
    return OrderResponse.model_validate(order)


def _assignment_response(routing, *, selection_method: str = "automatic") -> AssignmentPreviewResponse:
    candidates = [
        AssignmentCandidateResponse(
            rider_id=candidate.rider_id,
            rider_name=candidate.rider_name,
            rider_status=candidate.rider_status,
            score=round(candidate.score, 6),
            pickup_distance_km=candidate.pickup_dist_km,
            delivery_distance_km=candidate.delivery_dist_km,
            active_order_count=candidate.active_order_count,
            capacity_utilization_after=candidate.capacity_util_after,
            explanation=candidate.explanation,
        )
        for candidate in routing.candidates
    ]
    recommended = routing.candidates[0] if routing.candidates else None
    selected = next(
        (candidate for candidate in routing.candidates if candidate.rider_id == routing.rider_id),
        None,
    )
    return AssignmentPreviewResponse(
        assigned=routing.assigned,
        recommended_rider_id=recommended.rider_id if recommended else None,
        recommended_rider_name=recommended.rider_name if recommended else None,
        selected_rider_id=selected.rider_id if routing.assigned and selected else None,
        selected_rider_name=selected.rider_name if routing.assigned and selected else None,
        score=round(routing.score, 6) if routing.score is not None else None,
        selection_method=selection_method,
        explanation=routing.reason,
        candidates=candidates,
        rejected=[{"rider_id": rider_id, "reason": reason} for rider_id, reason in routing.rejected],
    )


@router.post("/assignment-preview", response_model=AssignmentPreviewResponse)
def assignment_preview(
    body: OrderAssignmentInput,
    db: Session = Depends(get_db),
) -> AssignmentPreviewResponse:
    """Return current feasible riders and deterministic scores without changing state."""
    try:
        _riders, routing = preview_order_assignment(db, body)
    except OrderIntakeError as exc:
        raise APIError(exc.status_code, exc.code, exc.message) from exc
    return _assignment_response(routing)


@router.post("/intake", response_model=OrderIntakeResponse, status_code=status.HTTP_201_CREATED)
def create_order_intake(
    body: OrderIntakeRequest,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=16, max_length=64),
    db: Session = Depends(get_db),
) -> OrderIntakeResponse:
    """Create and assign a new order atomically, with safe replay handling."""
    idempotency_key = idempotency_key.strip()
    if not idempotency_key:
        raise APIError(422, "VALIDATION_ERROR", "Idempotency-Key cannot be blank.")
    try:
        outcome = create_intake_order(db, body, idempotency_key)
        db.commit()
    except OrderIntakeError as exc:
        db.rollback()
        raise APIError(exc.status_code, exc.code, exc.message) from exc
    except IntegrityError as exc:
        db.rollback()
        try:
            replay = find_idempotent_order(db, idempotency_key, payload_hash_for_request(body))
        except OrderIntakeError as replay_error:
            raise APIError(replay_error.status_code, replay_error.code, replay_error.message) from replay_error
        if replay is None:
            raise APIError(409, "TRANSACTION_FAILED", "The order could not be saved. Refresh and try again.") from exc
        outcome = replay
    except Exception:
        db.rollback()
        raise

    db.refresh(outcome.order)
    response = OrderIntakeResponse(
        order=OrderResponse.model_validate(outcome.order),
        assignment=_assignment_response(outcome.routing, selection_method=outcome.selection_method),
        replayed=outcome.replayed,
    )
    if not outcome.replayed:
        order = outcome.order
        event_bus.broadcast_sync("ORDER_UPDATED", {
            "order_id": order.id,
            "status": order.status.value,
            "assigned_rider_id": order.assigned_rider_id,
            "completed_by_rider_id": order.completed_by_rider_id,
            "latitude": order.latitude,
            "longitude": order.longitude,
        })
        if order.assigned_rider_id:
            rider = db.get(Rider, order.assigned_rider_id)
            event_bus.broadcast_sync("ORDER_ASSIGNED", {
                "order_id": order.id, "rider_id": rider.id,
            })
            event_bus.broadcast_sync("RIDER_UPDATED", {
                "rider_id": rider.id,
                "status": rider.status.value,
                "current_load_g": rider.current_load_g,
            })
        for action_name in ("order.created", "order.intake", "order.assigned"):
            if action_name == "order.assigned" and not order.assigned_rider_id:
                continue
            event_bus.broadcast_sync("AUDIT_CREATED", {
                "entity_type": "order", "entity_id": order.id, "action": action_name,
            })
    return response


@router.post("", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
def create_order(
    body: OrderCreateRequest,
    db: Session = Depends(get_db),
) -> OrderResponse:
    """
    Create a new typed order.
    If coordinates are absent, order is created as UNPLACED;
    otherwise UNASSIGNED. Coordinates are never invented.
    """
    pickup = db.get(PickupLocation, body.pickup_location_id)
    if pickup is None:
        raise APIError(
            status_code=404,
            code="NOT_FOUND",
            message=f"Pickup location {body.pickup_location_id!r} not found.",
        )

    # Determine initial placement status
    if body.latitude is None or body.longitude is None:
        order_status = OrderStatus.UNPLACED
    else:
        order_status = OrderStatus.UNASSIGNED

    order = Order(
        pickup_location_id=body.pickup_location_id,
        raw_address=body.raw_address,
        weight_g=body.weight_g,
        priority=body.priority,
        latitude=body.latitude,
        longitude=body.longitude,
        status=order_status,
        ocr_status=OCRStatus.NOT_PROCESSED,
    )
    db.add(order)
    db.flush()

    audit.log_order_created(db, order, actor=ActorType.DISPATCHER)
    db.commit()
    db.refresh(order)
    event_bus.broadcast_sync("AUDIT_CREATED", {
        "entity_type": "order", "entity_id": order.id, "action": "order.created",
    })
    return OrderResponse.model_validate(order)


@router.post("/{order_id}/assign", response_model=OrderResponse)
def assign_order_endpoint(
    order_id: str,
    body: OrderAssignRequest,
    db: Session = Depends(get_db),
) -> OrderResponse:
    """
    Assign an order to a rider.
    Revalidates order existence, rider operational status, order state, and rider capacity.
    """
    order = db.query(Order).filter(Order.id == order_id).with_for_update().first()
    if order is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Order {order_id!r} not found.")

    rider = db.query(Rider).filter(Rider.id == body.rider_id).with_for_update().first()
    if rider is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Rider {body.rider_id!r} not found.")

    if not rider.is_operational:
        raise APIError(
            status_code=409,
            code="INVALID_STATE",
            message=f"Rider {rider.name} is not operational (status: {rider.status.value}).",
        )

    # assign_order raises CapacityExceededError or AssignmentError or InvalidTransitionError on failure
    previous_rider_id = order.assigned_rider_id
    assign_order(db, order, rider, actor=ActorType.DISPATCHER)
    db.commit()
    db.refresh(order)
    event_bus.broadcast_sync("ORDER_ASSIGNED", {
        "order_id": order.id, "rider_id": rider.id,
    })
    event_bus.broadcast_sync("ORDER_UPDATED", {
        "order_id": order.id, "status": order.status.value,
        "assigned_rider_id": order.assigned_rider_id,
        "previous_rider_id": previous_rider_id,
    })
    event_bus.broadcast_sync("RIDER_UPDATED", {
        "rider_id": rider.id, "status": rider.status.value,
        "current_load_g": rider.current_load_g,
    })
    event_bus.broadcast_sync("AUDIT_CREATED", {
        "entity_type": "order", "entity_id": order.id, "action": "order.assigned",
    })
    return OrderResponse.model_validate(order)


@router.post("/{order_id}/status", response_model=OrderResponse)
def update_order_status(
    order_id: str,
    body: OrderStatusUpdateRequest,
    db: Session = Depends(get_db),
) -> OrderResponse:
    """
    Update an order's status enforcing state-machine transition rules.
    If the order reaches a terminal state (DELIVERED / FAILED), the rider's load is decremented.
    """
    order = db.query(Order).filter(Order.id == order_id).with_for_update().first()
    if order is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Order {order_id!r} not found.")

    prev_status = order.status.value
    apply_order_transition(order, body.status)

    # Release rider capacity if transition is terminal
    updated_rider = None
    if body.status == OrderStatus.DELIVERED:
        order.delivered_at = datetime.now(timezone.utc)
        if order.assigned_rider_id:
            updated_rider = db.query(Rider).filter(Rider.id == order.assigned_rider_id).with_for_update().first()
            if updated_rider is not None:
                order.completed_by_rider_id = updated_rider.id
                remove_load(updated_rider, order.weight_g)
            audit.log_order_delivered(
                db, order, order.assigned_rider_id, order.delivered_at.isoformat(), ActorType.DISPATCHER
            )
    elif body.status == OrderStatus.FAILED and order.assigned_rider_id:
        updated_rider = db.query(Rider).filter(Rider.id == order.assigned_rider_id).with_for_update().first()
        if updated_rider is not None:
            order.completed_by_rider_id = updated_rider.id
            remove_load(updated_rider, order.weight_g)
        order.assigned_rider_id = None

    audit.log_order_status_changed(db, order, previous_status=prev_status, actor=ActorType.DISPATCHER)
    db.commit()
    db.refresh(order)
    if updated_rider is not None:
        db.refresh(updated_rider)
        event_bus.broadcast_sync("RIDER_UPDATED", {
            "rider_id": updated_rider.id,
            "status": updated_rider.status.value,
            "current_load_g": updated_rider.current_load_g,
        })
    event_bus.broadcast_sync("ORDER_UPDATED", {
        "order_id": order.id, "status": order.status.value,
        "assigned_rider_id": order.assigned_rider_id,
        "completed_by_rider_id": order.completed_by_rider_id,
        "delivered_at": order.delivered_at.isoformat() if order.delivered_at else None,
    })
    event_bus.broadcast_sync("AUDIT_CREATED", {
        "entity_type": "order", "entity_id": order.id, "action": "order.status_changed",
    })
    return OrderResponse.model_validate(order)


@router.post("/{order_id}/fail", response_model=OrderResponse)
def fail_order(
    order_id: str,
    body: OrderFailRequest = OrderFailRequest(),
    db: Session = Depends(get_db),
) -> OrderResponse:
    """
    Mark an order FAILED with a recorded reason.
    Transitions state, releases rider load, and writes an audit log.
    The order remains visible in the system and is never deleted.
    """
    order = db.query(Order).filter(Order.id == order_id).with_for_update().first()
    if order is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Order {order_id!r} not found.")

    prev_status = order.status.value
    apply_order_transition(order, OrderStatus.FAILED)

    updated_rider = None
    if order.assigned_rider_id:
        updated_rider = db.query(Rider).filter(Rider.id == order.assigned_rider_id).with_for_update().first()
        if updated_rider is not None:
            order.completed_by_rider_id = order.assigned_rider_id
            remove_load(updated_rider, order.weight_g)
        order.assigned_rider_id = None

    audit.log_order_status_changed(db, order, previous_status=prev_status, actor=ActorType.DISPATCHER)
    audit._log(
        db,
        entity_type="order",
        entity_id=order.id,
        action="order.failed",
        actor_type=ActorType.DISPATCHER,
        details={"reason": body.reason, "from": prev_status},
    )

    db.commit()
    db.refresh(order)
    if updated_rider is not None:
        db.refresh(updated_rider)
        event_bus.broadcast_sync("RIDER_UPDATED", {
            "rider_id": updated_rider.id,
            "status": updated_rider.status.value,
            "current_load_g": updated_rider.current_load_g,
        })
    event_bus.broadcast_sync("ORDER_UPDATED", {
        "order_id": order.id, "status": order.status.value,
        "assigned_rider_id": order.assigned_rider_id,
        "completed_by_rider_id": order.completed_by_rider_id,
    })
    event_bus.broadcast_sync("AUDIT_CREATED", {
        "entity_type": "order", "entity_id": order.id, "action": "order.failed",
    })
    return OrderResponse.model_validate(order)


@router.post("/{order_id}/address-image", response_model=AddressImageUploadResponse)
def upload_address_image(
    order_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> AddressImageUploadResponse:
    """
    Upload an address label image for an order.
    Persists original image to disk, sets OCR status to PROCESSING, and records audit.
    """
    order = db.get(Order, order_id)
    if order is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Order {order_id!r} not found.")

    # Validate image extension
    filename = file.filename or "upload.jpg"
    filename = os.path.basename(filename.replace("\\", "/"))
    ext = os.path.splitext(filename)[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"):
        raise APIError(
            status_code=400,
            code="VALIDATION_ERROR",
            message=f"Unsupported file format: {ext!r}. Supported: png, jpg, jpeg, webp.",
        )

    # Determine upload directory (fallback to ./uploads if /app/uploads is inaccessible)
    upload_dir = settings.UPLOAD_DIR
    try:
        os.makedirs(upload_dir, exist_ok=True)
    except OSError:
        upload_dir = "./uploads"
        os.makedirs(upload_dir, exist_ok=True)

    safe_hint = re.sub(r"[^a-z0-9_-]+", "_", os.path.splitext(filename)[0].lower())[:32]
    safe_filename = f"{order.id}_{uuid.uuid4().hex[:8]}_{safe_hint}{ext}"
    dest_path = os.path.join(upload_dir, safe_filename)

    contents = file.file.read(settings.MAX_UPLOAD_BYTES + 1)
    if len(contents) > settings.MAX_UPLOAD_BYTES:
        raise APIError(
            status_code=413,
            code="UPLOAD_TOO_LARGE",
            message=f"Address image exceeds the {settings.MAX_UPLOAD_BYTES}-byte upload limit.",
        )
    if not contents:
        raise APIError(status_code=400, code="VALIDATION_ERROR", message="Address image is empty.")
    with open(dest_path, "wb") as buffer:
        buffer.write(contents)

    order.source_image_path = f"/uploads/{safe_filename}"
    order.ocr_status = OCRStatus.PROCESSING

    audit.log_ocr_image_uploaded(db, order, filename, order.source_image_path)

    db.commit()
    event_bus.broadcast_sync("AUDIT_CREATED", {
        "entity_type": "order", "entity_id": order.id, "action": "ocr.image_uploaded",
    })
    pipeline_sessions = sessionmaker(bind=db.get_bind(), expire_on_commit=False, autoflush=False)
    process_address_pipeline(pipeline_sessions, order.id, dest_path)
    db.refresh(order)
    return AddressImageUploadResponse(
        order=OrderResponse.model_validate(order),
        structured_address=order.structured_address,
    )


@router.get("/{order_id}/address-image")
def get_address_image(order_id: str, db: Session = Depends(get_db)) -> FileResponse:
    """Return the preserved source label image for dispatcher review."""
    order = db.get(Order, order_id)
    if order is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Order {order_id!r} not found.")
    if not order.source_image_path:
        raise APIError(status_code=404, code="SOURCE_IMAGE_MISSING", message="No address image is stored for this order.")

    filename = os.path.basename(order.source_image_path.replace("\\", "/"))
    image_path = os.path.join(settings.UPLOAD_DIR, filename)
    if not os.path.isfile(image_path):
        fallback_path = os.path.join("./uploads", filename)
        if os.path.isfile(fallback_path):
            image_path = fallback_path
        else:
            raise APIError(status_code=404, code="SOURCE_IMAGE_MISSING", message="The preserved address image is unavailable.")

    media_type = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp",
    }.get(os.path.splitext(filename)[1].lower(), "application/octet-stream")
    return FileResponse(
        image_path,
        media_type=media_type,
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@router.post("/{order_id}/ocr/retry", response_model=AddressImageUploadResponse)
def retry_ocr(
    order_id: str,
    db: Session = Depends(get_db),
) -> AddressImageUploadResponse:
    """
    Retry OCR on an order using the preserved original image.
    Never deletes prior history.
    """
    order = db.get(Order, order_id)
    if order is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Order {order_id!r} not found.")

    if not order.source_image_path:
        raise APIError(
            status_code=400,
            code="INVALID_STATE",
            message="Cannot retry OCR: order has no preserved image.",
        )

    image_name = os.path.basename(order.source_image_path)
    image_path = os.path.join(settings.UPLOAD_DIR, image_name)
    if not os.path.isfile(image_path):
        fallback_path = os.path.join("./uploads", image_name)
        if os.path.isfile(fallback_path):
            image_path = fallback_path
        else:
            raise APIError(
                status_code=409,
                code="SOURCE_IMAGE_MISSING",
                message="The preserved address image is unavailable, so OCR cannot be retried.",
            )

    order.ocr_status = OCRStatus.PROCESSING
    audit._log(
        db,
        entity_type="order",
        entity_id=order.id,
        action="ocr.retry_requested",
        actor_type=ActorType.DISPATCHER,
        details={"source_image_path": order.source_image_path},
    )

    db.commit()
    pipeline_sessions = sessionmaker(bind=db.get_bind(), expire_on_commit=False, autoflush=False)
    process_address_pipeline(pipeline_sessions, order.id, image_path)
    db.refresh(order)
    return AddressImageUploadResponse(
        order=OrderResponse.model_validate(order),
        structured_address=order.structured_address,
    )


@router.post("/{order_id}/manual-address", response_model=OrderResponse)
def manual_address(
    order_id: str,
    body: OrderManualAddressRequest,
    db: Session = Depends(get_db),
) -> OrderResponse:
    """
    Dispatcher manually enters or corrects an address.
    Marks OCR status MANUAL and transitions UNPLACED -> UNASSIGNED when coordinates are present.
    Preserves prior OCR text and image.
    """
    order = db.get(Order, order_id)
    if order is None:
        raise APIError(status_code=404, code="NOT_FOUND", message=f"Order {order_id!r} not found.")

    if body.raw_address is not None:
        order.raw_address = body.raw_address
    if body.structured_address is not None:
        order.structured_address = body.structured_address.model_dump(exclude_none=True)

    if body.latitude is not None and body.longitude is not None:
        order.latitude = body.latitude
        order.longitude = body.longitude
        if order.status == OrderStatus.UNPLACED:
            apply_order_transition(order, OrderStatus.UNASSIGNED)

    order.ocr_status = OCRStatus.MANUAL

    audit._log(
        db,
        entity_type="order",
        entity_id=order.id,
        action="order.manual_address",
        actor_type=ActorType.DISPATCHER,
        details={"raw_address": body.raw_address,
                 "structured_address": order.structured_address,
                 "latitude": body.latitude, "longitude": body.longitude},
    )

    db.commit()
    db.refresh(order)
    event_bus.broadcast_sync(
        "OCR_UPDATED",
        {"order_id": order.id, "ocr_status": order.ocr_status.value,
         "ocr_text": order.ocr_text, "ocr_confidence": order.ocr_confidence,
         "status": order.status.value},
    )
    event_bus.broadcast_sync(
        "ORDER_UPDATED",
        {"order_id": order.id, "status": order.status.value,
         "latitude": order.latitude, "longitude": order.longitude},
    )
    event_bus.broadcast_sync("AUDIT_CREATED", {
        "entity_type": "order", "entity_id": order.id, "action": "order.manual_address",
    })
    return OrderResponse.model_validate(order)
