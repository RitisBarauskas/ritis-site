from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ritis_api.adapters.memory import InMemoryBookingRepository
from ritis_api.domain.booking import Booking, BookingStatus
from ritis_api.domain.identifiers import BookingId
from ritis_api.http.lava import NOTICE_PATH, RETURN_PATH, WRONG_KEY
from ritis_api.ports.payments import PaymentProviderError
from ritis_api.ports.storage import StorageUnavailableError
from tests.fakes import FakeProvider, RecordingNotifier, payment_id
from tests.http.conftest import AUTH, WEBHOOK_KEY, create, last_order, payment_event

LOGGER = "ritis_api.http.lava"
REFUND_ID = "7ea82675-4ded-4133-95a7-a6efbaf165cc"
CHARGEBACK_ID = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"


def refund_event(
    invoice: str, refund_type: str = "full", refund_id: str = REFUND_ID
) -> dict[str, Any]:
    return {
        "event_id": refund_id,
        "event_type": "refund.success",
        "created_at": "2026-12-09T10:00:00Z",
        "data": {
            "refund_id": refund_id,
            "parent_invoice_id": invoice,
            "refund_type": refund_type,
            "initiator": "creator",
            "amount": 200.0,
            "currency": "EUR",
        },
    }


def chargeback_event(invoice: str) -> dict[str, Any]:
    return {
        "event_id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
        "event_type": "chargeback.initiated",
        "created_at": "2026-12-09T10:00:00Z",
        "data": {
            "chargeback_id": CHARGEBACK_ID,
            "parent_invoice_id": invoice,
            "reason_category": "fraud",
            "amount": 200.0,
            "currency": "EUR",
        },
    }


def status(repository: InMemoryBookingRepository, booking: dict[str, Any]) -> BookingStatus:
    return repository.get(BookingId(booking["id"])).status


def test_a_wrong_key_has_an_alert_of_its_own_not_the_errors_one(
    client: TestClient, provider: FakeProvider, caplog: pytest.LogCaptureFixture
) -> None:
    create(client)
    event = payment_event(payment_id(last_order(provider)))

    def logged(headers: dict[str, str]) -> list[tuple[str, str]]:
        caplog.clear()
        client.post(NOTICE_PATH, json=event, headers=headers)
        return [(r.levelname, r.getMessage()) for r in caplog.records if r.name == LOGGER]

    # Lava's notices after a rotation half done: refunds and chargebacks come no other way.
    # Anyone can send a wrong key, so it must not reach the errors alert.
    assert logged({"X-Api-Key": WEBHOOK_KEY + "x"}) == [("WARNING", WRONG_KEY)]
    assert logged({"X-Api-Key": ""}) == [("WARNING", WRONG_KEY)]
    # No key at all: the cheapest request a scanner makes, never an error either.
    assert logged({}) == [("WARNING", "rejected a Lava notice without a webhook key")]


def test_the_wrong_key_alert_matches_the_line_and_comes_while_lava_still_resends() -> None:
    main_tf = (Path(__file__).parents[3] / "infra" / "main.tf").read_text(encoding="utf-8")
    start = main_tf.index('resource "google_monitoring_alert_policy" "lava_wrong_key" {')
    policy = main_tf[start : main_tf.index("\n}\n", start)]
    clauses = policy[policy.index("join(") : policy.index("])")]

    # Exactly the API's line from this service, at any level: the line is a WARNING.
    assert re.findall(r'^ +"(.+)",$', clauses, re.MULTILINE) == [
        'resource.type=\\"cloud_run_revision\\"',
        'resource.labels.service_name=\\"${google_cloud_run_v2_service.api.name}\\"',
        f'jsonPayload.message=\\"{WRONG_KEY}\\"',
    ]
    # One email per period at most: a stranger's wrong key must not silence Lava's own for
    # longer than Lava resends a notice (about five hours).
    period = re.search(r'period = "(\d+)s"', policy)
    assert period is not None
    assert int(period.group(1)) <= 3600


def test_the_key_is_checked_before_the_body_is_parsed(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    # A stranger learns nothing of what a notice holds; Lava's own we cannot read is an error.
    for body in (b"not json", b"[1]"):
        assert client.post(NOTICE_PATH, content=body).status_code == 401
        caplog.clear()
        response = client.post(
            NOTICE_PATH, content=body, headers={**AUTH, "Content-Type": "text/plain"}
        )
        assert response.status_code == 400
        assert [r.levelname for r in caplog.records if r.name == LOGGER] == ["ERROR"]


def test_a_notice_without_the_webhook_key_changes_nothing(
    client: TestClient, provider: FakeProvider, repository: InMemoryBookingRepository
) -> None:
    booking = create(client)
    provider.approve(last_order(provider))
    invoice = payment_id(last_order(provider))

    for headers in ({}, {"X-Api-Key": "w" * 39}, {"X-Api-Key": WEBHOOK_KEY + "x"}):
        response = client.post(NOTICE_PATH, json=payment_event(invoice), headers=headers)
        assert response.status_code == 401
    assert status(repository, booking) is BookingStatus.AWAITING_PAYMENT
    assert provider.report_calls == 0


def test_a_paid_notice_settles_the_booking_from_what_the_provider_says(
    client: TestClient,
    provider: FakeProvider,
    repository: InMemoryBookingRepository,
    notifier: RecordingNotifier,
) -> None:
    booking = create(client)
    provider.approve(last_order(provider))

    response = client.post(
        NOTICE_PATH, json=payment_event(payment_id(last_order(provider))), headers=AUTH
    )

    assert (response.status_code, response.text) == (200, "OK")
    assert status(repository, booking) is BookingStatus.PAID
    assert (notifier.paid, notifier.refunded, notifier.review) == ([booking["id"]], [], [])


def test_a_notice_is_only_a_signal_the_provider_is_asked(
    client: TestClient, provider: FakeProvider, repository: InMemoryBookingRepository
) -> None:
    # "Paid", says the notice; Lava itself says the invoice is unpaid.
    booking = create(client)

    response = client.post(
        NOTICE_PATH, json=payment_event(payment_id(last_order(provider))), headers=AUTH
    )

    # Any status but 2xx: Lava sends it again, by when its invoice may show the payment.
    assert response.status_code == 409
    assert status(repository, booking) is BookingStatus.AWAITING_PAYMENT


def test_a_failed_payment_notice_declines_the_booking(
    client: TestClient, provider: FakeProvider, repository: InMemoryBookingRepository
) -> None:
    booking = create(client)
    provider.decline(last_order(provider))
    invoice = payment_id(last_order(provider))

    response = client.post(NOTICE_PATH, json=payment_event(invoice, "payment.failed"), headers=AUTH)

    assert response.status_code == 200
    assert status(repository, booking) is BookingStatus.DECLINED


def test_a_full_refund_refunds_the_booking_and_tells_the_owner(
    client: TestClient,
    provider: FakeProvider,
    repository: InMemoryBookingRepository,
    notifier: RecordingNotifier,
) -> None:
    booking = create(client)
    provider.approve(last_order(provider))
    invoice = payment_id(last_order(provider))
    client.post(NOTICE_PATH, json=payment_event(invoice), headers=AUTH)

    for _ in range(2):  # Lava sends a notice again until it hears back: twice is once
        response = client.post(NOTICE_PATH, json=refund_event(invoice), headers=AUTH)
        assert response.status_code == 200

    assert status(repository, booking) is BookingStatus.REFUNDED
    assert (notifier.paid, notifier.refunded) == ([booking["id"]], [booking["id"]])


def test_a_refund_ahead_of_its_payment_is_read_and_recorded_in_order(
    client: TestClient, provider: FakeProvider, repository: InMemoryBookingRepository
) -> None:
    # The payment's notice has not come yet, but Lava says the invoice is paid.
    booking = create(client)
    provider.approve(last_order(provider))

    response = client.post(
        NOTICE_PATH, json=refund_event(payment_id(last_order(provider))), headers=AUTH
    )

    assert response.status_code == 200
    assert status(repository, booking) is BookingStatus.REFUNDED


def test_a_refund_of_an_invoice_not_paid_yet_is_asked_again(
    client: TestClient, provider: FakeProvider, repository: InMemoryBookingRepository
) -> None:
    booking = create(client)

    response = client.post(
        NOTICE_PATH, json=refund_event(payment_id(last_order(provider))), headers=AUTH
    )

    # Any status but 2xx: Lava sends it again later.
    assert response.status_code == 409
    assert status(repository, booking) is BookingStatus.AWAITING_PAYMENT


@pytest.mark.parametrize(
    ("event", "reason"),
    [
        (
            lambda invoice: refund_event(invoice, "partial"),
            f"a part of the charge was refunded ({REFUND_ID})",
        ),
        (
            chargeback_event,
            f"the customer's bank disputes the charge (chargeback) ({CHARGEBACK_ID})",
        ),
    ],
    ids=["partial refund", "chargeback"],
)
def test_what_only_a_human_can_settle_is_flagged_once(
    client: TestClient,
    provider: FakeProvider,
    repository: InMemoryBookingRepository,
    notifier: RecordingNotifier,
    event: Any,
    reason: str,
) -> None:
    booking = create(client)
    provider.approve(last_order(provider))
    order = last_order(provider)
    client.post(NOTICE_PATH, json=payment_event(payment_id(order)), headers=AUTH)

    for _ in range(2):
        response = client.post(NOTICE_PATH, json=event(payment_id(order)), headers=AUTH)
        assert response.status_code == 200

    stored = repository.get(BookingId(booking["id"]))
    assert stored.status is BookingStatus.NEEDS_REVIEW
    assert stored.review_reason == f"order {order}: {reason}"
    assert (notifier.paid, notifier.review) == ([booking["id"]], [booking["id"]])


def test_a_second_partial_refund_is_a_case_of_its_own(
    client: TestClient,
    provider: FakeProvider,
    repository: InMemoryBookingRepository,
    notifier: RecordingNotifier,
) -> None:
    booking = create(client)
    provider.approve(last_order(provider))
    order = last_order(provider)
    client.post(NOTICE_PATH, json=payment_event(payment_id(order)), headers=AUTH)

    for refund_id in ("refund-1", "refund-2"):
        payload = refund_event(payment_id(order), "partial", refund_id)
        assert client.post(NOTICE_PATH, json=payload, headers=AUTH).status_code == 200

    stored = repository.get(BookingId(booking["id"]))
    assert stored.review_reason == (
        f"order {order}: a part of the charge was refunded (refund-1); "
        f"order {order}: a part of the charge was refunded (refund-2)"
    )
    assert notifier.review == [booking["id"], booking["id"]]


def test_a_partial_refund_ahead_of_its_payment_notice_finds_the_payment_first(
    client: TestClient,
    provider: FakeProvider,
    repository: InMemoryBookingRepository,
    notifier: RecordingNotifier,
) -> None:
    booking = create(client)
    provider.approve(last_order(provider))
    order = last_order(provider)

    client.post(NOTICE_PATH, json=refund_event(payment_id(order), "partial"), headers=AUTH)
    client.post(NOTICE_PATH, json=payment_event(payment_id(order)), headers=AUTH)

    # One payment, recorded as one, and the refund flagged; not "a second payment".
    stored = repository.get(BookingId(booking["id"]))
    assert stored.review_reason == f"order {order}: a part of the charge was refunded ({REFUND_ID})"
    assert notifier.paid == [booking["id"]]


def test_an_invoice_of_no_booking_is_acknowledged(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    # Lava must not keep sending it. Money for no booking is an error for the owner's alert;
    # anything else of it is not.
    invoice = "00000000-0000-4000-8000-000000000000"
    for payload in (
        payment_event(invoice, "payment.failed"),
        refund_event(invoice),
        chargeback_event(invoice),
    ):
        assert client.post(NOTICE_PATH, json=payload, headers=AUTH).status_code == 200
    assert {r.levelname for r in caplog.records if r.name == "ritis_api.http.lava"} == {"WARNING"}

    caplog.clear()
    assert client.post(NOTICE_PATH, json=payment_event(invoice), headers=AUTH).status_code == 200
    assert [r.levelname for r in caplog.records if r.name == "ritis_api.http.lava"] == ["ERROR"]


def test_events_of_subscriptions_are_acknowledged_and_ignored(
    client: TestClient, provider: FakeProvider
) -> None:
    create(client)
    for event in ("subscription.cancelled", "subscription.recurring.payment.success"):
        payload = payment_event(payment_id(last_order(provider)), event)
        assert client.post(NOTICE_PATH, json=payload, headers=AUTH).status_code == 200
    assert provider.report_calls == 0


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"eventType": "payment.success"},
        {"eventType": "payment.success", "contractId": "../../api/v2/products"},
        {"event_type": "refund.success"},
        {"event_type": "refund.success", "data": {"parent_invoice_id": 7}},
        {"event_type": 7},
    ],
    ids=["empty", "no contract", "not an id", "no data", "id not a uuid", "type not text"],
)
def test_a_notice_we_cannot_read_is_refused(
    client: TestClient, payload: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    assert client.post(NOTICE_PATH, json=payload, headers=AUTH).status_code == 400
    # Lava's own, as its key says: Lava gives up on it after about five hours.
    assert [r.levelname for r in caplog.records if r.name == LOGGER] == ["ERROR"]


def test_a_notice_nested_too_deep_to_read_is_refused_not_a_crash(client: TestClient) -> None:
    for body in (b"[" * 20000, b'{"a":' * 6000):
        answer = client.post(
            NOTICE_PATH, content=body, headers={**AUTH, "Content-Type": "application/json"}
        )
        assert answer.status_code == 400


@pytest.mark.parametrize("failure", ["provider", "store"])
def test_a_notice_that_cannot_be_recorded_is_not_acknowledged(
    client: TestClient,
    provider: FakeProvider,
    repository: InMemoryBookingRepository,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    # Only an answer other than 2xx makes Lava send a notice again, and refunds and
    # chargebacks come no other way.
    booking = create(client)
    order = last_order(provider)
    provider.approve(order)
    if failure == "provider":
        provider.failing[order] = PaymentProviderError("timeout")
    else:

        def unreachable(_: Booking) -> None:
            raise StorageUnavailableError("ServiceUnavailable")

        monkeypatch.setattr(repository, "save", unreachable)

    for event in (payment_event(payment_id(order)), refund_event(payment_id(order))):
        answer = client.post(NOTICE_PATH, json=event, headers=AUTH)
        assert answer.status_code == {"provider": 502, "store": 503}[failure]
    assert status(repository, booking) is BookingStatus.AWAITING_PAYMENT


@pytest.mark.parametrize(
    ("lang", "page"),
    [
        ("ru", "https://ritis.dev/booking/"),
        ("ka", "https://ritis.dev/ka/booking/"),
        ("xx", "https://ritis.dev/booking/"),
    ],
)
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_the_customer_comes_back_to_the_booking_page(
    client: TestClient, lang: str, page: str, method: str
) -> None:
    booking = "0" * 31 + "1"
    # Lava adds its own invoice id and status: nothing in them is read.
    response = client.request(
        method,
        RETURN_PATH.format(language=lang, booking_id=booking),
        params={"invoiceId": "x", "status": "success", "lang": "ka"},
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"{page}?id={booking}"


def test_the_address_lava_is_given_brings_the_customer_back(
    client: TestClient, provider: FakeProvider
) -> None:
    booking = create(client, language="en")
    given = provider.checkout_requests[-1].return_url

    assert given.startswith("https://ritis.dev/api/")
    response = client.get(given.removeprefix("https://ritis.dev"))

    assert response.status_code == 303
    assert response.headers["location"] == f"https://ritis.dev/en/booking/?id={booking['id']}"


def test_a_return_without_a_booking_of_ours_lands_on_an_error(client: TestClient) -> None:
    response = client.get(RETURN_PATH.format(language="en", booking_id="evil.example"))

    assert response.headers["location"] == "https://ritis.dev/en/booking/?error=not_found"
