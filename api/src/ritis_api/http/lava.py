"""Where Lava calls us: notices of payments, refunds and chargebacks, and the customer's return
from the checkout."""

from __future__ import annotations

import json
import logging
import re
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Header, Request
from fastapi.responses import PlainTextResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from ritis_api.adapters.lava import InvalidNoticeError, LavaEvent, LavaNotices, Notice
from ritis_api.app.confirm_payment import ConfirmPayment, NotChargedYetError, UnknownOrderError
from ritis_api.app.open_booking import CheckoutSettings
from ritis_api.domain.booking import Language, ProviderCase
from ritis_api.http.schemas import BOOKING_ID_PATTERN

log = logging.getLogger(__name__)

NOTICE_PATH = "/api/payments/lava/notice"
# The booking and the language ride in the path: whatever Lava appends to the address cannot
# run into them.
RETURN_PATH = "/api/payments/lava/return/{language}/{booking_id}"

# What a notice with a wrong key is logged as: the owner's alert of its own picks it by these
# very words (infra/main.tf, lava_wrong_key).
WRONG_KEY = "rejected a Lava notice: wrong webhook key"

_CASES = {
    LavaEvent.REFUNDED_IN_PART: ProviderCase.REFUNDED_IN_PART,
    LavaEvent.CHARGEBACK: ProviderCase.CHARGEBACK,
}


def lava_checkout_settings(api_base_url: str) -> CheckoutSettings:
    """Where Lava sends the customer back, built from the very path the route below serves."""
    return CheckoutSettings(return_url_template=f"{api_base_url}{RETURN_PATH}")


def lava_router(notices: LavaNotices, confirm_payment: ConfirmPayment, site_url: str) -> APIRouter:
    router = APIRouter()
    site = site_url.rstrip("/")

    def booking_page(lang: str) -> str:
        # The site's own scheme: Russian at the root, every other language under its code. Only
        # a known language picks the path, so the address cannot send the customer elsewhere.
        language = Language(lang) if lang in set(Language) else Language.RU
        return f"{site}/booking/" if language is Language.RU else f"{site}/{language}/booking/"

    # The address in Lava's cabinet. Its answer: 2xx once recorded; any other status makes
    # Lava send the notice again: up to 20 attempts in all over about five hours (its docs).
    @router.post(NOTICE_PATH)
    async def notice(
        request: Request, api_key: Annotated[str | None, Header(alias="X-Api-Key")] = None
    ) -> PlainTextResponse:
        # The key before the body: a notice with the key is Lava's own, so one we cannot read
        # is an error, while a stranger learns nothing of what a notice must hold.
        if not notices.authentic(api_key):
            if api_key is None:
                log.warning("rejected a Lava notice without a webhook key")
            else:
                # Most likely Lava's after a rotation half done: refunds and chargebacks come
                # only as notices. Not an error: anyone can send a wrong key, and must not
                # drown the errors alert; this line has an alert of its own.
                log.warning(WRONG_KEY)
            return PlainTextResponse("unauthorized", status_code=401)
        try:
            read = notices.read(_json_object(await request.body()))
        except InvalidNoticeError as exc:
            log.error("could not read a Lava notice: %s", exc)
            return PlainTextResponse("invalid notice", status_code=400)
        # Recording reads Lava and writes the store: off the event loop.
        return await run_in_threadpool(settle, read)

    def settle(read: Notice) -> PlainTextResponse:
        if read.payment_id is None:
            return PlainTextResponse("OK")
        try:
            if read.event is LavaEvent.PAID:
                confirm_payment.paid(read.payment_id)
            elif read.event is LavaEvent.PAYMENT_FAILED:
                confirm_payment.confirm(read.payment_id)
            elif read.event is LavaEvent.REFUNDED:
                confirm_payment.refunded(read.payment_id)
            else:
                confirm_payment.refer(read.payment_id, _CASES[read.event], read.case_id)
        except UnknownOrderError:
            # Acknowledged, or Lava keeps sending it. Money for no booking is the owner's to
            # look into (an error is what the alert watches); the rest is noise.
            level = logging.ERROR if read.event is LavaEvent.PAID else logging.WARNING
            log.log(level, "Lava %s for an invoice of no booking: %s", read.event, read.payment_id)
        except NotChargedYetError:
            # Ahead of what reading the invoice shows: Lava sends it again later, each time
            # read again, and one still unconfirmed after a while is flagged for the owner
            # (ConfirmPayment.paid).
            log.warning("Lava %s ahead of its invoice: %s", read.event, read.payment_id)
            return PlainTextResponse("not yet", status_code=409)
        return PlainTextResponse("OK")

    # Lava sends the customer back here. Nothing it adds to the address, nor the method, is
    # trusted or read: only the booking's id, and the booking page asks the API.
    @router.api_route(RETURN_PATH, methods=["GET", "POST"])
    def customer_return(language: str, booking_id: str) -> RedirectResponse:
        valid = re.fullmatch(BOOKING_ID_PATTERN, booking_id)
        query = {"id": booking_id} if valid else {"error": "not_found"}
        return RedirectResponse(f"{booking_page(language)}?{urlencode(query)}", status_code=303)

    return router


def _json_object(body: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):  # nested deeper than the parser goes
        raise InvalidNoticeError("not JSON") from None
    if not isinstance(payload, dict):
        raise InvalidNoticeError("not a JSON object")
    return payload
