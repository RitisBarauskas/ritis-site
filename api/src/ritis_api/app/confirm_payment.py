"""Recording what the provider says about an order.

Every trigger ends here: the provider's notification, the customer's booking page asking, a
repeated request, the periodic sweep. Repeating a confirmation is harmless.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta

from ritis_api.app.deliver_notices import DeliverNotices
from ritis_api.app.runtime import Clock
from ritis_api.domain.booking import Booking
from ritis_api.domain.identifiers import BookingId, OrderId
from ritis_api.domain.payment import PaymentAttempt
from ritis_api.ports.payments import OrderNotFoundError, PaymentProvider, PaymentProviderError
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

    def reconcile(self, booking_id: BookingId) -> Booking:
        """For the sweep: read an open payment whose checkout has outlived its lifetime.

        An order still open, or one the provider could not be asked about, is marked as looked
        at, so later runs take the others first. An order the provider does not know is flagged
        for a human. Raises PaymentProviderError, once the mark is stored, when the provider
        failed.
        """
        booking = self._repository.get(booking_id)
        attempt = booking.open_attempt
        if attempt is None:
            return booking
        order_id = attempt.order_id

        def looked_at(b: Booking) -> bool:
            return b.looked_at_open_payment(order_id, self._clock())

        if not self._holds(attempt):
            return self._record(booking, looked_at)
        try:
            report = self._provider.report(order_id)
        except OrderNotFoundError:
            return self._record(booking, lambda b: b.report_order_lost(order_id, self._clock()))
        except PaymentProviderError:
            self._record(booking, looked_at)
            raise
        return self._record(
            booking, lambda b: b.apply_report(order_id, report, self._clock()) or looked_at(b)
        )

    def _open_attempt(self, booking: Booking) -> PaymentAttempt | None:
        attempt = booking.open_attempt
        return attempt if attempt and self._holds(attempt) else None

    def _holds(self, attempt: PaymentAttempt) -> bool:
        """Only the provider that holds an order may settle it."""
        return attempt.provider == self._provider.name

    def _settle(self, booking: Booking, order_id: OrderId) -> Booking:
        report = self._provider.report(order_id)
        return self._record(booking, lambda b: b.apply_report(order_id, report, self._clock()))

    def _record(self, booking: Booking, change: Callable[[Booking], bool]) -> Booking:
        for _ in range(self._SAVE_ATTEMPTS):
            if not change(booking):
                return booking
            try:
                self._repository.save(booking)
            except ConcurrentModificationError:
                # Someone else changed the booking; make the same change to their version.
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
