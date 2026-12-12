"""A paid booking of one of the site's formats: the aggregate that owns its payment attempts.

The provider is the source of truth about money. The booking records what it reports and,
when the report contradicts the booking (another amount, another currency, a second payment,
a refund above the charge), flags it for a human instead of guessing. A flag is never cleared
automatically, with one exception: a booking flagged only because the provider told of a
payment its read did not show is settled by that payment's charge, when no other was taken.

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
    TRANSFER,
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
    """The language the customer booked in: the offer they read, the currencies the price may
    be in, the checkout's language and the way back to the booking page follow it. A consumer
    may rely on the offer in this language (offer, 1.4).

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
# Closed on the provider's read or by the clock, without a payment.
_UNPAID = frozenset({BookingStatus.DECLINED, BookingStatus.EXPIRED})
_UNPAID_ATTEMPT = frozenset({AttemptStatus.DECLINED, AttemptStatus.EXPIRED})
# Published: the privacy policy keeps the form of a booking never paid for this long.
UNPAID_RETENTION = timedelta(days=30)
# Published: how long a bank transfer is given to arrive, in the offer (6.2) and the Georgian
# dialog and FAQ; the booking page names the moment. Well inside the retention, so a transfer
# arriving at the last moment is still recorded before its booking is deleted. Change the
# texts with it.
TRANSFER_WINDOW = timedelta(days=14)


class ProviderCase(StrEnum):
    """What a provider tells of an order that only a human can settle; the value is the reason
    the booking is flagged with.

    The values are stored in flags, and a case already flagged is known by its value: rewording
    one is a data migration.
    """

    CHARGEBACK = "the customer's bank disputes the charge (chargeback)"
    # Told of a payment that reading the order still does not show.
    PAYMENT_UNCONFIRMED = "told paid, but reading the order does not show it"
    # A provider that keeps no running total of refunds: what went back in all is summed by hand.
    REFUNDED_IN_PART = "a part of the charge was refunded"


class NoticeKind(StrEnum):
    PAID = "paid"
    REFUNDED = "refunded"
    NEEDS_REVIEW = "needs_review"
    # A booking to be paid by bank transfer: the owner watches the account for it.
    AWAITING_TRANSFER = "awaiting_transfer"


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
    # Where a card payment's receipt goes; bookings made before it was asked for have none.
    email: str | None = None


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
        """The attempt whose checkout is open, if any; whether the customer is to pay through it,
        open_checkout_url says."""
        attempt = self.current_attempt
        if self.status is BookingStatus.AWAITING_PAYMENT and attempt and attempt.is_open:
            return attempt
        return None

    @property
    def open_checkout_url(self) -> str | None:
        """Where the customer is to pay, if a checkout is open and no payment is awaited."""
        attempt = self.open_attempt
        return attempt.checkout_url if attempt and not self.told_paid_unconfirmed else None

    @property
    def told_paid_unconfirmed(self) -> bool:
        """The provider told one of the orders was paid, and its charge has not shown yet: the
        money may have moved, so the customer is given nothing to pay, old or new."""
        return any(a.told_paid_unconfirmed for a in self.attempts)

    @property
    def awaited_attempts(self) -> list[PaymentAttempt]:
        """The orders whose outcome is still to be read from their provider, the longest unseen
        first: the open one, and any the provider told was paid whose charge has not shown,
        whatever became of the booking since. Until that charge shows or a human looks, the
        money may have moved."""
        open_attempt = self.open_attempt
        awaited = [a for a in self.attempts if a is open_attempt or a.told_paid_unconfirmed]
        return sorted(awaited, key=_last_seen)

    @property
    def awaited_attempt(self) -> PaymentAttempt | None:
        """The awaited order unseen longest."""
        return next(iter(self.awaited_attempts), None)

    @property
    def payment_open_as_of(self) -> datetime | None:
        """The last time awaited_attempt was known to be unsettled: when it began, then each
        time the provider was asked and gave no outcome. None when no order is awaited. The
        sweep's queue; stored under this name."""
        attempt = self.awaited_attempt
        return None if attempt is None else _last_seen(attempt)

    @property
    def can_retry_payment(self) -> bool:
        attempt = self.current_attempt
        return (
            self.status in _RETRYABLE
            and not self.told_paid_unconfirmed
            and (attempt is None or attempt.status is not AttemptStatus.PENDING)
        )

    @property
    def discard_after(self) -> datetime | None:
        """When a booking no money ever moved for is to be deleted; None while it must be kept.

        Counted from the latest try to pay, so a checkout opened late is never outlived by its
        booking. Once money moved, charged or refunded, records and disputes need the booking:
        it is kept, flagged for a human or not. So is one the provider told was paid: until the
        charge shows or a human looks, the money may have moved.
        """
        if any(
            a.charged is not None or a.refunded is not None or a.announced_paid_at is not None
            for a in self.attempts
        ):
            return None
        latest = self.current_attempt.created_at if self.current_attempt else self.created_at
        return latest + UNPAID_RETENTION

    def attempt_with_payment_id(self, payment_id: str) -> PaymentAttempt | None:
        """The attempt the provider knows by `payment_id`, if it is this booking's."""
        for attempt in self.attempts:
            if attempt.provider_payment_id == payment_id:
                return attempt
        return None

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

    def expect_transfer(self, order_id: OrderId, now: datetime) -> PaymentAttempt:
        """The booking is to be paid by bank transfer to the owner's account: no checkout, one
        try for good, given TRANSFER_WINDOW; the owner is told to watch for it."""
        attempt = self.start_attempt(order_id, TRANSFER, now)
        attempt.expires_at = now + TRANSFER_WINDOW
        self.unsent_notices.append(OwnerNotice(NoticeKind.AWAITING_TRANSFER, now))
        return attempt

    def attach_checkout(
        self, order_id: OrderId, checkout_url: str, provider_payment_id: str, lifetime: timedelta
    ) -> None:
        """The provider's checkout for the attempt, open for `lifetime` from the attempt's
        start: counted from before the provider was asked, it never outlasts the provider's."""
        attempt = self._awaiting_checkout(order_id)
        attempt.checkout_url = checkout_url
        attempt.provider_payment_id = provider_payment_id
        attempt.expires_at = attempt.created_at + lifetime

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

    def looked_at_payment(self, order_id: OrderId, now: datetime) -> bool:
        """The provider was asked about an awaited order and gave no outcome. Returns False
        when that order is no longer awaited."""
        attempt = self._awaited_order(order_id)
        if attempt is None:
            return False
        attempt.checked_at = now
        return True

    def payment_announced(self, order_id: OrderId, now: datetime) -> bool:
        """The provider told the order was paid, and reading the order does not show it yet, or
        fails. An order already closed unpaid is awaited again, and its booking with it: the same as
        if the telling had come first. Returns False when that is already known, or the charge
        is already recorded."""
        attempt = self.attempt(order_id)
        if attempt.announced_paid_at is not None or attempt.status is AttemptStatus.APPROVED:
            return False
        attempt.announced_paid_at = now
        if attempt.status in _UNPAID_ATTEMPT:
            attempt.status = AttemptStatus.PENDING
        if self.status in _UNPAID:
            self.status = BookingStatus.AWAITING_PAYMENT
        return True

    def payment_unconfirmed(self, order_id: OrderId, now: datetime, after: timedelta) -> bool:
        """The provider was asked about an order it told was paid, `after` or longer since that
        telling, and the charge did not show: a case for a human, flagged once; the order is
        looked at, so the sweep takes the others first. Decided on the booking as it stands, so
        a retry after someone else's change decides again: returns False when the order is not
        told paid any more (its charge recorded, or a human cleared it) or not for that long."""
        attempt = self.attempt(order_id)
        announced = attempt.announced_paid_at
        if announced is None or not attempt.told_paid_unconfirmed or now - announced < after:
            return False
        attempt.checked_at = now
        self.report_case(order_id, ProviderCase.PAYMENT_UNCONFIRMED, now)
        return True

    def report_order_lost(self, order_id: OrderId, now: datetime) -> bool:
        """The provider does not know an awaited order any more: a case for a human, as
        anything the provider says that contradicts the booking. Flagged once; the order is
        looked at, so the sweep takes the others first. Returns False when that order is no
        longer awaited."""
        attempt = self._awaited_order(order_id)
        if attempt is None:
            return False
        attempt.checked_at = now
        reason = f"order {order_id}: unknown to the provider"
        if not self._flagged_with(reason):
            before = (self.status, self.review_reason)
            self._flag(reason)
            self._note_for_owner(*before, refund_grew=False, now=now)
        return True

    def report_case(
        self, order_id: OrderId, case: ProviderCase, now: datetime, case_id: str | None = None
    ) -> bool:
        """The provider tells of something on the order only a human can settle. Returns False
        when that case of that order is already flagged."""
        self.attempt(order_id)  # an order of this booking only
        reason = _case_reason(order_id, case, case_id)
        if self._flagged_with(reason):
            return False
        before = (self.status, self.review_reason)
        self._flag(reason)
        self._note_for_owner(*before, refund_grew=False, now=now)
        return True

    def notice_sent(self, notice: OwnerNotice) -> None:
        """The owner has the notice; one already gone (sent by a concurrent run) is fine."""
        if notice in self.unsent_notices:
            self.unsent_notices.remove(notice)

    # --- rules ---------------------------------------------------------------------------

    def _awaiting_checkout(self, order_id: OrderId) -> PaymentAttempt:
        attempt = self.attempt(order_id)
        waiting = attempt.status is AttemptStatus.PENDING and attempt.checkout_url is None
        if not waiting or attempt.by_transfer:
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
            paid_elsewhere = any(a.charged is not None for a in self.attempts if a is not attempt)
            unconfirmed = _case_reason(attempt.order_id, ProviderCase.PAYMENT_UNCONFIRMED)
            if self.review_reason == unconfirmed and not paid_elsewhere:
                # The one doubt was whether this very payment happened: its charge settles it.
                self.status, self.review_reason, self.paid_at = BookingStatus.PAID, None, now
            else:
                told = attempt.announced_paid_at is not None and not paid_elsewhere
                what = "the payment told of arrived" if told else "another successful payment"
                self._flag(f"order {attempt.order_id}: {what}")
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
        # Approval is final: a later failure for the same order is a stale report. So is the
        # provider's word that the order was paid: its own read may lag behind it, and only the
        # charge or a human closes such an order, never the clock or a failed read.
        told_paid = attempt.announced_paid_at is not None
        if told_paid or attempt.status in {attempt_status, AttemptStatus.APPROVED}:
            return False
        attempt.status = attempt_status
        # While another order is told paid, the booking awaits that one's charge.
        awaits_only_this = attempt is self.current_attempt and not self.told_paid_unconfirmed
        if self.status is BookingStatus.AWAITING_PAYMENT and awaits_only_this:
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

    def _flagged_with(self, reason: str) -> bool:
        return self.review_reason is not None and reason in self.review_reason.split("; ")

    def _awaited_order(self, order_id: OrderId) -> PaymentAttempt | None:
        return next((a for a in self.awaited_attempts if a.order_id == order_id), None)


def _last_seen(attempt: PaymentAttempt) -> datetime:
    return attempt.checked_at or attempt.created_at


def _case_reason(order_id: OrderId, case: ProviderCase, case_id: str | None = None) -> str:
    return f"order {order_id}: {case.value}" + (f" ({case_id})" if case_id else "")
