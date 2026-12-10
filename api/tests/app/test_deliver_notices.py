"""Owner notices: delivered right after the change, kept when the messenger is down, swept later."""

from __future__ import annotations

from ritis_api.adapters.memory import InMemoryBookingRepository
from ritis_api.app.confirm_payment import ConfirmPayment
from ritis_api.app.deliver_notices import DeliverNotices
from ritis_api.app.open_booking import OpenBooking
from ritis_api.domain.booking import Booking, BookingStatus, NoticeKind, OwnerNotice
from tests.conftest import (
    make_confirm_payment,
    make_open_booking,
    order_of,
    payment_of,
    start_command,
)
from tests.fakes import Clock, FakeProvider, MarkingFails, RacingRepository, RecordingNotifier


def test_a_delivered_notice_leaves_the_stored_booking(
    open_booking: OpenBooking,
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    repository: InMemoryBookingRepository,
) -> None:
    booking = open_booking.start(start_command())
    provider.approve(order_of(booking))

    confirm_payment.confirm(payment_of(booking))

    assert notifier.paid == [booking.id]
    assert repository.get(booking.id).unsent_notices == []


def test_marking_a_notice_sent_survives_a_concurrent_change(
    open_booking: OpenBooking,
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    repository: InMemoryBookingRepository,
) -> None:
    booking = open_booking.start(start_command())
    provider.approve(order_of(booking))
    notifier.broken = True
    confirm_payment.confirm(payment_of(booking))
    notifier.broken = False

    def competitor() -> None:
        # A note by someone else lands between our read and our write of the booking.
        other = repository.get(booking.id)
        other.review_reason = "looked at by hand"
        repository.save(other)

    racing = RacingRepository(repository, competitor, race_on="save")
    DeliverNotices(repository=racing, notifier=notifier).deliver(repository.get(booking.id))

    stored = repository.get(booking.id)
    assert stored.unsent_notices == []
    assert stored.review_reason == "looked at by hand", "and their change is kept"
    assert notifier.paid == [booking.id]


class CrashingNotifier:
    """A notifier with a bug: it fails with something other than NotifierError."""

    def send(self, notice: OwnerNotice, booking: Booking) -> None:
        raise KeyError(f"no message template for {notice.kind} of {booking.format}")


def test_a_bug_in_the_notifier_does_not_fail_the_recorded_payment(
    open_booking: OpenBooking,
    provider: FakeProvider,
    repository: InMemoryBookingRepository,
    clock: Clock,
) -> None:
    booking = open_booking.start(start_command())
    provider.approve(order_of(booking))
    confirm = make_confirm_payment(repository, provider, CrashingNotifier(), clock)

    assert confirm.confirm(payment_of(booking)).status is BookingStatus.PAID

    stored = repository.get(booking.id)
    assert stored.status is BookingStatus.PAID
    assert [n.kind for n in stored.unsent_notices] == [NoticeKind.PAID], "kept for the sweep"


def test_a_store_failing_to_mark_a_notice_sent_does_not_fail_the_payment(
    provider: FakeProvider, notifier: RecordingNotifier, clock: Clock
) -> None:
    repository = MarkingFails()
    confirm = make_confirm_payment(repository, provider, notifier, clock)
    booking = make_open_booking(repository, provider, clock, confirm).start(start_command())
    provider.approve(order_of(booking))

    assert confirm.confirm(payment_of(booking)).status is BookingStatus.PAID

    assert notifier.paid == [booking.id]
    # Still unsent in the store: the sweep sends it once more, a duplicate, never a loss.
    assert [n.kind for n in repository.get(booking.id).unsent_notices] == [NoticeKind.PAID]
