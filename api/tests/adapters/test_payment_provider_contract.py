"""The PaymentProvider contract, held by the real Lava adapter and by the test double alike.

Scenario tests run on FakeProvider; this suite is what makes their results mean something.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import pytest

from ritis_api.domain.booking import BookingFormat
from ritis_api.domain.identifiers import OrderId
from ritis_api.domain.money import Currency, Money
from ritis_api.domain.payment import Charged, NotCharged, Outcome, PaymentAttempt
from ritis_api.ports.payments import (
    CheckoutRequest,
    OrderNotFoundError,
    PaymentProvider,
)
from tests.fakes import NOW, FakeProvider
from tests.lava_simulator import LavaSimulator

PRICE = Money(20000, Currency.EUR)
ORDER = OrderId("order-1")


@dataclass
class World:
    provider: PaymentProvider
    # The provider's side: what a customer and the provider do to an order, by its own id.
    fake: FakeProvider | None = None
    lava: LavaSimulator | None = None

    def approve(self, attempt: PaymentAttempt, charged: Money | None = None) -> None:
        if self.fake is not None:
            self.fake.approve(attempt.order_id, charged)
        else:
            assert self.lava is not None
            assert attempt.provider_payment_id is not None
            self.lava.approve(attempt.provider_payment_id, charged)

    def decline(self, attempt: PaymentAttempt) -> None:
        if self.fake is not None:
            self.fake.decline(attempt.order_id)
        else:
            assert self.lava is not None
            assert attempt.provider_payment_id is not None
            self.lava.decline(attempt.provider_payment_id)


@pytest.fixture(params=["fake", "lava"])
def world(request: pytest.FixtureRequest) -> World:
    if request.param == "fake":
        fake = FakeProvider()
        return World(fake, fake=fake)
    lava = LavaSimulator()
    return World(lava.provider(), lava=lava)


def open_order(world: World, price: Money = PRICE) -> PaymentAttempt:
    checkout = world.provider.open_checkout(
        CheckoutRequest(
            order_id=ORDER,
            booking_format=BookingFormat.START,
            amount=price,
            customer_email="client@example.com",
            return_url="https://ritis.dev/return",
            language="ru",
        )
    )
    return PaymentAttempt(
        order_id=ORDER,
        provider=world.provider.name,
        price=price,
        created_at=NOW,
        checkout_url=checkout.checkout_url,
        provider_payment_id=checkout.provider_payment_id,
    )


def test_a_new_checkout_is_pending(world: World) -> None:
    attempt = open_order(world)

    assert attempt.checkout_url is not None
    assert attempt.checkout_url.startswith("https://")
    assert world.provider.report(attempt) == NotCharged(Outcome.PENDING)


def test_an_approved_order_reports_its_charge(world: World) -> None:
    attempt = open_order(world)
    world.approve(attempt)

    assert world.provider.report(attempt) == Charged(PRICE, Money(0, Currency.EUR))


@pytest.mark.parametrize("price", [Money(2_000_000, Currency.RUB), Money(19999, Currency.EUR)])
def test_a_charge_reads_back_in_exact_minor_units(world: World, price: Money) -> None:
    attempt = open_order(world, price)
    world.approve(attempt)

    assert world.provider.report(attempt) == Charged(price, Money.zero(price.currency))


def test_a_charge_other_than_the_price_is_reported_as_charged(world: World) -> None:
    attempt = open_order(world)
    world.approve(attempt, charged=Money(100, Currency.EUR))

    assert world.provider.report(attempt) == Charged(
        Money(100, Currency.EUR), Money(0, Currency.EUR)
    )


def test_a_declined_order_is_not_charged(world: World) -> None:
    attempt = open_order(world)
    world.decline(attempt)

    assert world.provider.report(attempt) == NotCharged(Outcome.DECLINED)


def test_an_order_unknown_to_the_provider(world: World) -> None:
    attempt = open_order(world)
    never = replace(attempt, provider_payment_id="00000000-0000-4000-8000-000000000000")

    with pytest.raises(OrderNotFoundError):
        world.provider.report(never)


def test_an_attempt_without_a_checkout_cannot_be_read(world: World) -> None:
    attempt = replace(open_order(world), provider_payment_id=None)

    with pytest.raises(OrderNotFoundError):
        world.provider.report(attempt)


def test_has_a_name_to_store_on_attempts(world: World) -> None:
    assert world.provider.name
