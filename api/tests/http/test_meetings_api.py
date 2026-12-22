from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from ritis_api.domain.booking import BookingFormat, Language
from ritis_api.domain.meeting import MeetingRequest
from tests.fakes import FakeProvider, RecordingNotifier

FORM: dict[str, Any] = {
    "format": "launch",
    "name": " Анна ",
    "contact": "@anna",
    "convenient_time": "будни после 18:00",
    "about": "MVP на FastAPI",
    "language": "ru",
    "website": "",
}


def test_a_request_reaches_the_owner_whole_and_asks_for_no_payment(
    client: TestClient, notifier: RecordingNotifier, provider: FakeProvider
) -> None:
    response = client.post("/api/meetings", json=FORM)

    assert (response.status_code, response.content) == (204, b"")
    assert notifier.meetings == [
        MeetingRequest(
            name="Анна",
            contact="@anna",
            convenient_time="будни после 18:00",
            about="MVP на FastAPI",
            language=Language.RU,
            booking_format=BookingFormat.LAUNCH,
        )
    ]
    assert provider.checkout_requests == []


def test_a_name_and_a_contact_are_enough(client: TestClient, notifier: RecordingNotifier) -> None:
    form = {"name": "Anna", "contact": "@anna", "language": "en", "format": None}

    assert client.post("/api/meetings", json=form).status_code == 204
    assert notifier.meetings[0].booking_format is None


def test_a_request_the_messenger_refused_is_a_failure(
    client: TestClient, notifier: RecordingNotifier
) -> None:
    notifier.broken = True

    response = client.post("/api/meetings", json=FORM)

    # It is stored nowhere: a visitor told «sent» would wait for an answer that never comes.
    assert (response.status_code, response.json()) == (502, {"detail": "owner_not_reached"})


@pytest.mark.parametrize(
    "change",
    [
        {"name": "   "},
        {"contact": "@"},
        {"convenient_time": "x" * 201},
        {"about": "x" * 2001},
        {"format": "teardown"},
        {"language": "de"},
        {"website": "http://spam.example"},
        {"email": "client@example.com"},
    ],
    ids=[
        "blank-name",
        "short-contact",
        "long-time",
        "long-about",
        "unknown-format",
        "unknown-language",
        "honeypot",
        "unknown-field",
    ],
)
def test_a_bad_form_does_not_reach_the_owner(
    client: TestClient, notifier: RecordingNotifier, change: dict[str, Any]
) -> None:
    response = client.post("/api/meetings", json={**FORM, **change})

    assert response.status_code == 422
    assert notifier.meetings == []
