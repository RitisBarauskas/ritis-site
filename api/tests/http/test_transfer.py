"""The owner's record of a bank transfer: only with the owner's token."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.fakes import NOW, FakeProvider, RecordingNotifier
from tests.http.conftest import FORM, KEY, OWNER_TOKEN, SWEEP_TOKEN, create

OWNER = {"Authorization": f"Bearer {OWNER_TOKEN}"}


def path(booking_id: str) -> str:
    return f"/api/internal/bookings/{booking_id}/transfer"


def in_lari(client: TestClient) -> dict[str, Any]:
    # Georgian pages sell in lari, paid by transfer: no email asked.
    return create(client, language="ka", email=None)


def test_a_booking_in_lari_shows_the_transfer_and_no_checkout(
    client: TestClient, provider: FakeProvider, notifier: RecordingNotifier
) -> None:
    booking = in_lari(client)

    assert (booking["payment"], booking["checkout_url"]) == ("transfer", None)
    # The page names the moment the transfer must arrive by.
    assert datetime.fromisoformat(booking["transfer_by"]) == NOW + timedelta(days=14)
    assert (booking["amount_minor"], booking["currency"]) == (60000, "GEL")
    assert booking["can_retry_payment"] is False
    assert provider.checkout_requests == []
    assert notifier.awaiting_transfer == [booking["id"]]


def test_the_owner_records_what_arrived(client: TestClient, notifier: RecordingNotifier) -> None:
    booking = in_lari(client)

    answer = client.post(path(booking["id"]), json={"received_minor": 60000}, headers=OWNER)

    assert answer.status_code == 200
    assert (answer.json()["id"], answer.json()["status"]) == (booking["id"], "paid")
    assert client.get(f"/api/bookings/{booking['id']}").json()["status"] == "paid"
    assert notifier.paid == [booking["id"]]


@pytest.mark.parametrize(
    "authorization",
    [None, "", f"Bearer {SWEEP_TOKEN}", f"Bearer {OWNER_TOKEN}x", OWNER_TOKEN],
    ids=["none", "empty", "the sweep's", "longer", "no scheme"],
)
def test_nobody_else_can_mark_a_booking_paid(client: TestClient, authorization: str | None) -> None:
    booking = in_lari(client)
    headers = {} if authorization is None else {"Authorization": authorization}

    answer = client.post(path(booking["id"]), json={"received_minor": 60000}, headers=headers)

    assert answer.status_code == 401
    assert client.get(f"/api/bookings/{booking['id']}").json()["status"] == "awaiting_payment"


def test_a_stranger_learns_nothing_of_what_the_route_takes(client: TestClient) -> None:
    # The token is checked before the body meets the model: no field errors for the
    # unauthorised, sent as the owner's own call sends it.
    answer = client.post(
        path("not-an-id"), json={"note": "x"}, headers={"Authorization": "Bearer x"}
    )

    assert answer.status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"received_minor": 0},
        {"received_minor": -1},
        {"received_minor": 600.5},
        {"received_minor": 60000, "returned_minor": -1},
        {"received_minor": 60000, "note": "x"},
        {"received_minor": 60000, "returned_minor": 60001},
    ],
)
def test_an_amount_that_is_no_amount_is_refused(client: TestClient, body: dict[str, Any]) -> None:
    booking = in_lari(client)

    answer = client.post(path(booking["id"]), json=body, headers=OWNER)

    # Refused as a field, before the booking is looked at.
    assert answer.status_code == 422
    assert isinstance(answer.json()["detail"], list)
    assert client.get(f"/api/bookings/{booking['id']}").json()["status"] == "awaiting_payment"


def test_a_booking_in_lari_with_an_email_is_refused(client: TestClient) -> None:
    answer = client.post("/api/bookings", json={**FORM, "language": "ka"}, headers=KEY)

    assert (answer.status_code, answer.json()) == (422, {"detail": "email_not_taken"})


def test_an_arrival_other_than_the_price_is_refused(client: TestClient) -> None:
    booking = in_lari(client)

    answer = client.post(path(booking["id"]), json={"received_minor": 6000}, headers=OWNER)

    assert (answer.status_code, answer.json()) == (422, {"detail": "not_the_price"})
    assert client.get(f"/api/bookings/{booking['id']}").json()["status"] == "awaiting_payment"


def test_a_booking_paid_by_card_is_refused(client: TestClient) -> None:
    by_card = create(client)

    answer = client.post(path(by_card["id"]), json={"received_minor": 20000}, headers=OWNER)

    assert (answer.status_code, answer.json()) == (409, {"detail": "booking_conflict"})


def test_an_unknown_booking_is_not_found(client: TestClient) -> None:
    answer = client.post(path("f" * 32), json={"received_minor": 60000}, headers=OWNER)

    assert answer.status_code == 404


def test_a_card_booking_without_an_email_is_refused(client: TestClient) -> None:
    answer = client.post("/api/bookings", json={**FORM, "email": None}, headers=KEY)

    assert (answer.status_code, answer.json()) == (422, {"detail": "email_required"})
