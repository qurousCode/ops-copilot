"""Realtime Server-Sent Events (SSE) endpoint."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.services.events import sse_event_generator
from app.services.authentication import AuthIdentity, get_current_identity

router = APIRouter(prefix="/events", tags=["Realtime Events"])


@router.get("/stream")
def event_stream(identity: AuthIdentity = Depends(get_current_identity)) -> StreamingResponse:
    """
    Server-Sent Events (SSE) realtime stream for live map and dashboard updates.
    """
    return StreamingResponse(
        sse_event_generator(identity),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
