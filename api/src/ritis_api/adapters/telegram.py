"""What the owner hears, as Telegram messages from the site's bot.

The bot token is part of every request URL, so no URL may reach a log or an error: the
composition root silences httpx's request log, and failures here name the error type only.
Messages carry what the privacy policy lists for this channel: the booking number; the
format, the name and the contact of a payment or a refund, and the amount of a payment; the
format and the amount of an awaited transfer, only; for a flag its reason; never the
description of the task. Anyone can book to be paid by transfer, for nothing: that message
carries nothing a stranger typed. A request for a meeting is the exception: it is kept nowhere
else, so its message carries the whole form.
"""

from __future__ import annotations

from typing import assert_never

import httpx

from ritis_api.domain.booking import Booking, NoticeKind, OwnerNotice
from ritis_api.domain.meeting import MeetingRequest
from ritis_api.ports.notifications import NotifierError

TELEGRAM_API = "https://api.telegram.org"
_MESSAGE_LIMIT = 4096  # Telegram's limit for one text message


class TelegramNotifier:
    def __init__(self, http: httpx.Client, *, token: str, chat_id: int) -> None:
        self._http = http
        self._url = f"{TELEGRAM_API}/bot{token}/sendMessage"
        self._chat_id = chat_id

    def send(self, notice: OwnerNotice, booking: Booking) -> None:
        self._say(message(notice, booking))

    def meeting_requested(self, request: MeetingRequest) -> None:
        self._say(meeting_message(request))

    def _say(self, text: str) -> None:
        # Plain text, no parse mode: a customer's name cannot turn into markup or a link.
        payload = {
            "chat_id": self._chat_id,
            "text": text[:_MESSAGE_LIMIT],
            "link_preview_options": {"is_disabled": True},
        }
        try:
            response = self._http.post(self._url, json=payload)
        except httpx.HTTPError as exc:
            raise NotifierError(f"Telegram unreachable: {type(exc).__name__}") from None
        if response.status_code != httpx.codes.OK:
            raise NotifierError(f"Telegram answered {response.status_code}")


def message(notice: OwnerNotice, booking: Booking) -> str:
    who = f"{booking.customer.name} — {booking.customer.contact}"
    match notice.kind:
        case NoticeKind.PAID:
            return f"Оплачена бронь {booking.id}: {booking.price}\n{booking.format}\n{who}"
        case NoticeKind.REFUNDED:
            return f"Возврат по брони {booking.id}\n{booking.format}\n{who}"
        case NoticeKind.NEEDS_REVIEW:
            return f"Бронь {booking.id} ждёт проверки\n{notice.reason}"
        case NoticeKind.AWAITING_TRANSFER:
            return f"Бронь {booking.id} ждёт перевода: {booking.price}\n{booking.format}"
        case _:
            assert_never(notice.kind)


def meeting_message(request: MeetingRequest) -> str:
    # Who and how to answer come first: what a limit would cut is the end of the description.
    lines = [
        "Заявка на встречу",
        f"{request.name} — {request.contact}",
        f"Удобное время: {request.convenient_time or 'не указано'}",
        f"Формат: {request.booking_format or 'не выбран'}",
        f"Язык сайта: {request.language}",
    ]
    if request.about:
        lines += ["", request.about]
    return "\n".join(lines)
