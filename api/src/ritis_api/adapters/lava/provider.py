from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from ritis_api.adapters.lava.client import LavaClient
from ritis_api.domain.booking import BookingFormat
from ritis_api.domain.money import Currency, Money
from ritis_api.domain.payment import (
    Charged,
    NotCharged,
    Outcome,
    PaymentAttempt,
    PaymentReport,
)
from ritis_api.ports.payments import (
    Checkout,
    CheckoutRequest,
    OrderNotFoundError,
    PaymentProviderError,
)

PROVIDER = "lava"
# The currencies Lava takes: roubles from cards issued in Russia, euros and dollars from others.
CURRENCIES = frozenset({Currency.RUB, Currency.EUR, Currency.USD})
# How long Lava's payment link takes payments (Lava's FAQ). The invoice's status never shows
# the end: an unpaid one reads IN_PROGRESS from its first minute to long after.
LINK_LIFETIME = {
    Currency.RUB: timedelta(hours=24),
    Currency.EUR: timedelta(minutes=15),
    Currency.USD: timedelta(minutes=15),
}
_PENDING = frozenset({"NEW", "IN_PROGRESS"})
# The languages Lava's checkout speaks; the others read it in English.
_CHECKOUT_LANGUAGES = {"ru": "RU", "en": "EN"}


class LavaPaymentProvider:
    """PaymentProvider over Lava's invoices: one invoice of the format's product per order, its
    price set by the request (the products are priced "by request through the API")."""

    name = PROVIDER

    def __init__(self, client: LavaClient, offers: Mapping[BookingFormat, str]) -> None:
        self._client = client
        self._offers = dict(offers)

    def open_checkout(self, request: CheckoutRequest) -> Checkout:
        offer = self._offers.get(request.booking_format)
        if offer is None:
            raise PaymentProviderError(f"no Lava product for {request.booking_format}")
        if request.amount.currency not in CURRENCIES:
            raise PaymentProviderError(f"Lava does not take {request.amount.currency}")
        reply = self._client.post(
            "/api/v3/invoice",
            {
                "email": request.customer_email,
                "offerId": offer,
                "currency": request.amount.currency.value,
                "amount": float(major(request.amount)),
                "buyerLanguage": _CHECKOUT_LANGUAGES.get(request.language, "EN"),
                # Where the customer comes back to, whatever came of it: the booking page asks
                # the API, never the address.
                "successful_return_url": request.return_url,
                "failure_return_url": request.return_url,
                "cancel_return_url": request.return_url,
            },
        )
        payment_url = reply.get("paymentUrl")
        if not isinstance(payment_url, str) or not payment_url.startswith("https://"):
            raise PaymentProviderError("Lava returned no usable paymentUrl")
        return Checkout(
            checkout_url=payment_url,
            provider_payment_id=invoice_id(reply.get("id")),
            lifetime=LINK_LIFETIME[request.amount.currency],
        )

    def report(self, attempt: PaymentAttempt) -> PaymentReport:
        if attempt.provider_payment_id is None:
            raise OrderNotFoundError(f"order {attempt.order_id} has no Lava invoice")
        payment_id = invoice_id(attempt.provider_payment_id)
        reply = self._client.get(f"/api/v2/invoices/{payment_id}")
        if reply.get("id") != payment_id:
            raise PaymentProviderError(f"Lava answered for invoice {reply.get('id')!r}")
        return _report(reply)


def invoice_id(raw: object) -> str:
    """Lava's invoice id in its one spelling; anything else is refused, so it cannot reach a
    URL path."""
    try:
        return str(uuid.UUID(str(raw)))
    except ValueError:
        raise PaymentProviderError(f"not a Lava invoice id: {raw!r}") from None


def major(money: Money) -> Decimal:
    return Decimal(money.amount_minor) / 100


def money(amount: object, currency: object) -> Money:
    """Lava's amount in whole units, as a JSON number, made exact in minor units."""
    try:
        code = Currency(str(currency))
    except ValueError:
        raise PaymentProviderError(f"Lava reports an unknown currency {currency!r}") from None
    if isinstance(amount, bool) or not isinstance(amount, int | float):
        raise PaymentProviderError(f"Lava reports an amount that is not a number: {amount!r}")
    try:
        minor = Decimal(str(amount)) * 100
    except InvalidOperation:
        raise PaymentProviderError(f"Lava reports an amount it cannot be: {amount!r}") from None
    if not minor.is_finite() or minor != minor.to_integral_value() or minor < 0:
        raise PaymentProviderError(f"Lava reports an amount of no whole minor units: {amount!r}")
    return Money(int(minor), code)


def _report(reply: Mapping[str, Any]) -> PaymentReport:
    status = reply.get("status")
    if status in _PENDING:
        return NotCharged(Outcome.PENDING)
    if status == "FAILED":
        return NotCharged(Outcome.DECLINED)
    if status != "COMPLETED":
        raise PaymentProviderError(f"unknown Lava invoice status {status!r}")
    receipt = reply.get("receipt")
    if not isinstance(receipt, dict):
        raise PaymentProviderError("a completed Lava invoice without its receipt")
    charged = money(receipt.get("amount"), receipt.get("currency"))
    # Lava's invoice does not show refunds: they come as notices (adapters/lava/notices.py).
    return Charged(amount=charged, refunded=Money.zero(charged.currency))
