"""Recording a bank transfer the owner saw arrive: the only way a booking paid by transfer is
paid. Nothing else can say it: there is no provider to read."""

from __future__ import annotations

from ritis_api.app.deliver_notices import DeliverNotices
from ritis_api.app.runtime import Clock
from ritis_api.domain.booking import Booking
from ritis_api.domain.errors import BookingError
from ritis_api.domain.identifiers import BookingId
from ritis_api.domain.money import Money
from ritis_api.domain.payment import Charged
from ritis_api.ports.storage import BookingRepository, ConcurrentModificationError


class NotThePriceError(Exception):
    """The owner records an arrival other than the booking's price."""


class RecordTransfer:
    _SAVE_ATTEMPTS = 3

    def __init__(
        self, *, repository: BookingRepository, notices: DeliverNotices, clock: Clock
    ) -> None:
        self._repository = repository
        self._notices = notices
        self._clock = clock

    def record(self, booking_id: BookingId, received: int, returned: int = 0) -> Booking:
        """What arrived on the account for the booking, and what the owner sent back since, in
        minor units of the booking's currency, each as a total. Recording the same totals again
        changes nothing.

        Raises BookingError for a booking not paid by transfer, and NotThePriceError for an
        arrival other than the price: the owner is the only source here, and a record the
        booking flagged could not be taken back. A part of the price is recorded once the rest
        arrived; a surplus is sent back first.
        """
        for _ in range(self._SAVE_ATTEMPTS):
            booking = self._repository.get(booking_id)
            attempt = booking.current_attempt
            if attempt is None or not attempt.by_transfer:
                raise BookingError(f"booking {booking_id} is not paid by transfer")
            if received != booking.price.amount_minor:
                raise NotThePriceError(f"booking {booking_id} costs {booking.price}")
            currency = booking.price.currency
            report = Charged(Money(received, currency), Money(returned, currency))
            if not booking.apply_report(attempt.order_id, report, self._clock()):
                return booking
            try:
                self._repository.save(booking)
            except ConcurrentModificationError:
                continue
            return self._notices.deliver(booking)
        raise ConcurrentModificationError(booking_id)
