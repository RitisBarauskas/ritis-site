"""The Lava adapter against Lava's API as its specification has it (tests/lava_simulator.py)."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import httpx
import pytest

from ritis_api.adapters.lava import LavaClient, LavaPaymentProvider
from ritis_api.adapters.lava.provider import money
from ritis_api.domain.booking import BookingFormat
from ritis_api.domain.identifiers import OrderId
from ritis_api.domain.money import Currency, Money
from ritis_api.domain.payment import Charged, NotCharged, Outcome, PaymentAttempt
from ritis_api.ports.payments import CheckoutRequest, OrderNotFoundError, PaymentProviderError
from tests.fakes import NOW
from tests.lava_simulator import OFFERS, LavaSimulator

EMAIL = "anna.private@example.com"
PRICE = Money(20000, Currency.EUR)


def request(
    amount: Money = PRICE,
    booking_format: BookingFormat = BookingFormat.START,
    language: str = "ru",
) -> CheckoutRequest:
    return CheckoutRequest(
        order_id=OrderId("order-1"),
        booking_format=booking_format,
        amount=amount,
        customer_email=EMAIL,
        return_url="https://api.ritis.dev/api/payments/lava/return?booking=b&lang=ru",
        language=language,
    )


def attempt(payment_id: str | None) -> PaymentAttempt:
    return PaymentAttempt(
        order_id=OrderId("order-1"),
        provider="lava",
        price=Money(20000, Currency.EUR),
        created_at=NOW,
        provider_payment_id=payment_id,
    )


def test_an_invoice_is_opened_on_the_format_s_offer_for_the_booked_amount() -> None:
    lava = LavaSimulator()

    checkout = lava.provider().open_checkout(
        request(Money(5_000_000, Currency.RUB), BookingFormat.LAUNCH)
    )

    (sent,) = lava.requests
    assert sent == {
        "email": EMAIL,
        "offerId": OFFERS[BookingFormat.LAUNCH],
        "currency": "RUB",
        "amount": 50000.0,
        "buyerLanguage": "RU",
        "successful_return_url": request().return_url,
        "failure_return_url": request().return_url,
        "cancel_return_url": request().return_url,
    }
    assert (
        checkout.checkout_url
        == f"https://app.lava.top/products/checkout/{checkout.provider_payment_id}"
    )
    assert checkout.provider_payment_id in lava.invoices


@pytest.mark.parametrize(("language", "lava_language"), [("ru", "RU"), ("en", "EN"), ("ka", "EN")])
def test_the_checkout_speaks_the_customer_s_language_or_english(
    language: str, lava_language: str
) -> None:
    lava = LavaSimulator()

    lava.provider().open_checkout(request(language=language))

    assert lava.requests[0]["buyerLanguage"] == lava_language


@pytest.mark.parametrize("cents", [1, 19999, 20000, 123456789])
def test_an_amount_goes_out_and_comes_back_exact(cents: int) -> None:
    lava = LavaSimulator()
    provider = lava.provider()
    price = Money(cents, Currency.EUR)
    checkout = provider.open_checkout(request(price))
    lava.approve(checkout.provider_payment_id)

    assert provider.report(attempt(checkout.provider_payment_id)) == Charged(
        price, Money.zero(Currency.EUR)
    )


def test_lari_are_not_sent_to_lava() -> None:
    lava = LavaSimulator()

    with pytest.raises(PaymentProviderError, match="does not take GEL"):
        lava.provider().open_checkout(request(Money(60000, Currency.GEL)))

    assert lava.requests == []


def test_a_format_without_a_lava_offer_is_not_sent() -> None:
    lava = LavaSimulator()
    provider = LavaPaymentProvider(
        lava.client(), {BookingFormat.START: OFFERS[BookingFormat.START]}
    )

    with pytest.raises(PaymentProviderError, match="no Lava product for launch"):
        provider.open_checkout(request(booking_format=BookingFormat.LAUNCH))

    assert lava.requests == []


def test_lava_s_refusal_is_named_without_what_it_repeats_of_the_request() -> None:
    # Lava's error text repeats the request, the customer's email in it.
    lava = LavaSimulator()
    lava.next_answer = (
        400,
        f'{{"error": "bad {EMAIL}", "details": {{"email": "invalid {EMAIL}"}}}}',
    )

    with pytest.raises(PaymentProviderError) as refused:
        lava.provider().open_checkout(request())

    assert str(refused.value) == "Lava /api/v3/invoice: HTTP 400 (fields: email)"
    assert EMAIL not in str(refused.value)


def test_a_wrong_api_key_is_a_provider_error() -> None:
    lava = LavaSimulator()
    provider = LavaPaymentProvider(lava.client(api_key="x" * 64), OFFERS)

    with pytest.raises(PaymentProviderError, match="HTTP 401"):
        provider.open_checkout(request())


@pytest.mark.parametrize(
    "answer",
    [
        (201, "not json"),
        (201, "[]"),
        (201, '{"id": "6f1c4d8e-2b7a-4c39-9e5d-0a8b7c6d5e4f"}'),
        (201, '{"id": "6f1c4d8e-2b7a-4c39-9e5d-0a8b7c6d5e4f", "paymentUrl": "http://pay"}'),
        (201, '{"id": "../products", "paymentUrl": "https://pay"}'),
        (502, "<html>Bad gateway</html>"),
    ],
    ids=["not json", "not an object", "no url", "plain http", "id not a uuid", "gateway"],
)
def test_an_answer_that_opens_no_checkout_is_a_provider_error(answer: tuple[int, str]) -> None:
    lava = LavaSimulator()
    lava.next_answer = answer

    with pytest.raises(PaymentProviderError):
        lava.provider().open_checkout(request())


def test_lava_out_of_reach_is_a_provider_error() -> None:
    def down(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out")

    client = LavaClient(httpx.Client(transport=httpx.MockTransport(down)), api_key="k" * 64)

    with pytest.raises(PaymentProviderError, match="ConnectTimeout"):
        LavaPaymentProvider(client, OFFERS).open_checkout(request())


def test_an_invoice_in_payment_is_still_pending() -> None:
    lava = LavaSimulator()
    provider = lava.provider()
    checkout = provider.open_checkout(request())
    lava.start(checkout.provider_payment_id)

    assert provider.report(attempt(checkout.provider_payment_id)) == NotCharged(Outcome.PENDING)


@pytest.mark.parametrize(
    "reply",
    [
        '{"id": "%s", "status": "HELD"}',
        '{"id": "%s", "status": "COMPLETED"}',
        '{"id": "%s", "status": "COMPLETED", "receipt": {"amount": 200.001, "currency": "EUR"}}',
        '{"id": "%s", "status": "COMPLETED", "receipt": {"amount": "200", "currency": "EUR"}}',
        '{"id": "%s", "status": "COMPLETED", "receipt": {"amount": -1, "currency": "EUR"}}',
        '{"id": "%s", "status": "COMPLETED", "receipt": {"amount": 200, "currency": "XYZ"}}',
        '{"id": "00000000-0000-4000-8000-000000000000", "status": "NEW"}',
    ],
    ids=[
        "unknown status",
        "no receipt",
        "a part of a cent",
        "text",
        "negative",
        "currency",
        "another invoice",
    ],
)
def test_a_report_we_cannot_trust_is_a_provider_error(reply: str) -> None:
    lava = LavaSimulator()
    invoice = "6f1c4d8e-2b7a-4c39-9e5d-0a8b7c6d5e4f"
    lava.next_answer = (200, reply.replace("%s", invoice))

    with pytest.raises(PaymentProviderError):
        lava.provider().report(attempt(invoice))


def test_an_invoice_lava_does_not_know_is_not_found() -> None:
    with pytest.raises(OrderNotFoundError):
        LavaSimulator().provider().report(attempt("00000000-0000-4000-8000-000000000000"))


@pytest.mark.parametrize("payment_id", [None, "../../api/v2/products", "6F1C4D8E-2B7A-4C39-9E5D"])
def test_an_attempt_without_a_lava_invoice_is_never_sent(payment_id: str | None) -> None:
    lava = LavaSimulator()

    with pytest.raises(PaymentProviderError):
        lava.provider().report(attempt(payment_id))

    assert lava.requests == []


def test_an_invoice_id_is_read_in_its_one_spelling() -> None:
    lava = LavaSimulator()
    provider = lava.provider()
    checkout = provider.open_checkout(request())
    lava.approve(checkout.provider_payment_id)

    upper = replace(
        attempt(checkout.provider_payment_id),
        provider_payment_id=checkout.provider_payment_id.upper(),
    )

    assert isinstance(provider.report(upper), Charged)


@pytest.mark.parametrize(
    ("amount", "minor"),
    [(200, 20000), (200.0, 20000), (199.99, 19999), (0.1, 10), (20000.5, 2000050)],
)
def test_lava_s_amounts_become_exact_minor_units(amount: float, minor: int) -> None:
    assert money(amount, "EUR") == Money(minor, Currency.EUR)


@pytest.mark.parametrize("amount", [True, "1", None, 0.001, float("nan"), float("inf"), -0.01])
def test_what_is_no_amount_is_refused(amount: object) -> None:
    with pytest.raises(PaymentProviderError):
        money(amount, "EUR")


@pytest.mark.parametrize(
    ("amount", "lifetime"),
    [
        (Money(2_000_000, Currency.RUB), timedelta(hours=24)),
        (Money(20000, Currency.EUR), timedelta(minutes=15)),
        (Money(22000, Currency.USD), timedelta(minutes=15)),
    ],
)
def test_a_checkout_lives_as_long_as_lava_s_payment_link(
    amount: Money, lifetime: timedelta
) -> None:
    # Lava's FAQ. Its invoice never shows the end: read on 09.12, an unpaid one in euros was
    # still IN_PROGRESS 22 minutes after it was opened.
    checkout = LavaSimulator().provider().open_checkout(request(amount))

    assert checkout.lifetime == lifetime
