"""The BookingRepository contract. Every implementation must pass it.

The Firestore runs need the emulator (api/README.md): `uv run pytest -m firestore`.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from ritis_api.adapters.firestore import FirestoreBookingRepository
from ritis_api.adapters.memory import InMemoryBookingRepository
from ritis_api.domain.booking import Booking, BookingStatus, NoticeKind, OwnerNotice
from ritis_api.domain.identifiers import BookingId, OrderId
from ritis_api.domain.money import Currency, Money
from ritis_api.domain.payment import AttemptStatus, PaymentAttempt
from ritis_api.ports.storage import (
    BookingNotFoundError,
    BookingRepository,
    ConcurrentModificationError,
    DuplicateIdempotencyKeyError,
)
from tests.fakes import NOW
from tests.support import PAYMENT_ID, booking, emulated_firestore

HOUR = timedelta(hours=1)


@pytest.fixture(params=["memory", pytest.param("firestore", marks=pytest.mark.firestore)])
def repository(request: pytest.FixtureRequest) -> BookingRepository:
    if request.param == "firestore":
        return FirestoreBookingRepository(emulated_firestore())
    return InMemoryBookingRepository()


def lived_through_everything() -> Booking:
    """A booking with every field set, none at its default: a round trip must keep them all."""
    stored = booking()
    euros = Currency.EUR
    stored.attempts = [
        PaymentAttempt(
            order_id=OrderId("order-1"),
            provider="fake",
            price=Money(20000, euros),
            created_at=NOW,
            status=AttemptStatus.DECLINED,
            checkout_url="https://pay.example/order-1",
            expires_at=NOW + timedelta(minutes=15, microseconds=222222),
            provider_payment_id="p-1",
            checked_at=NOW + timedelta(minutes=1, microseconds=111111),
            announced_paid_at=NOW + timedelta(minutes=2, microseconds=333333),
        ),
        PaymentAttempt(
            order_id=OrderId("order-2"),
            provider="fake",
            price=Money(20000, euros),
            created_at=NOW + timedelta(minutes=5, microseconds=654321),
            status=AttemptStatus.APPROVED,
            charged=Money(20000, euros),
            refunded=Money(5000, euros),
            checkout_url="https://pay.example/order-2",
            provider_payment_id="p-2",
        ),
    ]
    stored.status = BookingStatus.NEEDS_REVIEW
    stored.paid_at = NOW + timedelta(minutes=6, microseconds=123456)
    stored.review_reason = "refunded 50.00 EUR of 200.00 EUR"
    stored.unsent_notices = [
        OwnerNotice(NoticeKind.PAID, NOW + timedelta(minutes=6, microseconds=123456)),
        OwnerNotice(NoticeKind.NEEDS_REVIEW, NOW + timedelta(minutes=7), stored.review_reason),
    ]
    return stored


def test_reads_back_what_was_stored(repository: BookingRepository) -> None:
    # Every field counts: the accepted offer revision settles refund and chargeback disputes.
    stored = lived_through_everything()
    repository.add(stored)

    loaded = repository.get(stored.id)

    assert replace(loaded, version=0) == replace(stored, version=0)


def test_changes_are_kept_only_when_saved(repository: BookingRepository) -> None:
    stored = booking()
    repository.add(stored)
    loaded = repository.get(stored.id)
    loaded.mark_checkout_failed(OrderId("order-1"))
    assert repository.get(stored.id).attempts[0].status.value == "pending"

    repository.save(loaded)
    assert repository.get(stored.id).attempts[0].status.value == "failed"


def test_finds_by_idempotency_key_and_by_the_provider_s_payment_id(
    repository: BookingRepository,
) -> None:
    stored = booking()
    stored.attach_checkout(OrderId("order-1"), "https://pay.example/1", PAYMENT_ID, HOUR)
    repository.add(stored)
    by_key = repository.find_by_idempotency_key("key-0000000000000001")
    by_payment = repository.find_by_payment_id(PAYMENT_ID)
    assert by_key is not None
    assert by_payment is not None
    assert by_key.id == by_payment.id == "a" * 32
    assert repository.find_by_idempotency_key("key-0000000000000002") is None
    assert repository.find_by_payment_id("00000000-0000-4000-8000-000000000000") is None


def test_the_customer_s_email_is_kept(repository: BookingRepository) -> None:
    repository.add(booking())

    assert repository.get(BookingId("a" * 32)).customer.email == "a@b.c"


def test_one_booking_per_idempotency_key(repository: BookingRepository) -> None:
    repository.add(booking())
    with pytest.raises(DuplicateIdempotencyKeyError):
        repository.add(booking(booking_id="b" * 32))


def test_a_stale_copy_cannot_overwrite_a_newer_one(repository: BookingRepository) -> None:
    repository.add(booking())
    first = repository.get(BookingId("a" * 32))
    second = repository.get(BookingId("a" * 32))
    repository.save(first)
    with pytest.raises(ConcurrentModificationError):
        repository.save(second)


def test_unknown_booking(repository: BookingRepository) -> None:
    with pytest.raises(BookingNotFoundError):
        repository.get(BookingId("f" * 32))


def test_finds_the_bookings_that_keep_unsent_notices(repository: BookingRepository) -> None:
    quiet = booking(booking_id="1" * 32, key="key-0000000000000001")
    repository.add(quiet)
    for n in range(2, 5):
        loud = booking(booking_id=str(n) * 32, key=f"key-000000000000000{n}")
        loud.unsent_notices = [OwnerNotice(NoticeKind.PAID, NOW)]
        repository.add(loud)

    found = repository.with_unsent_notices(limit=10)
    few = repository.with_unsent_notices(limit=2)

    assert sorted(b.id for b in found) == ["2" * 32, "3" * 32, "4" * 32]
    assert len(few) == 2


def test_finds_open_payments_older_than_a_cutoff_the_oldest_first(
    repository: BookingRepository,
) -> None:
    # Ids in the opposite order of age: a store that answered in id order would show it.
    for n, minutes_ago in [(1, 20), (2, 30), (3, 10)]:
        opened = booking(booking_id=str(n) * 32, key=f"key-000000000000000{n}")
        attempt = opened.current_attempt
        assert attempt is not None
        attempt.created_at = NOW - timedelta(minutes=minutes_ago)
        opened.attach_checkout(attempt.order_id, f"https://pay.example/{n}", f"payment-{n}", HOUR)
        repository.add(opened)
    repository.add(booking(booking_id="4" * 32, key="key-0000000000000004"))  # no checkout yet

    found = repository.with_open_payments_older_than(NOW - timedelta(minutes=15), limit=10)
    first = repository.with_open_payments_older_than(NOW - timedelta(minutes=15), limit=1)

    assert [b.id for b in found] == ["2" * 32, "1" * 32]
    assert [b.id for b in first] == ["2" * 32]


def test_a_payment_looked_at_since_waits_behind_the_others(
    repository: BookingRepository,
) -> None:
    for n in (1, 2):
        opened = booking(booking_id=str(n) * 32, key=f"key-000000000000000{n}")
        attempt = opened.current_attempt
        assert attempt is not None
        attempt.created_at = NOW - timedelta(minutes=40 - n)
        opened.attach_checkout(attempt.order_id, f"https://pay.example/{n}", f"payment-{n}", HOUR)
        repository.add(opened)
    looked = repository.get(BookingId("1" * 32))
    looked.looked_at_payment(OrderId("order-1"), NOW - timedelta(minutes=20))
    repository.save(looked)

    found = repository.with_open_payments_older_than(NOW - timedelta(minutes=15), limit=10)

    assert [b.id for b in found] == ["2" * 32, "1" * 32]
