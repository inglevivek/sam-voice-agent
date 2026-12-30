"""HTTP error handlers. One error shape everywhere: {"error": {"code", "message"}}.

These do not cover an open call: CallSession turns the same exceptions into speech.
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.exceptions import AppError

log = logging.getLogger(__name__)


def _body(code: str, message: str) -> dict[str, dict[str, str]]:
    return {"error": {"code": code, "message": message}}


async def _app_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    log.warning("app error", extra={"code": exc.code, "status": exc.http_status})
    return JSONResponse(_body(exc.code, exc.message), status_code=exc.http_status)


async def _validation_error(_: Request, exc: Exception) -> JSONResponse:
    # Field locations only: the input values may hold caller details.
    assert isinstance(exc, RequestValidationError)
    fields = ", ".join(".".join(str(p) for p in e["loc"]) for e in exc.errors())
    return JSONResponse(_body("validation_failed", f"Invalid fields: {fields}"), status_code=422)


async def _unexpected(_: Request, exc: Exception) -> JSONResponse:
    log.exception("unhandled error")
    return JSONResponse(_body("internal_error", "Something went wrong."), status_code=500)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(Exception, _unexpected)
