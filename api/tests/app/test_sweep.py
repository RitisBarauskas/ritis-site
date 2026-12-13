"""The periodic run: payments nobody told us about, then the notices left behind, in a budget."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from ritis_api.adapters.memory import InMemoryBookingRepository
from ritis_api.app.confirm_payment import ConfirmPayment, NotChargedYetError
from ritis_api.app.open_booking import OpenBooking
from ritis_api.app.sweep import Sweep
from ritis_api.domain.booking import Booking, BookingStatus, Language, NoticeKind, OwnerNotice
from ritis_api.domain.identifiers import BookingId
from ritis_api.domain.payment import PaymentAttempt, PaymentReport
from ritis_api.ports.payments import PaymentProviderError
from ritis_api.ports.storage import ConcurrentModificationError
from tests.conftest import (
    CATALOG_WITH_LARI,
    LIFETIME,
    RECHECK_AFTER,
    UNCONFIRMED,
    make_confirm_payment,
    make_open_booking,
    make_sweep,
    order_of,
    payment_of,
    start_command,
)
from tests.fakes import Clock, FakeProvider, MarkingFails, RacingRepository, RecordingNotifier


def test_a_payment_nobody_told_us_about_is_found_and_announced(
    open_booking: OpenBooking,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    repository: InMemoryBookingRepository,
    clock: Clock,
    sweep: Sweep,
) -> None:
    booking = open_booking.start(start_command())
    provider.approve(order_of(booking))  # paid; the notification never came, nobody polled
    clock.advance(LIFETIME.total_seconds() + 1)

    assert sweep.run() is True

    stored = repository.get(booking.id)
    assert stored.status is BookingStatus.PAID
    assert stored.discard_after is None, "money was taken: the booking is kept"
    assert notifier.paid == [booking.id]


def test_a_checkout_that_lapsed_unpaid_is_closed(
    open_booking: OpenBooking,
    repository: InMemoryBookingRepository,
    clock: Clock,
    sweep: Sweep,
) -> None:
    # The provider still has it open, as Lava keeps every invoice: past its lifetime it is the
    # booking's to close.
    booking = open_booking.start(start_command())
    clock.advance(LIFETIME.total_seconds() + 1)

    sweep.run()

    stored = repository.get(booking.id)
    assert stored.status is BookingStatus.EXPIRED
    assert stored.payment_open_as_of is None, "settled: later runs leave it alone"


def test_an_open_payment_seen_lately_is_left_to_its_notice(
    open_booking: OpenBooking, provider: FakeProvider, clock: Clock, sweep: Sweep
) -> None:
    booking = open_booking.start(start_command())
    provider.approve(order_of(booking))
    clock.advance(RECHECK_AFTER.total_seconds() - 60)

    assert sweep.run() is True

    assert provider.report_calls == 0


def test_a_provider_out_of_reach_fails_the_run(
    open_booking: OpenBooking, provider: FakeProvider, clock: Clock, sweep: Sweep
) -> None:
    open_booking.start(start_command())
    clock.advance(LIFETIME.total_seconds() + 1)
    provider.report_error = PaymentProviderError("down")

    assert sweep.run() is False


def test_a_notice_waits_out_a_down_messenger_and_a_later_run_delivers_it(
    open_booking: OpenBooking,
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    repository: InMemoryBookingRepository,
    sweep: Sweep,
) -> None:
    booking = open_booking.start(start_command())
    provider.approve(order_of(booking))
    notifier.broken = True
    confirm_payment.confirm(payment_of(booking))

    assert repository.get(booking.id).status is BookingStatus.PAID, "the money is not lost"
    assert sweep.run() is False, "still down: the booking keeps its notice"
    notifier.broken = False
    assert sweep.run() is True

    assert notifier.paid == [booking.id]
    assert repository.get(booking.id).unsent_notices == []


def test_a_messenger_that_refuses_is_asked_once_per_run(
    open_booking: OpenBooking,
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    sweep: Sweep,
) -> None:
    notifier.broken = True
    for n in range(1, 4):
        booking = open_booking.start(start_command(key=f"key-000000000000000{n}"))
        provider.approve(order_of(booking))
        confirm_payment.confirm(payment_of(booking))
    tries_before = notifier.tries

    # Asking it again for each of the rest would only stretch the run.
    assert sweep.run() is False
    assert notifier.tries - tries_before == 1


def test_a_store_that_does_not_take_the_mark_fails_the_run(
    provider: FakeProvider, notifier: RecordingNotifier, clock: Clock
) -> None:
    repository = MarkingFails()
    confirm = make_confirm_payment(repository, provider, notifier, clock)
    booking = make_open_booking(repository, provider, clock, confirm).start(start_command())
    provider.approve(order_of(booking))
    confirm.confirm(payment_of(booking))

    # The messenger took it, the store kept it unsent: a run that says "finished" here would
    # send it again every ten minutes while the alert stays silent.
    assert make_sweep(repository, confirm, notifier, clock).run() is False


class SlowNotifier(RecordingNotifier):
    """A messenger that answers, slowly: each message takes 15 s of the run's clock."""

    def __init__(self, clock: Clock) -> None:
        super().__init__()
        self._clock = clock

    def send(self, notice: OwnerNotice, booking: Booking) -> None:
        self._clock.advance(15)
        super().send(notice, booking)


def test_a_run_past_its_budget_leaves_the_rest_for_the_next(
    open_booking: OpenBooking,
    provider: FakeProvider,
    repository: InMemoryBookingRepository,
    clock: Clock,
) -> None:
    down = RecordingNotifier()
    down.broken = True
    confirm = make_confirm_payment(repository, provider, down, clock)
    for n in range(1, 4):
        booking = open_booking.start(start_command(key=f"key-000000000000000{n}"))
        provider.approve(order_of(booking))
        confirm.confirm(payment_of(booking))
    slow = SlowNotifier(clock)
    sweep = make_sweep(repository, confirm, slow, clock)

    assert sweep.run() is True, "out of time is not a failure"
    assert len(slow.paid) == 2  # each started before 20 s had passed; the third would not
    assert len(repository.with_unsent_notices(10)) == 1
    assert sweep.run() is True
    assert repository.with_unsent_notices(10) == []


class SlowProvider(FakeProvider):
    """A provider that answers, slowly: each read takes 15 s of the run's clock."""

    def __init__(self, clock: Clock) -> None:
        super().__init__()
        self._clock = clock

    def report(self, attempt: PaymentAttempt) -> PaymentReport:
        self._clock.advance(15)
        return super().report(attempt)


def test_payments_past_the_budget_are_read_by_the_next_run(
    repository: InMemoryBookingRepository, notifier: RecordingNotifier, clock: Clock
) -> None:
    provider = SlowProvider(clock)
    confirm = make_confirm_payment(repository, provider, notifier, clock)
    open_booking = make_open_booking(repository, provider, clock, confirm)
    for n in range(1, 4):
        booking = open_booking.start(start_command(key=f"key-000000000000000{n}"))
        provider.approve(order_of(booking))
    clock.advance(LIFETIME.total_seconds() + 1)
    sweep = make_sweep(repository, confirm, notifier, clock)

    assert sweep.run() is True, "out of time is not a failure"
    # Payments have the first 10 s: a read started then takes 15, so one read a run.
    assert len(notifier.paid) == 1
    assert sweep.run() is True
    assert sweep.run() is True
    assert len(notifier.paid) == 3


def opened(open_booking: OpenBooking, clock: Clock, count: int) -> list[Booking]:
    """`count` bookings with a checkout each, a second apart, the first the oldest."""
    found = []
    for n in range(1, count + 1):
        found.append(open_booking.start(start_command(key=f"key-{n:016d}")))
        clock.advance(1)
    return found


def test_orders_the_provider_cannot_answer_for_go_to_the_back_of_the_queue(
    open_booking: OpenBooking,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    repository: InMemoryBookingRepository,
    clock: Clock,
    sweep: Sweep,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Two checkouts the provider cannot answer for, a batch of two, and behind them a payment
    # nobody told us about.
    monkeypatch.setattr(Sweep, "BATCH", 2)
    first, second, paid = opened(open_booking, clock, 3)
    for unanswered in (first, second):
        provider.failing[order_of(unanswered)] = PaymentProviderError("no usable reply")
    provider.approve(order_of(paid))
    clock.advance(LIFETIME.total_seconds() + 1)

    sweep.run()
    clock.advance(60)
    sweep.run()

    assert repository.get(paid.id).status is BookingStatus.PAID
    assert notifier.paid == [paid.id]
    for still_open in (first, second):
        assert repository.get(still_open.id).status is BookingStatus.AWAITING_PAYMENT


def test_one_order_the_provider_cannot_answer_for_does_not_stop_the_run(
    open_booking: OpenBooking,
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    repository: InMemoryBookingRepository,
    clock: Clock,
    sweep: Sweep,
) -> None:
    odd, paid, earlier = opened(open_booking, clock, 3)
    provider.failing[order_of(odd)] = PaymentProviderError("unknown Lava invoice status 'HELD'")
    provider.approve(order_of(paid))
    provider.approve(order_of(earlier))
    notifier.broken = True
    confirm_payment.confirm(payment_of(earlier))  # its notice waits for the messenger
    notifier.broken = False
    clock.advance(LIFETIME.total_seconds() + 1)

    finished = sweep.run()

    assert finished is False, "the odd order is still a failure the owner must hear of"
    assert repository.get(odd.id).payment_open_as_of == clock(), "to the back of the queue"
    assert repository.get(paid.id).status is BookingStatus.PAID
    assert sorted(notifier.paid) == sorted([paid.id, earlier.id])


def test_a_provider_that_is_down_is_asked_a_few_times_and_notices_still_go_out(
    open_booking: OpenBooking,
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    clock: Clock,
    sweep: Sweep,
) -> None:
    waiting = opened(open_booking, clock, 5)
    provider.approve(order_of(waiting[0]))
    notifier.broken = True
    confirm_payment.confirm(payment_of(waiting[0]))
    notifier.broken = False
    clock.advance(LIFETIME.total_seconds() + 1)
    provider.report_error = PaymentProviderError("timeout")
    calls_before = provider.report_calls

    assert sweep.run() is False

    assert provider.report_calls - calls_before == Sweep.PROVIDER_DOWN_AFTER
    assert notifier.paid == [waiting[0].id], "the messenger is up: its notice went out"


def test_an_order_the_provider_lost_goes_to_a_human(
    open_booking: OpenBooking,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    repository: InMemoryBookingRepository,
    clock: Clock,
    sweep: Sweep,
) -> None:
    booking = open_booking.start(start_command())
    provider.lose(order_of(booking))
    clock.advance(LIFETIME.total_seconds() + 1)

    assert sweep.run() is True

    stored = repository.get(booking.id)
    assert stored.status is BookingStatus.NEEDS_REVIEW
    assert notifier.review == [booking.id]
    assert stored.discard_after is not None, "no money moved: the 30 days still apply"


def test_an_order_of_another_provider_is_only_put_back_in_the_queue(
    repository: InMemoryBookingRepository,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    clock: Clock,
) -> None:
    # Made through the test merchant before going live, say: never read with the live key.
    other = OtherProvider()
    confirm_other = make_confirm_payment(repository, other, notifier, clock)
    booking = make_open_booking(repository, other, clock, confirm_other).start(start_command())
    clock.advance(LIFETIME.total_seconds() + 1)
    confirm = make_confirm_payment(repository, provider, notifier, clock)

    assert make_sweep(repository, confirm, notifier, clock).run() is True

    assert provider.report_calls == 0
    assert repository.get(booking.id).payment_open_as_of == clock()


def test_an_order_of_another_provider_told_paid_is_flagged_without_being_read(
    repository: InMemoryBookingRepository,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    clock: Clock,
) -> None:
    # Told paid before the provider was changed: no one reads it now, and only a human can.
    other = OtherProvider()
    confirm_other = make_confirm_payment(repository, other, notifier, clock)
    booking = make_open_booking(repository, other, clock, confirm_other).start(start_command())
    with pytest.raises(NotChargedYetError):
        confirm_other.paid(payment_of(booking))
    confirm = make_confirm_payment(repository, provider, notifier, clock)

    clock.advance(UNCONFIRMED.total_seconds())
    confirm.reconcile(booking.id)
    confirm.reconcile(booking.id)

    assert provider.report_calls == 0
    assert len(notifier.review) == 1


class OtherProvider(FakeProvider):
    name = "other"


def test_a_booking_that_keeps_changing_is_left_for_the_next_run(
    provider: FakeProvider, notifier: RecordingNotifier, clock: Clock
) -> None:
    repository = BusyFor()
    confirm = make_confirm_payment(repository, provider, notifier, clock)
    open_booking = make_open_booking(repository, provider, clock, confirm)
    busy, paid = opened(open_booking, clock, 2)
    repository.busy = busy.id
    provider.approve(order_of(paid))
    clock.advance(LIFETIME.total_seconds() + 1)

    assert make_sweep(repository, confirm, notifier, clock).run() is True

    assert repository.get(paid.id).status is BookingStatus.PAID


class BusyFor(InMemoryBookingRepository):
    """A store where one booking is changed by others before every save of ours."""

    busy: BookingId | None = None

    def save(self, booking: Booking) -> None:
        if booking.id == self.busy:
            raise ConcurrentModificationError(booking.id)
        super().save(booking)


def test_a_booking_the_retention_deleted_meanwhile_is_skipped(
    provider: FakeProvider, notifier: RecordingNotifier, clock: Clock
) -> None:
    repository = DeletesTheFirstFound()
    confirm = make_confirm_payment(repository, provider, notifier, clock)
    _, paid = opened(make_open_booking(repository, provider, clock, confirm), clock, 2)
    provider.approve(order_of(paid))
    clock.advance(LIFETIME.total_seconds() + 1)

    assert make_sweep(repository, confirm, notifier, clock).run() is True

    assert repository.get(paid.id).status is BookingStatus.PAID


class DeletesTheFirstFound(InMemoryBookingRepository):
    """The retention deletes the oldest open booking right after the sweep found it."""

    def with_open_payments_older_than(self, cutoff: datetime, limit: int) -> list[Booking]:
        found = super().with_open_payments_older_than(cutoff, limit)
        if found:
            self._bookings.pop(found[0].id)
        return found


def test_a_notice_recorded_meanwhile_by_another_path_is_no_failure(
    open_booking: OpenBooking,
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    repository: InMemoryBookingRepository,
    clock: Clock,
) -> None:
    booking = open_booking.start(start_command())
    provider.approve(order_of(booking))
    notifier.broken = True
    confirm_payment.confirm(payment_of(booking))
    notifier.broken = False

    def refund_notice_arrives() -> None:
        other = repository.get(booking.id)
        other.unsent_notices.append(OwnerNotice(NoticeKind.REFUNDED, clock()))
        repository.save(other)

    racing = RacingRepository(repository, refund_notice_arrives, race_on="save")
    confirm = make_confirm_payment(racing, provider, notifier, clock)

    assert make_sweep(racing, confirm, notifier, clock).run() is True
    assert notifier.paid == [booking.id]


def test_a_run_out_of_time_says_so(
    repository: InMemoryBookingRepository,
    clock: Clock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    slow = SlowProvider(clock)
    confirm = make_confirm_payment(repository, slow, RecordingNotifier(), clock)
    opened(make_open_booking(repository, slow, clock, confirm), clock, 2)
    clock.advance(LIFETIME.total_seconds() + 1)

    make_sweep(repository, confirm, RecordingNotifier(), clock).run()

    assert "out of time" in caplog.text


def test_a_checkout_still_taking_payments_is_read_again_only_as_long_later(
    open_booking: OpenBooking,
    provider: FakeProvider,
    repository: InMemoryBookingRepository,
    clock: Clock,
    sweep: Sweep,
) -> None:
    # Lava's link in roubles takes payments 24 hours: the sweep reads it meanwhile, and a run
    # finding it open puts it behind the others rather than reading it again next time.
    provider.lifetime = timedelta(hours=24)
    booking = open_booking.start(start_command())
    clock.advance(RECHECK_AFTER.total_seconds() + 1)

    sweep.run()
    sweep.run()

    assert provider.report_calls == 1
    assert repository.get(booking.id).status is BookingStatus.AWAITING_PAYMENT

    clock.advance(RECHECK_AFTER.total_seconds() + 1)
    sweep.run()

    assert provider.report_calls == 2


def test_a_booking_paid_by_transfer_is_never_read_from_a_provider(
    repository: InMemoryBookingRepository,
    provider: FakeProvider,
    clock: Clock,
    confirm_payment: ConfirmPayment,
    sweep: Sweep,
) -> None:
    open_booking = make_open_booking(
        repository, provider, clock, confirm_payment, catalog=CATALOG_WITH_LARI
    )
    booking = open_booking.start(start_command(language=Language.KA, email=None))
    version = repository.get(booking.id).version
    clock.advance(RECHECK_AFTER.total_seconds() * 24)

    assert sweep.run() is True

    # Not taken at all: neither read nor marked as looked at.
    stored = repository.get(booking.id)
    assert provider.report_calls == 0
    assert (stored.status, stored.payment_open_as_of) == (BookingStatus.AWAITING_PAYMENT, None)
    assert stored.version == version


def test_a_payment_told_of_and_flagged_is_read_on_until_its_charge_shows(
    open_booking: OpenBooking,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    repository: InMemoryBookingRepository,
    clock: Clock,
    confirm_payment: ConfirmPayment,
    sweep: Sweep,
) -> None:
    # Lava told of the payment, its read did not agree, and Lava stopped telling. The flag must
    # not end the order: the booking of a customer Lava charged would wait for the retention.
    booking = open_booking.start(start_command())
    with pytest.raises(NotChargedYetError):
        confirm_payment.paid(payment_of(booking))
    clock.advance(UNCONFIRMED.total_seconds())

    sweep.run()
    flagged = repository.get(booking.id)
    assert flagged.status is BookingStatus.NEEDS_REVIEW
    assert flagged.discard_after is None, "the money may have moved"
    assert notifier.review == [booking.id]

    # Still unpaid at the next read: looked at again, the owner not told twice.
    clock.advance(RECHECK_AFTER.total_seconds() + 1)
    sweep.run()
    assert repository.get(booking.id).payment_open_as_of == clock()
    assert notifier.review == [booking.id]

    provider.approve(order_of(booking))
    clock.advance(RECHECK_AFTER.total_seconds() + 1)
    sweep.run()

    stored = repository.get(booking.id)
    assert (stored.status, stored.review_reason) == (BookingStatus.PAID, None)
    assert stored.payment_open_as_of is None, "settled: later runs leave it alone"
    assert notifier.paid == [booking.id]
