"""Opening a paid booking: create it and give the customer a checkout to pay through."""

from __future__ import annotations

from dataclasses import dataclass

from ritis_api.app.catalog import Catalog
from ritis_api.app.confirm_payment import ConfirmPayment
from ritis_api.app.deliver_notices import DeliverNotices
from ritis_api.app.runtime import Clock, IdFactory
from ritis_api.domain.booking import (
    Booking,
    BookingFormat,
    BookingStatus,
    Customer,
    Language,
)
from ritis_api.domain.errors import BookingError
from ritis_api.domain.identifiers import BookingId, OrderId
from ritis_api.domain.money import Currency, Money
from ritis_api.domain.payment import AttemptStatus
from ritis_api.ports.payments import CheckoutRequest, PaymentProvider, PaymentProviderError
from ritis_api.ports.storage import (
    BookingRepository,
    ConcurrentModificationError,
    DuplicateIdempotencyKeyError,
)


class IdempotencyKeyReusedError(Exception):
    """The key already belongs to a booking made from a different request."""


class EmailRequiredError(Exception):
    """A booking paid by card needs the customer's email: the provider sends the receipt to it."""


class EmailNotTakenError(Exception):
    """A booking paid by bank transfer takes no email: nobody needs it, so it is not kept."""


@dataclass(frozen=True, slots=True)
class CheckoutSettings:
    # Built by the composition root from the provider's inbound routes.
    return_url_template: str  # with "{booking_id}" and "{language}" placeholders

    def return_url(self, booking_id: BookingId, language: Language) -> str:
        return self.return_url_template.format(booking_id=booking_id, language=language.value)


@dataclass(frozen=True, slots=True)
class StartBooking:
    # From the client: repeating a request with the same key must not create a second booking.
    idempotency_key: str
    booking_format: BookingFormat
    customer: Customer
    language: Language
    # One the language also sells in, picked at payment; None for the language's own.
    currency: Currency | None = None


class OpenBooking:
    def __init__(
        self,
        *,
        repository: BookingRepository,
        provider: PaymentProvider,
        catalog: Catalog,
        settings: CheckoutSettings,
        confirm_payment: ConfirmPayment,
        notices: DeliverNotices,
        clock: Clock,
        new_id: IdFactory,
    ) -> None:
        self._repository = repository
        self._provider = provider
        self._catalog = catalog
        self._settings = settings
        self._confirm_payment = confirm_payment
        self._notices = notices
        self._clock = clock
        self._new_id = new_id

    def start(self, command: StartBooking) -> Booking:
        existing = self._repository.find_by_idempotency_key(command.idempotency_key)
        if existing is not None:
            return self._repeat(existing, command)
        price = self._price(command)
        by_transfer = price.currency in self._catalog.paid_by_transfer
        if by_transfer and command.customer.email is not None:
            raise EmailNotTakenError(command.idempotency_key)
        if not by_transfer and command.customer.email is None:
            raise EmailRequiredError(command.idempotency_key)
        booking = Booking.new(
            booking_id=BookingId(self._new_id()),
            idempotency_key=command.idempotency_key,
            booking_format=command.booking_format,
            customer=command.customer,
            price=price,
            offer_revision=self._catalog.offer_revision,
            language=command.language,
            now=self._clock(),
        )
        if by_transfer:
            order_id = booking.expect_transfer(OrderId(self._new_id()), self._clock()).order_id
        else:
            order_id = self._new_attempt(booking)
        try:
            self._repository.add(booking)
        except DuplicateIdempotencyKeyError:
            twin = self._repository.find_by_idempotency_key(command.idempotency_key)
            if twin is None:
                raise
            return self._repeat(twin, command)
        if by_transfer:
            # Stored with the booking, so a messenger down now loses nothing: the sweep sends it.
            return self._notices.deliver(booking)
        return self._open_checkout(booking, order_id)

    def retry(self, booking_id: BookingId) -> Booking:
        """Pay again after a declined or expired checkout; an open checkout is returned as is.

        The old order is not asked about first: a payment it still completes, one begun before
        its checkout ended or taken after a decline, comes with the provider's notice; the
        booking then records it and flags a second one for a human.
        """
        booking = self._ensure_checkout(self._repository.get(booking_id))
        if booking.open_checkout_url is None:
            raise BookingError(f"booking {booking_id} cannot be paid in {booking.status}")
        return booking

    def _repeat(self, booking: Booking, command: StartBooking) -> Booking:
        asked = (command.booking_format, command.customer, command.language)
        price = self._price(command)
        if (booking.format, booking.customer, booking.language) != asked or (
            booking.price.currency is not price.currency
        ):
            raise IdempotencyKeyReusedError(command.idempotency_key)
        return self._ensure_checkout(booking)

    def _price(self, command: StartBooking) -> Money:
        offer = self._catalog.offer(command.booking_format)
        return offer.price(command.language, command.currency)

    def _ensure_checkout(self, booking: Booking) -> Booking:
        if booking.current_attempt is not None and booking.current_attempt.by_transfer:
            # Paid by transfer: there is no checkout to open, now or later.
            return booking
        attempt = booking.open_attempt
        if (
            attempt is not None
            and attempt.outlived(self._clock())
            and not booking.told_paid_unconfirmed
        ):
            # Past its lifetime the checkout takes no payment, but one made just before may not
            # be told yet: ask, so the customer is not asked to pay twice. A provider that
            # cannot answer fails the request rather than guess.
            booking = self._confirm_payment.reread(booking.id)
        if booking.open_checkout_url is not None or booking.told_paid_unconfirmed:
            # Told paid, the booking waits for that charge: there is nothing to hand out.
            return booking
        attempt = booking.current_attempt
        if (
            booking.status is BookingStatus.AWAITING_PAYMENT
            and attempt is not None
            and attempt.status is AttemptStatus.PENDING
        ):
            # This attempt's checkout was never handed out: an earlier call died before the
            # provider answered, or a concurrent repeat of the request is still waiting for it.
            # Either way it is retired. A fresh order id cannot collide at the provider, and a
            # concurrent twin at worst leaves there an order nobody was given to pay.
            booking.mark_checkout_failed(attempt.order_id)
        if not booking.can_retry_payment:
            return booking
        return self._open_checkout(booking, self._new_attempt(booking))

    def _open_checkout(self, booking: Booking, order_id: OrderId) -> Booking:
        try:
            checkout = self._provider.open_checkout(self._checkout_request(booking, order_id))
        except PaymentProviderError:
            booking.mark_checkout_failed(order_id)
            self._save_or_reload(booking)
            raise
        booking.attach_checkout(
            order_id, checkout.checkout_url, checkout.provider_payment_id, checkout.lifetime
        )
        return self._save_or_reload(booking)

    def _new_attempt(self, booking: Booking) -> OrderId:
        attempt = booking.start_attempt(OrderId(self._new_id()), self._provider.name, self._clock())
        return attempt.order_id

    def _checkout_request(self, booking: Booking, order_id: OrderId) -> CheckoutRequest:
        email = booking.customer.email
        if email is None:
            # The API asks for it with every booking paid by card.
            raise BookingError(f"booking {booking.id} has no email for the receipt")
        return CheckoutRequest(
            order_id=order_id,
            booking_format=self._catalog.charged_as[booking.format],
            amount=booking.price,
            customer_email=email,
            return_url=self._settings.return_url(booking.id, booking.language),
            language=booking.language.value,
        )

    def _save_or_reload(self, booking: Booking) -> Booking:
        try:
            self._repository.save(booking)
        except ConcurrentModificationError:
            # A concurrent repeat of the same request won; its state is the answer.
            return self._repository.get(booking.id)
        return booking
