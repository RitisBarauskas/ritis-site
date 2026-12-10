"""The owner records a bank transfer that arrived: the only way a booking in lari is paid."""

from __future__ import annotations

import pytest

from ritis_api.adapters.memory import InMemoryBookingRepository
from ritis_api.app.confirm_payment import ConfirmPayment
from ritis_api.app.deliver_notices import DeliverNotices
from ritis_api.app.open_booking import OpenBooking
from ritis_api.app.record_transfer import NotThePriceError, RecordTransfer
from ritis_api.domain.booking import Booking, BookingStatus, Language
from ritis_api.domain.errors import BookingError
from ritis_api.domain.identifiers import BookingId
from ritis_api.ports.storage import BookingNotFoundError
from tests.conftest import CATALOG_WITH_LARI, LARI, make_open_booking, start_command
from tests.fakes import Clock, FakeProvider, RacingRepository, RecordingNotifier


@pytest.fixture
def open_booking(
    repository: InMemoryBookingRepository,
    provider: FakeProvider,
    clock: Clock,
    confirm_payment: ConfirmPayment,
    notifier: RecordingNotifier,
) -> OpenBooking:
    return make_open_booking(
        repository, provider, clock, confirm_payment, catalog=CATALOG_WITH_LARI, notifier=notifier
    )


@pytest.fixture
def transfers(
    repository: InMemoryBookingRepository, notifier: RecordingNotifier, clock: Clock
) -> RecordTransfer:
    notices = DeliverNotices(repository=repository, notifier=notifier)
    return RecordTransfer(repository=repository, notices=notices, clock=clock)


@pytest.fixture
def booking(open_booking: OpenBooking) -> Booking:
    return open_booking.start(start_command(language=Language.KA, email=None))


def test_the_price_arrived_pays_the_booking_and_tells_the_owner_once(
    transfers: RecordTransfer,
    booking: Booking,
    repository: InMemoryBookingRepository,
    notifier: RecordingNotifier,
) -> None:
    transfers.record(booking.id, LARI.amount_minor)
    transfers.record(booking.id, LARI.amount_minor)

    stored = repository.get(booking.id)
    assert stored.status is BookingStatus.PAID
    assert stored.attempts[0].charged == LARI
    assert notifier.paid == [booking.id]


@pytest.mark.parametrize("received", [LARI.amount_minor - 1, LARI.amount_minor + 1])
def test_an_arrival_other_than_the_price_is_refused_and_changes_nothing(
    transfers: RecordTransfer,
    booking: Booking,
    repository: InMemoryBookingRepository,
    notifier: RecordingNotifier,
    received: int,
) -> None:
    # A typo, or a part of the price: flagged, the booking could never be put right.
    with pytest.raises(NotThePriceError):
        transfers.record(booking.id, received)

    assert repository.get(booking.id).status is BookingStatus.AWAITING_PAYMENT
    assert (notifier.paid, notifier.review) == ([], [])

    transfers.record(booking.id, LARI.amount_minor)
    assert repository.get(booking.id).status is BookingStatus.PAID


def test_sent_back_in_full_refunds_the_booking(
    transfers: RecordTransfer,
    booking: Booking,
    repository: InMemoryBookingRepository,
    notifier: RecordingNotifier,
) -> None:
    transfers.record(booking.id, LARI.amount_minor)

    transfers.record(booking.id, LARI.amount_minor, returned=LARI.amount_minor)

    assert repository.get(booking.id).status is BookingStatus.REFUNDED
    assert notifier.refunded == [booking.id]


def test_a_booking_paid_by_card_is_not_the_owner_s_to_mark(
    transfers: RecordTransfer, open_booking: OpenBooking, repository: InMemoryBookingRepository
) -> None:
    by_card = open_booking.start(start_command(key="key-0000000000000002"))

    with pytest.raises(BookingError):
        transfers.record(by_card.id, by_card.price.amount_minor)

    assert repository.get(by_card.id).status is BookingStatus.AWAITING_PAYMENT


def test_a_booking_that_is_gone_is_not_found(transfers: RecordTransfer) -> None:
    with pytest.raises(BookingNotFoundError):
        transfers.record(BookingId("f" * 32), LARI.amount_minor)


def test_a_concurrent_change_of_the_booking_does_not_lose_the_record(
    repository: InMemoryBookingRepository,
    booking: Booking,
    notifier: RecordingNotifier,
    clock: Clock,
) -> None:
    # Another path stores the booking first (the sweep delivering a notice, say).
    racing = RacingRepository(
        repository, lambda: repository.save(repository.get(booking.id)), race_on="save"
    )
    notices = DeliverNotices(repository=racing, notifier=notifier)
    transfers = RecordTransfer(repository=racing, notices=notices, clock=clock)

    transfers.record(booking.id, LARI.amount_minor)

    assert repository.get(booking.id).status is BookingStatus.PAID
    assert racing.raced
