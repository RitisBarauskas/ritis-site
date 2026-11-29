"""Owner notices as Telegram messages from the site's bot.

The bot token is part of every request URL, so no URL may reach a log or an error: the
composition root silences httpx's request log, and failures here name the error type only.
Messages carry what the privacy policy lists for this channel: the booking number, the format,
the name and the contact, and for a flag its reason; never the description of the task.
"""

from __future__ import annotations

from typing import assert_never

import httpx

from ritis_api.domain.booking import Booking, NoticeKind, OwnerNotice
from ritis_api.ports.notifications import NotifierError

TELEGRAM_API = "https://api.telegram.org"
_MESSAGE_LIMIT = 4096  # Telegram's limit for one text message
TEST_PAYMENTS = "Тестовая оплата: деньги не списаны"


class TelegramNotifier:
    def __init__(
        self, http: httpx.Client, *, token: str, chat_id: int, test_provider: str | None = None
    ) -> None:
        self._http = http
        self._url = f"{TELEGRAM_API}/bot{token}/sendMessage"
        self._chat_id = chat_id
        # A booking paid through this provider took no money: its "paid" must never read as
        # money received, whatever the site is configured with when the message goes out.
        self._test_provider = test_provider

    def send(self, notice: OwnerNotice, booking: Booking) -> None:
        # Plain text, no parse mode: a customer's name cannot turn into markup or a link.
        payload = {
            "chat_id": self._chat_id,
            "text": self._text(notice, booking)[:_MESSAGE_LIMIT],
            "link_preview_options": {"is_disabled": True},
        }
        try:
            response = self._http.post(self._url, json=payload)
        except httpx.HTTPError as exc:
            raise NotifierError(f"Telegram unreachable: {type(exc).__name__}") from None
        if response.status_code != httpx.codes.OK:
            raise NotifierError(f"Telegram answered {response.status_code}")

    def _text(self, notice: OwnerNotice, booking: Booking) -> str:
        text = message(notice, booking)
        attempt = booking.current_attempt
        test = attempt is not None and attempt.provider == self._test_provider
        return f"{TEST_PAYMENTS}\n{text}" if test else text


def message(notice: OwnerNotice, booking: Booking) -> str:
    who = f"{booking.customer.name} — {booking.customer.contact}"
    match notice.kind:
        case NoticeKind.PAID:
            return f"Оплачена бронь {booking.id}\n{booking.format}\n{who}"
        case NoticeKind.REFUNDED:
            return f"Возврат по брони {booking.id}\n{booking.format}\n{who}"
        case NoticeKind.NEEDS_REVIEW:
            return f"Бронь {booking.id} ждёт проверки\n{notice.reason}"
        case _:
            assert_never(notice.kind)
