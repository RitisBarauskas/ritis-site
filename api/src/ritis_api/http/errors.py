from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ritis_api.app.open_booking import IdempotencyKeyReusedError
from ritis_api.domain.errors import BookingError
from ritis_api.http.limits import TooManyRequestsError
from ritis_api.ports.payments import PaymentProviderError
from ritis_api.ports.storage import (
    BookingNotFoundError,
    ConcurrentModificationError,
    StorageUnavailableError,
)

log = logging.getLogger(__name__)


def install_error_handlers(app: FastAPI) -> None:
    """Domain and provider failures as HTTP answers with stable codes and no internals."""

    def answer(detail: str, status_code: int) -> JSONResponse:
        return JSONResponse({"detail": detail}, status_code=status_code)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Which fields failed and why, as the site reads it; never the input itself, which is
        # the customer's and can be as large as the body allows.
        fields = [{"loc": list(e["loc"]), "type": e["type"]} for e in exc.errors()]
        return JSONResponse({"detail": fields}, status_code=422)

    @app.exception_handler(BookingNotFoundError)
    async def not_found(_: Request, __: Exception) -> JSONResponse:
        return answer("booking_not_found", 404)

    @app.exception_handler(IdempotencyKeyReusedError)
    async def key_reused(_: Request, __: Exception) -> JSONResponse:
        return answer("idempotency_key_reused", 422)

    @app.exception_handler(BookingError)
    async def conflict(_: Request, exc: Exception) -> JSONResponse:
        log.info("booking conflict: %s", exc)
        return answer("booking_conflict", 409)

    @app.exception_handler(ConcurrentModificationError)
    async def busy(_: Request, exc: Exception) -> JSONResponse:
        log.warning("booking kept changing under us: %s", exc)
        return answer("booking_busy", 409)

    @app.exception_handler(TooManyRequestsError)
    async def too_many(_: Request, __: Exception) -> JSONResponse:
        log.warning("booking requests over this instance's limit")
        response = answer("too_many_requests", 429)
        response.headers["Retry-After"] = "60"
        return response

    @app.exception_handler(PaymentProviderError)
    async def provider_failed(_: Request, exc: Exception) -> JSONResponse:
        log.error("payment provider failed: %s", exc)
        return answer("payment_provider_unavailable", 502)

    @app.exception_handler(StorageUnavailableError)
    async def storage_failed(_: Request, exc: Exception) -> JSONResponse:
        log.error("storage failed: %s", exc, exc_info=exc)
        return answer("storage_unavailable", 503)
