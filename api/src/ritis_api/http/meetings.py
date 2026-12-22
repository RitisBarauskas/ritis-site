from __future__ import annotations

from fastapi import APIRouter

from ritis_api.http.schemas import MeetingCreate
from ritis_api.ports.notifications import MeetingInbox


def meetings_router(inbox: MeetingInbox) -> APIRouter:
    router = APIRouter(prefix="/api/meetings")

    # Answered once the owner has the request, and not before: it is stored nowhere, so a
    # messenger that refused it must reach the visitor as a failure. A repeat after an answer
    # lost on the way costs the owner a second message, never a lost customer.
    @router.post("", status_code=204)
    def ask(body: MeetingCreate) -> None:
        inbox.meeting_requested(body.to_request())

    return router
