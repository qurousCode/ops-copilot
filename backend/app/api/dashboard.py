"""Dashboard aggregate API endpoint."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import check_db_connection, get_db
from app.models.domain import AuditLog, Order, PickupLocation, Proposal, Rider
from app.models.enums import ProposalStatus
from app.schemas.audit import AuditLogResponse
from app.schemas.dashboard import DashboardResponse
from app.schemas.order import OrderResponse
from app.schemas.pickup import PickupLocationResponse
from app.schemas.proposal import ProposalResponse
from app.schemas.rider import RiderResponse

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])
settings = get_settings()


@router.get("", response_model=DashboardResponse)
def get_dashboard(
    include_orders: bool = Query(default=True),
    db: Session = Depends(get_db),
) -> DashboardResponse:
    """
    Return all information needed for initial dashboard hydration in one call.
    Reduces frontend request count on startup.
    """
    riders = db.query(Rider).order_by(Rider.name.asc()).all()
    pickup_locations = db.query(PickupLocation).order_by(PickupLocation.name.asc()).all()
    # Dispatcher order management uses GET /orders for scalable server-side
    # filtering and pagination. Keep the legacy aggregate behavior by default.
    orders = db.query(Order).order_by(Order.created_at.desc()).all() if include_orders else []
    pending_proposals = (
        db.query(Proposal)
        .filter(Proposal.status == ProposalStatus.PENDING)
        .order_by(Proposal.created_at.desc())
        .all()
    )
    recent_audit = (
        db.query(AuditLog)
        .order_by(AuditLog.created_at.desc())
        .limit(50)
        .all()
    )

    db_status = check_db_connection()
    system_health = {
        "status": "ok",
        "database": db_status,
        "ocr": "ready",
        "llm": "ready",
        "demo_mode": settings.DEMO_MODE,
    }

    return DashboardResponse(
        riders=[RiderResponse.model_validate(r) for r in riders],
        pickup_locations=[PickupLocationResponse.model_validate(p) for p in pickup_locations],
        orders=[OrderResponse.model_validate(o) for o in orders],
        pending_proposals=[ProposalResponse.model_validate(p) for p in pending_proposals],
        recent_audit=[AuditLogResponse.model_validate(a) for a in recent_audit],
        system_health=system_health,
    )
