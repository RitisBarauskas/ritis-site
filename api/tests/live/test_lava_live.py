"""The adapter against Lava itself: what its specification does not settle, its answers do.

Run by hand with the account's key (`uv run pytest -m live`), RITIS_LAVA_API_KEY read as the
app reads it: from the environment, else from api/.env. It opens an invoice nobody pays (no
money moves; Lava reads it back as in progress) and reads it back.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from ritis_api.adapters.lava import LavaClient, LavaPaymentProvider
from ritis_api.domain.booking import BookingFormat
from ritis_api.domain.identifiers import OrderId
from ritis_api.domain.money import Currency, Money
from ritis_api.domain.payment import NotCharged, Outcome, PaymentAttempt
from ritis_api.ports.payments import CheckoutRequest, OrderNotFoundError
from tests.lava_simulator import OFFERS

pytestmark = pytest.mark.live


class _Key(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RITIS_", env_file=Path(__file__).parents[2] / ".env", extra="ignore"
    )
    lava_api_key: SecretStr | None = None


@pytest.fixture
def provider() -> LavaPaymentProvider:
    key = _Key().lava_api_key
    if key is None or not key.get_secret_value():
        # Asked for by name (-m live): a skip would pass for a check that never ran.
        pytest.fail("no RITIS_LAVA_API_KEY in the environment or in api/.env")
    client = LavaClient(httpx.Client(timeout=30), api_key=key.get_secret_value())
    return LavaPaymentProvider(client, OFFERS)


def test_an_invoice_opened_reads_back_as_unpaid(provider: LavaPaymentProvider) -> None:
    price = Money(20000, Currency.EUR)
    checkout = provider.open_checkout(
        CheckoutRequest(
            order_id=OrderId("live-check"),
            booking_format=BookingFormat.START,
            amount=price,
            customer_email="lava-contract-check@example.com",
            return_url="https://ritis.dev/booking/",
            language="ru",
        )
    )
    attempt = PaymentAttempt(
        order_id=OrderId("live-check"),
        provider=provider.name,
        price=price,
        created_at=datetime.now(UTC),
        checkout_url=checkout.checkout_url,
        provider_payment_id=checkout.provider_payment_id,
    )

    assert checkout.checkout_url.startswith("https://")
    assert provider.report(attempt) == NotCharged(Outcome.PENDING)


def test_an_invoice_lava_never_issued_is_not_found(provider: LavaPaymentProvider) -> None:
    attempt = PaymentAttempt(
        order_id=OrderId("live-check"),
        provider=provider.name,
        price=Money(20000, Currency.EUR),
        created_at=datetime.now(UTC),
        provider_payment_id="00000000-0000-4000-8000-000000000000",
    )

    with pytest.raises(OrderNotFoundError):
        provider.report(attempt)
