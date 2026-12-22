"""The Telegram notifier against a stand-in for the Bot API: what it sends and how it fails."""

from __future__ import annotations

import json

import httpx
import pytest

from ritis_api.adapters.telegram import TelegramNotifier
from ritis_api.domain.booking import (
    Booking,
    BookingFormat,
    Customer,
    Language,
    NoticeKind,
    OwnerNotice,
)
from ritis_api.domain.meeting import MeetingRequest
from ritis_api.ports.notifications import NotifierError
from tests.fakes import NOW
from tests.support import booking

TOKEN = "123456:bot-token-that-must-stay-secret"
PAID = OwnerNotice(NoticeKind.PAID, NOW)


def notifier(handler: httpx.MockTransport) -> TelegramNotifier:
    return TelegramNotifier(httpx.Client(transport=handler), token=TOKEN, chat_id=42)


def customer_booking() -> Booking:
    b = booking()
    b.customer = Customer(
        name="Anna <b>", contact="@anna", about="secret plans of the startup", links="https://x"
    )
    return b


def test_sends_the_booking_to_the_owner_chat_as_plain_text() -> None:
    sent: list[httpx.Request] = []

    def bot_api(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"ok": True, "result": {}})

    notifier(httpx.MockTransport(bot_api)).send(PAID, customer_booking())

    (request,) = sent
    assert str(request.url) == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    body = json.loads(request.content)
    assert body["chat_id"] == 42
    assert "parse_mode" not in body, "a customer's name must stay text, never markup"
    # The privacy policy lists for this channel the number, the format, the name and the contact.
    assert body["text"] == f"Оплачена бронь {'a' * 32}: 200.00 EUR\nstart\nAnna <b> — @anna"


def test_a_flag_carries_its_reason() -> None:
    texts: list[str] = []

    def bot_api(request: httpx.Request) -> httpx.Response:
        texts.append(json.loads(request.content)["text"])
        return httpx.Response(200, json={"ok": True})

    notice = OwnerNotice(NoticeKind.NEEDS_REVIEW, NOW, "charged 300.00 EUR, expected 200.00 EUR")
    notifier(httpx.MockTransport(bot_api)).send(notice, customer_booking())

    assert "charged 300.00 EUR, expected 200.00 EUR" in texts[0]


@pytest.mark.parametrize("status", [400, 401, 429, 500])
def test_a_refusal_is_a_notifier_error(status: int) -> None:
    bot_api = httpx.MockTransport(lambda _: httpx.Response(status, json={"ok": False}))

    with pytest.raises(NotifierError, match=str(status)):
        notifier(bot_api).send(PAID, customer_booking())


def test_an_unreachable_api_is_a_notifier_error_without_the_token() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}", request=request)

    with pytest.raises(NotifierError) as caught:
        notifier(httpx.MockTransport(down)).send(PAID, customer_booking())

    # The connection error names the URL, and the URL holds the token: none of it may surface.
    assert TOKEN not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__


def test_an_awaited_transfer_carries_nothing_a_stranger_typed() -> None:
    texts: list[str] = []

    def bot_api(request: httpx.Request) -> httpx.Response:
        texts.append(json.loads(request.content)["text"])
        return httpx.Response(200, json={"ok": True})

    notice = OwnerNotice(NoticeKind.AWAITING_TRANSFER, NOW)
    notifier(httpx.MockTransport(bot_api)).send(notice, customer_booking())

    # No name, no contact: such a booking costs nothing to make, and its text would reach the
    # owner's chat, links and all. The name comes with the payment, once the owner records it.
    assert texts == [f"Бронь {'a' * 32} ждёт перевода: 200.00 EUR\nstart"]


def test_a_refund_names_the_booking_and_the_customer() -> None:
    texts: list[str] = []

    def bot_api(request: httpx.Request) -> httpx.Response:
        texts.append(json.loads(request.content)["text"])
        return httpx.Response(200, json={"ok": True})

    notice = OwnerNotice(NoticeKind.REFUNDED, NOW)
    notifier(httpx.MockTransport(bot_api)).send(notice, customer_booking())

    # A part as much as the whole: how much went back is in Lava's cabinet.
    assert texts == [f"Возврат по брони {'a' * 32}\nstart\nAnna <b> — @anna"]


def test_a_meeting_request_carries_the_whole_form() -> None:
    bodies: list[dict[str, object]] = []

    def bot_api(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True})

    request = MeetingRequest(
        name="Anna <b>",
        contact="@anna",
        convenient_time="weekdays after 18:00",
        about="A shop, https://github.com/anna/shop",
        language=Language.EN,
        booking_format=BookingFormat.LAUNCH,
    )
    notifier(httpx.MockTransport(bot_api)).meeting_requested(request)

    # Nothing else keeps it: what the message leaves out, the owner never learns.
    assert bodies[0]["text"] == (
        "Заявка на встречу\nAnna <b> — @anna\n"
        "Удобное время: weekdays after 18:00\n"
        "Формат: launch\nЯзык сайта: en\n\nA shop, https://github.com/anna/shop"
    )
    assert "parse_mode" not in bodies[0]


def test_the_largest_meeting_request_fits_one_message() -> None:
    texts: list[str] = []

    def bot_api(request: httpx.Request) -> httpx.Response:
        texts.append(json.loads(request.content)["text"])
        return httpx.Response(200, json={"ok": True})

    # The limits of the form (http/schemas.py).
    request = MeetingRequest("n" * 100, "c" * 200, "t" * 200, "a" * 1999 + "Z", Language.RU)
    notifier(httpx.MockTransport(bot_api)).meeting_requested(request)

    assert texts[0].endswith("Z")


def test_a_refused_meeting_request_is_a_notifier_error() -> None:
    bot_api = httpx.MockTransport(lambda _: httpx.Response(500, json={"ok": False}))

    with pytest.raises(NotifierError):
        notifier(bot_api).meeting_requested(MeetingRequest("Anna", "@anna", "", "", Language.RU))
