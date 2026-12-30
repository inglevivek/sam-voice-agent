"""Staff API: requests, handoffs and alerts (paginated), and a live event stream.

Every route needs `Authorization: Bearer <STAFF_TOKEN>`. For the demo machine only (see README).
"""

import asyncio
import hmac
import json
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from app.core.exceptions import Unauthorised
from app.services.staff import StaffService

HEARTBEAT_S = 15.0


def require_staff(request: Request) -> StaffService:
    token = request.app.state.settings.staff_token
    scheme, _, given = request.headers.get("authorization", "").partition(" ")
    if not token or scheme != "Bearer" or not hmac.compare_digest(given.strip().encode(), token.encode()):
        raise Unauthorised("A valid staff token is required.")
    return request.app.state.staff


Staff = Annotated[StaffService, Depends(require_staff)]
Page = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(alias="pageSize", ge=1, le=100)]

router = APIRouter(prefix="/api/staff")


def _page(data: list[dict[str, Any]], total: int, page: int, size: int) -> dict[str, Any]:
    return {
        "data": data,
        "pagination": {"page": page, "pageSize": size, "totalItems": total, "totalPages": -(-total // size)},
    }


@router.get("/requests")
async def requests(staff: Staff, page: Page = 1, page_size: PageSize = 20) -> dict[str, Any]:
    return _page(*await staff.requests_page(page_size, (page - 1) * page_size), page, page_size)


@router.get("/handoffs")
async def handoffs(staff: Staff, page: Page = 1, page_size: PageSize = 20) -> dict[str, Any]:
    return _page(*await staff.events_page("handoff", page_size, (page - 1) * page_size), page, page_size)


@router.get("/alerts")
async def alerts(staff: Staff, page: Page = 1, page_size: PageSize = 20) -> dict[str, Any]:
    return _page(*await staff.events_page("alert", page_size, (page - 1) * page_size), page, page_size)


@router.get("/events")
async def events(staff: Staff, request: Request) -> StreamingResponse:
    """Server-sent events: alert, handoff, request, calls. A comment line every 15 s keeps proxies open."""

    async def stream() -> AsyncIterator[str]:
        q = staff.bus.subscribe()
        try:
            yield f"event: calls\ndata: {json.dumps({'type': 'calls', 'active': staff.active_calls})}\n\n"
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(q.get(), HEARTBEAT_S)
                except TimeoutError:
                    yield ": heartbeat\n\n"
                    continue
                yield f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"
        finally:
            staff.bus.unsubscribe(q)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})
