from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ritis_api.app.catalog import CurrencyNotSoldError
from ritis_api.app.open_booking import (
    EmailNotTakenError,
    EmailRequiredError,
    IdempotencyKeyReusedError,
)
from ritis_api.app.record_transfer import NotThePriceError
from ritis_api.domain.errors import BookingError
from ritis_api.ports.notifications import NotifierError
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

    @app.exception_handler(EmailRequiredError)
    async def email_required(_: Request, __: Exception) -> JSONResponse:
        return answer("email_required", 422)

    @app.exception_handler(CurrencyNotSoldError)
    async def currency_not_sold(_: Request, __: Exception) -> JSONResponse:
        return answer("currency_not_sold", 422)

    @app.exception_handler(EmailNotTakenError)
    async def email_not_taken(_: Request, __: Exception) -> JSONResponse:
        return answer("email_not_taken", 422)

    @app.exception_handler(NotThePriceError)
    async def not_the_price(_: Request, __: Exception) -> JSONResponse:
        return answer("not_the_price", 422)

    @app.exception_handler(BookingError)
    async def conflict(_: Request, exc: Exception) -> JSONResponse:
        log.info("booking conflict: %s", exc)
        return answer("booking_conflict", 409)

    @app.exception_handler(ConcurrentModificationError)
    async def busy(_: Request, exc: Exception) -> JSONResponse:
        log.warning("booking kept changing under us: %s", exc)
        return answer("booking_busy", 409)

    @app.exception_handler(PaymentProviderError)
    async def provider_failed(_: Request, exc: Exception) -> JSONResponse:
        log.error("payment provider failed: %s", exc)
        return answer("payment_provider_unavailable", 502)

    @app.exception_handler(NotifierError)
    async def owner_not_reached(_: Request, exc: Exception) -> JSONResponse:
        # An error, which the owner is mailed about: a customer was turned away.
        log.error("a request for a meeting did not reach the owner: %s", exc)
        return answer("owner_not_reached", 502)

    @app.exception_handler(StorageUnavailableError)
    async def storage_failed(_: Request, exc: Exception) -> JSONResponse:
        log.error("storage failed: %s", exc, exc_info=exc)
        return answer("storage_unavailable", 503)
