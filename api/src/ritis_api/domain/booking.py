"""A paid booking of one of the site's formats: the aggregate that owns its payment attempts.

The provider is the source of truth about money. The booking records what it reports and,
when the report contradicts the booking (another amount, another currency, a second payment,
a refund above the charge), flags it for a human instead of guessing. A flag is never cleared
automatically.

What the owner must hear about (a payment, a refund, a new flag) the booking records as a
notice, stored with it in the same write as the change.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import StrEnum

from ritis_api.domain.errors import BookingError
from ritis_api.domain.identifiers import BookingId, OrderId
from ritis_api.domain.money import Money
from ritis_api.domain.payment import (
    AttemptStatus,
    Charged,
    NotCharged,
    Outcome,
    PaymentAttempt,
    PaymentReport,
)


class BookingFormat(StrEnum):
    """Paid formats; what booking each one costs is in the catalog.

    The values are stored with bookings: renaming one is a data migration.
    """

    START = "start"
    LAUNCH = "launch"
    FOUNDATION = "foundation"
    SUBSCRIPTION = "subscription"


class Language(StrEnum):
    """The language the customer booked in: the offer they read, the currency of the price, the
    checkout and the order description follow it. A consumer may rely on the offer in this
    language (offer, 1.4).

    The values are stored with bookings: renaming one is a data migration.
    """

    RU = "ru"
    KA = "ka"
    EN = "en"


class BookingStatus(StrEnum):
    AWAITING_PAYMENT = "awaiting_payment"
    PAID = "paid"
    DECLINED = "declined"
    EXPIRED = "expired"
    REFUNDED = "refunded"
    NEEDS_REVIEW = "needs_review"


_RETRYABLE = frozenset(
    {BookingStatus.AWAITING_PAYMENT, BookingStatus.DECLINED, BookingStatus.EXPIRED}
)
_SETTLED = frozenset({BookingStatus.PAID, BookingStatus.REFUNDED})
# The privacy policy keeps the form of a booking that was never paid for 30 days.
UNPAID_RETENTION = timedelta(days=30)


class NoticeKind(StrEnum):
    PAID = "paid"
    REFUNDED = "refunded"
    NEEDS_REVIEW = "needs_review"


@dataclass(frozen=True, slots=True)
class OwnerNotice:
    """Something about a booking its owner must hear; kept with the booking until delivered."""

    kind: NoticeKind
    at: datetime
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class Customer:
    name: str
    contact: str
    about: str
    links: str


@dataclass(slots=True)
class Booking:
    id: BookingId
    idempotency_key: str
    format: BookingFormat
    customer: Customer
    price: Money
    created_at: datetime
    # The offer the customer accepted at created_at, asking to start work at once: what a
    # refund or a chargeback dispute is settled by.
    offer_revision: date
    language: Language
    status: BookingStatus = BookingStatus.AWAITING_PAYMENT
    attempts: list[PaymentAttempt] = field(default_factory=list)
    paid_at: datetime | None = None
    review_reason: str | None = None
    unsent_notices: list[OwnerNotice] = field(default_factory=list)
    # Optimistic-concurrency token, owned by the repository.
    version: int = 0

    @classmethod
    def new(
        cls,
        *,
        booking_id: BookingId,
        idempotency_key: str,
        booking_format: BookingFormat,
        customer: Customer,
        price: Money,
        offer_revision: date,
        language: Language,
        now: datetime,
    ) -> Booking:
        return cls(
            id=booking_id,
            idempotency_key=idempotency_key,
            format=booking_format,
            customer=customer,
            price=price,
            created_at=now,
            offer_revision=offer_revision,
            language=language,
        )

    # --- queries -------------------------------------------------------------------------

    @property
    def current_attempt(self) -> PaymentAttempt | None:
        return self.attempts[-1] if self.attempts else None

    @property
    def open_attempt(self) -> PaymentAttempt | None:
        """The attempt the customer can still pay through, if any."""
        attempt = self.current_attempt
        if self.status is BookingStatus.AWAITING_PAYMENT and attempt and attempt.is_open:
            return attempt
        return None

    @property
    def open_checkout_url(self) -> str | None:
        """Where the customer can still pay, if a checkout is open."""
        attempt = self.open_attempt
        return attempt.checkout_url if attempt else None

    @property
    def payment_open_as_of(self) -> datetime | None:
        """The last time the open payment was known to be open: when it began, then each time
        the provider was asked and gave no outcome. None when no payment is open."""
        attempt = self.open_attempt
        if attempt is None:
            return None
        return attempt.checked_at or attempt.created_at

    @property
    def can_retry_payment(self) -> bool:
        attempt = self.current_attempt
        return self.status in _RETRYABLE and (
            attempt is None or attempt.status is not AttemptStatus.PENDING
        )

    @property
    def discard_after(self) -> datetime | None:
        """When a booking no money ever moved for is to be deleted; None while it must be kept.

        Counted from the latest try to pay, so a checkout opened late is never outlived by its
        booking. Once money moved, charged or refunded, records and disputes need the booking:
        it is kept, flagged for a human or not.
        """
        if any(a.charged is not None or a.refunded is not None for a in self.attempts):
            return None
        latest = self.current_attempt.created_at if self.current_attempt else self.created_at
        return latest + UNPAID_RETENTION

    def attempt(self, order_id: OrderId) -> PaymentAttempt:
        for attempt in self.attempts:
            if attempt.order_id == order_id:
                return attempt
        raise BookingError(f"booking {self.id} has no payment attempt {order_id}")

    # --- commands ------------------------------------------------------------------------

    def start_attempt(self, order_id: OrderId, provider: str, now: datetime) -> PaymentAttempt:
        if not self.can_retry_payment:
            raise BookingError(f"cannot start a payment for booking {self.id} in {self.status}")
        attempt = PaymentAttempt(
            order_id=order_id, provider=provider, price=self.price, created_at=now
        )
        self.attempts.append(attempt)
        self.status = BookingStatus.AWAITING_PAYMENT
        return attempt

    def attach_checkout(
        self, order_id: OrderId, checkout_url: str, provider_payment_id: str
    ) -> None:
        attempt = self._awaiting_checkout(order_id)
        attempt.checkout_url = checkout_url
        attempt.provider_payment_id = provider_payment_id

    def mark_checkout_failed(self, order_id: OrderId) -> None:
        self._awaiting_checkout(order_id).status = AttemptStatus.FAILED

    def apply_report(self, order_id: OrderId, report: PaymentReport, now: datetime) -> bool:
        """Record what the provider says about one order. Returns False when nothing changed."""
        attempt = self.attempt(order_id)
        before = (self.status, self.review_reason)
        refund_grew = False
        if isinstance(report, Charged):
            changed = self._record_charge(attempt, report.amount, now)
            refund_grew = self._record_refund(attempt, report.refunded)
            changed = refund_grew or changed
        else:
            changed = self._record_not_charged(attempt, report)
        self._note_for_owner(*before, refund_grew=refund_grew, now=now)
        return changed

    def looked_at_open_payment(self, order_id: OrderId, now: datetime) -> bool:
        """The provider was asked about the open order and gave no outcome. Returns False when
        that order is no longer the open one."""
        attempt = self.open_attempt
        if attempt is None or attempt.order_id != order_id:
            return False
        attempt.checked_at = now
        return True

    def report_order_lost(self, order_id: OrderId, now: datetime) -> bool:
        """The provider does not know the open order any more: a case for a human, as anything
        the provider says that contradicts the booking. Returns False when that order is no
        longer the open one."""
        attempt = self.open_attempt
        if attempt is None or attempt.order_id != order_id:
            return False
        before = (self.status, self.review_reason)
        self._flag(f"order {order_id}: unknown to the provider")
        self._note_for_owner(*before, refund_grew=False, now=now)
        return True

    def notice_sent(self, notice: OwnerNotice) -> None:
        """The owner has the notice; one already gone (sent by a concurrent run) is fine."""
        if notice in self.unsent_notices:
            self.unsent_notices.remove(notice)

    # --- rules ---------------------------------------------------------------------------

    def _awaiting_checkout(self, order_id: OrderId) -> PaymentAttempt:
        attempt = self.attempt(order_id)
        if attempt.status is not AttemptStatus.PENDING or attempt.checkout_url is not None:
            raise BookingError(f"attempt {order_id} is not waiting for a checkout")
        return attempt

    def _record_charge(self, attempt: PaymentAttempt, amount: Money, now: datetime) -> bool:
        if attempt.status is AttemptStatus.APPROVED:
            if attempt.charged == amount:
                return False
            self._flag(
                f"order {attempt.order_id}: charge changed from {attempt.charged} to {amount}"
            )
            attempt.charged = amount
            return True
        settled_before = self.status in _SETTLED
        attempt.status = AttemptStatus.APPROVED
        attempt.charged = amount
        if amount != attempt.price:
            self._flag(f"order {attempt.order_id}: charged {amount}, expected {attempt.price}")
        elif settled_before:
            self._flag(f"order {attempt.order_id}: a second successful payment for one booking")
        elif self.status is BookingStatus.NEEDS_REVIEW:
            self._flag(f"order {attempt.order_id}: another successful payment")
        else:
            self.status = BookingStatus.PAID
            self.paid_at = now
        return True

    def _record_refund(self, attempt: PaymentAttempt, refunded: Money) -> bool:
        previous = attempt.refunded
        if previous is None and refunded.amount_minor == 0:
            return False
        if previous is not None and previous.currency is refunded.currency and refunded <= previous:
            # Totals only grow: a repeat changes nothing and a smaller one is a stale report.
            return False
        attempt.refunded = refunded
        charged = attempt.charged
        if charged is None or charged.currency is not refunded.currency or charged < refunded:
            self._flag(f"order {attempt.order_id}: refunded {refunded} of {charged}")
        elif self.status is BookingStatus.PAID and self._everything_refunded():
            self.status = BookingStatus.REFUNDED
        return True

    def _record_not_charged(self, attempt: PaymentAttempt, report: NotCharged) -> bool:
        match report.outcome:
            case Outcome.PENDING:
                return False
            case Outcome.DECLINED:
                return self._record_failure(attempt, AttemptStatus.DECLINED, BookingStatus.DECLINED)
            case Outcome.EXPIRED:
                return self._record_failure(attempt, AttemptStatus.EXPIRED, BookingStatus.EXPIRED)

    def _record_failure(
        self, attempt: PaymentAttempt, attempt_status: AttemptStatus, booking_status: BookingStatus
    ) -> bool:
        # Approval is final: a later failure for the same order is a stale report.
        if attempt.status in {attempt_status, AttemptStatus.APPROVED}:
            return False
        attempt.status = attempt_status
        if self.status is BookingStatus.AWAITING_PAYMENT and attempt is self.current_attempt:
            self.status = booking_status
        return True

    def _note_for_owner(
        self,
        status_before: BookingStatus,
        reason_before: str | None,
        *,
        refund_grew: bool,
        now: datetime,
    ) -> None:
        if self.status is BookingStatus.PAID and status_before is not BookingStatus.PAID:
            self.unsent_notices.append(OwnerNotice(NoticeKind.PAID, now))
        if refund_grew:
            # Any money going back, a part of it too, and also in the first report: a return
            # the owner did not make (a reversal by the bank) must not pass unseen.
            self.unsent_notices.append(OwnerNotice(NoticeKind.REFUNDED, now))
        if self.status is BookingStatus.NEEDS_REVIEW and self.review_reason != reason_before:
            self.unsent_notices.append(
                OwnerNotice(NoticeKind.NEEDS_REVIEW, now, self.review_reason)
            )

    def _everything_refunded(self) -> bool:
        approved = [a for a in self.attempts if a.status is AttemptStatus.APPROVED]
        return bool(approved) and all(a.refunded_in_full for a in approved)

    def _flag(self, reason: str) -> None:
        self.status = BookingStatus.NEEDS_REVIEW
        self.review_reason = (
            reason if self.review_reason is None else f"{self.review_reason}; {reason}"
        )
