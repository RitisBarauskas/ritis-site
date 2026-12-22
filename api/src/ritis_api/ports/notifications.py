from __future__ import annotations

from typing import Protocol

from ritis_api.domain.booking import Booking, OwnerNotice
from ritis_api.domain.meeting import MeetingRequest


class NotifierError(Exception):
    """The messenger did not take the message. A booking's notice stays unsent and is tried again;
    a request for a meeting is kept nowhere, so the visitor must be told."""


class Notifier(Protocol):
    """Tells the owner what a booking's notice says: a payment, a refund, a flag."""

    def send(self, notice: OwnerNotice, booking: Booking) -> None:
        """Deliver the notice, or raise NotifierError."""
        ...


class MeetingInbox(Protocol):
    """Where requests for a meeting reach the owner."""

    def meeting_requested(self, request: MeetingRequest) -> None:
        """Hand the request over, or raise NotifierError: returning means the owner has it."""
        ...


class OwnerMessenger(Notifier, MeetingInbox, Protocol):
    """The one channel to the owner, for both."""
