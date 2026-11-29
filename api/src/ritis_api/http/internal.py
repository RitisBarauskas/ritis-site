"""Routes for the platform, not for people: Cloud Scheduler's sweep of undelivered notices."""

from __future__ import annotations

import hmac
import logging
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import JSONResponse

from ritis_api.app.deliver_notices import DeliverNotices

SWEEP_PATH = "/api/internal/notices"

log = logging.getLogger(__name__)


def internal_router(deliver_notices: DeliverNotices, sweep_token: str | None) -> APIRouter:
    router = APIRouter()

    @router.post(SWEEP_PATH)
    def sweep(authorization: Annotated[str | None, Header()] = None) -> JSONResponse:
        # No token configured (local runs): the route does not exist.
        if sweep_token is None:
            raise HTTPException(status_code=404)
        expected = f"Bearer {sweep_token}".encode()
        given = (authorization or "").encode()
        if not hmac.compare_digest(given, expected):
            raise HTTPException(status_code=401)
        if deliver_notices.sweep():
            return JSONResponse({"delivered": True})
        # An error in the log is what the owner's alert watches (infra/), and a 5xx is a failed
        # run to Cloud Scheduler: a messenger that keeps refusing gets noticed both ways.
        log.error("the sweep left owner notices undelivered")
        return JSONResponse({"detail": "notices_undelivered"}, status_code=503)

    return router
