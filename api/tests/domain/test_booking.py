from __future__ import annotations

from datetime import date, timedelta

import pytest

from ritis_api.domain.booking import (
    Booking,
    BookingFormat,
    BookingStatus,
    Customer,
    Language,
    NoticeKind,
    OwnerNotice,
    ProviderCase,
)
from ritis_api.domain.errors import BookingError
from ritis_api.domain.identifiers import BookingId, OrderId
from ritis_api.domain.money import Currency, Money
from ritis_api.domain.payment import AttemptStatus, Charged, NotCharged, Outcome
from tests.fakes import NOW

PRICE = Money(20000, Currency.EUR)
O1, O2 = OrderId("o1"), OrderId("o2")
PENDING = NotCharged(Outcome.PENDING)
DECLINED = NotCharged(Outcome.DECLINED)
EXPIRED = NotCharged(Outcome.EXPIRED)


def eur(minor: int) -> Money:
    return Money(minor, Currency.EUR)


def charged(amount: Money = PRICE, refunded: Money | None = None) -> Charged:
    return Charged(amount, refunded or Money.zero(amount.currency))


def status(booking: Booking) -> BookingStatus:
    # Read through a call: mypy would otherwise narrow `booking.status` across mutations.
    return booking.status


def new_booking() -> Booking:
    return Booking.new(
        booking_id=BookingId("b" * 32),
        idempotency_key="k" * 16,
        booking_format=BookingFormat.START,
        customer=Customer(name="A", contact="a@b.c", about="", links=""),
        price=PRICE,
        offer_revision=date(2026, 11, 27),
        language=Language.RU,
        now=NOW,
    )


def with_checkout(booking: Booking, order_id: OrderId) -> Booking:
    booking.start_attempt(order_id, "fake", NOW)
    booking.attach_checkout(order_id, f"https://pay.example/{order_id}", "p", timedelta(hours=1))
    return booking


def paid_booking() -> Booking:
    booking = with_checkout(new_booking(), O1)
    booking.apply_report(O1, charged(), NOW)
    return booking


def flagged_booking() -> Booking:
    booking = with_checkout(new_booking(), O1)
    booking.apply_report(O1, charged(eur(30000)), NOW)
    assert status(booking) is BookingStatus.NEEDS_REVIEW
    return booking


class TestByTransfer:
    def test_a_transfer_is_given_two_weeks_and_its_booking_kept_well_past_them(self) -> None:
        # Published: 14 days to arrive (the offer, 6.2), an unpaid form kept 30 (the privacy
        # policy). The gap is the owner's to record a transfer that came on the last day.
        booking = new_booking()
        attempt = booking.expect_transfer(O1, NOW)

        assert attempt.expires_at == NOW + timedelta(days=14)
        assert booking.discard_after == NOW + timedelta(days=30)

    def test_a_transfer_never_takes_a_checkout(self) -> None:
        booking = new_booking()
        booking.expect_transfer(O1, NOW)

        with pytest.raises(BookingError):
            booking.attach_checkout(O1, "https://pay.example/o1", "p", timedelta(hours=1))
        with pytest.raises(BookingError):
            booking.mark_checkout_failed(O1)


def test_a_payment_the_provider_told_of_is_remembered_once() -> None:
    booking = with_checkout(new_booking(), O1)

    assert booking.payment_announced(O1, NOW) is True
    assert booking.payment_announced(O1, NOW + timedelta(minutes=5)) is False
    assert booking.attempt(O1).announced_paid_at == NOW
    # Recorded charged already: nothing left to wait for.
    assert paid_booking().payment_announced(O1, NOW) is False


def told_paid_and_flagged() -> Booking:
    booking = with_checkout(new_booking(), O1)
    booking.payment_announced(O1, NOW)
    booking.report_case(O1, ProviderCase.PAYMENT_UNCONFIRMED, NOW)
    assert status(booking) is BookingStatus.NEEDS_REVIEW
    return booking


class TestToldPaid:
    """An order the provider told was paid while reading it did not show the charge: only the
    charge or a human closes it, never the clock, a failed read or the retention."""

    def test_neither_a_failed_read_nor_the_clock_closes_it(self) -> None:
        for outcome in (DECLINED, EXPIRED):
            booking = with_checkout(new_booking(), O1)
            booking.payment_announced(O1, NOW)

            assert booking.apply_report(O1, outcome, NOW) is False
            assert (status(booking), booking.attempt(O1).status) == (
                BookingStatus.AWAITING_PAYMENT,
                AttemptStatus.PENDING,
            )
            assert not booking.can_retry_payment, "the customer is not asked to pay twice"

    def test_told_after_it_was_closed_it_is_awaited_again_as_if_told_before(self) -> None:
        for failure in (DECLINED, EXPIRED):
            booking = with_checkout(new_booking(), O1)
            booking.apply_report(O1, failure, NOW)
            assert booking.can_retry_payment

            assert booking.payment_announced(O1, NOW) is True

            assert (status(booking), booking.attempt(O1).status) == (
                BookingStatus.AWAITING_PAYMENT,
                AttemptStatus.PENDING,
            )
            assert not booking.can_retry_payment, "the customer is not asked to pay twice"

    def test_its_checkout_is_not_handed_out_while_its_charge_is_awaited(self) -> None:
        booking = with_checkout(new_booking(), O1)
        assert booking.open_checkout_url is not None

        booking.payment_announced(O1, NOW)

        assert booking.open_checkout_url is None
        assert booking.open_attempt is booking.attempt(O1), "the page's poll reads it on"

    def test_told_of_an_older_order_no_newer_one_is_to_be_paid(self) -> None:
        # Closed by the clock, the customer opened a second checkout; then the first is told paid.
        booking = with_checkout(new_booking(), O1)
        booking.apply_report(O1, EXPIRED, NOW)
        with_checkout(booking, O2)

        booking.payment_announced(O1, NOW)
        assert booking.open_checkout_url is None

        # The second lapses unpaid: still no third payment to ask for.
        assert booking.apply_report(O2, EXPIRED, NOW) is True
        assert booking.attempt(O2).status is AttemptStatus.EXPIRED
        assert status(booking) is BookingStatus.AWAITING_PAYMENT
        assert not booking.can_retry_payment

        booking.apply_report(O1, charged(), NOW)
        assert (status(booking), booking.review_reason) == (BookingStatus.PAID, None)

    def test_told_of_an_older_order_once_the_newer_one_lapsed(self) -> None:
        booking = with_checkout(new_booking(), O1)
        booking.apply_report(O1, EXPIRED, NOW)
        with_checkout(booking, O2)
        booking.apply_report(O2, DECLINED, NOW)

        booking.payment_announced(O1, NOW)

        assert status(booking) is BookingStatus.AWAITING_PAYMENT
        assert not booking.can_retry_payment

    def test_told_of_an_order_a_paid_or_flagged_booking_stays_as_it_is(self) -> None:
        paid = with_checkout(new_booking(), O1)
        paid.apply_report(O1, EXPIRED, NOW)
        with_checkout(paid, O2)
        paid.apply_report(O2, charged(), NOW)
        paid.payment_announced(O1, NOW)
        assert status(paid) is BookingStatus.PAID

        flagged = with_checkout(new_booking(), O1)
        flagged.report_order_lost(O1, NOW)
        flagged.payment_announced(O1, NOW)
        assert status(flagged) is BookingStatus.NEEDS_REVIEW

    def test_flagged_it_is_still_awaited_and_kept(self) -> None:
        booking = told_paid_and_flagged()

        assert booking.awaited_attempt is booking.attempt(O1), "the sweep reads it on"
        assert booking.payment_open_as_of == booking.attempt(O1).created_at
        assert booking.discard_after is None, "the money may have moved"

    def test_its_charge_settles_the_flag_it_alone_raised(self) -> None:
        booking = told_paid_and_flagged()
        booking.unsent_notices.clear()

        assert booking.apply_report(O1, charged(), NOW) is True

        assert (status(booking), booking.review_reason) == (BookingStatus.PAID, None)
        assert [n.kind for n in booking.unsent_notices] == [NoticeKind.PAID]
        assert booking.awaited_attempt is None

    def test_its_charge_keeps_a_flag_raised_for_anything_else(self) -> None:
        booking = told_paid_and_flagged()
        booking.report_order_lost(O1, NOW)

        booking.apply_report(O1, charged(), NOW)

        assert status(booking) is BookingStatus.NEEDS_REVIEW
        assert booking.review_reason is not None
        assert booking.review_reason.endswith(f"order {O1}: the payment told of arrived")

    def test_its_charge_after_another_payment_is_a_second_one_not_a_settled_doubt(self) -> None:
        # The first checkout lapsed and the customer paid a second; Lava then tells of a
        # payment on the first, and the sweep flags it while its read lags.
        booking = with_checkout(new_booking(), O1)
        booking.apply_report(O1, EXPIRED, NOW)
        booking.start_attempt(O2, "fake", NOW)
        booking.attach_checkout(O2, "https://pay.example/o2", "p2", timedelta(hours=1))
        booking.apply_report(O2, charged(), NOW)
        booking.payment_announced(O1, NOW)
        booking.report_case(O1, ProviderCase.PAYMENT_UNCONFIRMED, NOW)

        booking.apply_report(O1, charged(), NOW)

        assert status(booking) is BookingStatus.NEEDS_REVIEW
        assert booking.review_reason is not None
        assert booking.review_reason.endswith(f"order {O1}: another successful payment")

    def test_a_lost_order_is_flagged_once_and_moved_back_in_the_queue(self) -> None:
        booking = with_checkout(new_booking(), O1)
        booking.payment_announced(O1, NOW)
        later = NOW + timedelta(hours=2)

        assert booking.report_order_lost(O1, NOW) is True
        assert booking.report_order_lost(O1, later) is True

        assert booking.review_reason == f"order {O1}: unknown to the provider"
        assert [n.kind for n in booking.unsent_notices] == [NoticeKind.NEEDS_REVIEW]
        assert booking.payment_open_as_of == later

    def test_unconfirmed_is_flagged_once_after_the_lag_and_the_order_looked_at_each_time(
        self,
    ) -> None:
        lag = timedelta(hours=1)
        booking = with_checkout(new_booking(), O1)
        booking.payment_announced(O1, NOW)

        assert booking.payment_unconfirmed(O1, NOW + lag - timedelta(seconds=1), lag) is False
        assert status(booking) is BookingStatus.AWAITING_PAYMENT
        assert booking.payment_unconfirmed(O1, NOW + lag, lag) is True
        assert booking.payment_unconfirmed(O1, NOW + 2 * lag, lag) is True

        unconfirmed = ProviderCase.PAYMENT_UNCONFIRMED.value
        assert booking.review_reason == f"order {O1}: {unconfirmed}"
        assert [n.kind for n in booking.unsent_notices] == [NoticeKind.NEEDS_REVIEW]
        assert booking.payment_open_as_of == NOW + 2 * lag, "the sweep takes the others first"

    def test_unconfirmed_is_not_decided_on_an_order_charged_or_cleared_since(self) -> None:
        # Decided on the booking as it stands: a retry after a concurrent change decides again.
        lag = timedelta(hours=1)
        for since in ("charged", "cleared by hand"):
            booking = with_checkout(new_booking(), O1)
            booking.payment_announced(O1, NOW)
            if since == "charged":
                booking.apply_report(O1, charged(), NOW)
            else:
                booking.attempt(O1).announced_paid_at = None

            assert booking.payment_unconfirmed(O1, NOW + lag, lag) is False, since
            assert booking.review_reason is None, since

    def test_of_two_awaited_orders_the_one_unseen_longest_is_read_first(self) -> None:
        # The first checkout lapsed, a second is open, and Lava then tells of a payment on the
        # first: the sweep must not keep reading only one of them.
        booking = with_checkout(new_booking(), O1)
        booking.apply_report(O1, EXPIRED, NOW)
        with_checkout(booking, O2)
        booking.payment_announced(O1, NOW)

        booking.looked_at_payment(O1, NOW + timedelta(hours=1))
        first = booking.awaited_attempt
        booking.looked_at_payment(O2, NOW + timedelta(hours=2))
        second = booking.awaited_attempt

        assert (first, second) == (booking.attempt(O2), booking.attempt(O1))


def test_a_report_cannot_refund_in_another_currency_than_it_charged() -> None:
    with pytest.raises(ValueError, match="refund in USD"):
        Charged(PRICE, Money(0, Currency.USD))


class TestPaying:
    def test_a_charge_of_the_price_pays_once(self) -> None:
        booking = with_checkout(new_booking(), O1)
        assert booking.open_checkout_url == "https://pay.example/o1"

        assert booking.apply_report(O1, charged(), NOW) is True
        assert status(booking) is BookingStatus.PAID
        assert booking.paid_at == NOW
        assert booking.attempt(O1).charged == PRICE
        assert booking.open_checkout_url is None

        assert booking.apply_report(O1, charged(), NOW) is False

    def test_pending_changes_nothing(self) -> None:
        booking = with_checkout(new_booking(), O1)
        assert booking.apply_report(O1, PENDING, NOW) is False
        assert status(booking) is BookingStatus.AWAITING_PAYMENT

    def test_a_charge_other_than_the_price_is_flagged_and_kept(self) -> None:
        booking = with_checkout(new_booking(), O1)
        booking.apply_report(O1, charged(eur(30000)), NOW)
        assert status(booking) is BookingStatus.NEEDS_REVIEW
        assert booking.paid_at is None
        assert booking.attempt(O1).charged == eur(30000), "a human reconciles the real charge"
        assert booking.review_reason is not None
        assert "expected" in booking.review_reason

    def test_a_charge_in_another_currency_is_flagged(self) -> None:
        booking = with_checkout(new_booking(), O1)
        booking.apply_report(O1, charged(Money(20000, Currency.USD)), NOW)
        assert status(booking) is BookingStatus.NEEDS_REVIEW

    @pytest.mark.parametrize("settled", ["paid", "refunded"])
    def test_a_second_successful_payment_is_flagged(self, settled: str) -> None:
        booking = with_checkout(new_booking(), O1)
        booking.apply_report(O1, DECLINED, NOW)
        with_checkout(booking, O2)
        booking.apply_report(O2, charged(), NOW)
        if settled == "refunded":
            booking.apply_report(O2, charged(refunded=PRICE), NOW)
            assert status(booking) is BookingStatus.REFUNDED
        # The first checkout gets paid too, from a tab left open.
        booking.apply_report(O1, charged(), NOW)
        assert status(booking) is BookingStatus.NEEDS_REVIEW
        assert booking.review_reason is not None
        assert "second successful payment" in booking.review_reason

    def test_a_provider_changing_a_recorded_charge_is_flagged(self) -> None:
        booking = paid_booking()
        assert booking.apply_report(O1, charged(eur(19000)), NOW) is True
        assert status(booking) is BookingStatus.NEEDS_REVIEW
        assert booking.attempt(O1).charged == eur(19000)

    @pytest.mark.parametrize(
        ("failure", "failed_status"),
        [(DECLINED, BookingStatus.DECLINED), (EXPIRED, BookingStatus.EXPIRED)],
    )
    def test_a_failure_then_a_new_attempt(
        self, failure: NotCharged, failed_status: BookingStatus
    ) -> None:
        booking = with_checkout(new_booking(), O1)
        assert booking.apply_report(O1, failure, NOW) is True
        assert status(booking) is failed_status
        assert booking.can_retry_payment

        with_checkout(booking, O2)
        assert status(booking) is BookingStatus.AWAITING_PAYMENT
        assert booking.open_checkout_url == "https://pay.example/o2"

    def test_a_late_success_of_a_failed_order_still_counts(self) -> None:
        # Money taken is money taken, whatever we believed about the order before.
        booking = with_checkout(new_booking(), O1)
        booking.apply_report(O1, DECLINED, NOW)
        booking.apply_report(O1, charged(), NOW)
        assert status(booking) is BookingStatus.PAID

    def test_a_failure_after_approval_is_stale(self) -> None:
        booking = paid_booking()
        assert booking.apply_report(O1, DECLINED, NOW) is False
        assert booking.apply_report(O1, EXPIRED, NOW) is False
        assert status(booking) is BookingStatus.PAID

    def test_an_old_attempt_failing_leaves_the_open_one_alone(self) -> None:
        booking = with_checkout(new_booking(), O1)
        booking.apply_report(O1, EXPIRED, NOW)
        with_checkout(booking, O2)
        booking.apply_report(O1, DECLINED, NOW)
        assert status(booking) is BookingStatus.AWAITING_PAYMENT

    def test_one_open_attempt_at_a_time(self) -> None:
        with pytest.raises(BookingError):
            with_checkout(new_booking(), O1).start_attempt(O2, "fake", NOW)
        with pytest.raises(BookingError):
            paid_booking().start_attempt(O2, "fake", NOW)

    def test_a_failed_checkout_frees_the_way_for_a_new_attempt(self) -> None:
        booking = new_booking()
        booking.start_attempt(O1, "fake", NOW)
        booking.mark_checkout_failed(O1)
        assert booking.attempt(O1).status is AttemptStatus.FAILED
        assert booking.can_retry_payment
        with pytest.raises(BookingError):
            booking.attach_checkout(O1, "https://late.example", "p", timedelta(hours=1))


class TestReviewIsSticky:
    """Whatever the provider reports afterwards, a flagged booking waits for a human."""

    def test_a_failure_while_flagged_keeps_the_flag(self) -> None:
        booking = with_checkout(new_booking(), O1)
        booking.apply_report(O1, DECLINED, NOW)
        with_checkout(booking, O2)
        # Contradicting reports: the declined order turns out charged, with a wrong amount...
        booking.apply_report(O1, charged(eur(30000)), NOW)
        # ...and then the open checkout is declined.
        assert booking.apply_report(O2, DECLINED, NOW) is True

        assert status(booking) is BookingStatus.NEEDS_REVIEW
        assert not booking.can_retry_payment, "no new checkout while a human sorts it out"

    def test_a_correct_payment_after_a_flag_does_not_clear_it(self) -> None:
        booking = with_checkout(new_booking(), O1)
        booking.apply_report(O1, DECLINED, NOW)
        with_checkout(booking, O2)
        # The old tab's order turns out charged with a wrong amount...
        booking.apply_report(O1, charged(eur(30000)), NOW)
        # ...and then the open checkout is paid correctly.
        assert booking.apply_report(O2, charged(), NOW) is True

        assert status(booking) is BookingStatus.NEEDS_REVIEW
        assert booking.paid_at is None
        assert booking.review_reason is not None
        assert "o2" in booking.review_reason, "the human must see both payments"


class TestRefunds:
    def test_running_totals_from_the_provider(self) -> None:
        booking = paid_booking()
        assert booking.apply_report(O1, charged(refunded=eur(5000)), NOW) is True
        assert status(booking) is BookingStatus.PAID
        assert booking.attempt(O1).refunded == eur(5000)

        # Repeated and stale totals change nothing.
        assert booking.apply_report(O1, charged(refunded=eur(5000)), NOW) is False
        assert booking.apply_report(O1, charged(refunded=eur(1000)), NOW) is False

        assert booking.apply_report(O1, charged(refunded=PRICE), NOW) is True
        assert status(booking) is BookingStatus.REFUNDED

    def test_a_zero_refund_is_no_change(self) -> None:
        booking = paid_booking()
        version_of_truth = booking.attempt(O1).refunded
        assert booking.apply_report(O1, charged(), NOW) is False
        assert booking.attempt(O1).refunded == version_of_truth

    def test_a_refund_above_the_charge_is_flagged_not_raised(self) -> None:
        booking = paid_booking()
        assert booking.apply_report(O1, charged(PRICE, eur(20001)), NOW) is True
        assert status(booking) is BookingStatus.NEEDS_REVIEW

    def test_refunding_an_overcharge_keeps_the_flag(self) -> None:
        # Charged 300 for a 200 booking, then refunded in full: still a case for a human.
        booking = flagged_booking()
        assert booking.apply_report(O1, charged(eur(30000), eur(30000)), NOW) is True
        assert status(booking) is BookingStatus.NEEDS_REVIEW
        assert booking.attempt(O1).refunded == eur(30000)

    def test_refunding_part_of_an_overcharge_does_not_settle_it(self) -> None:
        booking = flagged_booking()
        booking.apply_report(O1, charged(eur(30000), PRICE), NOW)
        assert status(booking) is BookingStatus.NEEDS_REVIEW, "100 still charged"

    def test_a_refund_in_another_currency_is_flagged(self) -> None:
        booking = paid_booking()
        booking.apply_report(O1, Charged(Money(20000, Currency.USD), Money(100, Currency.USD)), NOW)
        assert status(booking) is BookingStatus.NEEDS_REVIEW


# --- retention: the privacy policy keeps an unpaid booking's form for 30 days ----------------


def test_a_booking_nobody_paid_for_goes_after_thirty_days() -> None:
    booking = with_checkout(new_booking(), O1)

    booking.apply_report(O1, DECLINED, NOW)

    assert booking.discard_after == NOW + timedelta(days=30)


def test_a_late_try_to_pay_moves_the_deletion_date() -> None:
    # Declined on the first day, tried again on the 29th: the booking must outlive the checkout,
    # or the payment would land on a booking deleted meanwhile.
    booking = with_checkout(new_booking(), O1)
    booking.apply_report(O1, DECLINED, NOW)
    late = NOW + timedelta(days=29)

    booking.start_attempt(O2, "fake", late)

    assert booking.discard_after == late + timedelta(days=30)


def test_a_booking_that_took_money_is_kept() -> None:
    booking = with_checkout(new_booking(), O1)

    booking.apply_report(O1, charged(refunded=PRICE), NOW)

    # Refunded in full, yet money moved: records and disputes need the booking.
    assert booking.status is BookingStatus.REFUNDED
    assert booking.discard_after is None


# --- owner notices: stored with the booking, so none is lost when the messenger is down ------


def test_a_payment_leaves_one_notice_for_the_owner() -> None:
    booking = with_checkout(new_booking(), O1)

    booking.apply_report(O1, charged(), NOW)
    booking.apply_report(O1, charged(), NOW)

    assert booking.unsent_notices == [OwnerNotice(NoticeKind.PAID, NOW)], "a repeat is no news"


def test_a_partial_refund_leaves_a_notice_each_time_more_goes_back() -> None:
    booking = with_checkout(new_booking(), O1)
    booking.apply_report(O1, charged(), NOW)

    booking.apply_report(O1, charged(refunded=eur(5000)), NOW)
    booking.apply_report(O1, charged(refunded=eur(5000)), NOW)  # a repeat: no news
    booking.apply_report(O1, charged(refunded=eur(8000)), NOW)

    assert booking.status is BookingStatus.PAID, "partly refunded is still paid"
    assert [n.kind for n in booking.unsent_notices] == [
        NoticeKind.PAID,
        NoticeKind.REFUNDED,
        NoticeKind.REFUNDED,
    ]


def test_an_open_payment_counts_from_its_try_until_it_is_settled() -> None:
    booking = new_booking()
    assert booking.payment_open_as_of is None, "no checkout yet: nothing to pay through"

    booking = with_checkout(booking, O1)
    attempt = booking.current_attempt
    assert attempt is not None
    assert booking.payment_open_as_of == attempt.created_at

    booking.apply_report(O1, charged(), NOW)
    assert booking.payment_open_as_of is None


def test_each_new_problem_leaves_a_notice_with_its_reason() -> None:
    booking = with_checkout(new_booking(), O1)

    booking.apply_report(O1, charged(eur(30000)), NOW)
    first = booking.review_reason
    booking.apply_report(O1, charged(eur(30000), refunded=eur(30001)), NOW)
    booking.apply_report(O1, charged(eur(30000), refunded=eur(30001)), NOW)  # a repeat: no news

    assert booking.unsent_notices == [
        OwnerNotice(NoticeKind.NEEDS_REVIEW, NOW, first),
        OwnerNotice(NoticeKind.REFUNDED, NOW),  # money went back, more than came: both
        OwnerNotice(NoticeKind.NEEDS_REVIEW, NOW, booking.review_reason),
    ]
    assert first != booking.review_reason


def test_a_failed_payment_leaves_no_notice() -> None:
    booking = with_checkout(new_booking(), O1)

    booking.apply_report(O1, DECLINED, NOW)

    assert booking.unsent_notices == []


def test_a_sent_notice_leaves_the_booking() -> None:
    booking = with_checkout(new_booking(), O1)
    booking.apply_report(O1, charged(), NOW)
    (notice,) = booking.unsent_notices

    booking.notice_sent(notice)
    booking.notice_sent(notice)  # sent by a concurrent run as well: nothing to do

    assert booking.unsent_notices == []


def test_money_that_came_and_went_leaves_a_refund_notice() -> None:
    # The first report already says charged and returned in full: no payment notice, yet the
    # owner must hear of it, all the more when the return was not theirs.
    booking = with_checkout(new_booking(), O1)

    booking.apply_report(O1, charged(refunded=PRICE), NOW)
    booking.apply_report(O1, charged(refunded=PRICE), NOW)

    assert booking.status is BookingStatus.REFUNDED
    assert booking.unsent_notices == [OwnerNotice(NoticeKind.REFUNDED, NOW)]


def test_a_paid_booking_refunded_later_leaves_both_notices() -> None:
    booking = with_checkout(new_booking(), O1)
    booking.apply_report(O1, charged(), NOW)

    booking.apply_report(O1, charged(refunded=PRICE), NOW)

    assert [n.kind for n in booking.unsent_notices] == [NoticeKind.PAID, NoticeKind.REFUNDED]


def test_a_look_that_found_no_outcome_moves_the_open_payment_on() -> None:
    booking = with_checkout(new_booking(), O1)
    later = NOW + timedelta(hours=2)

    assert booking.looked_at_payment(O1, later) is True
    assert booking.payment_open_as_of == later
    assert booking.looked_at_payment(OrderId("not-the-open-one"), later) is False


def test_an_order_the_provider_lost_is_flagged_and_still_kept_only_thirty_days() -> None:
    booking = with_checkout(new_booking(), O1)

    assert booking.report_order_lost(O1, NOW) is True

    assert booking.status is BookingStatus.NEEDS_REVIEW
    assert [n.kind for n in booking.unsent_notices] == [NoticeKind.NEEDS_REVIEW]
    assert booking.payment_open_as_of is None, "out of the sweep's queue"
    assert booking.discard_after is not None, "no money moved: the privacy policy's 30 days"


def test_once_money_moved_the_booking_is_kept_whatever_its_status() -> None:
    refunded_unpaid = with_checkout(new_booking(), O1)
    refunded_unpaid.apply_report(O1, charged(refunded=PRICE), NOW)
    flagged = flagged_booking()

    assert refunded_unpaid.discard_after is None
    assert flagged.discard_after is None
