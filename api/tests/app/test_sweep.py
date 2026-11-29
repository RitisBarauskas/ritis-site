"""The periodic run: payments nobody told us about, then the notices left behind, in a budget."""

from __future__ import annotations

from ritis_api.adapters.memory import InMemoryBookingRepository
from ritis_api.app.confirm_payment import ConfirmPayment
from ritis_api.app.open_booking import OpenBooking
from ritis_api.app.sweep import Sweep
from ritis_api.domain.booking import Booking, BookingStatus, OwnerNotice
from ritis_api.domain.identifiers import OrderId
from ritis_api.domain.payment import PaymentReport
from ritis_api.ports.payments import PaymentProviderError
from tests.conftest import (
    SETTINGS,
    make_confirm_payment,
    make_open_booking,
    make_sweep,
    order_of,
    start_command,
)
from tests.fakes import Clock, FakeProvider, MarkingFails, RecordingNotifier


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
    assert stored.payment_open_since is None, "settled: later runs leave it alone"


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
    assert len(notifier.paid) == 2  # each read started before 20 s had passed; the third not
    assert sweep.run() is True
    assert len(notifier.paid) == 3
