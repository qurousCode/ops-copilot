"""Master API v1 router combining all domain endpoint modules."""
from __future__ import annotations

from fastapi import APIRouter

from app.api.audit import router as audit_router
from app.api.dashboard import router as dashboard_router
from app.api.demo import router as demo_router
from app.api.disruptions import router as disruptions_router
from app.api.orders import router as orders_router
from app.api.pickups import router as pickups_router
from app.api.proposals import router as proposals_router
from app.api.riders import router as riders_router

api_router = APIRouter()

api_router.include_router(riders_router)
api_router.include_router(pickups_router)
api_router.include_router(orders_router)
api_router.include_router(disruptions_router)
api_router.include_router(proposals_router)
api_router.include_router(audit_router)
api_router.include_router(dashboard_router)
api_router.include_router(demo_router)
