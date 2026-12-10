"""Builders and stores shared by test modules: a stored booking, and Firestore on the emulator."""

from __future__ import annotations

import os
import uuid
from datetime import date

import pytest
from google.cloud import firestore

from ritis_api.domain.booking import Booking, BookingFormat, Customer, Language
from ritis_api.domain.identifiers import BookingId, OrderId
from ritis_api.domain.money import Currency, Money
from tests.fakes import NOW

EMULATOR = "FIRESTORE_EMULATOR_HOST"


PAYMENT_ID = "6f1c4d8e-2b7a-4c39-9e5d-0a8b7c6d5e4f"


def booking(booking_id: str = "a" * 32, key: str = "key-0000000000000001") -> Booking:
    """A new booking with one payment attempt under way, as a store holds it."""
    new = Booking.new(
        booking_id=BookingId(booking_id),
        idempotency_key=key,
        booking_format=BookingFormat.START,
        customer=Customer(name="A", contact="@a", about="", links="", email="a@b.c"),
        price=Money(20000, Currency.EUR),
        offer_revision=date(2026, 11, 27),
        language=Language.KA,
        now=NOW,
    )
    new.start_attempt(OrderId("order-1"), "fake", NOW)
    return new


def emulated_firestore_project(project: str) -> firestore.Client:
    if not os.environ.get(EMULATOR):
        pytest.fail(f"Firestore tests need the emulator: set {EMULATOR} (see api/README.md)")
    return firestore.Client(project=project)


def emulated_firestore() -> firestore.Client:
    # The emulator keeps projects apart: a project of its own per test needs no cleanup.
    return emulated_firestore_project(f"demo-ritis-{uuid.uuid4().hex[:12]}")
