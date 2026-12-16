"""What Lava's notices say, read only as far as the booking needs.

Lava sends two shapes: a payment event ({"eventType", "contractId", …}) and a refund or a
chargeback ({"event_type", "data": {"parent_invoice_id", …}}). A notice is authentic when it
carries the webhook key set in Lava's cabinet; Lava signs nothing.
"""

from __future__ import annotations

import hmac
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Any

from ritis_api.adapters.lava.provider import invoice_id
from ritis_api.ports.payments import PaymentProviderError


class InvalidNoticeError(Exception):
    """Not a notice from Lava, or not one we can read."""


class LavaEvent(StrEnum):
    # A payment succeeded, or one failed: either way the invoice is read again from Lava.
    PAID = "paid"
    PAYMENT_FAILED = "payment_failed"
    # The whole charge went back.
    REFUNDED = "refunded"
    # A part of it went back: Lava keeps no running total to read, so a human sums it.
    REFUNDED_IN_PART = "refunded_in_part"
    # The customer's bank disputes the charge.
    CHARGEBACK = "chargeback"
    # Subscriptions, anything newer, and what others of the account sell: nothing a booking holds.
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class Notice:
    event: LavaEvent
    payment_id: str | None  # Lava's invoice id; None for OTHER
    # Lava's id of the refund or the chargeback: two partial refunds of one invoice are two.
    case_id: str | None = None


_PAYMENT_EVENTS = {"payment.success": LavaEvent.PAID, "payment.failed": LavaEvent.PAYMENT_FAILED}
_CASE_IDS = {"refund.success": "refund_id", "chargeback.initiated": "chargeback_id"}
# Lava's ids are UUIDs; the id ends up in the booking's flag, so nothing else gets in.
_CASE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")

# How long reading an invoice is given to show a payment Lava's notice told of. Not measured:
# Lava sends a notice again for about five hours, so an hour leaves the flag raised while it
# still does.
NOTICE_READ_LAG = timedelta(hours=1)


class LavaNotices:
    def __init__(self, webhook_key: str, other_products: Iterable[str] = ()) -> None:
        if not webhook_key:
            # An empty key would let a notice without one through.
            raise ValueError("no webhook key")
        self._key = webhook_key.encode()
        # Lava tells every address of all that its account sells. What others sell is named, not
        # what we do: money for a product nobody named is still an error, not silence.
        self._other_products = frozenset(other_products)

    def authentic(self, given_key: str | None) -> bool:
        return hmac.compare_digest((given_key or "").encode(), self._key)

    def read(self, payload: Mapping[str, Any]) -> Notice:
        if _product(payload) in self._other_products:
            return Notice(LavaEvent.OTHER, None)
        if "eventType" in payload:
            event = _event_type(payload["eventType"])
            if event not in _PAYMENT_EVENTS:
                return Notice(LavaEvent.OTHER, None)
            return Notice(_PAYMENT_EVENTS[event], _id(payload.get("contractId")))
        event = _event_type(payload.get("event_type"))
        if event not in _CASE_IDS:
            return Notice(LavaEvent.OTHER, None)
        data = payload.get("data")
        if not isinstance(data, dict):
            raise InvalidNoticeError(f"{event} without its data")
        payment_id = _id(data.get("parent_invoice_id"))
        case_id = data.get(_CASE_IDS[event])
        if not isinstance(case_id, str) or not _CASE_ID.fullmatch(case_id):
            raise InvalidNoticeError(f"{event} without a readable id")
        if event == "chargeback.initiated":
            return Notice(LavaEvent.CHARGEBACK, payment_id, case_id)
        whole = data.get("refund_type") == "full"
        kind = LavaEvent.REFUNDED if whole else LavaEvent.REFUNDED_IN_PART
        return Notice(kind, payment_id, case_id)


def _product(payload: Mapping[str, Any]) -> str | None:
    """What was sold, if the notice says: a payment's at its top, the others' in their data."""
    data = payload.get("data")
    for holder, name in ((payload, "id"), (data, "product_id")):
        product = holder.get("product") if isinstance(holder, Mapping) else None
        sold = product.get(name) if isinstance(product, Mapping) else None
        if isinstance(sold, str):
            return sold.lower()
    return None


def _event_type(raw: object) -> str:
    if not isinstance(raw, str):
        raise InvalidNoticeError("no event type")
    return raw


def _id(raw: object) -> str:
    try:
        return invoice_id(raw)
    except PaymentProviderError as exc:
        raise InvalidNoticeError(str(exc)) from None
