from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ritis_api.domain.booking import Booking, BookingFormat, BookingStatus, Language
from ritis_api.domain.meeting import MeetingRequest
from ritis_api.domain.money import Currency

BOOKING_ID_PATTERN = r"^[0-9a-f]{32}$"
BookingIdParam = Annotated[str, Field(pattern=BOOKING_ID_PATTERN)]


class SiteForm(BaseModel):
    """What both forms of the site ask: who writes, how to answer, what about."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=100)
    contact: str = Field(min_length=3, max_length=200)
    about: str = Field(default="", max_length=2000)
    # The site's language: the visitor is answered in it; the offer a customer read and the
    # checkout are in it too.
    language: Language
    # Honeypot: hidden from people, filled in by bots.
    website: str = Field(default="", max_length=200)

    @field_validator("website")
    @classmethod
    def _honeypot_empty(cls, value: str) -> str:
        if value:
            raise ValueError("rejected")
        return value


class MeetingCreate(SiteForm):
    # The format the visitor came for, if they chose one.
    format: BookingFormat | None = None
    convenient_time: str = Field(default="", max_length=200)

    def to_request(self) -> MeetingRequest:
        return MeetingRequest(
            name=self.name,
            contact=self.contact,
            convenient_time=self.convenient_time,
            about=self.about,
            language=self.language,
            booking_format=self.format,
        )


class BookingCreate(SiteForm):
    format: BookingFormat
    # Where a card payment's receipt goes: the payment provider needs it. A booking paid by
    # bank transfer goes without.
    email: str | None = Field(
        default=None, min_length=6, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    )
    links: str = Field(default="", max_length=1000)
    # The checkout requires the customer to accept the site's policies before paying.
    consent: bool
    # The refund terms keep the cost of work done only if the customer asked to start at once.
    start_immediately: bool
    # The language's own or one it also sells in (roubles on Russian pages); none means its own.
    currency: Currency | None = None

    @field_validator("consent")
    @classmethod
    def _consent_given(cls, value: bool) -> bool:
        if not value:
            raise ValueError("the policies must be accepted before paying")
        return value

    @field_validator("start_immediately")
    @classmethod
    def _start_requested(cls, value: bool) -> bool:
        if not value:
            raise ValueError("work starts right after payment, and the customer must ask for it")
        return value


class BookingView(BaseModel):
    """What the browser may see about a booking: no personal data."""

    id: str
    status: BookingStatus
    format: BookingFormat
    amount_minor: int
    currency: Currency
    # "card": through the provider's checkout; "transfer": to the owner's bank account, with
    # the booking's id as the payment's reference.
    payment: Literal["card", "transfer"]
    # The moment a transfer must arrive by (the offer, 6.2); none for a card.
    transfer_by: datetime | None
    checkout_url: str | None
    can_retry_payment: bool

    @classmethod
    def of(cls, booking: Booking) -> BookingView:
        attempt = booking.current_attempt
        by_transfer = attempt is not None and attempt.by_transfer
        return cls(
            id=booking.id,
            status=booking.status,
            format=booking.format,
            amount_minor=booking.price.amount_minor,
            currency=booking.price.currency,
            payment="transfer" if by_transfer else "card",
            transfer_by=attempt.expires_at if attempt is not None and by_transfer else None,
            checkout_url=booking.open_checkout_url,
            can_retry_payment=booking.can_retry_payment,
        )


class TransferRecorded(BaseModel):
    """What the owner saw arrive for a booking, and what was sent back since: totals, in minor
    units of the booking's currency."""

    model_config = ConfigDict(extra="forbid")

    received_minor: int = Field(ge=1, le=100_000_000)
    returned_minor: int = Field(default=0, ge=0, le=100_000_000)

    @model_validator(mode="after")
    def _returned_from_what_arrived(self) -> TransferRecorded:
        if self.returned_minor > self.received_minor:
            raise ValueError("more sent back than arrived")
        return self
