from __future__ import annotations

from datetime import date, timedelta

import pytest

from ritis_api.adapters.memory import InMemoryBookingRepository
from ritis_api.app.catalog import Catalog, Offer, Prices
from ritis_api.app.confirm_payment import ConfirmPayment
from ritis_api.app.deliver_notices import DeliverNotices
from ritis_api.app.open_booking import CheckoutSettings, OpenBooking, StartBooking
from ritis_api.app.sweep import Sweep
from ritis_api.domain.booking import Booking, BookingFormat, Customer, Language
from ritis_api.domain.identifiers import OrderId
from ritis_api.domain.money import Currency, Money
from ritis_api.ports.notifications import Notifier
from ritis_api.ports.storage import BookingRepository
from tests.fakes import Clock, FakeProvider, Ids, RecordingNotifier

PRICE = Money(20000, Currency.EUR)
# Russian pages also take roubles, from cards issued in Russia.
PRICE_RUB = Money(2_000_000, Currency.RUB)
OFFER_REVISION = date(2026, 11, 27)
CATALOG = Catalog(
    {
        fmt: Offer(
            {
                lang: Prices(PRICE, (PRICE_RUB,)) if lang is Language.RU else Prices(PRICE)
                for lang in Language
            }
        )
        for fmt in BookingFormat
    },
    OFFER_REVISION,
    {fmt: fmt for fmt in BookingFormat},
)
RECHECK = timedelta(seconds=5)
# The fake provider's checkouts take payments this long; the sweep reads an open one unseen
# for as long.
LIFETIME = timedelta(hours=1)
RECHECK_AFTER = LIFETIME
# A notice of a payment the fake provider's read does not show is flagged after this long.
UNCONFIRMED = timedelta(hours=2)
SETTINGS = CheckoutSettings(
    return_url_template="https://api.example/return/{language}/{booking_id}"
)
# Georgian pages sell in lari, paid by bank transfer.
LARI = Money(60000, Currency.GEL)
CATALOG_WITH_LARI = Catalog(
    {
        fmt: Offer(
            {
                Language.RU: Prices(PRICE, (PRICE_RUB,)),
                Language.KA: Prices(LARI),
                Language.EN: Prices(PRICE),
            }
        )
        for fmt in BookingFormat
    },
    OFFER_REVISION,
    {fmt: fmt for fmt in BookingFormat},
    paid_by_transfer=frozenset({Currency.GEL}),
)


@pytest.fixture
def provider() -> FakeProvider:
    return FakeProvider()


@pytest.fixture
def notifier() -> RecordingNotifier:
    return RecordingNotifier()


@pytest.fixture
def repository() -> InMemoryBookingRepository:
    return InMemoryBookingRepository()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def confirm_payment(
    repository: InMemoryBookingRepository,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    clock: Clock,
) -> ConfirmPayment:
    return make_confirm_payment(repository, provider, notifier, clock)


@pytest.fixture
def open_booking(
    repository: InMemoryBookingRepository,
    provider: FakeProvider,
    clock: Clock,
    confirm_payment: ConfirmPayment,
    notifier: RecordingNotifier,
) -> OpenBooking:
    return make_open_booking(repository, provider, clock, confirm_payment, notifier=notifier)


def make_confirm_payment(
    repository: BookingRepository,
    provider: FakeProvider,
    notifier: Notifier,
    clock: Clock,
) -> ConfirmPayment:
    return ConfirmPayment(
        repository=repository,
        provider=provider,
        notices=DeliverNotices(repository=repository, notifier=notifier),
        clock=clock,
        recheck_interval=RECHECK,
        unconfirmed_after=UNCONFIRMED,
    )


def make_sweep(
    repository: BookingRepository,
    confirm_payment: ConfirmPayment,
    notifier: Notifier,
    clock: Clock,
) -> Sweep:
    return Sweep(
        repository=repository,
        confirm_payment=confirm_payment,
        deliver_notices=DeliverNotices(repository=repository, notifier=notifier),
        recheck_after=RECHECK_AFTER,
        clock=clock,
    )


@pytest.fixture
def sweep(
    repository: InMemoryBookingRepository,
    confirm_payment: ConfirmPayment,
    notifier: RecordingNotifier,
    clock: Clock,
) -> Sweep:
    return make_sweep(repository, confirm_payment, notifier, clock)


def make_open_booking(
    repository: BookingRepository,
    provider: FakeProvider,
    clock: Clock,
    confirm_payment: ConfirmPayment,
    settings: CheckoutSettings = SETTINGS,
    catalog: Catalog = CATALOG,
    notifier: Notifier | None = None,
) -> OpenBooking:
    return OpenBooking(
        repository=repository,
        provider=provider,
        catalog=catalog,
        settings=settings,
        confirm_payment=confirm_payment,
        notices=DeliverNotices(repository=repository, notifier=notifier or RecordingNotifier()),
        clock=clock,
        new_id=Ids(),
    )


def start_command(
    key: str = "key-0000000000000001",
    contact: str = "client@example.com",
    name: str = "Анна",
    booking_format: BookingFormat = BookingFormat.FOUNDATION,
    language: Language = Language.RU,
    currency: Currency | None = None,
    email: str | None = "client@example.com",
) -> StartBooking:
    return StartBooking(
        idempotency_key=key,
        booking_format=booking_format,
        customer=Customer(
            name=name, contact=contact, about="MVP на FastAPI", links="", email=email
        ),
        language=language,
        currency=currency,
    )


def order_of(booking: Booking) -> OrderId:
    assert booking.current_attempt is not None
    return booking.current_attempt.order_id


def payment_of(booking: Booking) -> str:
    """The provider's id of the booking's current order: what its notices name."""
    attempt = booking.current_attempt
    assert attempt is not None
    assert attempt.provider_payment_id is not None
    return attempt.provider_payment_id
