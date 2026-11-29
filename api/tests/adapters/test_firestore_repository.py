"""What only the Firestore repository has to prove: retention fields and real concurrency."""

from __future__ import annotations

import contextlib
import socket
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from functools import partial
from typing import Any

import pytest
from google.cloud import firestore

from ritis_api.adapters.firestore import BOOKINGS, IDEMPOTENCY_KEYS, FirestoreBookingRepository
from ritis_api.domain.booking import Booking
from ritis_api.domain.identifiers import BookingId, OrderId
from ritis_api.domain.money import Currency, Money
from ritis_api.domain.payment import Charged
from ritis_api.ports.storage import (
    ConcurrentModificationError,
    DuplicateIdempotencyKeyError,
    StorageUnavailableError,
)
from tests.fakes import NOW
from tests.support import EMULATOR, booking, emulated_firestore

pytestmark = pytest.mark.firestore


def test_an_unpaid_booking_and_its_key_carry_their_deletion_date() -> None:
    client = emulated_firestore()
    repository = FirestoreBookingRepository(client)
    stored = booking()

    repository.add(stored)

    deadline = NOW + timedelta(days=30)
    assert client.collection(BOOKINGS).document(stored.id).get().get("expire_at") == deadline
    (key,) = client.collection(IDEMPOTENCY_KEYS).stream()
    assert key.get("expire_at") == deadline


def test_a_paid_booking_is_kept() -> None:
    client = emulated_firestore()
    repository = FirestoreBookingRepository(client)
    stored = booking()
    repository.add(stored)
    stored.attach_checkout(OrderId("order-1"), "https://pay.example/order-1", "p-1")
    price = Money(20000, Currency.EUR)

    stored.apply_report(OrderId("order-1"), Charged(price, Money.zero(Currency.EUR)), NOW)
    repository.save(stored)

    assert client.collection(BOOKINGS).document(stored.id).get().get("expire_at") is None


def race_adding(client: firestore.Client, count: int) -> list[str]:
    repository = FirestoreBookingRepository(client)
    twins = [booking(booking_id=f"{n:032x}") for n in range(1, count + 1)]

    def add(twin: Booking) -> str:
        try:
            repository.add(twin)
        except DuplicateIdempotencyKeyError:
            return "refused"
        except ConcurrentModificationError:
            return "busy"
        return "added"

    with ThreadPoolExecutor(max_workers=count) as pool:
        return sorted(pool.map(add, twins))


def race_saving(client: firestore.Client, count: int) -> tuple[list[str], int]:
    repository = FirestoreBookingRepository(client)
    repository.add(booking())
    copies = [repository.get(BookingId("a" * 32)) for _ in range(count)]

    def save(copy: Booking) -> str:
        try:
            repository.save(copy)
        except ConcurrentModificationError:
            return "refused"
        return "saved"

    with ThreadPoolExecutor(max_workers=count) as pool:
        outcomes = sorted(pool.map(save, copies))
    return outcomes, repository.get(BookingId("a" * 32)).version


def test_a_double_click_makes_one_booking() -> None:
    assert race_adding(emulated_firestore(), 2) == ["added", "refused"]


def test_twins_crowding_one_key_never_make_two_bookings() -> None:
    # Twelve at once exhaust the client's retries on the emulator: some may hear "busy, try
    # again", which is honest. What may never happen is a second booking for the key.
    client = emulated_firestore()

    outcomes = race_adding(client, 12)

    added = outcomes.count("added")
    assert added <= 1
    assert len(list(client.collection(BOOKINGS).stream())) == added
    assert set(outcomes) <= {"added", "refused", "busy"}


def test_two_writers_from_one_read_keep_one_change() -> None:
    outcomes, version = race_saving(emulated_firestore(), 2)

    assert (outcomes, version) == (["refused", "saved"], 2)


def test_a_writer_the_client_gives_up_on_hears_busy_never_a_crash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Two writers, one try each, both reading before either commits: the loser can only lose
    # at commit, where the client gives up with a ValueError caused by Aborted. It must reach
    # the caller as the port's "changed under you, try again" (on the emulator: every run).
    client = emulated_firestore()
    repository = FirestoreBookingRepository(client)
    repository.add(booking())
    copies = [repository.get(BookingId("a" * 32)) for _ in range(2)]
    monkeypatch.setattr(client, "transaction", partial(client.transaction, max_attempts=1))
    both_read = threading.Barrier(2, timeout=20)
    read = firestore.DocumentReference.get

    def read_then_wait(self: firestore.DocumentReference, *args: Any, **kwargs: Any) -> Any:
        snapshot = read(self, *args, **kwargs)
        if kwargs.get("transaction") is not None:
            both_read.wait()
        return snapshot

    monkeypatch.setattr(firestore.DocumentReference, "get", read_then_wait)

    def save(copy: Booking) -> str:
        try:
            repository.save(copy)
        except ConcurrentModificationError:
            return "refused"
        return "saved"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = sorted(pool.map(save, copies))

    assert outcomes == ["refused", "saved"]


def test_a_key_whose_booking_is_gone_is_taken_by_the_next_booking() -> None:
    # Retention deletes a booking and its key on their own schedules, in no set order.
    client = emulated_firestore()
    repository = FirestoreBookingRepository(client)
    repository.add(booking())
    client.collection(BOOKINGS).document("a" * 32).delete()

    assert repository.find_by_idempotency_key("key-0000000000000001") is None
    repository.add(booking(booking_id="b" * 32))

    found = repository.find_by_idempotency_key("key-0000000000000001")
    assert found is not None
    assert found.id == "b" * 32


@pytest.fixture
def silent_server() -> Iterator[str]:
    """An address that takes connections and never says a word, as a hung store does."""
    server = socket.create_server(("127.0.0.1", 0))
    held: list[socket.socket] = []

    def accept() -> None:
        with contextlib.suppress(OSError):
            while True:
                held.append(server.accept()[0])

    threading.Thread(target=accept, daemon=True).start()
    yield f"127.0.0.1:{server.getsockname()[1]}"
    server.close()
    for connection in held:
        connection.close()


@pytest.mark.parametrize(
    "read",
    [
        lambda r: r.get(BookingId("a" * 32)),
        lambda r: r.with_open_payments_older_than(NOW, 10),
    ],
    ids=["document", "query"],
)
@pytest.mark.parametrize("store", ["refusing", "silent"])
def test_a_store_out_of_reach_is_told_within_seconds(
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    store: str,
    read: Callable[[FirestoreBookingRepository], object],
) -> None:
    # The real client against a port nobody listens on, and against one that never answers.
    # Its own default would retry the read for five minutes; the site's page gives up after 20 s.
    address = "127.0.0.1:1" if store == "refusing" else request.getfixturevalue("silent_server")
    monkeypatch.setenv(EMULATOR, address)
    repository = FirestoreBookingRepository(firestore.Client(project="demo-unreachable"))
    started = time.monotonic()

    with pytest.raises(StorageUnavailableError):
        read(repository)

    assert time.monotonic() - started < 15


def test_a_twin_that_loses_hears_the_key_is_taken_not_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    # Two twins with one try each, both reading the key before either commits: the loser's
    # client gives up, and with no rounds left only the check for a winning twin can tell it
    # "taken" rather than "busy, try again".
    client = emulated_firestore()
    repository = FirestoreBookingRepository(client)
    monkeypatch.setattr(client, "transaction", partial(client.transaction, max_attempts=1))
    monkeypatch.setattr(FirestoreBookingRepository, "_CREATE_ROUNDS", 1)
    both_read = threading.Barrier(2, timeout=20)
    waited = threading.local()
    read = firestore.DocumentReference.get

    def first_read_waits(self: firestore.DocumentReference, *args: Any, **kwargs: Any) -> Any:
        snapshot = read(self, *args, **kwargs)
        if kwargs.get("transaction") is not None and not getattr(waited, "done", False):
            waited.done = True
            both_read.wait()
        return snapshot

    monkeypatch.setattr(firestore.DocumentReference, "get", first_read_waits)

    def add(twin: Booking) -> str:
        try:
            repository.add(twin)
        except DuplicateIdempotencyKeyError:
            return "refused"
        except ConcurrentModificationError:
            return "busy"
        return "added"

    twins = [booking(booking_id="1" * 32), booking(booking_id="2" * 32)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = sorted(pool.map(add, twins))

    assert outcomes == ["added", "refused"]
