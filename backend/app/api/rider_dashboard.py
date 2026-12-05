"""Authenticated rider-only dashboard and order actions."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.domain import Rider
from app.schemas.order import OrderStatusUpdateRequest
from app.schemas.rider_dashboard import (
    RiderDashboardResponse,
    RiderOrderActionResponse,
    RiderOrderResponse,
)
from app.schemas.rider import RiderResponse
from app.services.authentication import AuthIdentity, require_rider
from app.services.rider_dashboard import (
    RiderActionError,
    get_rider_dashboard,
    update_rider_order_status,
)

router = APIRouter(prefix="/rider/me", tags=["Rider Dashboard"])


@router.get("/dashboard", response_model=RiderDashboardResponse)
def rider_dashboard(
    identity: AuthIdentity = Depends(require_rider),
    db: Session = Depends(get_db),
) -> RiderDashboardResponse:
    try:
        return get_rider_dashboard(db, identity.rider_id or "")
    except RiderActionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/orders/{order_id}/status", response_model=RiderOrderActionResponse)
def rider_update_order(
    order_id: str,
    body: OrderStatusUpdateRequest,
    identity: AuthIdentity = Depends(require_rider),
    db: Session = Depends(get_db),
) -> RiderOrderActionResponse:
    try:
        order = update_rider_order_status(db, identity.rider_id or "", order_id, body.status)
        rider = db.get(Rider, identity.rider_id)
        order_data = RiderOrderResponse.model_validate(order).model_dump()
        return RiderOrderActionResponse(**order_data, rider=RiderResponse.model_validate(rider))
    except RiderActionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
