from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter()


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(request: Request) -> JSONResponse:
    result = await request.app.state.health.readiness()
    return JSONResponse(
        {"ready": result.ready, "checks": result.checks},
        status_code=200 if result.ready else 503,
    )
