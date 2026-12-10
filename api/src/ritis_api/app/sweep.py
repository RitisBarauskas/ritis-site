"""What Cloud Scheduler runs every ten minutes: payments nobody told us about, then notices.

A payment's outcome comes with the provider's notice, or when the customer's page asks. If
neither happens, the booking would wait unpaid until the retention deletes it, with the money
taken. So an open payment nobody told us about for a while is read from the provider here, and
read again as long again later while it stays open. So is an order the provider told was paid
while its read did not show the charge, whatever became of the booking, until the charge shows
or a human looks (Booking.awaited_attempt). Any other order already taken as expired is not: a
payment completed after that comes only with the provider's notice (app/confirm_payment.py).
Then the notices a down messenger left are delivered.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from ritis_api.app.confirm_payment import ConfirmPayment
from ritis_api.app.deliver_notices import DeliverNotices
from ritis_api.app.runtime import Clock
from ritis_api.ports.payments import PaymentProviderError
from ritis_api.ports.storage import (
    BookingNotFoundError,
    BookingRepository,
    ConcurrentModificationError,
)

log = logging.getLogger(__name__)


class Sweep:
    # Bookings a run takes of each kind.
    BATCH = 50
    # A run starts no new work after this, and the next run takes the rest. Payments have the
    # first half, so a slow provider never keeps the notices from going out. One booking can
    # still take a provider's or a messenger's timeout past it: infra/ gives the request 60 s.
    BUDGET = timedelta(seconds=20)
    # Failures of the provider in a row that mean it is down, not that one order is odd.
    PROVIDER_DOWN_AFTER = 3

    def __init__(
        self,
        *,
        repository: BookingRepository,
        confirm_payment: ConfirmPayment,
        deliver_notices: DeliverNotices,
        recheck_after: timedelta,
        clock: Clock,
    ) -> None:
        self._repository = repository
        self._confirm_payment = confirm_payment
        self._deliver_notices = deliver_notices
        self._recheck_after = recheck_after
        self._clock = clock

    def run(self) -> bool:
        """False when the provider or the messenger failed; what is left waits for the next."""
        started = self._clock()
        payments_read = self._read_payments(started, until=started + self.BUDGET / 2)
        notices_sent = self._send_notices(until=started + self.BUDGET)
        return payments_read and notices_sent

    def _read_payments(self, started: datetime, *, until: datetime) -> bool:
        failed = in_a_row = 0
        due = self._repository.with_open_payments_older_than(
            started - self._recheck_after, self.BATCH
        )
        for booking in due:
            if self._clock() >= until:
                log.warning("sweep out of time with open payments left to read")
                break
            try:
                self._confirm_payment.reconcile(booking.id)
            except PaymentProviderError:
                log.warning("could not read the payment of booking %s", booking.id, exc_info=True)
                failed += 1
                in_a_row += 1
                if in_a_row >= self.PROVIDER_DOWN_AFTER:
                    break
                continue
            except (ConcurrentModificationError, BookingNotFoundError):
                continue  # changed by another path, or deleted by the retention meanwhile
            in_a_row = 0
        return failed == 0

    def _send_notices(self, *, until: datetime) -> bool:
        for booking in self._repository.with_unsent_notices(self.BATCH):
            if self._clock() >= until:
                log.warning("sweep out of time with owner notices left to send")
                return True
            delivered = self._deliver_notices.deliver(booking)
            # Only its own notices count: one recorded meanwhile by another path is no failure.
            # Refused or not marked, asking again for each of the rest would only stretch the run.
            if any(n in delivered.unsent_notices for n in booking.unsent_notices):
                return False
        return True
