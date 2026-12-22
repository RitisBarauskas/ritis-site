from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from ritis_api.adapters.lava import LavaNotices
from ritis_api.app.confirm_payment import ConfirmPayment
from ritis_api.app.open_booking import OpenBooking
from ritis_api.app.record_transfer import RecordTransfer
from ritis_api.app.sweep import Sweep
from ritis_api.http.bookings import bookings_router
from ritis_api.http.errors import install_error_handlers
from ritis_api.http.internal import internal_router
from ritis_api.http.lava import lava_router
from ritis_api.http.limits import BodyLimit
from ritis_api.http.meetings import meetings_router
from ritis_api.ports.notifications import MeetingInbox

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]

log = logging.getLogger(__name__)


def create_app(
    *,
    open_booking: OpenBooking,
    confirm_payment: ConfirmPayment,
    lava_notices: LavaNotices,
    sweep: Sweep,
    record_transfer: RecordTransfer,
    meeting_inbox: MeetingInbox,
    site_url: str,
    sweep_token: str | None = None,
    owner_token: str | None = None,
    lifespan: Lifespan | None = None,
) -> FastAPI:
    # No public OpenAPI docs: the only client is our own site.
    app = FastAPI(
        title="ritis-api", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan
    )
    app.add_middleware(BodyLimit)

    # Added last, so outermost: it sees every answer, a refused body and a crash included.
    # Firebase Hosting is a CDN in front of the API, and a booking's state must never be served
    # from a cache.
    @app.middleware("http")
    async def never_cached(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        try:
            response = await call_next(request)
        except Exception:
            log.exception("unhandled error on %s %s", request.method, request.url.path)
            response = JSONResponse({"detail": "internal_error"}, status_code=500)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(meetings_router(meeting_inbox))
    app.include_router(bookings_router(open_booking, confirm_payment))
    app.include_router(lava_router(lava_notices, confirm_payment, site_url))
    app.include_router(
        internal_router(sweep, record_transfer, sweep_token=sweep_token, owner_token=owner_token)
    )
    install_error_handlers(app)
    return app
