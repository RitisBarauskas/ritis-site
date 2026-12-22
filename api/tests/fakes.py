"""Test doubles. FakeProvider is held to the same contract suite as the real Lava adapter."""

from __future__ import annotations

import itertools
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Literal, assert_never

from ritis_api.adapters.memory import InMemoryBookingRepository
from ritis_api.domain.booking import Booking, NoticeKind, OwnerNotice
from ritis_api.domain.identifiers import BookingId, OrderId
from ritis_api.domain.meeting import MeetingRequest
from ritis_api.domain.money import Money
from ritis_api.domain.payment import Charged, NotCharged, Outcome, PaymentAttempt, PaymentReport
from ritis_api.ports.notifications import NotifierError
from ritis_api.ports.payments import (
    Checkout,
    CheckoutRequest,
    OrderNotFoundError,
    PaymentProviderError,
)
from ritis_api.ports.storage import StorageUnavailableError

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class Ids:
    """Deterministic 32-hex ids: 000…001, 000…002, …"""

    def __init__(self) -> None:
        self._counter = itertools.count(1)

    def __call__(self) -> str:
        return f"{next(self._counter):032x}"


def payment_id(order_id: OrderId) -> str:
    """The id FakeProvider gives an order, shaped as Lava's: what its notices name."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"fake-provider/{order_id}"))


class FakeProvider:
    """A provider whose orders the test settles, as a customer and the provider would."""

    name = "fake"
    lifetime = timedelta(hours=1)

    def __init__(self) -> None:
        self.checkout_requests: list[CheckoutRequest] = []
        # Raised by open_checkout in order; any exception, to also stand for a crash.
        self.open_errors: list[Exception] = []
        # The next order is created, but its reply never reaches us (a timeout after the fact).
        self.lose_next_reply = False
        self.report_error: PaymentProviderError | None = None
        # Errors for one order only: the provider answers, but nothing usable about it.
        self.failing: dict[OrderId, PaymentProviderError] = {}
        self.report_calls = 0
        self._prices: dict[OrderId, Money] = {}
        self._reports: dict[OrderId, PaymentReport] = {}
        self._by_payment_id: dict[str, OrderId] = {}

    def open_checkout(self, request: CheckoutRequest) -> Checkout:
        self.checkout_requests.append(request)
        if self.open_errors:
            raise self.open_errors.pop(0)
        if request.order_id in self._reports:
            raise PaymentProviderError(f"duplicate order {request.order_id}")
        self._prices[request.order_id] = request.amount
        self._reports[request.order_id] = NotCharged(Outcome.PENDING)
        self._by_payment_id[payment_id(request.order_id)] = request.order_id
        if self.lose_next_reply:
            self.lose_next_reply = False
            raise PaymentProviderError("timeout: the order was created, the reply was lost")
        return Checkout(
            checkout_url=f"https://pay.example/{request.order_id}",
            provider_payment_id=payment_id(request.order_id),
            lifetime=self.lifetime,
        )

    def report(self, attempt: PaymentAttempt) -> PaymentReport:
        # Read by the provider's own id, as a real provider does.
        if attempt.provider_payment_id is None:
            raise OrderNotFoundError(attempt.order_id)
        order_id = self._by_payment_id.get(attempt.provider_payment_id)
        if order_id is None:
            raise OrderNotFoundError(attempt.provider_payment_id)
        self.report_calls += 1
        if self.report_error is not None:
            raise self.report_error
        if order_id in self.failing:
            raise self.failing[order_id]
        if order_id not in self._reports:
            raise OrderNotFoundError(order_id)
        return self._reports[order_id]

    # --- what happens on the provider's side -------------------------------------------------

    def approve(self, order_id: OrderId, charged: Money | None = None) -> None:
        # Whether Lava takes a payment on an invoice whose first payment failed is not known:
        # taken here, so the booking is proven to record it.
        if self._reports[order_id] != NotCharged(Outcome.DECLINED):
            self._still_open(order_id)
        amount = charged or self._prices[order_id]
        self._reports[order_id] = Charged(amount, Money.zero(amount.currency))

    def decline(self, order_id: OrderId) -> None:
        self._still_open(order_id)
        self._reports[order_id] = NotCharged(Outcome.DECLINED)

    def lose(self, order_id: OrderId) -> None:
        """The provider no longer knows the order: another merchant now, or its data reset."""
        del self._reports[order_id]

    def _still_open(self, order_id: OrderId) -> None:
        # A paid order never changes outcome. One the booking took as expired is still open
        # here, as at Lava, which never says an order expired: a payment under way as the
        # checkout's lifetime ended may complete late.
        assert self._reports[order_id] == NotCharged(Outcome.PENDING), f"{order_id} is settled"


class RacingRepository:
    """A real repository that lets a competitor write first, once, right before our write.

    Nothing is faked about the conflict: the competitor's write moves the stored version or
    takes the idempotency key, and the inner repository refuses ours as a database would.
    """

    def __init__(
        self,
        inner: InMemoryBookingRepository,
        competitor: Callable[[], object],
        *,
        race_on: Literal["add", "save"],
    ) -> None:
        self._inner = inner
        self._competitor = competitor
        self._race_on = race_on
        self.raced = False

    def add(self, booking: Booking) -> None:
        if self._race_on == "add":
            self._race()
        self._inner.add(booking)

    def save(self, booking: Booking) -> None:
        if self._race_on == "save":
            self._race()
        self._inner.save(booking)

    def get(self, booking_id: BookingId) -> Booking:
        return self._inner.get(booking_id)

    def find_by_idempotency_key(self, key: str) -> Booking | None:
        return self._inner.find_by_idempotency_key(key)

    def find_by_payment_id(self, payment_id: str) -> Booking | None:
        return self._inner.find_by_payment_id(payment_id)

    def with_unsent_notices(self, limit: int) -> list[Booking]:
        return self._inner.with_unsent_notices(limit)

    def with_open_payments_older_than(self, cutoff: datetime, limit: int) -> list[Booking]:
        return self._inner.with_open_payments_older_than(cutoff, limit)

    def _race(self) -> None:
        if not self.raced:
            self.raced = True
            self._competitor()


class RecordingNotifier:
    """Records what the owner was told; `broken` makes the messenger refuse every message."""

    def __init__(self) -> None:
        self.paid: list[str] = []
        self.refunded: list[str] = []
        self.review: list[str] = []
        self.awaiting_transfer: list[str] = []
        self.meetings: list[MeetingRequest] = []
        self.broken = False
        self.tries = 0

    def send(self, notice: OwnerNotice, booking: Booking) -> None:
        self.tries += 1
        if self.broken:
            raise NotifierError("messenger is down")
        match notice.kind:
            case NoticeKind.PAID:
                self.paid.append(booking.id)
            case NoticeKind.REFUNDED:
                self.refunded.append(booking.id)
            case NoticeKind.NEEDS_REVIEW:
                self.review.append(booking.id)
            case NoticeKind.AWAITING_TRANSFER:
                self.awaiting_transfer.append(booking.id)
            case _:
                assert_never(notice.kind)

    def meeting_requested(self, request: MeetingRequest) -> None:
        if self.broken:
            raise NotifierError("messenger is down")
        self.meetings.append(request)


class MarkingFails(InMemoryBookingRepository):
    """Keeps every change, then fails as an unreachable store on a save that marks a notice."""

    def save(self, booking: Booking) -> None:
        if len(booking.unsent_notices) < len(self.get(booking.id).unsent_notices):
            raise StorageUnavailableError("ServiceUnavailable")
        super().save(booking)
