from __future__ import annotations

from datetime import datetime
from typing import Protocol

from ritis_api.domain.booking import Booking
from ritis_api.domain.identifiers import BookingId


class BookingNotFoundError(Exception):
    pass


class DuplicateIdempotencyKeyError(Exception):
    """Another booking was created with the same idempotency key in the meantime."""


class ConcurrentModificationError(Exception):
    """The booking changed since it was read, or others kept writing it: read and try again."""


class StorageUnavailableError(Exception):
    """The store did not answer, or failed. Whether a write took effect is unknown: read again
    before deciding anything."""


class BookingRepository(Protocol):
    """Any method may raise StorageUnavailableError."""

    def add(self, booking: Booking) -> None:
        """Store a new booking. Raises DuplicateIdempotencyKeyError if the key is taken.

        Raises ConcurrentModificationError if the store stayed too contended to write: the
        caller may try again.
        """
        ...

    def get(self, booking_id: BookingId) -> Booking:
        """Raises BookingNotFoundError."""
        ...

    def find_by_idempotency_key(self, key: str) -> Booking | None: ...

    def find_by_payment_id(self, payment_id: str) -> Booking | None:
        """The booking with an attempt the provider knows by `payment_id`."""
        ...

    def with_unsent_notices(self, limit: int) -> list[Booking]:
        """Up to `limit` bookings that keep owner notices not yet delivered."""
        ...

    def with_open_payments_older_than(self, cutoff: datetime, limit: int) -> list[Booking]:
        """Up to `limit` bookings whose awaited order was last known unsettled before `cutoff`
        (Booking.payment_open_as_of), the longest unseen first."""
        ...

    def save(self, booking: Booking) -> None:
        """Store changes if nobody saved this booking since it was read.

        Raises ConcurrentModificationError otherwise, and when the store stayed too contended
        to write. On success bumps `booking.version`.
        """
        ...
