"""Recording what the provider says about an order.

Every trigger ends here: the provider's notification, the customer's booking page asking, a
repeated request, the periodic sweep. Repeating a confirmation is harmless.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta

from ritis_api.app.deliver_notices import DeliverNotices
from ritis_api.app.runtime import Clock
from ritis_api.domain.booking import Booking, BookingStatus
from ritis_api.domain.identifiers import BookingId, OrderId
from ritis_api.domain.payment import PaymentAttempt
from ritis_api.ports.payments import PaymentProvider, PaymentProviderError
from ritis_api.ports.storage import BookingRepository, ConcurrentModificationError

log = logging.getLogger(__name__)


class UnknownOrderError(Exception):
    """An order that no booking of ours made with this provider."""


class ConfirmPayment:
    _SAVE_ATTEMPTS = 3

    def __init__(
        self,
        *,
        repository: BookingRepository,
        provider: PaymentProvider,
        notices: DeliverNotices,
        clock: Clock,
        recheck_interval: timedelta,
    ) -> None:
        self._repository = repository
        self._provider = provider
        self._notices = notices
        self._clock = clock
        self._rechecks = _RecheckGate(clock, recheck_interval)

    def confirm(self, order_id: OrderId) -> Booking:
        booking = self._repository.find_by_order_id(order_id)
        if booking is None or not self._holds(booking.attempt(order_id)):
            raise UnknownOrderError(order_id)
        return self._settle(booking, order_id)

    def reread(self, booking_id: BookingId) -> Booking:
        """Read the open payment of a booking from the provider and record what it says.

        Raises PaymentProviderError when the provider cannot answer.
        """
        booking = self._repository.get(booking_id)
        attempt = self._open_attempt(booking)
        return booking if attempt is None else self._settle(booking, attempt.order_id)

    def refresh(self, booking_id: BookingId) -> Booking:
        """As reread, for the booking page's poll: at most one provider read per order and
        interval, and a provider out of reach leaves the booking as stored, for the page to ask
        again. The provider's notification remains the main path."""
        booking = self._repository.get(booking_id)
        attempt = self._open_attempt(booking)
        if attempt is None or not self._rechecks.admit(attempt.order_id):
            return booking
        try:
            return self._settle(booking, attempt.order_id)
        except PaymentProviderError:
            log.warning("could not re-check the payment of booking %s", booking_id, exc_info=True)
            return booking

    def _open_attempt(self, booking: Booking) -> PaymentAttempt | None:
        attempt = booking.current_attempt
        if booking.status is BookingStatus.AWAITING_PAYMENT and (
            attempt and attempt.is_open and self._holds(attempt)
        ):
            return attempt
        return None

    def _holds(self, attempt: PaymentAttempt) -> bool:
        """Only the provider that holds an order may settle it."""
        return attempt.provider == self._provider.name

    def _settle(self, booking: Booking, order_id: OrderId) -> Booking:
        report = self._provider.report(order_id)
        for _ in range(self._SAVE_ATTEMPTS):
            if not booking.apply_report(order_id, report, self._clock()):
                return booking
            try:
                self._repository.save(booking)
            except ConcurrentModificationError:
                # Someone else changed the booking; apply the same report to their version.
                booking = self._repository.get(booking.id)
                continue
            # The change and its notices are stored together; delivery comes after.
            return self._notices.deliver(booking)
        raise ConcurrentModificationError(booking.id)


class _RecheckGate:
    """Lets one provider read per order through per interval, within this process.

    Polling pages share the request thread pool with the provider's notifications; without the
    gate a page polling fast turns into as many signed calls to the provider.
    """

    def __init__(self, clock: Clock, interval: timedelta) -> None:
        self._clock = clock
        self._interval = interval
        self._lock = threading.Lock()
        self._last: dict[OrderId, datetime] = {}

    def admit(self, order_id: OrderId) -> bool:
        now = self._clock()
        with self._lock:
            # A clock set back must not lock re-checks out: a read "from the future" has expired.
            self._last = {
                o: t for o, t in self._last.items() if timedelta(0) <= now - t < self._interval
            }
            if order_id in self._last:
                return False
            self._last[order_id] = now
            return True
