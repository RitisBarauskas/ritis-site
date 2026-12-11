"""Routes for the platform and its owner, not for customers: the sweep Cloud Scheduler runs
(app/sweep.py), and the owner's record of a bank transfer that arrived (app/record_transfer.py).
Each has a token of its own: one leaked opens only its own door."""

from __future__ import annotations

import hmac
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Path
from fastapi.responses import JSONResponse

from ritis_api.app.record_transfer import RecordTransfer
from ritis_api.app.sweep import Sweep
from ritis_api.domain.identifiers import BookingId
from ritis_api.http.schemas import BookingIdParam, BookingView, TransferRecorded

SWEEP_PATH = "/api/internal/sweep"
TRANSFER_PATH = "/api/internal/bookings/{booking_id}/transfer"

log = logging.getLogger(__name__)


def _authorize(token: str | None, authorization: str | None) -> None:
    # No token configured (local runs): the route does not exist.
    if token is None:
        raise HTTPException(status_code=404)
    if not hmac.compare_digest((authorization or "").encode(), f"Bearer {token}".encode()):
        raise HTTPException(status_code=401)


def internal_router(
    sweep: Sweep,
    record_transfer: RecordTransfer,
    *,
    sweep_token: str | None,
    owner_token: str | None,
) -> APIRouter:
    router = APIRouter()

    @router.post(SWEEP_PATH)
    def run_sweep(authorization: Annotated[str | None, Header()] = None) -> JSONResponse:
        _authorize(sweep_token, authorization)
        if sweep.run():
            return JSONResponse({"finished": True})
        # A 5xx is a failed attempt to Cloud Scheduler, which asks once more and logs each one:
        # the owner's alert counts them (infra/), so a timeout the next attempt heals sends no
        # mail and a failure that keeps coming back does. A warning, not an error: the error
        # alert mails on every one.
        log.warning("the sweep left work undone: the payment provider or the messenger failed")
        return JSONResponse({"detail": "sweep_failed"}, status_code=503)

    def owner(authorization: Annotated[str | None, Header()] = None) -> None:
        _authorize(owner_token, authorization)

    # The token is checked as a dependency, before the body is checked against the model: a
    # stranger learns nothing of the fields the route takes. (JSON that does not parse is
    # refused before any dependency runs; that says nothing of the route.)
    @router.post(TRANSFER_PATH, dependencies=[Depends(owner)])
    def transfer_arrived(
        booking_id: Annotated[BookingIdParam, Path()], body: TransferRecorded
    ) -> BookingView:
        booking = record_transfer.record(
            BookingId(booking_id), body.received_minor, body.returned_minor
        )
        log.info("transfer recorded by the owner: booking=%s status=%s", booking.id, booking.status)
        return BookingView.of(booking)

    return router
