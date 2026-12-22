from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from ritis_api.adapters.lava import LavaNotices
from ritis_api.adapters.memory import InMemoryBookingRepository
from ritis_api.app.confirm_payment import ConfirmPayment
from ritis_api.app.deliver_notices import DeliverNotices
from ritis_api.app.record_transfer import RecordTransfer
from ritis_api.domain.identifiers import OrderId
from ritis_api.http.app import create_app
from ritis_api.http.lava import lava_checkout_settings
from tests.conftest import CATALOG_WITH_LARI, make_open_booking, make_sweep
from tests.fakes import Clock, FakeProvider, RecordingNotifier

WEBHOOK_KEY = "w" * 40
KEY = {"Idempotency-Key": "key-0000000000000001"}
SWEEP_TOKEN = "s" * 40
OWNER_TOKEN = "o" * 40
FORM: dict[str, Any] = {
    "format": "foundation",
    "name": "Анна",
    "contact": "@anna",
    "email": "client@example.com",
    "about": "MVP на FastAPI",
    "links": "",
    "consent": True,
    "start_immediately": True,
    "language": "ru",
}


@pytest.fixture
def client(
    repository: InMemoryBookingRepository,
    provider: FakeProvider,
    confirm_payment: ConfirmPayment,
    notifier: RecordingNotifier,
    clock: Clock,
) -> TestClient:
    # The same URL builder as the composition root, so the URLs handed out match the routes.
    settings = lava_checkout_settings("https://ritis.dev")
    open_booking = make_open_booking(
        repository,
        provider,
        clock,
        confirm_payment,
        settings,
        catalog=CATALOG_WITH_LARI,
        notifier=notifier,
    )
    app = create_app(
        open_booking=open_booking,
        confirm_payment=confirm_payment,
        lava_notices=LavaNotices(WEBHOOK_KEY),
        sweep=make_sweep(repository, confirm_payment, notifier, clock),
        record_transfer=RecordTransfer(
            repository=repository,
            notices=DeliverNotices(repository=repository, notifier=notifier),
            clock=clock,
        ),
        meeting_inbox=notifier,
        site_url="https://ritis.dev/",
        sweep_token=SWEEP_TOKEN,
        owner_token=OWNER_TOKEN,
    )
    return TestClient(app, follow_redirects=False)


def create(client: TestClient, **fields: Any) -> dict[str, Any]:
    response = client.post("/api/bookings", json={**FORM, **fields}, headers=KEY)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def last_order(provider: FakeProvider) -> OrderId:
    return provider.checkout_requests[-1].order_id


AUTH = {"X-Api-Key": WEBHOOK_KEY}


def payment_event(invoice: str, event: str = "payment.success") -> dict[str, Any]:
    # As Lava sends it (the specification's example), the fields we do not read included.
    return {
        "eventType": event,
        "product": {"id": "ad0b8eee-3c5f-44d1-8a1b-375c21430af7", "title": "Технический старт"},
        "contractId": invoice,
        "buyer": {"email": "client@example.com"},
        "amount": 200.0,
        "currency": "EUR",
        "timestamp": "2026-12-09T10:00:00Z",
        "status": "completed" if event == "payment.success" else "failed",
        "errorMessage": "",
    }
