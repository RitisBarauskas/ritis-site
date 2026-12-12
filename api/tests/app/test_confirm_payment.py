from __future__ import annotations

from functools import partial

import pytest

from ritis_api.adapters.memory import InMemoryBookingRepository
from ritis_api.app.confirm_payment import ConfirmPayment, NotChargedYetError, UnknownOrderError
from ritis_api.app.open_booking import OpenBooking
from ritis_api.domain.booking import Booking, BookingStatus, ProviderCase
from ritis_api.domain.money import Currency, Money
from ritis_api.ports.payments import PaymentProviderError
from tests.conftest import (
    LIFETIME,
    PRICE,
    RECHECK,
    UNCONFIRMED,
    make_confirm_payment,
    order_of,
    payment_of,
    start_command,
)
from tests.fakes import Clock, FakeProvider, RacingRepository, RecordingNotifier


@pytest.fixture
def booking(open_booking: OpenBooking) -> Booking:
    return open_booking.start(start_command())


def test_a_payment_is_recorded_and_announced_once(
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    repository: InMemoryBookingRepository,
    booking: Booking,
) -> None:
    provider.approve(order_of(booking))
    assert confirm_payment.confirm(payment_of(booking)).status is BookingStatus.PAID
    version = repository.get(booking.id).version

    assert confirm_payment.confirm(payment_of(booking)).status is BookingStatus.PAID
    assert notifier.paid == [booking.id]
    assert repository.get(booking.id).version == version, "a repeat must not write"


def test_a_partial_refund_is_not_announced_as_a_payment(
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    booking: Booking,
) -> None:
    provider.approve(order_of(booking))
    confirm_payment.confirm(payment_of(booking))

    refunded = confirm_payment.refer(payment_of(booking), ProviderCase.REFUNDED_IN_PART)

    assert refunded.status is BookingStatus.NEEDS_REVIEW
    assert (notifier.paid, notifier.review) == ([booking.id], [booking.id])


def test_every_new_problem_is_announced_for_review(
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    booking: Booking,
) -> None:
    provider.approve(order_of(booking), charged=Money(30000, Currency.EUR))
    assert confirm_payment.confirm(payment_of(booking)).status is BookingStatus.NEEDS_REVIEW

    confirm_payment.refer(payment_of(booking), ProviderCase.CHARGEBACK)
    confirm_payment.refer(payment_of(booking), ProviderCase.CHARGEBACK)

    assert notifier.paid == []
    assert notifier.review == [booking.id, booking.id]


def test_a_full_refund_made_in_the_provider_cabinet_refunds_the_booking(
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    booking: Booking,
) -> None:
    provider.approve(order_of(booking))
    confirm_payment.confirm(payment_of(booking))

    refunded = confirm_payment.refunded(payment_of(booking))

    assert refunded.status is BookingStatus.REFUNDED
    assert refunded.attempt(order_of(booking)).refunded == PRICE
    assert notifier.refunded == [booking.id]


def test_a_refund_of_a_payment_not_recorded_yet_reads_the_payment_first(
    confirm_payment: ConfirmPayment, provider: FakeProvider, booking: Booking
) -> None:
    provider.approve(order_of(booking))

    assert confirm_payment.refunded(payment_of(booking)).status is BookingStatus.REFUNDED


def test_a_refund_of_an_unpaid_order_waits_for_the_payment(
    confirm_payment: ConfirmPayment,
    repository: InMemoryBookingRepository,
    booking: Booking,
) -> None:
    with pytest.raises(NotChargedYetError):
        confirm_payment.refunded(payment_of(booking))

    assert repository.get(booking.id).status is BookingStatus.AWAITING_PAYMENT


def test_a_paid_notice_ahead_of_the_provider_s_read_is_asked_again_not_expired(
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    repository: InMemoryBookingRepository,
    clock: Clock,
    booking: Booking,
) -> None:
    # Past the checkout's lifetime the provider still shows the order unpaid; its notice says
    # it was paid. Closed as expired, the order would never be read again.
    clock.advance(LIFETIME.total_seconds())

    with pytest.raises(NotChargedYetError):
        confirm_payment.paid(payment_of(booking))
    assert repository.get(booking.id).status is BookingStatus.AWAITING_PAYMENT

    provider.approve(order_of(booking))
    assert confirm_payment.paid(payment_of(booking)).status is BookingStatus.PAID


def test_a_paid_notice_the_read_calls_failed_is_flagged_not_recorded_declined(
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    repository: InMemoryBookingRepository,
    clock: Clock,
    booking: Booking,
) -> None:
    # The first card failed and was recorded; Lava then tells of a payment its read still
    # calls failed. Answered "declined", the one message that carries the payment is gone.
    provider.decline(order_of(booking))
    confirm_payment.confirm(payment_of(booking))

    with pytest.raises(NotChargedYetError):
        confirm_payment.paid(payment_of(booking))
    waiting = repository.get(booking.id)
    assert (waiting.status, notifier.review) == (BookingStatus.AWAITING_PAYMENT, [])

    clock.advance(UNCONFIRMED.total_seconds())
    # Flagged, and still not acknowledged: Lava keeps telling, and each telling reads again.
    with pytest.raises(NotChargedYetError):
        confirm_payment.paid(payment_of(booking))
    flagged = repository.get(booking.id)
    assert flagged.status is BookingStatus.NEEDS_REVIEW
    assert flagged.review_reason == (
        f"order {order_of(booking)}: {ProviderCase.PAYMENT_UNCONFIRMED.value}"
    )
    assert notifier.review == [booking.id]

    # The owner is told once.
    with pytest.raises(NotChargedYetError):
        confirm_payment.paid(payment_of(booking))
    assert notifier.review == [booking.id]

    # The read catches up with a later telling: the payment, and the flag it alone raised goes.
    provider.approve(order_of(booking))
    paid = confirm_payment.paid(payment_of(booking))
    assert (paid.status, paid.review_reason, notifier.paid) == (
        BookingStatus.PAID,
        None,
        [booking.id],
    )


def test_an_order_told_paid_is_closed_by_its_charge_or_a_human_never_by_the_clock(
    confirm_payment: ConfirmPayment,
    notifier: RecordingNotifier,
    clock: Clock,
    booking: Booking,
) -> None:
    with pytest.raises(NotChargedYetError):
        confirm_payment.paid(payment_of(booking))
    clock.advance(LIFETIME.total_seconds())

    # The customer's page and the sweep, past the checkout's lifetime: not "expired, pay again".
    assert confirm_payment.refresh(booking.id).status is BookingStatus.AWAITING_PAYMENT
    assert confirm_payment.reconcile(booking.id).status is BookingStatus.AWAITING_PAYMENT

    # Lava stopped telling; the sweep flags what its read still does not show.
    clock.advance((UNCONFIRMED - LIFETIME).total_seconds())
    assert confirm_payment.reconcile(booking.id).status is BookingStatus.NEEDS_REVIEW
    assert notifier.review == [booking.id]


def test_the_charge_read_after_a_paid_notice_is_the_payment(
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    clock: Clock,
    booking: Booking,
) -> None:
    with pytest.raises(NotChargedYetError):
        confirm_payment.paid(payment_of(booking))
    clock.advance(LIFETIME.total_seconds())
    provider.approve(order_of(booking))

    assert confirm_payment.refresh(booking.id).status is BookingStatus.PAID
    assert (notifier.paid, notifier.review) == ([booking.id], [])


def test_a_charge_read_past_the_lag_is_the_payment_not_a_flag(
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    clock: Clock,
    open_booking: OpenBooking,
) -> None:
    # The usual timing of the sweep's second read, and of Lava's later tellings.
    for read in ("notice", "sweep"):
        booking = open_booking.start(start_command(key=f"key-of-the-{read}-read"))
        with pytest.raises(NotChargedYetError):
            confirm_payment.paid(payment_of(booking))
        clock.advance(UNCONFIRMED.total_seconds())
        provider.approve(order_of(booking))

        if read == "notice":
            settled = confirm_payment.paid(payment_of(booking))
        else:
            settled = confirm_payment.reconcile(booking.id)

        assert (settled.status, settled.review_reason) == (BookingStatus.PAID, None), read
    assert notifier.review == []


def test_an_order_told_paid_is_not_closed_by_a_read_that_says_declined(
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    repository: InMemoryBookingRepository,
    booking: Booking,
) -> None:
    with pytest.raises(NotChargedYetError):
        confirm_payment.paid(payment_of(booking))
    provider.decline(order_of(booking))

    confirm_payment.confirm(payment_of(booking))
    confirm_payment.refresh(booking.id)
    confirm_payment.reconcile(booking.id)

    stored = repository.get(booking.id)
    assert stored.status is BookingStatus.AWAITING_PAYMENT
    assert not stored.can_retry_payment, "the customer is not offered a second payment"


def test_an_order_told_paid_after_it_expired_is_read_on_by_the_page_until_its_charge_shows(
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    clock: Clock,
    booking: Booking,
) -> None:
    # Paid in the link's last seconds: the page's poll closes the order by the clock before
    # Lava's notice comes, and Lava's own read lags behind its notice.
    clock.advance(LIFETIME.total_seconds())
    assert confirm_payment.refresh(booking.id).status is BookingStatus.EXPIRED
    with pytest.raises(NotChargedYetError):
        confirm_payment.paid(payment_of(booking))
    clock.advance(RECHECK.total_seconds())

    waiting = confirm_payment.refresh(booking.id)
    assert (waiting.status, waiting.can_retry_payment, waiting.open_checkout_url) == (
        BookingStatus.AWAITING_PAYMENT,
        False,
        None,
    )

    provider.approve(order_of(booking))
    clock.advance(RECHECK.total_seconds())
    assert confirm_payment.refresh(booking.id).status is BookingStatus.PAID
    assert (notifier.paid, notifier.review) == ([booking.id], [])


def test_an_order_told_paid_is_remembered_when_it_cannot_be_read(
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    clock: Clock,
    open_booking: OpenBooking,
) -> None:
    for closed_first in (True, False):
        booking = open_booking.start(start_command(key=f"key-closed-first-{closed_first}"))
        if closed_first:
            clock.advance(LIFETIME.total_seconds())
            assert confirm_payment.refresh(booking.id).status is BookingStatus.EXPIRED
        provider.failing[order_of(booking)] = PaymentProviderError("timeout")
        with pytest.raises(PaymentProviderError):
            confirm_payment.paid(payment_of(booking))
        del provider.failing[order_of(booking)]
        clock.advance(LIFETIME.total_seconds())

        waiting = confirm_payment.refresh(booking.id)
        assert waiting.status is BookingStatus.AWAITING_PAYMENT, closed_first
        assert not waiting.can_retry_payment
        assert waiting.open_checkout_url is None

        provider.approve(order_of(booking))
        clock.advance(RECHECK.total_seconds())
        assert confirm_payment.refresh(booking.id).status is BookingStatus.PAID


@pytest.mark.parametrize("asked_by", ["sweep", "notice"])
def test_an_order_told_paid_that_cannot_be_read_is_flagged_once_after_the_lag(
    asked_by: str,
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    clock: Clock,
    booking: Booking,
) -> None:
    # The customer paid, and every read of the order fails: no one else will tell the owner.
    provider.failing[order_of(booking)] = PaymentProviderError("an answer we do not accept")
    with pytest.raises(PaymentProviderError):
        confirm_payment.paid(payment_of(booking))

    ask = (
        partial(confirm_payment.reconcile, booking.id)
        if asked_by == "sweep"
        else partial(confirm_payment.paid, payment_of(booking))
    )
    for later, flags in ((UNCONFIRMED.total_seconds() - 1, 0), (1, 1), (1, 1)):
        clock.advance(later)
        with pytest.raises(PaymentProviderError):
            ask()
        assert len(notifier.review) == flags


def test_the_page_reads_every_awaited_order(
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    clock: Clock,
    open_booking: OpenBooking,
    booking: Booking,
) -> None:
    clock.advance(LIFETIME.total_seconds())
    confirm_payment.refresh(booking.id)
    newer = open_booking.retry(booking.id)
    with pytest.raises(NotChargedYetError):
        confirm_payment.paid(payment_of(booking))
    # The older order is told paid, the newer one was paid too, and nobody told of it.
    provider.approve(order_of(newer))
    clock.advance(RECHECK.total_seconds())

    assert confirm_payment.refresh(booking.id).status is BookingStatus.PAID


def test_the_page_reads_an_older_order_told_paid_until_its_charge_shows(
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    clock: Clock,
    open_booking: OpenBooking,
    booking: Booking,
) -> None:
    clock.advance(LIFETIME.total_seconds())
    confirm_payment.refresh(booking.id)
    open_booking.retry(booking.id)
    with pytest.raises(NotChargedYetError):
        confirm_payment.paid(payment_of(booking))
    provider.approve(order_of(booking))
    clock.advance(RECHECK.total_seconds())

    assert confirm_payment.refresh(booking.id).status is BookingStatus.PAID


def test_an_expiry_decided_before_a_paid_notice_was_stored_is_not_applied_after_it(
    repository: InMemoryBookingRepository,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    clock: Clock,
    confirm_payment: ConfirmPayment,
    booking: Booking,
) -> None:
    # The page's poll reads the order unpaid past its lifetime and decides "expired"; Lava's
    # notice of the payment is stored between that read and the poll's write.
    clock.advance(LIFETIME.total_seconds())

    def notice() -> None:
        with pytest.raises(NotChargedYetError):
            confirm_payment.paid(payment_of(booking))

    racing = RacingRepository(repository, notice, race_on="save")
    poll = make_confirm_payment(racing, provider, notifier, clock)

    assert poll.refresh(booking.id).status is BookingStatus.AWAITING_PAYMENT
    assert racing.raced
    stored = repository.get(booking.id)
    assert stored.current_attempt is not None
    assert stored.current_attempt.announced_paid_at is not None
    assert (stored.status, stored.can_retry_payment) == (BookingStatus.AWAITING_PAYMENT, False)


@pytest.mark.parametrize("flagged_by", ["sweep", "notice"])
def test_a_charge_recorded_while_the_order_was_being_flagged_is_not_flagged_after_it(
    flagged_by: str,
    repository: InMemoryBookingRepository,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    clock: Clock,
    confirm_payment: ConfirmPayment,
    booking: Booking,
) -> None:
    # Past the lag, one path reads the told-paid order unpaid and decides to flag it; the
    # other, whose read already shows the charge, stores it between that read and that write.
    with pytest.raises(NotChargedYetError):
        confirm_payment.paid(payment_of(booking))
    clock.advance(UNCONFIRMED.total_seconds())

    def charge_shows() -> None:
        provider.approve(order_of(booking))
        if flagged_by == "sweep":
            confirm_payment.paid(payment_of(booking))
        else:
            confirm_payment.reconcile(booking.id)

    racing = RacingRepository(repository, charge_shows, race_on="save")
    flagging = make_confirm_payment(racing, provider, notifier, clock)

    if flagged_by == "sweep":
        flagging.reconcile(booking.id)
    else:
        with pytest.raises(NotChargedYetError):
            flagging.paid(payment_of(booking))

    assert racing.raced
    stored = repository.get(booking.id)
    assert (stored.status, stored.review_reason) == (BookingStatus.PAID, None)
    assert (notifier.paid, notifier.review) == ([booking.id], [])


def test_unknown_orders_and_orders_of_another_provider(
    confirm_payment: ConfirmPayment,
    repository: InMemoryBookingRepository,
    booking: Booking,
) -> None:
    with pytest.raises(UnknownOrderError):
        confirm_payment.confirm("00000000-0000-4000-8000-000000000000")

    stored = repository.get(booking.id)
    stored.attempts[0].provider = "another-provider"
    repository.save(stored)
    with pytest.raises(UnknownOrderError):
        confirm_payment.confirm(payment_of(booking))


def test_a_payment_survives_a_concurrent_change_of_the_booking(
    repository: InMemoryBookingRepository,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    clock: Clock,
    confirm_payment: ConfirmPayment,
    booking: Booking,
) -> None:
    # The page's poll records the payment between our read of the booking and our write.
    provider.approve(order_of(booking))
    racing = RacingRepository(
        repository, lambda: confirm_payment.refresh(booking.id), race_on="save"
    )
    ours = make_confirm_payment(racing, provider, notifier, clock)

    assert ours.confirm(payment_of(booking)).status is BookingStatus.PAID
    assert repository.get(booking.id).status is BookingStatus.PAID
    assert notifier.paid == [booking.id]


def test_a_broken_notifier_does_not_lose_the_payment(
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    repository: InMemoryBookingRepository,
    booking: Booking,
) -> None:
    provider.approve(order_of(booking))
    notifier.broken = True
    confirm_payment.confirm(payment_of(booking))
    assert repository.get(booking.id).status is BookingStatus.PAID


class TestRefresh:
    def test_rechecks_an_open_payment(
        self, confirm_payment: ConfirmPayment, provider: FakeProvider, booking: Booking
    ) -> None:
        provider.approve(order_of(booking))
        assert confirm_payment.refresh(booking.id).status is BookingStatus.PAID

    def test_asks_the_provider_at_most_once_per_interval(
        self,
        confirm_payment: ConfirmPayment,
        provider: FakeProvider,
        clock: Clock,
        booking: Booking,
    ) -> None:
        for _ in range(10):
            confirm_payment.refresh(booking.id)
        assert provider.report_calls == 1

        clock.advance(5.1)
        provider.approve(order_of(booking))
        assert confirm_payment.refresh(booking.id).status is BookingStatus.PAID
        assert provider.report_calls == 2

    def test_a_clock_set_back_does_not_lock_out_rechecks(
        self,
        confirm_payment: ConfirmPayment,
        provider: FakeProvider,
        clock: Clock,
        booking: Booking,
    ) -> None:
        confirm_payment.refresh(booking.id)
        clock.advance(-3600)
        confirm_payment.refresh(booking.id)
        assert provider.report_calls == 2

    def test_a_refresh_leaves_another_providers_order_alone(
        self,
        confirm_payment: ConfirmPayment,
        provider: FakeProvider,
        repository: InMemoryBookingRepository,
        booking: Booking,
    ) -> None:
        stored = repository.get(booking.id)
        stored.attempts[0].provider = "another-provider"
        repository.save(stored)
        provider.approve(order_of(booking))

        assert confirm_payment.refresh(booking.id).status is BookingStatus.AWAITING_PAYMENT
        assert provider.report_calls == 0

    def test_answers_during_a_provider_outage(
        self, confirm_payment: ConfirmPayment, provider: FakeProvider, booking: Booking
    ) -> None:
        provider.report_error = PaymentProviderError("down")
        assert confirm_payment.refresh(booking.id).status is BookingStatus.AWAITING_PAYMENT

    def test_leaves_a_settled_booking_alone(
        self,
        confirm_payment: ConfirmPayment,
        provider: FakeProvider,
        clock: Clock,
        booking: Booking,
    ) -> None:
        provider.approve(order_of(booking))
        confirm_payment.refresh(booking.id)
        clock.advance(60)
        calls = provider.report_calls
        confirm_payment.refresh(booking.id)
        assert provider.report_calls == calls
