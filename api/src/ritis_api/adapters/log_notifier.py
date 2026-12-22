from __future__ import annotations

import logging
from typing import assert_never

from ritis_api.domain.booking import Booking, NoticeKind, OwnerNotice
from ritis_api.domain.meeting import MeetingRequest

log = logging.getLogger(__name__)


class LoggingNotifier:
    """For running locally without a messenger: writes to the log, without personal data."""

    def send(self, notice: OwnerNotice, booking: Booking) -> None:
        match notice.kind:
            case NoticeKind.PAID:
                log.info(
                    "booking paid: id=%s format=%s price=%s",
                    booking.id,
                    booking.format,
                    booking.price,
                )
            case NoticeKind.REFUNDED:
                log.info("money returned on booking: id=%s", booking.id)
            case NoticeKind.NEEDS_REVIEW:
                log.error("booking needs review: id=%s reason=%s", booking.id, notice.reason)
            case NoticeKind.AWAITING_TRANSFER:
                log.info("booking awaits a transfer: id=%s price=%s", booking.id, booking.price)
            case _:
                assert_never(notice.kind)

    def meeting_requested(self, request: MeetingRequest) -> None:
        log.info("meeting requested: format=%s", request.booking_format)
