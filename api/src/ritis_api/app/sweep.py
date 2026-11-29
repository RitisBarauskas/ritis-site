"""What Cloud Scheduler runs every ten minutes: payments nobody told us about, then notices.

A payment's outcome comes with the provider's notice, or when the customer's page asks. If
neither happens, the booking would wait unpaid until the retention deletes it, with the money
taken. So a checkout that has outlived its lifetime is read from the provider here. Then the
notices a down messenger left are delivered.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from ritis_api.app.confirm_payment import ConfirmPayment
from ritis_api.app.deliver_notices import DeliverNotices
from ritis_api.app.runtime import Clock
from ritis_api.ports.payments import PaymentProviderError
from ritis_api.ports.storage import BookingRepository, ConcurrentModificationError

log = logging.getLogger(__name__)


class Sweep:
    # Bookings a run takes of each kind; the oldest open payments come first.
    BATCH = 50
    # A run stops starting new work after this, and the next run takes the rest. One booking can
    # still take a provider's or a messenger's timeout past it: infra/ gives the request 60 s.
    BUDGET = timedelta(seconds=20)

    def __init__(
        self,
        *,
        repository: BookingRepository,
        confirm_payment: ConfirmPayment,
        deliver_notices: DeliverNotices,
        checkout_lifetime: timedelta,
        clock: Clock,
    ) -> None:
        self._repository = repository
        self._confirm_payment = confirm_payment
        self._deliver_notices = deliver_notices
        self._checkout_lifetime = checkout_lifetime
        self._clock = clock

    def run(self) -> bool:
        """False when the provider or the messenger failed and work was left for that reason."""
        started = self._clock()
        until = started + self.BUDGET
        cutoff = started - self._checkout_lifetime
        for booking in self._repository.with_open_payments_older_than(cutoff, self.BATCH):
            if self._clock() >= until:
                return True
            try:
                self._confirm_payment.reread(booking.id)
            except PaymentProviderError:
                log.warning("could not read the payment of booking %s", booking.id, exc_info=True)
                return False
            except ConcurrentModificationError:
                continue  # changed under us by another path: the next run reads it again
        for booking in self._repository.with_unsent_notices(self.BATCH):
            if self._clock() >= until:
                return True
            # The messenger refused, or the store did not take the mark: asking again for each
            # of the rest would only stretch the run.
            if self._deliver_notices.deliver(booking).unsent_notices:
                return False
        return True
