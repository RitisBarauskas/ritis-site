from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Protocol

from ritis_api.domain.booking import BookingFormat
from ritis_api.domain.identifiers import OrderId
from ritis_api.domain.money import Money
from ritis_api.domain.payment import PaymentAttempt, PaymentReport


@dataclass(frozen=True, slots=True)
class CheckoutRequest:
    order_id: OrderId
    booking_format: BookingFormat  # what is sold: the provider names it at its checkout
    amount: Money
    customer_email: str  # where the provider sends the receipt
    return_url: str
    language: str


@dataclass(frozen=True, slots=True)
class Checkout:
    checkout_url: str
    # The provider's own id of the order: what it is read by and what its notices name.
    provider_payment_id: str
    # How long the checkout takes payments, counted from when it was asked for.
    lifetime: timedelta


class PaymentProviderError(Exception):
    """The provider failed or answered something we cannot use."""


class OrderNotFoundError(PaymentProviderError):
    """The provider has no order with this id."""


class PaymentProvider(Protocol):
    """A card-payment provider with a hosted checkout page.

    A checkout is meant for one try: paying again takes a new order. It takes payments for its
    lifetime only, and an order still unpaid past it is taken as expired
    (app/confirm_payment.py), whether or not the provider ever says so, unless the provider told
    it was paid. A payment already under way as the lifetime ends may still be reported charged
    later; the booking records it, and flags a second one for a human.
    """

    @property
    def name(self) -> str:
        """Stored on every attempt: an order is settled only with the provider that holds it."""
        ...

    def open_checkout(self, request: CheckoutRequest) -> Checkout: ...

    def report(self, attempt: PaymentAttempt) -> PaymentReport:
        """What the provider says about the attempt's order now, read from the provider itself
        by the id the provider gave it at checkout."""
        ...
