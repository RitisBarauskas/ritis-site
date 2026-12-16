from __future__ import annotations

from typing import Any

import pytest

from ritis_api.adapters.lava import InvalidNoticeError, LavaEvent, LavaNotices, Notice

INVOICE = "c5a0cacc-3453-44b0-9532-aa492f1ba191"
REFUND = "7ea82675-4ded-4133-95a7-a6efbaf165cc"
NOTICES = LavaNotices("w" * 40)


def test_only_the_webhook_key_is_authentic() -> None:
    assert NOTICES.authentic("w" * 40)
    for given in (None, "", "w" * 39, "w" * 41, "W" * 40, " " + "w" * 40):
        assert not NOTICES.authentic(given)


def test_an_empty_webhook_key_is_refused() -> None:
    # It would take a notice that carries no key for an authentic one.
    with pytest.raises(ValueError, match="no webhook key"):
        LavaNotices("")


def refund(refund_type: str | None) -> dict[str, Any]:
    data = {"parent_invoice_id": INVOICE, "refund_id": REFUND}
    if refund_type is not None:
        data["refund_type"] = refund_type
    return {"event_type": "refund.success", "data": data}


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (
            {"eventType": "payment.success", "contractId": INVOICE},
            Notice(LavaEvent.PAID, INVOICE),
        ),
        (
            {"eventType": "payment.failed", "contractId": INVOICE},
            Notice(LavaEvent.PAYMENT_FAILED, INVOICE),
        ),
        (refund("full"), Notice(LavaEvent.REFUNDED, INVOICE, REFUND)),
        (refund("partial"), Notice(LavaEvent.REFUNDED_IN_PART, INVOICE, REFUND)),
        # A refund that does not say it is whole is not taken for one.
        (refund(None), Notice(LavaEvent.REFUNDED_IN_PART, INVOICE, REFUND)),
        (
            {
                "event_type": "chargeback.initiated",
                "data": {"parent_invoice_id": INVOICE, "chargeback_id": "cb-1"},
            },
            Notice(LavaEvent.CHARGEBACK, INVOICE, "cb-1"),
        ),
    ],
)
def test_reads_what_the_notice_is_about(payload: dict[str, Any], expected: Notice) -> None:
    assert NOTICES.read(payload) == expected


@pytest.mark.parametrize(
    "payload",
    [
        {"eventType": "subscription.cancelled", "contractId": INVOICE},
        {"eventType": "subscription.recurring.payment.success", "contractId": "not-even-an-id"},
        {"event_type": "payout.success", "data": {}},
    ],
)
def test_events_no_booking_holds_are_left_alone(payload: dict[str, Any]) -> None:
    assert NOTICES.read(payload) == Notice(LavaEvent.OTHER, None)


OURS, THEIRS = "ad0b8eee-3c5f-44d1-8a1b-375c21430af7", "00000000-0000-4000-8000-00000000000a"


def sold(event: str, product: str) -> dict[str, Any]:
    if event.startswith("payment"):
        return {"eventType": event, "contractId": INVOICE, "product": {"id": product}}
    case = {"refund_id": REFUND, "chargeback_id": "cb-1", "refund_type": "full"}
    data = {"parent_invoice_id": INVOICE, "product": {"product_id": product}, **case}
    return {"event_type": event, "data": data}


@pytest.mark.parametrize(
    "event", ["payment.success", "payment.failed", "refund.success", "chargeback.initiated"]
)
def test_what_others_of_the_account_sell_is_left_alone(event: str) -> None:
    notices = LavaNotices("w" * 40, [THEIRS])
    assert notices.read(sold(event, THEIRS)) == Notice(LavaEvent.OTHER, None)
    assert notices.read(sold(event, THEIRS.upper())) == Notice(LavaEvent.OTHER, None)
    # Ours, and one nobody named, which may be ours and is not to go unheard.
    for product in (OURS, "00000000-0000-4000-8000-00000000000b"):
        assert notices.read(sold(event, product)).payment_id == INVOICE


@pytest.mark.parametrize("product", [None, "x", {}, {"id": None}, {"id": ["x"]}])
def test_a_notice_that_does_not_say_what_was_sold_is_read_all_the_same(product: object) -> None:
    said = {"eventType": "payment.success", "contractId": INVOICE, "product": product}
    assert LavaNotices("w" * 40, [THEIRS]).read(said) == Notice(LavaEvent.PAID, INVOICE)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"eventType": ["payment.success"], "contractId": INVOICE},
        {"eventType": None, "contractId": INVOICE},
        {"event_type": {"name": "refund.success"}, "data": {}},
        {"event_type": "refund.success", "data": "not an object"},
        # A case without its own id could not be told from the next one of its kind.
        {"event_type": "refund.success", "data": {"parent_invoice_id": INVOICE}},
        {"event_type": "refund.success", "data": {"parent_invoice_id": INVOICE, "refund_id": ""}},
        {
            "event_type": "chargeback.initiated",
            "data": {"parent_invoice_id": INVOICE, "chargeback_id": "x" * 65},
        },
        # The id goes into the booking's flag, where "; " parts one case from the next.
        {
            "event_type": "chargeback.initiated",
            "data": {"parent_invoice_id": INVOICE, "chargeback_id": "a; b"},
        },
        {"eventType": "payment.success", "contractId": "not-an-invoice"},
    ],
)
def test_a_notice_it_cannot_read_is_refused(payload: dict[str, Any]) -> None:
    with pytest.raises(InvalidNoticeError):
        NOTICES.read(payload)


def test_an_invoice_id_is_read_in_its_one_spelling() -> None:
    notice = NOTICES.read({"eventType": "payment.success", "contractId": INVOICE.upper()})

    assert notice.payment_id == INVOICE
