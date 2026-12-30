"""What staff see: red-flag alerts, handoffs, saved requests and live call count, stored and pushed live.

Events go to every open staff screen through an in-process bus (one backend process: see README limits).
Recording an event never breaks a call: if Postgres is down the event is still pushed live and logged.
"""

import asyncio
import logging
from dataclasses import asdict
from typing import Any

from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.exceptions import StorageUnavailable
from app.repositories.call_events import CallEventRepository, CallEventRow, Kind
from app.repositories.requests import RequestRepository, RequestRow

log = logging.getLogger(__name__)
_DB_ERRORS = (OperationalError, DBAPIError, OSError)


class EventBus:
    """Fan-out to staff screens. A slow screen drops events rather than holding up a call."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=100)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def publish(self, event: dict[str, Any]) -> None:
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                log.warning("staff screen too slow: event dropped")


def _jsonable(row: Any) -> dict[str, Any]:
    return {k: v.isoformat() if hasattr(v, "isoformat") else v for k, v in asdict(row).items()}


class StaffService:
    def __init__(self, engine: AsyncEngine, bus: EventBus) -> None:
        self.engine = engine
        self.bus = bus
        self.events = CallEventRepository()
        self.requests = RequestRepository()
        self.active_calls = 0

    async def record(self, call_id: str, kind: Kind, detail: str) -> None:
        """An alert or handoff: stored for the staff screen's history and pushed live."""
        event: dict[str, Any] = {"type": kind, "call_id": call_id, "detail": detail}
        try:
            async with self.engine.begin() as conn:
                row = await self.events.insert(conn, call_id=call_id, kind=kind, detail=detail)
            event = {"type": kind, **_jsonable(row)}
        except _DB_ERRORS:
            log.error("staff event not stored; pushed live only", extra={"call_id": call_id, "kind": kind})
        self.bus.publish(event)

    def request_saved(self, row_id: int, call_id: str, spooled: bool) -> None:
        self.bus.publish({"type": "request", "id": row_id, "call_id": call_id, "spooled": spooled})

    def call_started(self) -> None:
        self.active_calls += 1
        self.bus.publish({"type": "calls", "active": self.active_calls})

    def call_ended(self) -> None:
        self.active_calls -= 1
        self.bus.publish({"type": "calls", "active": self.active_calls})

    async def requests_page(self, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
        try:
            async with self.engine.connect() as conn:
                rows: list[RequestRow] = await self.requests.list_recent(conn, limit, offset)
                total = await self.requests.count(conn)
        except _DB_ERRORS as exc:
            raise StorageUnavailable() from exc
        return [_jsonable(r) for r in rows], total

    async def events_page(self, kind: Kind, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
        try:
            async with self.engine.connect() as conn:
                rows: list[CallEventRow]
                rows, total = await self.events.page(conn, kind, limit, offset)
        except _DB_ERRORS as exc:
            raise StorageUnavailable() from exc
        return [_jsonable(r) for r in rows], total
