from typing import Any

from fastapi import APIRouter, Request

router = APIRouter(prefix="/api/metrics")


@router.get("/latency")
async def latency(request: Request) -> dict[str, Any]:
    """Recent turn timings in ms (p50, p95, max). Public: timings only, no caller details."""
    return request.app.state.metrics.summary()
