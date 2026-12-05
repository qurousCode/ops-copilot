"""Demo / Simulation API endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.seed import load_seed_data
from app.db.session import get_db
from app.models.domain import AuthUser, AuditLog, Disruption, Order, PickupLocation, Proposal, Rider
from app.schemas.demo import DemoResetResponse, DemoStateResponse

router = APIRouter(prefix="/demo", tags=["Demo / Simulation"])
settings = get_settings()

# In-memory mock failure toggles for resilience testing
MOCK_FAILURE_STATE: dict[str, bool] = {
    "ocr_failure": False,
    "llm_failure": False,
}


@router.post("/reset", response_model=DemoResetResponse)
def reset_demo(db: Session = Depends(get_db)) -> DemoResetResponse:
    """
    Reset application state to deterministic seeded fixtures.
    Idempotent and reproducible.
    """
    # Keep deterministic rider login identities linked across the data reset.
    rider_accounts = [
        (user, user.rider_id)
        for user in db.query(AuthUser).filter(AuthUser.rider_id.is_not(None)).all()
    ]
    for user, _rider_id in rider_accounts:
        user.rider_id = None
    db.flush()

    # Clear tables in child-to-parent order to respect foreign key constraints
    db.query(AuditLog).delete()
    db.query(Proposal).delete()
    db.query(Disruption).delete()
    db.query(Order).delete()
    db.query(Rider).delete()
    db.query(PickupLocation).delete()
    db.flush()

    # Reload deterministic seed fixtures
    counts = load_seed_data(db, skip_if_exists=False)
    seeded_rider_ids = {rider.id for rider in db.query(Rider).all()}
    for user, rider_id in rider_accounts:
        if rider_id in seeded_rider_ids:
            user.rider_id = rider_id
        else:
            # A rider removed by demo reset must not leave a usable orphan login.
            user.is_active = False
    db.commit()

    # Reset mock failure toggles
    MOCK_FAILURE_STATE["ocr_failure"] = False
    MOCK_FAILURE_STATE["llm_failure"] = False

    return DemoResetResponse(
        status="reset",
        riders=counts.get("riders", 0),
        pickup_locations=counts.get("pickup_locations", 0),
        orders=counts.get("orders", 0),
    )


@router.post("/failure/ocr")
def toggle_ocr_failure() -> dict[str, str]:
    """Enable next OCR call to fail deterministically for resilience testing."""
    MOCK_FAILURE_STATE["ocr_failure"] = True
    return {"status": "ok", "mock_failure": "ocr"}


@router.post("/failure/llm")
def toggle_llm_failure() -> dict[str, str]:
    """Enable next LLM call to fail deterministically for resilience testing."""
    MOCK_FAILURE_STATE["llm_failure"] = True
    return {"status": "ok", "mock_failure": "llm"}


@router.get("/state", response_model=DemoStateResponse)
def get_demo_state(db: Session = Depends(get_db)) -> DemoStateResponse:
    """Return current demo configuration, mock failure flags, and database counts."""
    r_count = db.query(Rider).count()
    pl_count = db.query(PickupLocation).count()
    o_count = db.query(Order).count()

    return DemoStateResponse(
        demo_mode=settings.DEMO_MODE,
        mock_ocr_failure=MOCK_FAILURE_STATE["ocr_failure"],
        mock_llm_failure=MOCK_FAILURE_STATE["llm_failure"],
        counts={
            "riders": r_count,
            "pickup_locations": pl_count,
            "orders": o_count,
        },
    )
