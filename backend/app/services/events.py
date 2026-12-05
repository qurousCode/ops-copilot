"""
Realtime SSE event broadcasting service.

Maintains an in-memory pub-sub for SSE clients.
"""
from __future__ import annotations

import asyncio
import json
import concurrent.futures
from typing import Any, AsyncGenerator

from app.models.enums import UserRole
from app.services.authentication import AuthIdentity


class EventBus:
    """Simple in-memory async event broadcaster for Server-Sent Events."""

    def __init__(self) -> None:
        self._subscribers: list[tuple[asyncio.Queue, asyncio.AbstractEventLoop]] = []

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._subscribers.append((q, asyncio.get_running_loop()))
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers = [(queue, loop) for queue, loop in self._subscribers if queue is not q]

    async def broadcast(self, event_type: str, data: dict[str, Any]) -> None:
        for q, _loop in list(self._subscribers):
            try:
                await q.put((event_type, data))
            except Exception:
                pass

    def broadcast_sync(self, event_type: str, data: dict[str, Any]) -> None:
        """Publish from FastAPI's synchronous route worker after DB commit."""
        for queue, loop in list(self._subscribers):
            if loop.is_closed():
                continue
            future = asyncio.run_coroutine_threadsafe(queue.put((event_type, data)), loop)
            try:
                future.result(timeout=2)
            except (concurrent.futures.TimeoutError, RuntimeError):
                pass


event_bus = EventBus()


def _rider_event(identity: AuthIdentity, event_type: str, data: dict[str, Any]):
    """Return a sanitized event only when it belongs to this rider."""
    rider_id = identity.rider_id
    if event_type == "SYSTEM_HEALTH_CHANGED":
        return event_type, {"status": data.get("status", "ok")}
    if event_type == "RIDER_UPDATED" and data.get("rider_id") == rider_id:
        return event_type, {
            "rider_id": rider_id,
            "status": data.get("status"),
            "current_load_g": data.get("current_load_g"),
        }
    if event_type == "ORDER_UPDATED" and rider_id in (
        data.get("assigned_rider_id"), data.get("completed_by_rider_id"),
        data.get("previous_rider_id"),
    ):
        return event_type, {
            "order_id": data.get("order_id"),
            "status": data.get("status"),
            "assigned_to_me": data.get("assigned_rider_id") == rider_id,
        }
    if event_type == "ORDER_ASSIGNED" and data.get("rider_id") == rider_id:
        return event_type, {"order_id": data.get("order_id"), "assigned_to_me": True}
    return None


async def sse_event_generator(identity: AuthIdentity) -> AsyncGenerator[str, None]:
    """Yield Server-Sent Events to connected HTTP clients."""
    # Initial connection heartbeat
    yield f"event: SYSTEM_HEALTH_CHANGED\ndata: {json.dumps({'status': 'ok'})}\n\n"

    q = event_bus.subscribe()
    try:
        while True:
            try:
                event_type, data = await asyncio.wait_for(q.get(), timeout=15.0)
                if identity.role == UserRole.RIDER:
                    filtered = _rider_event(identity, event_type, data)
                    if filtered is None:
                        continue
                    event_type, data = filtered
                yield f"event: {event_type}\ndata: {json.dumps(data)}\n\n"
            except asyncio.TimeoutError:
                yield ": keep-alive\n\n"
    except asyncio.CancelledError:
        pass
    finally:
        event_bus.unsubscribe(q)
