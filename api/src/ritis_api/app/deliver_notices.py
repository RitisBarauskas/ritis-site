"""Delivering the owner notices a booking keeps: right after it changes, and in a sweep later.

At least once: a notice leaves the booking only after the messenger took it, so a crash between
the two sends it again. The sweep (app/sweep.py) picks up whatever was left behind.
"""

from __future__ import annotations

import copy
import logging

from ritis_api.domain.booking import Booking, OwnerNotice
from ritis_api.ports.notifications import Notifier, NotifierError
from ritis_api.ports.storage import BookingRepository, ConcurrentModificationError

log = logging.getLogger(__name__)


class DeliverNotices:
    _SAVE_ATTEMPTS = 3

    def __init__(self, *, repository: BookingRepository, notifier: Notifier) -> None:
        self._repository = repository
        self._notifier = notifier

    def deliver(self, booking: Booking) -> Booking:
        """Hand the booking's notices to the messenger; returns the booking as stored after.

        A notice counts as delivered once the store has it marked sent: the booking comes back
        with notices still unsent when the messenger refused them, or the store did not take
        the mark. Those go out again later.
        """
        sent: list[OwnerNotice] = []
        for notice in booking.unsent_notices:
            try:
                self._notifier.send(notice, booking)
            except NotifierError as exc:
                # The messenger is down: the rest would fail the same way; the sweep retries.
                log.warning("notice for booking %s not delivered: %s", booking.id, exc)
                break
            except Exception:
                # A bug in a notifier must not fail the request that recorded the money: the
                # notice stays, and the error is in the log to be fixed.
                log.exception("notifier failed on booking %s", booking.id)
                break
            sent.append(notice)
        if not sent:
            return booking
        try:
            return self._forget(booking, sent)
        except Exception:
            # Never a failure of the request that recorded the money: the store keeps the
            # notices unsent, and so does the booking handed back.
            log.exception("could not mark notices of booking %s as sent", booking.id)
            return booking

    def _forget(self, booking: Booking, sent: list[OwnerNotice]) -> Booking:
        current = copy.deepcopy(booking)
        for _ in range(self._SAVE_ATTEMPTS):
            for notice in sent:
                current.notice_sent(notice)
            try:
                self._repository.save(current)
            except ConcurrentModificationError:
                current = self._repository.get(booking.id)
                continue
            return current
        log.warning("booking %s kept changing; its notices go out once more", booking.id)
        return booking
