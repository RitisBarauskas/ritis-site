"""A request for a meeting: how work with a customer begins.

Nothing is sold or promised yet, so there is nothing to keep: the request goes to the owner, who
writes back and agrees on the time. The booking comes after the meeting, with the payment.
"""

from __future__ import annotations

from dataclasses import dataclass

from ritis_api.domain.booking import BookingFormat, Language


@dataclass(frozen=True, slots=True)
class MeetingRequest:
    name: str
    contact: str
    convenient_time: str  # in the visitor's own words
    about: str
    language: Language
    # The format whose button was pressed; None when the visitor has not chosen.
    booking_format: BookingFormat | None = None
