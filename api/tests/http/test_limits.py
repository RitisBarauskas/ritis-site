"""What a flood may cost: a ceiling per instance on requests that open orders."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ritis_api.http.limits import RateLimit, TooManyRequestsError
from tests.fakes import FakeProvider
from tests.http.conftest import FORM, create, last_order, signed_notification


@pytest.fixture
def booking_limit() -> RateLimit:
    return RateLimit(per_minute=1)


class Seconds:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_a_minute_lets_its_requests_through_then_refuses() -> None:
    seconds = Seconds()
    limit = RateLimit(per_minute=3, clock=seconds)

    for _ in range(3):
        limit.take()

    with pytest.raises(TooManyRequestsError):
        limit.take()


def test_the_allowance_comes_back_with_time() -> None:
    seconds = Seconds()
    limit = RateLimit(per_minute=3, clock=seconds)
    for _ in range(3):
        limit.take()

    seconds.now = 20.0  # a third of a minute: one request's worth

    limit.take()
    with pytest.raises(TooManyRequestsError):
        limit.take()


def test_only_the_requests_that_open_orders_are_limited(
    client: TestClient, provider: FakeProvider
) -> None:
    booking = create(client)
    another = {"Idempotency-Key": "key-0000000000000002"}

    assert client.post("/api/bookings", json=FORM, headers=another).status_code == 429
    refused = client.post(f"/api/bookings/{booking['id']}/payments")
    assert (refused.status_code, refused.json()) == (429, {"detail": "too_many_requests"})
    assert refused.headers["retry-after"] == "60"
    # The page's poll and the provider's notification never wait on a flood of new orders.
    assert client.get(f"/api/bookings/{booking['id']}").status_code == 200
    provider.approve(last_order(provider))
    notified = client.post(
        "/api/payments/flitt/notification", json=signed_notification(last_order(provider))
    )
    assert notified.status_code == 200
