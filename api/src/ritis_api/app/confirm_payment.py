"""Recording what the provider says about an order.

Every trigger ends here: the provider's notice, the customer's booking page asking, a repeated
request, the periodic sweep. Repeating a confirmation is harmless.

A checkout still unpaid past its lifetime is taken as expired here, whatever the provider
says: a provider that never tells an order expired would otherwise hold a booking open for
good. Not one the provider told was paid: its own read may lag behind its notice. The booking
takes no expiry or failure for such an order; it is flagged for a human when the order is asked
about `unconfirmed_after` or later since the telling, and the charge still does not show: the
order reads unpaid, or cannot be read. Each telling after that reads the order again, and so does
the sweep after the provider stops telling, whatever became of the booking, until the charge
shows or a human looks: a charge that shows late is still recorded.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta

from ritis_api.app.deliver_notices import DeliverNotices
from ritis_api.app.runtime import Clock
from ritis_api.domain.booking import Booking, ProviderCase
from ritis_api.domain.identifiers import BookingId, OrderId
from ritis_api.domain.payment import Charged, NotCharged, Outcome, PaymentAttempt, PaymentReport
from ritis_api.ports.payments import OrderNotFoundError, PaymentProvider, PaymentProviderError
from ritis_api.ports.storage import BookingRepository, ConcurrentModificationError

log = logging.getLogger(__name__)


class UnknownOrderError(Exception):
    """An order that no booking of ours made with this provider."""


class NotChargedYetError(Exception):
    """The provider tells of a payment, or of a refund of one, that reading its order does not
    show yet: the provider is to tell again later."""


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
        unconfirmed_after: timedelta,
    ) -> None:
        self._repository = repository
        self._provider = provider
        self._notices = notices
        self._clock = clock
        self._rechecks = _RecheckGate(clock, recheck_interval)
        self._unconfirmed_after = unconfirmed_after

    def confirm(self, payment_id: str) -> Booking:
        """The provider tells that its order `payment_id` changed: read it and record it."""
        booking, attempt = self._order(payment_id)
        return self._settle(booking, attempt.order_id)

    def paid(self, payment_id: str) -> Booking:
        """The provider tells that its order `payment_id` was paid: read it and record it.

        A read that does not show the charge, unpaid or failed alike, raises NotChargedYetError,
        and an order that could not be read PaymentProviderError, for the provider to tell again
        and the order to be read again. Either way the order is remembered as told paid: the
        customer is not to pay again before that. `unconfirmed_after` since the first telling,
        the booking is also flagged for a human.
        """
        booking, attempt = self._order(payment_id)
        order_id = attempt.order_id

        def told(b: Booking) -> bool:
            now = self._clock()
            announced = b.payment_announced(order_id, now)
            return b.payment_unconfirmed(order_id, now, self._unconfirmed_after) or announced

        try:
            report = self._provider.report(attempt)
        except PaymentProviderError:
            self._record(booking, told)
            raise
        if isinstance(report, Charged):
            return self._record(booking, lambda b: b.apply_report(order_id, report, self._clock()))
        self._record(booking, told)
        raise NotChargedYetError(payment_id)

    def refunded(self, payment_id: str) -> Booking:
        """The provider tells that the whole charge of its order went back.

        Raises NotChargedYetError when the order is not recorded charged even after reading it:
        the provider's notice of the payment has not caught up yet, and retrying later will.
        """
        booking, attempt = self._order(payment_id)
        if attempt.charged is None:
            booking = self._settle(booking, attempt.order_id)
            attempt = booking.attempt(attempt.order_id)
        charged = attempt.charged
        if charged is None:
            raise NotChargedYetError(payment_id)
        order_id = attempt.order_id
        whole = Charged(amount=charged, refunded=charged)
        return self._record(booking, lambda b: b.apply_report(order_id, whole, self._clock()))

    def refer(self, payment_id: str, case: ProviderCase, case_id: str | None = None) -> Booking:
        """The provider tells of something on its order only a human can settle; `case_id` is
        its own id of the case, so two cases of one kind are two.

        An order not yet recorded charged is read first: the case is about a payment, and one
        recorded after the case would look like a second one.
        """
        booking, attempt = self._order(payment_id)
        order_id = attempt.order_id
        if attempt.charged is None:
            booking = self._settle(booking, order_id)
        return self._record(
            booking, lambda b: b.report_case(order_id, case, self._clock(), case_id)
        )

    def _order(self, payment_id: str) -> tuple[Booking, PaymentAttempt]:
        booking = self._repository.find_by_payment_id(payment_id)
        attempt = booking.attempt_with_payment_id(payment_id) if booking else None
        if booking is None or attempt is None or not self._holds(attempt):
            raise UnknownOrderError(payment_id)
        return booking, attempt

    def reread(self, booking_id: BookingId) -> Booking:
        """Read the open payment of a booking from the provider and record what it says.

        Raises PaymentProviderError when the provider cannot answer.
        """
        booking = self._repository.get(booking_id)
        attempt = booking.open_attempt
        if attempt is None or not self._holds(attempt):
            return booking
        return self._settle(booking, attempt.order_id)

    def refresh(self, booking_id: BookingId) -> Booking:
        """For the booking page's poll: reads the awaited orders (Booking.awaited_attempts),
        each at most once per interval. A provider out of reach leaves the booking as stored,
        for the page to ask again. The provider's notification remains the main path."""
        booking = self._repository.get(booking_id)
        try:
            for attempt in booking.awaited_attempts:
                if self._holds(attempt) and self._rechecks.admit(attempt.order_id):
                    booking = self._settle(booking, attempt.order_id)
        except PaymentProviderError:
            log.warning("could not re-check the payment of booking %s", booking_id, exc_info=True)
        return booking

    def reconcile(self, booking_id: BookingId) -> Booking:
        """For the sweep: read an order nobody told us about for a while, the booking's
        awaited one unseen longest (Booking.awaited_attempt): an open checkout, or an order the
        provider told was paid whose charge has not shown.

        An open one unpaid past its checkout's lifetime is closed as expired. One the read
        leaves awaited, or one the provider could not be asked about, is marked as looked at,
        so later runs take the others first. An order the provider does not know is flagged for
        a human, and so is one it told was paid `unconfirmed_after` ago or earlier, while the
        read does not show the charge or fails. Raises PaymentProviderError, once the mark is
        stored, when the provider failed.
        """
        booking = self._repository.get(booking_id)
        attempt = booking.awaited_attempt
        if attempt is None:
            # Nothing awaited, yet in the sweep's queue: settled since it was listed, or edited
            # by hand in the console. Stored again, its queue field follows what it holds.
            self._repository.save(booking)
            return booking
        order_id = attempt.order_id

        def looked_at(b: Booking) -> bool:
            now = self._clock()
            flagged = b.payment_unconfirmed(order_id, now, self._unconfirmed_after)
            # Looked at every time, or the order would stay first in the queue.
            return b.looked_at_payment(order_id, now) or flagged

        if not self._holds(attempt):
            return self._record(booking, looked_at)
        try:
            report = self._read(attempt)
        except OrderNotFoundError:
            return self._record(booking, lambda b: b.report_order_lost(order_id, self._clock()))
        except PaymentProviderError:
            self._record(booking, looked_at)
            raise

        def record(b: Booking) -> bool:
            applied = b.apply_report(order_id, report, self._clock())
            return looked_at(b) or applied

        return self._record(booking, record)

    def _holds(self, attempt: PaymentAttempt) -> bool:
        """Only the provider that holds an order may settle it."""
        return attempt.provider == self._provider.name

    def _settle(self, booking: Booking, order_id: OrderId) -> Booking:
        report = self._read(booking.attempt(order_id))
        return self._record(booking, lambda b: b.apply_report(order_id, report, self._clock()))

    def _read(self, attempt: PaymentAttempt) -> PaymentReport:
        report = self._provider.report(attempt)
        if isinstance(report, Charged):
            return report
        if attempt.outlived(self._clock()) and report.outcome is Outcome.PENDING:
            return NotCharged(Outcome.EXPIRED)
        return report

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
