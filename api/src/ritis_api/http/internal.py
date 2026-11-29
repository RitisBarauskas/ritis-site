"""Routes for the platform, not for people: the sweep Cloud Scheduler runs (app/sweep.py)."""

from __future__ import annotations

import hmac
import logging
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import JSONResponse

from ritis_api.app.sweep import Sweep

SWEEP_PATH = "/api/internal/sweep"

log = logging.getLogger(__name__)


def internal_router(sweep: Sweep, sweep_token: str | None) -> APIRouter:
    router = APIRouter()

    @router.post(SWEEP_PATH)
    def run_sweep(authorization: Annotated[str | None, Header()] = None) -> JSONResponse:
        # No token configured (local runs): the route does not exist.
        if sweep_token is None:
            raise HTTPException(status_code=404)
        expected = f"Bearer {sweep_token}".encode()
        given = (authorization or "").encode()
        if not hmac.compare_digest(given, expected):
            raise HTTPException(status_code=401)
        if sweep.run():
            return JSONResponse({"finished": True})
        # An error in the log is what the owner's alert watches (infra/), and a 5xx is a failed
        # run to Cloud Scheduler: a provider or a messenger that keeps failing is noticed both
        # ways.
        log.error("the sweep left work undone: the payment provider or the messenger failed")
        return JSONResponse({"detail": "sweep_failed"}, status_code=503)

    return router
