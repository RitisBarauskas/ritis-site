from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta

import pytest

from ritis_api.adapters.memory import InMemoryBookingRepository
from ritis_api.app.catalog import Catalog, CurrencyNotSoldError, Offer, Prices
from ritis_api.app.confirm_payment import ConfirmPayment, NotChargedYetError
from ritis_api.app.open_booking import (
    EmailNotTakenError,
    EmailRequiredError,
    IdempotencyKeyReusedError,
    OpenBooking,
)
from ritis_api.domain.booking import BookingFormat, BookingStatus, Language, NoticeKind
from ritis_api.domain.errors import BookingError
from ritis_api.domain.money import Currency, Money
from ritis_api.domain.payment import AttemptStatus
from ritis_api.ports.payments import PaymentProviderError
from ritis_api.ports.storage import BookingRepository
from tests.conftest import (
    CATALOG,
    CATALOG_WITH_LARI,
    LARI,
    LIFETIME,
    PRICE,
    PRICE_RUB,
    make_confirm_payment,
    make_open_booking,
    order_of,
    payment_of,
    start_command,
)
from tests.fakes import Clock, FakeProvider, RacingRepository, RecordingNotifier


def catalog_of(prices: dict[Language, Prices], **charged_as: BookingFormat) -> Catalog:
    return Catalog(
        {fmt: Offer(prices) for fmt in BookingFormat},
        date(2026, 11, 27),
        {fmt: charged_as.get(fmt.value, fmt) for fmt in BookingFormat},
    )


def test_charges_the_format_a_package_starts_with(
    repository: InMemoryBookingRepository,
    provider: FakeProvider,
    clock: Clock,
    confirm_payment: ConfirmPayment,
) -> None:
    euros = {lang: Prices(Money(20000, Currency.EUR)) for lang in Language}
    catalog = catalog_of(euros, foundation=BookingFormat.START)
    open_booking = make_open_booking(repository, provider, clock, confirm_payment, catalog=catalog)

    booking = open_booking.start(start_command(booking_format=BookingFormat.FOUNDATION))

    # The provider names what is paid for: the package's first stage.
    (request,) = provider.checkout_requests
    assert (request.booking_format, request.amount) == (BookingFormat.START, booking.price)
    assert booking.format is BookingFormat.FOUNDATION


def test_charges_the_price_of_the_format_booked(
    repository: InMemoryBookingRepository,
    provider: FakeProvider,
    clock: Clock,
    confirm_payment: ConfirmPayment,
) -> None:
    start, launch = Money(20000, Currency.EUR), Money(50000, Currency.EUR)
    offers = {
        fmt: Offer(
            {lang: Prices(launch if fmt is BookingFormat.LAUNCH else start) for lang in Language}
        )
        for fmt in BookingFormat
    }
    catalog = Catalog(offers, date(2026, 11, 27), {fmt: fmt for fmt in BookingFormat})
    open_booking = make_open_booking(repository, provider, clock, confirm_payment, catalog=catalog)

    booking = open_booking.start(start_command(booking_format=BookingFormat.LAUNCH))

    assert booking.price == launch
    assert provider.checkout_requests[0].amount == launch


def test_a_booking_is_charged_in_the_currency_of_its_language(
    repository: InMemoryBookingRepository,
    provider: FakeProvider,
    clock: Clock,
    confirm_payment: ConfirmPayment,
) -> None:
    euros, dollars = Money(20000, Currency.EUR), Money(22000, Currency.USD)
    prices = {
        Language.RU: Prices(euros),
        Language.KA: Prices(euros),
        Language.EN: Prices(dollars),
    }
    open_booking = make_open_booking(
        repository, provider, clock, confirm_payment, catalog=catalog_of(prices)
    )

    booking = open_booking.start(start_command(language=Language.EN))

    (request,) = provider.checkout_requests
    assert request.amount == dollars
    assert repository.get(booking.id).price == dollars


def test_a_customer_pays_in_a_currency_the_language_also_sells_in(
    open_booking: OpenBooking, provider: FakeProvider, repository: InMemoryBookingRepository
) -> None:
    booking = open_booking.start(start_command(currency=Currency.RUB))

    (request,) = provider.checkout_requests
    assert request.amount == PRICE_RUB
    assert repository.get(booking.id).price == PRICE_RUB


def test_a_currency_the_language_does_not_sell_in_is_refused(
    open_booking: OpenBooking, provider: FakeProvider, repository: InMemoryBookingRepository
) -> None:
    # English pages sell in euros only.
    with pytest.raises(CurrencyNotSoldError):
        open_booking.start(start_command(language=Language.EN, currency=Currency.RUB))

    assert provider.checkout_requests == []
    assert repository.find_by_idempotency_key("key-0000000000000001") is None


def test_a_repeat_in_another_currency_is_another_request(open_booking: OpenBooking) -> None:
    open_booking.start(start_command(currency=Currency.RUB))

    with pytest.raises(IdempotencyKeyReusedError):
        open_booking.start(start_command())


def test_records_which_revision_of_the_offer_the_customer_accepted(
    repository: InMemoryBookingRepository,
    provider: FakeProvider,
    clock: Clock,
    confirm_payment: ConfirmPayment,
) -> None:
    catalog = Catalog(CATALOG.offers, date(2027, 2, 1), CATALOG.charged_as)
    open_booking = make_open_booking(repository, provider, clock, confirm_payment, catalog=catalog)

    booking = open_booking.start(start_command())

    assert repository.get(booking.id).offer_revision == date(2027, 2, 1)


def test_opens_a_checkout_for_the_booked_price(
    open_booking: OpenBooking, provider: FakeProvider
) -> None:
    booking = open_booking.start(start_command(contact="@client", email="anna@example.com"))

    assert booking.status is BookingStatus.AWAITING_PAYMENT
    assert booking.open_checkout_url == f"https://pay.example/{order_of(booking)}"
    assert booking.current_attempt is not None
    assert booking.current_attempt.provider == provider.name
    (request,) = provider.checkout_requests
    assert request.amount == PRICE
    assert request.return_url == f"https://api.example/return/ru/{booking.id}"
    # The receipt goes to the email given for it, whatever the contact is.
    assert request.customer_email == "anna@example.com"


def test_a_repeated_request_returns_the_same_checkout(
    open_booking: OpenBooking, provider: FakeProvider
) -> None:
    first = open_booking.start(start_command())
    second = open_booking.start(start_command())
    assert (second.id, second.open_checkout_url) == (first.id, first.open_checkout_url)
    assert len(provider.checkout_requests) == 1


def test_a_repeat_after_the_checkout_lifetime_asks_the_provider_first(
    open_booking: OpenBooking, provider: FakeProvider, clock: Clock
) -> None:
    first = open_booking.start(start_command())
    # Unpaid past its lifetime: the provider still has it open, the booking takes it as expired.
    clock.advance(LIFETIME.total_seconds())

    second = open_booking.start(start_command())

    assert second.id == first.id
    assert second.open_checkout_url is not None
    assert second.open_checkout_url != first.open_checkout_url, "never the dead order again"
    assert len(provider.checkout_requests) == 2


def test_a_repeat_of_an_outlived_checkout_fails_while_the_provider_is_down(
    open_booking: OpenBooking,
    provider: FakeProvider,
    repository: InMemoryBookingRepository,
    clock: Clock,
) -> None:
    first = open_booking.start(start_command())
    clock.advance(LIFETIME.total_seconds())
    provider.report_error = PaymentProviderError("down")

    with pytest.raises(PaymentProviderError):
        open_booking.start(start_command())

    assert len(provider.checkout_requests) == 1, "no new order while the old one is unknown"
    assert repository.get(first.id).attempts == first.attempts


def test_a_poll_just_before_does_not_let_a_repeat_hand_out_an_outlived_checkout(
    open_booking: OpenBooking,
    confirm_payment: ConfirmPayment,
    provider: FakeProvider,
    clock: Clock,
) -> None:
    # The page's poll has its own pace (one provider read per order and interval): it must not
    # spend the read that the repeat needs.
    first = open_booking.start(start_command())
    clock.advance(LIFETIME.total_seconds())
    provider.report_error = PaymentProviderError("down")
    confirm_payment.refresh(first.id)

    with pytest.raises(PaymentProviderError):
        open_booking.start(start_command())


def test_a_repeat_within_the_lifetime_does_not_ask_the_provider(
    open_booking: OpenBooking, provider: FakeProvider, clock: Clock
) -> None:
    first = open_booking.start(start_command())
    clock.advance(LIFETIME.total_seconds() - 1)

    second = open_booking.start(start_command())

    assert second.open_checkout_url == first.open_checkout_url
    assert provider.report_calls == 0


def test_a_repeat_of_an_outlived_checkout_that_was_paid_hands_out_none(
    open_booking: OpenBooking, provider: FakeProvider, clock: Clock
) -> None:
    first = open_booking.start(start_command())
    provider.approve(order_of(first))
    clock.advance(LIFETIME.total_seconds())

    second = open_booking.start(start_command())

    assert second.status is BookingStatus.PAID
    assert second.open_checkout_url is None
    assert len(provider.checkout_requests) == 1


def test_a_key_reused_for_another_request_is_refused(
    open_booking: OpenBooking, provider: FakeProvider
) -> None:
    open_booking.start(start_command())
    with pytest.raises(IdempotencyKeyReusedError):
        open_booking.start(start_command(contact="typo-fixed@example.com"))
    assert len(provider.checkout_requests) == 1


def test_a_key_reused_in_another_language_is_refused(
    open_booking: OpenBooking, provider: FakeProvider
) -> None:
    # The language picks the offer text the customer accepted: it is part of the request.
    open_booking.start(start_command())
    with pytest.raises(IdempotencyKeyReusedError):
        open_booking.start(start_command(language=Language.EN))
    assert len(provider.checkout_requests) == 1


def test_the_checkout_speaks_the_language_the_customer_booked_in(
    open_booking: OpenBooking, provider: FakeProvider, repository: InMemoryBookingRepository
) -> None:
    booking = open_booking.start(start_command(language=Language.KA))

    (request,) = provider.checkout_requests
    assert request.language == "ka"
    assert request.return_url == f"https://api.example/return/ka/{booking.id}"
    assert repository.get(booking.id).language is Language.KA


def test_after_a_provider_failure_the_repeat_opens_a_fresh_order(
    open_booking: OpenBooking,
    provider: FakeProvider,
    repository: InMemoryBookingRepository,
) -> None:
    provider.open_errors.append(PaymentProviderError("down"))
    with pytest.raises(PaymentProviderError):
        open_booking.start(start_command())
    stored = repository.find_by_idempotency_key(start_command().idempotency_key)
    assert stored is not None
    assert [a.status for a in stored.attempts] == [AttemptStatus.FAILED]

    booking = open_booking.start(start_command())
    assert booking.id == stored.id
    assert booking.open_checkout_url is not None
    first, second = provider.checkout_requests
    assert first.order_id != second.order_id


def test_an_interrupted_start_is_finished_with_a_new_order(
    open_booking: OpenBooking,
    provider: FakeProvider,
    repository: InMemoryBookingRepository,
) -> None:
    # The process died after storing the booking and before the provider answered.
    provider.open_errors.append(RuntimeError("process died"))
    with pytest.raises(RuntimeError):
        open_booking.start(start_command())

    booking = open_booking.start(start_command())
    assert [a.status for a in booking.attempts] == [AttemptStatus.FAILED, AttemptStatus.PENDING]
    assert repository.get(booking.id).open_checkout_url == booking.open_checkout_url


class TestConcurrentStarts:
    @pytest.fixture
    def confirms(
        self, provider: FakeProvider, clock: Clock
    ) -> Callable[[BookingRepository], ConfirmPayment]:
        return lambda store: make_confirm_payment(store, provider, RecordingNotifier(), clock)

    def test_a_twin_request_answers_with_the_winners_checkout(
        self,
        repository: InMemoryBookingRepository,
        provider: FakeProvider,
        clock: Clock,
        confirms: Callable[[BookingRepository], ConfirmPayment],
    ) -> None:
        winner = make_open_booking(repository, provider, clock, confirms(repository))
        racing = RacingRepository(repository, lambda: winner.start(start_command()), race_on="add")
        loser = make_open_booking(racing, provider, clock, confirms(racing))

        answer = loser.start(start_command())

        stored = repository.find_by_idempotency_key(start_command().idempotency_key)
        assert stored is not None
        assert (answer.id, answer.open_checkout_url) == (stored.id, stored.open_checkout_url)
        assert answer.open_checkout_url is not None
        assert len(provider.checkout_requests) == 1, "the loser never reached the provider"

    def test_losing_the_write_answers_with_the_stored_state(
        self,
        repository: InMemoryBookingRepository,
        provider: FakeProvider,
        clock: Clock,
        confirms: Callable[[BookingRepository], ConfirmPayment],
    ) -> None:
        competitor = make_open_booking(repository, provider, clock, confirms(repository))
        # The competitor repeats the request while ours waits for the provider: it retires our
        # attempt, opens its own checkout and saves first.
        racing = RacingRepository(
            repository, lambda: competitor.start(start_command()), race_on="save"
        )
        ours = make_open_booking(racing, provider, clock, confirms(racing))

        answer = ours.start(start_command())

        stored = repository.get(answer.id)
        assert [a.status for a in stored.attempts] == [AttemptStatus.FAILED, AttemptStatus.PENDING]
        assert answer.open_checkout_url == stored.open_checkout_url
        assert answer.open_checkout_url == f"https://pay.example/{order_of(stored)}"


class TestRetry:
    def test_pay_again_after_a_decline(
        self, open_booking: OpenBooking, confirm_payment: ConfirmPayment, provider: FakeProvider
    ) -> None:
        booking = open_booking.start(start_command())
        provider.decline(order_of(booking))
        confirm_payment.confirm(payment_of(booking))

        again = open_booking.retry(booking.id)
        assert again.open_checkout_url is not None
        assert order_of(again) != order_of(booking)

    def test_an_open_checkout_is_returned_as_is(
        self, open_booking: OpenBooking, provider: FakeProvider
    ) -> None:
        booking = open_booking.start(start_command())
        assert open_booking.retry(booking.id).open_checkout_url == booking.open_checkout_url
        assert len(provider.checkout_requests) == 1

    def test_pay_again_after_an_expiry(
        self, open_booking: OpenBooking, confirm_payment: ConfirmPayment, clock: Clock
    ) -> None:
        booking = open_booking.start(start_command())
        clock.advance(LIFETIME.total_seconds())
        assert confirm_payment.confirm(payment_of(booking)).status is BookingStatus.EXPIRED

        again = open_booking.retry(booking.id)
        assert order_of(again) != order_of(booking)
        assert again.open_checkout_url is not None

    def test_an_order_told_paid_after_it_expired_is_not_paid_again(
        self,
        open_booking: OpenBooking,
        confirm_payment: ConfirmPayment,
        provider: FakeProvider,
        clock: Clock,
    ) -> None:
        # The page still offers to pay again: it last asked before Lava told of the payment.
        booking = open_booking.start(start_command())
        clock.advance(LIFETIME.total_seconds())
        confirm_payment.confirm(payment_of(booking))
        with pytest.raises(NotChargedYetError):
            confirm_payment.paid(payment_of(booking))

        # Whether or not the provider can be asked now.
        provider.failing[order_of(booking)] = PaymentProviderError("timeout")

        with pytest.raises(BookingError):
            open_booking.retry(booking.id)
        again = open_booking.start(start_command())

        assert (again.status, again.open_checkout_url) == (BookingStatus.AWAITING_PAYMENT, None)
        assert len(provider.checkout_requests) == 1

    def test_an_older_order_told_paid_takes_the_newer_checkout_away(
        self,
        open_booking: OpenBooking,
        confirm_payment: ConfirmPayment,
        provider: FakeProvider,
        clock: Clock,
    ) -> None:
        first = open_booking.start(start_command())
        first_payment = payment_of(first)
        clock.advance(LIFETIME.total_seconds())
        confirm_payment.confirm(first_payment)
        second = open_booking.retry(first.id)
        with pytest.raises(NotChargedYetError):
            confirm_payment.paid(first_payment)

        with pytest.raises(BookingError):
            open_booking.retry(first.id)
        again = open_booking.start(start_command())

        assert order_of(again) == order_of(second)
        assert again.open_checkout_url is None
        assert len(provider.checkout_requests) == 2

    def test_a_late_payment_of_an_expired_order_is_still_recorded(
        self,
        open_booking: OpenBooking,
        confirm_payment: ConfirmPayment,
        provider: FakeProvider,
        clock: Clock,
    ) -> None:
        # The provider never expires its orders: the customer pays the old one from an old tab.
        booking = open_booking.start(start_command())
        clock.advance(LIFETIME.total_seconds())
        confirm_payment.confirm(payment_of(booking))
        provider.approve(order_of(booking))

        assert confirm_payment.confirm(payment_of(booking)).status is BookingStatus.PAID

    def test_a_payment_in_its_lifetime_is_never_taken_as_expired(
        self, open_booking: OpenBooking, confirm_payment: ConfirmPayment, clock: Clock
    ) -> None:
        booking = open_booking.start(start_command())
        clock.advance(LIFETIME.total_seconds() - 1)

        assert confirm_payment.confirm(payment_of(booking)).status is BookingStatus.AWAITING_PAYMENT


def test_a_paid_booking_cannot_be_paid_again(
    open_booking: OpenBooking, confirm_payment: ConfirmPayment, provider: FakeProvider
) -> None:
    booking = open_booking.start(start_command())
    provider.approve(order_of(booking))
    confirm_payment.confirm(payment_of(booking))
    with pytest.raises(BookingError):
        open_booking.retry(booking.id)
    assert len(provider.checkout_requests) == 1


def test_a_checkout_lives_as_long_as_its_provider_takes_payments_through_it(
    open_booking: OpenBooking, provider: FakeProvider, clock: Clock
) -> None:
    # Lava's link in euros takes payments 15 minutes; its status never shows the end.
    provider.lifetime = timedelta(minutes=15)
    first = open_booking.start(start_command())
    clock.advance(15 * 60 - 1)

    assert open_booking.start(start_command()).open_checkout_url == first.open_checkout_url
    assert provider.report_calls == 0

    clock.advance(1)
    second = open_booking.start(start_command())

    assert second.open_checkout_url not in (None, first.open_checkout_url)
    assert provider.report_calls == 1


def test_a_card_payment_without_an_email_is_refused_before_anything_is_stored(
    open_booking: OpenBooking, provider: FakeProvider, repository: InMemoryBookingRepository
) -> None:
    with pytest.raises(EmailRequiredError):
        open_booking.start(start_command(email=None))

    assert repository.find_by_idempotency_key("key-0000000000000001") is None
    assert provider.checkout_requests == []


class TestPaidByTransfer:
    """Lari go to the owner's account by bank transfer: no provider, no checkout."""

    @pytest.fixture
    def open_booking(
        self,
        repository: InMemoryBookingRepository,
        provider: FakeProvider,
        clock: Clock,
        confirm_payment: ConfirmPayment,
        notifier: RecordingNotifier,
    ) -> OpenBooking:
        return make_open_booking(
            repository,
            provider,
            clock,
            confirm_payment,
            catalog=CATALOG_WITH_LARI,
            notifier=notifier,
        )

    def test_the_owner_is_told_to_watch_for_it_and_no_checkout_opens(
        self,
        open_booking: OpenBooking,
        provider: FakeProvider,
        repository: InMemoryBookingRepository,
        notifier: RecordingNotifier,
    ) -> None:
        booking = open_booking.start(start_command(language=Language.KA, email=None))

        stored = repository.get(booking.id)
        assert stored.status is BookingStatus.AWAITING_PAYMENT
        assert stored.price == LARI
        assert stored.current_attempt is not None
        assert stored.current_attempt.by_transfer
        assert (stored.open_checkout_url, stored.can_retry_payment) == (None, False)
        assert provider.checkout_requests == []
        assert notifier.awaiting_transfer == [booking.id]
        assert stored.unsent_notices == []

    def test_a_repeat_returns_the_same_booking_and_tells_no_one_again(
        self, open_booking: OpenBooking, provider: FakeProvider, notifier: RecordingNotifier
    ) -> None:
        first = open_booking.start(start_command(language=Language.KA, email=None))

        again = open_booking.start(start_command(language=Language.KA, email=None))

        assert again.id == first.id
        assert again.attempts == first.attempts
        assert notifier.awaiting_transfer == [first.id]
        assert provider.checkout_requests == []

    def test_an_email_is_not_taken_and_nothing_is_stored(
        self, open_booking: OpenBooking, repository: InMemoryBookingRepository
    ) -> None:
        # The privacy policy asks for an email for card payments only.
        with pytest.raises(EmailNotTakenError):
            open_booking.start(start_command(language=Language.KA))

        assert repository.find_by_idempotency_key("key-0000000000000001") is None

    def test_there_is_no_checkout_to_retry(self, open_booking: OpenBooking) -> None:
        booking = open_booking.start(start_command(language=Language.KA, email=None))

        with pytest.raises(BookingError):
            open_booking.retry(booking.id)

    def test_a_down_messenger_leaves_the_notice_for_the_sweep(
        self,
        open_booking: OpenBooking,
        repository: InMemoryBookingRepository,
        notifier: RecordingNotifier,
    ) -> None:
        notifier.broken = True

        booking = open_booking.start(start_command(language=Language.KA, email=None))

        (notice,) = repository.get(booking.id).unsent_notices
        assert notice.kind is NoticeKind.AWAITING_TRANSFER
