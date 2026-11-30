"""The periodic run: payments nobody told us about, then the notices left behind, in a budget."""

from __future__ import annotations

from datetime import datetime

import pytest

from ritis_api.adapters.memory import InMemoryBookingRepository
from ritis_api.app.confirm_payment import ConfirmPayment
from ritis_api.app.open_booking import OpenBooking
from ritis_api.app.sweep import Sweep
from ritis_api.domain.booking import Booking, BookingStatus, NoticeKind, OwnerNotice
from ritis_api.domain.identifiers import BookingId, OrderId
from ritis_api.domain.payment import PaymentReport
from ritis_api.ports.payments import PaymentProviderError
from ritis_api.ports.storage import ConcurrentModificationError
from tests.conftest import (
    SETTINGS,
    make_confirm_payment,
    make_open_booking,
    make_sweep,
    order_of,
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
    clock.advance(SETTINGS.lifetime_seconds + 1)

    assert sweep.run() is True

    stored = repository.get(booking.id)
    assert stored.status is BookingStatus.PAID
    assert stored.discard_after is None, "money was taken: the booking is kept"
    assert notifier.paid == [booking.id]


def test_a_checkout_that_lapsed_unpaid_is_closed(
    open_booking: OpenBooking,
    provider: FakeProvider,
    repository: InMemoryBookingRepository,
    clock: Clock,
    sweep: Sweep,
) -> None:
    booking = open_booking.start(start_command())
    provider.expire(order_of(booking))
    clock.advance(SETTINGS.lifetime_seconds + 1)

    sweep.run()

    stored = repository.get(booking.id)
    assert stored.status is BookingStatus.EXPIRED
    assert stored.payment_open_as_of is None, "settled: later runs leave it alone"


def test_a_checkout_within_its_lifetime_is_left_to_its_notice(
    open_booking: OpenBooking, provider: FakeProvider, clock: Clock, sweep: Sweep
) -> None:
    booking = open_booking.start(start_command())
    provider.approve(order_of(booking))
    clock.advance(SETTINGS.lifetime_seconds - 60)

    assert sweep.run() is True

    assert provider.report_calls == 0


def test_a_provider_out_of_reach_fails_the_run(
    open_booking: OpenBooking, provider: FakeProvider, clock: Clock, sweep: Sweep
) -> None:
    open_booking.start(start_command())
    clock.advance(SETTINGS.lifetime_seconds + 1)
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
    confirm_payment.confirm(order_of(booking))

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
        confirm_payment.confirm(order_of(booking))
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
    confirm.confirm(order_of(booking))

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
        confirm.confirm(order_of(booking))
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

    def report(self, order_id: OrderId) -> PaymentReport:
        self._clock.advance(15)
        return super().report(order_id)


def test_payments_past_the_budget_are_read_by_the_next_run(
    repository: InMemoryBookingRepository, notifier: RecordingNotifier, clock: Clock
) -> None:
    provider = SlowProvider(clock)
    confirm = make_confirm_payment(repository, provider, notifier, clock)
    open_booking = make_open_booking(repository, provider, clock, confirm)
    for n in range(1, 4):
        booking = open_booking.start(start_command(key=f"key-000000000000000{n}"))
        provider.approve(order_of(booking))
    clock.advance(SETTINGS.lifetime_seconds + 1)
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


def test_orders_the_provider_keeps_open_go_to_the_back_of_the_queue(
    open_booking: OpenBooking,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    repository: InMemoryBookingRepository,
    clock: Clock,
    sweep: Sweep,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Two checkouts the provider still calls open long after their lifetime, a batch of two,
    # and behind them a payment nobody told us about.
    monkeypatch.setattr(Sweep, "BATCH", 2)
    first, second, paid = opened(open_booking, clock, 3)
    provider.approve(order_of(paid))
    clock.advance(SETTINGS.lifetime_seconds + 1)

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
    provider.failing[order_of(odd)] = PaymentProviderError("unknown Flitt order_status 'held'")
    provider.approve(order_of(paid))
    provider.approve(order_of(earlier))
    notifier.broken = True
    confirm_payment.confirm(order_of(earlier))  # its notice waits for the messenger
    notifier.broken = False
    clock.advance(SETTINGS.lifetime_seconds + 1)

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
    confirm_payment.confirm(order_of(waiting[0]))
    notifier.broken = False
    clock.advance(SETTINGS.lifetime_seconds + 1)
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
    clock.advance(SETTINGS.lifetime_seconds + 1)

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
    clock.advance(SETTINGS.lifetime_seconds + 1)
    confirm = make_confirm_payment(repository, provider, notifier, clock)

    assert make_sweep(repository, confirm, notifier, clock).run() is True

    assert provider.report_calls == 0
    assert repository.get(booking.id).payment_open_as_of == clock()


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
    clock.advance(SETTINGS.lifetime_seconds + 1)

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
    clock.advance(SETTINGS.lifetime_seconds + 1)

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
    confirm_payment.confirm(order_of(booking))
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
    clock.advance(SETTINGS.lifetime_seconds + 1)

    make_sweep(repository, confirm, RecordingNotifier(), clock).run()

    assert "out of time" in caplog.text
