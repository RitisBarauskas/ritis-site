"""Prove that the tests can fail: break each key rule and expect its own test to catch it.

Run from api/: uv run python scripts/check_mutations.py

A mutant counts as caught only when its named test runs and fails: pytest reports failures and
no errors. A mutant that does not import, or breaks a fixture, is reported as broken, not as
caught. Each fragment must occur exactly once in its file, so a refactoring that moves a rule
makes this script fail loudly until the mutation is updated. The original of the file being
mutated is kept in .mutation-backup until it is restored, so a run killed half-way is repaired
by the next one.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

SRC = Path("src/ritis_api")
BACKUP = Path(".mutation-backup")


@dataclass(frozen=True)
class Mutation:
    file: str
    original: str
    mutant: str
    caught_by: str  # a pytest -k expression naming the test that must fail
    # Firestore mutants run the tests that only the emulator can serve.
    marks: str = "not live and not firestore"

    def apply(self) -> bytes:
        """Write the mutant and return the file's original bytes, to be restored as they were."""
        path = SRC / self.file
        # Bytes, not text: text mode would rewrite line endings on Windows.
        original = path.read_bytes()
        source = original.decode("utf-8")
        if source.count(self.original) != 1:
            raise SystemExit(f"{self.file}: fragment not found exactly once: {self.original!r}")
        backup = {"file": str(path), "original": base64.b64encode(original).decode()}
        BACKUP.write_text(json.dumps(backup), encoding="utf-8")
        path.write_bytes(source.replace(self.original, self.mutant).encode("utf-8"))
        return original

    def restore(self, original: bytes) -> None:
        (SRC / self.file).write_bytes(original)
        BACKUP.unlink()


M = Mutation
MUTATIONS = [
    # Money and review rules of the Booking aggregate.
    M(
        "domain/booking.py",
        "if amount != attempt.price:",
        "if False:",
        "test_a_charge_other_than_the_price_is_flagged_and_kept",
    ),
    M(
        "domain/booking.py",
        "elif settled_before:",
        "elif False:",
        "test_a_second_successful_payment_is_flagged",
    ),
    M(
        "domain/booking.py",
        "settled_before = self.status in _SETTLED",
        "settled_before = self.status is BookingStatus.PAID",
        "test_a_second_successful_payment_is_flagged and refunded",
    ),
    M(
        "domain/booking.py",
        "elif self.status is BookingStatus.NEEDS_REVIEW:",
        "elif False:",
        "test_a_correct_payment_after_a_flag_does_not_clear_it",
    ),
    M(
        "domain/booking.py",
        "elif self.status is BookingStatus.PAID and self._everything_refunded():",
        "elif self._everything_refunded():",
        "test_refunding_an_overcharge_keeps_the_flag",
    ),
    M(
        "domain/booking.py",
        "and refunded <= previous:",
        "and refunded < previous:",
        "test_running_totals_from_the_provider",
    ),
    M(
        "domain/booking.py",
        "if charged is None or charged.currency is not refunded.currency or charged < refunded:",
        "if charged is None:",
        "test_a_refund_above_the_charge_is_flagged_not_raised",
    ),
    M(
        "domain/booking.py",
        "if attempt.status in {attempt_status, AttemptStatus.APPROVED}:",
        "if attempt.status in {attempt_status}:",
        "test_a_failure_after_approval_is_stale",
    ),
    M(
        "domain/booking.py",
        "self.status is BookingStatus.AWAITING_PAYMENT and attempt is self.current_attempt",
        "attempt is self.current_attempt",
        "test_a_failure_while_flagged_keeps_the_flag",
    ),
    M(
        "domain/booking.py",
        " and attempt is self.current_attempt:",
        ":",
        "test_an_old_attempt_failing_leaves_the_open_one_alone",
    ),
    M(
        "domain/booking.py",
        "if attempt.charged == amount:",
        "if True:",
        "test_a_provider_changing_a_recorded_charge_is_flagged",
    ),
    M(
        "domain/booking.py",
        "return bool(approved) and all(a.refunded_in_full for a in approved)",
        "return bool(approved)",
        "test_running_totals_from_the_provider",
    ),
    M(
        "domain/payment.py",
        "if self.refunded.currency is not self.amount.currency:",
        "if False:",
        "test_a_report_cannot_refund_in_another_currency_than_it_charged",
    ),
    # Flitt: signature, notifications, replies.
    M(
        "adapters/flitt/signature.py",
        "for name in sorted(fields):",
        "for name in sorted(fields, reverse=True):",
        "test_matches_the_documented_example",
    ),
    M(
        "adapters/flitt/signature.py",
        "return hmac.compare_digest(received.encode(), self.sign(fields).encode())",
        "return True",
        "test_rejects_tampered_or_missing_signatures",
    ),
    M(
        "adapters/flitt/notifications.py",
        'if str(payload.get("merchant_id")) != str(self._merchant_id):',
        "if False:",
        "test_a_notification_for_another_merchant",
    ),
    M(
        "adapters/flitt/notifications.py",
        "if not isinstance(order_id, str) or not order_id:",
        "if not isinstance(order_id, str):",
        "test_a_notification_without_an_order",
    ),
    M(
        "adapters/flitt/provider.py",
        '"delayed": "N",',
        "",
        "test_a_signed_request_for_one_try_per_order",
    ),
    M(
        "adapters/flitt/provider.py",
        'self._amount("actual_amount")',
        'self._amount("amount")',
        "test_the_charge_is_what_the_card_paid_not_what_was_asked",
    ),
    M(
        "adapters/flitt/provider.py",
        'raw = self._reply.get("actual_currency")',
        'raw = self._reply.get("currency")',
        "test_the_charge_is_what_the_card_paid_not_what_was_asked",
    ),
    M(
        "adapters/flitt/provider.py",
        'refunded = charged if status == "reversed" else Money.zero(currency)',
        "refunded = Money.zero(currency)",
        "test_a_full_reversal_without_an_amount_refunds_the_whole_charge",
    ),
    M(
        "adapters/flitt/client.py",
        "if signed_reply and not self._signer.verify(reply):",
        "if False:",
        "test_unusable_status_replies and tampered",
    ),
    M("adapters/flitt/client.py", '"1018": OrderNotFoundError,', "", "test_recorded_unknown_order"),
    M(
        "adapters/memory.py",
        "if stored.version != booking.version:",
        "if False:",
        "test_a_stale_copy_cannot_overwrite_a_newer_one",
    ),
    # Confirming payments.
    M(
        "app/confirm_payment.py",
        "if booking is None or not self._holds(booking.attempt(order_id)):",
        "if booking is None:",
        "test_unknown_orders_and_orders_of_another_provider",
    ),
    M(
        "app/confirm_payment.py",
        "if attempt is None or not self._rechecks.admit(attempt.order_id):",
        "if attempt is None:",
        "test_asks_the_provider_at_most_once_per_interval",
    ),
    M(
        "app/confirm_payment.py",
        "timedelta(0) <= now - t < self._interval",
        "timedelta(0) <= now - t",
        "test_asks_the_provider_at_most_once_per_interval",
    ),
    M(
        "app/confirm_payment.py",
        "timedelta(0) <= now - t < self._interval",
        "now - t < self._interval",
        "test_a_clock_set_back_does_not_lock_out_rechecks",
    ),
    M(
        "app/confirm_payment.py",
        "return attempt.provider == self._provider.name",
        "return True",
        "test_a_refresh_leaves_another_providers_order_alone",
    ),
    M(
        "app/confirm_payment.py",
        '        except PaymentProviderError:\n            log.warning("could not re-check',
        '        except ValueError:\n            log.warning("could not re-check',
        "test_answers_during_a_provider_outage",
    ),
    M(
        "app/confirm_payment.py",
        "for _ in range(self._SAVE_ATTEMPTS):",
        "for _ in range(1):",
        "test_a_payment_survives_a_concurrent_change_of_the_booking",
    ),
    M(
        "app/deliver_notices.py",
        "current = self._repository.get(booking.id)",
        "return booking",
        "test_marking_a_notice_sent_survives_a_concurrent_change",
    ),
    # Opening bookings.
    M(
        "app/open_booking.py",
        "if booking.open_checkout_url is not None:",
        "if False:",
        "test_a_repeated_request_returns_the_same_checkout",
    ),
    M(
        "app/open_booking.py",
        "booking.mark_checkout_failed(attempt.order_id)",
        "pass",
        "test_an_interrupted_start_is_finished_with_a_new_order",
    ),
    M(
        "app/open_booking.py",
        "customer_email=contact if _EMAIL.match(contact) else None,",
        "customer_email=contact,",
        "test_a_telegram_handle_is_not_passed_as_email",
    ),
    M(
        "app/open_booking.py",
        "return self._repeat(twin, command)",
        "raise",
        "test_a_twin_request_answers_with_the_winners_checkout",
    ),
    M(
        "app/open_booking.py",
        "return self._repository.get(booking.id)",
        "return booking",
        "test_losing_the_write_answers_with_the_stored_state",
    ),
    M(
        "app/open_booking.py",
        "asked = (command.booking_format, command.customer, command.language)",
        "asked = (booking.format, booking.customer, booking.language)",
        "test_a_key_reused_for_another_request_is_refused",
    ),
    M(
        "app/open_booking.py",
        "asked = (command.booking_format, command.customer, command.language)",
        "asked = (command.booking_format, command.customer, booking.language)",
        "test_a_key_reused_in_another_language_is_refused",
    ),
    # The customer's language: the checkout, its description and the way back follow it.
    M(
        "app/open_booking.py",
        "language=booking.language.value,",
        'language="ru",',
        "test_the_checkout_speaks_the_language_the_customer_booked_in",
    ),
    M(
        "app/open_booking.py",
        "description=self._catalog.offer(booking.format).description(booking.language),",
        "description=self._catalog.offer(booking.format).description(Language.RU),",
        "test_the_checkout_speaks_the_language_the_customer_booked_in",
    ),
    M(
        "app/open_booking.py",
        "language=command.language,",
        "language=Language.RU,",
        "test_the_checkout_speaks_the_language_the_customer_booked_in",
    ),
    M(
        "http/flitt.py",
        "language = Language(lang) if lang in set(Language) else Language.RU",
        "language = Language.RU",
        "test_the_customer_comes_back_to_the_booking_page_in_their_language",
    ),
    M(
        "http/flitt.py",
        '?booking={{booking_id}}&lang={{language}}",',
        '?booking={{booking_id}}",',
        "test_the_customer_comes_back_to_the_booking_page_in_their_language",
    ),
    M(
        "app/catalog.py",
        "missing = set(Language) - set(self.description)",
        "missing: set[Language] = set()",
        "test_rejects_a_broken_catalog and no_georgian_description",
    ),
    # Wiring of Flitt's inbound path.
    M(
        "http/flitt.py",
        'notification_url=f"{api_base_url}{NOTIFICATION_PATH}",',
        'notification_url=f"{api_base_url}{RETURN_PATH}",',
        "test_the_notification_url_handed_to_the_provider_reaches_the_handler",
    ),
    M(
        "main.py",
        "FlittNotifications.for_merchant(\n            merchant_id=settings.flitt_merchant_id,\n            secret_key=settings.flitt_secret_key.get_secret_value(),",
        "FlittNotifications.for_merchant(\n            merchant_id=settings.flitt_merchant_id,\n            secret_key='not-the-key',",
        "test_the_app_is_wired_end_to_end",
    ),
    M(
        "main.py",
        "FlittNotifications.for_merchant(\n            merchant_id=settings.flitt_merchant_id,\n            secret_key=settings.flitt_secret_key.get_secret_value(),",
        "FlittNotifications.for_merchant(\n            merchant_id=0,\n            secret_key=settings.flitt_secret_key.get_secret_value(),",
        "test_the_app_is_wired_end_to_end",
    ),
    M(
        "settings.py",
        "if unknown:",
        "if False:",
        "test_a_misspelt_environment_variable_stops_the_start",
    ),
    # Each format is booked at its own price and reads as itself at the provider.
    M(
        "app/open_booking.py",
        "price=self._catalog.offer(command.booking_format).price(command.language),",
        "price=next(iter(self._catalog.offers.values())).price(command.language),",
        "test_charges_and_names_the_format_that_was_booked",
    ),
    M(
        "app/open_booking.py",
        "price=self._catalog.offer(command.booking_format).price(command.language),",
        "price=self._catalog.offer(command.booking_format).price(Language.RU),",
        "test_a_booking_is_charged_in_the_currency_of_its_language",
    ),
    M(
        "app/open_booking.py",
        "description=self._catalog.offer(booking.format).description(booking.language),",
        "description=next(iter(self._catalog.offers.values())).description(booking.language),",
        "test_charges_and_names_the_format_that_was_booked",
    ),
    M(
        "app/catalog.py",
        "own[entry.starts_with or booking_format]",
        "entry.from_minor or own[booking_format]",
        "test_a_package_is_booked_at_the_price_of_the_format_it_starts_with",
    ),
    M(
        "app/catalog.py",
        "if (self.price_minor is None) == (self.starts_with is None):",
        "if False:",
        "test_rejects_a_broken_catalog and (both_prices or no_price)",
    ),
    M(
        "app/catalog.py",
        "missing = set(BookingFormat) - set(self.formats)",
        "missing: set[BookingFormat] = set()",
        "test_rejects_a_broken_catalog and drop_format",
    ),
    M(
        "app/catalog.py",
        "and self.formats[entry.starts_with].price_minor is None",
        "and False",
        "test_rejects_a_broken_catalog and starts_with_a_package",
    ),
    # Each language sells in its currency, and every price is given in each one sold in.
    M(
        "app/catalog.py",
        "lang: Money(minor[currency], currency) for lang, currency in parsed.currency.items()",
        "lang: Money(minor[currency], currency)"
        " for lang in parsed.currency for currency in [parsed.currency[Language.RU]]",
        "test_a_booking_is_priced_in_the_currency_of_its_language",
    ),
    M(
        "app/catalog.py",
        "missing = set(Language) - set(self.currency)",
        "missing: set[Language] = set()",
        "test_rejects_a_broken_catalog and no_currency_for_a_language",
    ),
    M(
        "app/catalog.py",
        "if prices is not None and set(prices) != sold_in:",
        "if False:",
        "test_rejects_a_broken_catalog and price_missing_a_currency",
    ),
    M(
        "app/catalog.py",
        "set(prices) != sold_in",
        "not set(prices) >= sold_in",
        "test_rejects_a_broken_catalog and price_in_a_currency_not_sold_in",
    ),
    # HTTP edges.
    M(
        "http/flitt.py",
        "order_id = notifications.order_id_of(payload)",
        'order_id = payload["order_id"]',
        "test_a_forged_notification_is_rejected_without_touching_the_order",
    ),
    M(
        "http/flitt.py",
        "except UnknownOrderError:",
        "except Exception:",
        "test_when_the_order_cannot_be_read_flitt_is_told_to_retry",
    ),
    M(
        "http/flitt.py",
        "valid = booking is not None and re.fullmatch(BOOKING_ID_PATTERN, booking)",
        "valid = booking is not None",
        "test_a_return_without_a_valid_booking_id",
    ),
    M(
        "http/schemas.py",
        'raise ValueError("the policies must be accepted before paying")',
        "pass",
        "no-consent",
    ),
    M(
        "http/schemas.py",
        'raise ValueError("work starts right after payment, and the customer must ask for it")',
        "pass",
        "no-start-request",
    ),
    M(
        "app/open_booking.py",
        "offer_revision=self._catalog.offer_revision,",
        "offer_revision=self._catalog.offer_revision.replace(year=2000),",
        "test_records_which_revision_of_the_offer_the_customer_accepted",
    ),
    M("http/schemas.py", 'raise ValueError("rejected")', "pass", "honeypot"),
    M(
        "settings.py",
        'if not (parts.scheme == "https" or local) or not parts.hostname:',
        "if not parts.hostname:",
        "test_base_urls_must_be_https_without_a_query",
    ),
    M(
        "settings.py",
        "if parts.query or parts.fragment:",
        "if False:",
        "test_base_urls_must_be_https_without_a_query",
    ),
    # Storage on Firestore: uniqueness, concurrency and the round trip, against the emulator.
    M(
        "adapters/firestore.py",
        "                key.exists\n                and _read(self._bookings.document(",
        "                False\n                and _read(self._bookings.document(",
        "test_one_booking_per_idempotency_key and firestore or test_a_double_click",
        marks="firestore",
    ),
    M(
        "adapters/firestore.py",
        'if _data(stored)["version"] != booking.version:',
        "if False:",
        "test_a_stale_copy_cannot_overwrite_a_newer_one and firestore",
        marks="firestore",
    ),
    M(
        "adapters/firestore.py",
        '"order_ids": [a.order_id for a in booking.attempts],',
        '"order_ids": [],',
        "test_finds_by_idempotency_key_and_order and firestore",
        marks="firestore",
    ),
    M(
        "adapters/firestore.py",
        "utc.year, utc.month, utc.day, utc.hour, utc.minute, utc.second, utc.microsecond, tzinfo=UTC",
        "utc.year, utc.month, utc.day, utc.hour, utc.minute, utc.second, 0, tzinfo=UTC",
        "test_reads_back_what_was_stored and firestore",
        marks="firestore",
    ),
    M(
        "adapters/firestore.py",
        '"expire_at": booking.discard_after,',
        '"expire_at": None,',
        "test_an_unpaid_booking_and_its_key_carry_their_deletion_date",
        marks="firestore",
    ),
    M(
        "main.py",
        'if settings.storage == "firestore":',
        "if False:",
        "test_the_app_is_wired_to_firestore",
        marks="firestore",
    ),
    M(
        "settings.py",
        'if self.storage == "memory":',
        "if False:",
        "test_memory_storage_is_refused_on_cloud_run",
    ),
    # Retention: the privacy policy keeps an unpaid form 30 days from the last try to pay.
    M(
        "domain/booking.py",
        "        if any(a.charged is not None or a.refunded is not None for a in self.attempts):\n            return None\n",
        "",
        "test_a_booking_that_took_money_is_kept",
    ),
    M(
        "domain/booking.py",
        "return latest + UNPAID_RETENTION",
        "return None",
        "test_a_booking_nobody_paid_for_goes_after_thirty_days",
    ),
    M(
        "domain/booking.py",
        "latest = self.current_attempt.created_at if self.current_attempt else self.created_at",
        "latest = self.created_at",
        "test_a_late_try_to_pay_moves_the_deletion_date",
    ),
    # Owner notices: recorded with the change, delivered at least once, sent nowhere else.
    M(
        "domain/booking.py",
        "if self.status is BookingStatus.PAID and status_before is not BookingStatus.PAID:",
        "if self.status is BookingStatus.PAID:",
        "test_a_payment_leaves_one_notice_for_the_owner",
    ),
    M(
        "domain/booking.py",
        "if self.status is BookingStatus.NEEDS_REVIEW and self.review_reason != reason_before:",
        "if self.status is BookingStatus.NEEDS_REVIEW:",
        "test_each_new_problem_leaves_a_notice_with_its_reason",
    ),
    M(
        "app/confirm_payment.py",
        "return self._notices.deliver(booking)",
        "return booking",
        "test_a_payment_is_recorded_and_announced_once",
    ),
    M(
        "app/deliver_notices.py",
        "                current.notice_sent(notice)",
        "                pass",
        "test_a_delivered_notice_leaves_the_stored_booking",
    ),
    M(
        "app/deliver_notices.py",
        "current = self._repository.get(booking.id)",
        "return booking",
        "test_marking_a_notice_sent_survives_a_concurrent_change",
    ),
    M(
        "app/deliver_notices.py",
        "            except Exception:\n                # A bug in a notifier",
        "            except NotifierError:\n                # A bug in a notifier",
        "test_a_bug_in_the_notifier_does_not_fail_the_recorded_payment",
    ),
    M(
        "app/deliver_notices.py",
        "        except Exception:\n            # Never a failure",
        "        except ConcurrentModificationError:\n            # Never a failure",
        "test_a_store_failing_to_mark_a_notice_sent_does_not_fail_the_payment",
    ),
    M(
        "app/sweep.py",
        "            if any(n in delivered.unsent_notices for n in booking.unsent_notices):\n                return False",
        "            if any(n in delivered.unsent_notices for n in booking.unsent_notices):\n                continue",
        "test_a_messenger_that_refuses_is_asked_once_per_run",
    ),
    M(
        "domain/booking.py",
        "if refund_grew:",
        "if False:",
        "test_money_that_came_and_went_leaves_a_refund_notice or test_a_partial_refund_leaves",
    ),
    M(
        "adapters/telegram.py",
        'return f"Возврат по брони {booking.id}\\n{booking.format}\\n{who}"',
        'return f"Возврат по брони {booking.id}\\n{booking.format}\\n{booking.price}"',
        "test_a_refund_names_the_booking_and_the_customer",
    ),
    # A repeated request never hands out a dead order; no answer of the API is cached.
    M(
        "app/open_booking.py",
        "if booking.open_checkout_url is not None and self._outlived(booking):",
        "if False:",
        "test_a_repeat_after_the_checkout_lifetime_asks_the_provider_first",
    ),
    M(
        "app/open_booking.py",
        "return attempt is not None and attempt.created_at + lifetime <= self._clock()",
        "return attempt is not None",
        "test_a_repeat_within_the_lifetime_does_not_ask_the_provider",
    ),
    M(
        "http/app.py",
        'response.headers["Cache-Control"] = "no-store"',
        "pass",
        "test_no_answer_of_the_api_may_be_cached",
    ),
    M(
        "http/internal.py",
        "if not hmac.compare_digest(given, expected):",
        "if False:",
        "test_the_sweep_needs_its_token",
    ),
    M(
        "adapters/telegram.py",
        'raise NotifierError(f"Telegram unreachable: {type(exc).__name__}") from None',
        'raise NotifierError(f"Telegram unreachable: {exc}") from exc',
        "test_an_unreachable_api_is_a_notifier_error_without_the_token",
    ),
    M(
        "adapters/telegram.py",
        "if response.status_code != httpx.codes.OK:",
        "if False:",
        "test_a_refusal_is_a_notifier_error",
    ),
    M(
        "adapters/telegram.py",
        'f"{booking.customer.name} — {booking.customer.contact}"',
        'f"{booking.customer.name} — {booking.customer.contact} — {booking.customer.about}"',
        "test_sends_the_booking_to_the_owner_chat_as_plain_text",
    ),
    M(
        "main.py",
        'logging.getLogger("httpx").setLevel(logging.WARNING)',
        "pass",
        "test_the_bot_token_never_reaches_the_log",
    ),
    M(
        "settings.py",
        'if self.log_format != "json":',
        "if False:",
        "test_cloud_run_needs_logs_that_carry_their_level",
    ),
    M(
        "settings.py",
        "if self.telegram_bot_token is None or self.sweep_token is None:",
        "if False:",
        "test_cloud_run_needs_telegram_and_the_sweep",
    ),
    M(
        "adapters/firestore.py",
        '"has_unsent_notices": bool(booking.unsent_notices),',
        '"has_unsent_notices": False,',
        "test_finds_the_bookings_that_keep_unsent_notices and firestore",
        marks="firestore",
    ),
    M(
        "adapters/firestore.py",
        '"unsent_notices": [_encode_notice(n) for n in booking.unsent_notices],',
        '"unsent_notices": [],',
        "test_reads_back_what_was_stored and firestore",
        marks="firestore",
    ),
    M(
        "adapters/firestore.py",
        "                raise ConcurrentModificationError(booking.id) from exc",
        "                raise",
        "test_a_save_the_client_gives_up_on_is_busy_not_a_crash or test_a_creation_the_client_gives_up_on",
        marks="firestore",
    ),
    M(
        "adapters/firestore.py",
        "return isinstance(exc, Aborted) or isinstance(exc.__cause__, Aborted)",
        "return isinstance(exc, Aborted)",
        "test_a_save_the_client_gives_up_on_is_busy_not_a_crash or test_a_creation_the_client_gives_up_on",
        marks="firestore",
    ),
    # A key outlives its booking, or the store is out of reach: the port's answers, not Google's.
    M(
        "adapters/firestore.py",
        '_read(self._bookings.document(_data(key)["booking_id"]), transaction).exists\n            ):',
        '_read(self._bookings.document(_data(key)["booking_id"]), transaction).exists\n                or key.exists\n            ):',
        "test_a_key_whose_booking_is_gone_is_taken_by_the_next_booking",
        marks="firestore",
    ),
    M(
        "adapters/firestore.py",
        "            transaction.set(\n                key_ref,",
        "            transaction.create(\n                key_ref,",
        "test_a_key_whose_booking_is_gone_is_taken_by_the_next_booking",
        marks="firestore",
    ),
    M(
        "adapters/firestore.py",
        "raise StorageUnavailableError(type(exc).__name__) from exc",
        "raise",
        "test_a_store_out_of_reach_is_told_within_seconds",
        marks="firestore",
    ),
    M(
        "http/errors.py",
        'return answer("storage_unavailable", 503)',
        'return answer("internal_error", 500)',
        "storage-down",
    ),
    # An outlived checkout with the provider out of reach fails; the page's poll does not.
    M(
        "app/open_booking.py",
        "booking = self._confirm_payment.reread(booking.id)",
        "booking = self._confirm_payment.refresh(booking.id)",
        "test_a_repeat_of_an_outlived_checkout_fails_while_the_provider_is_down",
    ),
    M(
        "app/confirm_payment.py",
        "        except PaymentProviderError:\n            log.warning(",
        "        except ValueError:\n            log.warning(",
        "test_answers_during_a_provider_outage",
    ),
    # The sweep: only with its token, and a run that could not deliver fails loudly.
    M(
        "http/internal.py",
        "if sweep_token is None:",
        "if False:",
        "test_without_a_sweep_token_the_route_does_not_exist",
    ),
    M(
        "http/internal.py",
        "if sweep.run():",
        "if True:",
        "test_a_sweep_that_could_not_deliver_fails_for_the_scheduler",
    ),
    M(
        "http/internal.py",
        'log.error("the sweep left work undone: the payment provider or the messenger failed")',
        "pass",
        "test_a_sweep_that_could_not_deliver_fails_for_the_scheduler",
    ),
    # What a request, and a flood of them, may cost.
    M(
        "http/limits.py",
        "if size > self._max_bytes:",
        "if False:",
        "test_a_body_too_large_is_refused_before_any_route or test_a_body_streamed",
    ),
    M(
        "http/errors.py",
        'fields = [{"loc": list(e["loc"]), "type": e["type"]} for e in exc.errors()]',
        'fields = [{"loc": list(e["loc"]), "type": e["type"], "input": e.get("input")} for e in exc.errors()]',
        "test_an_invalid_form_is_answered_without_echoing_it",
    ),
    M(
        "http/app.py",
        'response = JSONResponse({"detail": "internal_error"}, status_code=500)',
        "raise",
        "test_a_crash_is_answered_plainly_and_never_cached",
    ),
    # Wiring: one confirmation, one notifier, for both ways a payment is found.
    M(
        "main.py",
        # Indented as an argument of ConfirmPayment: create_app's deliver_notices= ends the same.
        "        notices=deliver_notices,",
        "        notices=DeliverNotices(repository=repository, notifier=LoggingNotifier()),",
        "test_a_repeat_that_finds_the_payment_tells_the_owner",
    ),
    # Logs on Cloud Run: each line JSON with its level, uvicorn's included.
    M(
        "main.py",
        "uvicorn.propagate = True",
        "pass",
        "test_on_cloud_run_uvicorn_logs_as_json_too",
    ),
    M(
        "main.py",
        "handler = logging.StreamHandler(sys.stdout)",
        "handler = logging.StreamHandler()",
        "test_on_cloud_run_uvicorn_logs_as_json_too",
    ),
    M(
        "cloud_logging.py",
        'message = f"{message}\\n{self.formatException(record.exc_info)}"',
        "pass",
        "test_logs_on_cloud_run_carry_their_severity_on_one_line",
    ),
    # A secret with a stray space or line break stops the start, rather than fail later.
    M(
        "settings.py",
        '_ONE_TOKEN = re.compile(r"^[!-~]+$")',
        '_ONE_TOKEN = re.compile(r".+")',
        "test_a_secret_that_is_not_one_clean_token_stops_the_start",
    ),
    M(
        "settings.py",
        '_BOT_TOKEN = re.compile(r"^\\d+:[A-Za-z0-9_-]+$")',
        '_BOT_TOKEN = re.compile(r".+")',
        "test_a_secret_that_is_not_one_clean_token_stops_the_start",
    ),
    # Open payments found before the retention, the sweep's budget, bounded reads, refunds of
    # any size, test payments marked, secrets never echoed.
    M(
        "settings.py",
        'extra="forbid", hide_input_in_errors=True',
        'extra="forbid", hide_input_in_errors=False',
        "test_a_secret_that_is_not_one_clean_token_stops_the_start",
    ),
    M(
        "app/deliver_notices.py",
        "current = copy.deepcopy(booking)",
        "current = booking",
        "test_a_store_that_does_not_take_the_mark_fails_the_run",
    ),
    M(
        "app/confirm_payment.py",
        "return booking if attempt is None else self._settle(booking, attempt.order_id)",
        "return booking if attempt is None or not self._rechecks.admit(attempt.order_id) else self._settle(booking, attempt.order_id)",
        "test_a_poll_just_before_does_not_let_a_repeat_hand_out_an_outlived_checkout",
    ),
    M(
        "domain/booking.py",
        "        if attempt is None:\n            return None\n        return attempt.checked_at or attempt.created_at",
        "        return None",
        "test_an_open_payment_counts_from_its_try_until_it_is_settled",
    ),
    M(
        "app/sweep.py",
        "            started - self._checkout_lifetime, self.BATCH",
        "            started + self._checkout_lifetime, self.BATCH",
        "test_a_checkout_within_its_lifetime_is_left_to_its_notice",
    ),
    M(
        "app/sweep.py",
        "        for booking in due:\n            if self._clock() >= until:",
        "        for booking in due:\n            if False:",
        "test_payments_past_the_budget_are_read_by_the_next_run",
    ),
    M(
        "app/sweep.py",
        "        for booking in self._repository.with_unsent_notices(self.BATCH):\n            if self._clock() >= until:",
        "        for booking in self._repository.with_unsent_notices(self.BATCH):\n            if False:",
        "test_a_run_past_its_budget_leaves_the_rest_for_the_next",
    ),
    M(
        "app/sweep.py",
        "            except PaymentProviderError:\n                log.warning(",
        "            except ValueError:\n                log.warning(",
        "test_a_provider_out_of_reach_fails_the_run",
    ),
    M(
        "app/sweep.py",
        "                self._confirm_payment.reconcile(booking.id)",
        "                pass",
        "test_a_payment_nobody_told_us_about_is_found_and_announced",
    ),
    M(
        "adapters/firestore.py",
        '"payment_open_as_of": booking.payment_open_as_of,',
        '"payment_open_as_of": None,',
        "test_finds_open_payments_older_than_a_cutoff_the_oldest_first and firestore",
        marks="firestore",
    ),
    M(
        "adapters/memory.py",
        "due.sort(key=lambda pair: pair[0])",
        "due.sort(key=lambda pair: pair[1].id)",
        "test_finds_open_payments_older_than_a_cutoff_the_oldest_first and memory",
    ),
    M(
        "adapters/firestore.py",
        "    timeout=8.0,\n)",
        "    timeout=30.0,\n)",
        "test_a_store_out_of_reach_is_told_within_seconds",
        marks="firestore",
    ),
    M(
        "adapters/telegram.py",
        "test = attempt is not None and attempt.provider == self._test_provider",
        "test = False",
        "test_a_payment_through_the_test_provider_says_so",
    ),
    M(
        "main.py",
        "test_provider=TEST_PROVIDER,",
        "test_provider=None,",
        "test_notices_say_when_a_booking_was_paid_through_the_test_merchant",
    ),
    # A sweep no single booking can jam, its queue moving on; retention by money; the test
    # merchant as a provider of its own.
    M(
        "app/confirm_payment.py",
        "        except OrderNotFoundError:\n            return self._record(",
        "        except KeyError:\n            return self._record(",
        "test_an_order_the_provider_lost_goes_to_a_human",
    ),
    M(
        "app/confirm_payment.py",
        "booking, lambda b: b.apply_report(order_id, report, self._clock()) or looked_at(b)",
        "booking, lambda b: b.apply_report(order_id, report, self._clock())",
        "test_orders_the_provider_keeps_open_go_to_the_back_of_the_queue",
    ),
    M(
        "app/confirm_payment.py",
        "            self._record(booking, looked_at)\n            raise",
        "            raise",
        "test_one_order_the_provider_cannot_answer_for_does_not_stop_the_run",
    ),
    M(
        "app/confirm_payment.py",
        "        if not self._holds(attempt):\n            return self._record(booking, looked_at)\n",
        "",
        "test_an_order_of_another_provider_is_only_put_back_in_the_queue",
    ),
    M(
        "app/sweep.py",
        "                if in_a_row >= self.PROVIDER_DOWN_AFTER:\n                    break",
        "                if False:\n                    break",
        "test_a_provider_that_is_down_is_asked_a_few_times_and_notices_still_go_out",
    ),
    M(
        "app/sweep.py",
        "                    break\n                continue\n",
        "                    break\n                return False\n",
        "test_one_order_the_provider_cannot_answer_for_does_not_stop_the_run",
    ),
    M(
        "app/sweep.py",
        "        notices_sent = self._send_notices(until=started + self.BUDGET)\n        return payments_read and notices_sent",
        "        return payments_read and self._send_notices(until=started + self.BUDGET)",
        "test_a_provider_that_is_down_is_asked_a_few_times_and_notices_still_go_out",
    ),
    M(
        "app/sweep.py",
        "until=started + self.BUDGET / 2",
        "until=started + self.BUDGET",
        "test_payments_past_the_budget_are_read_by_the_next_run",
    ),
    M(
        "app/sweep.py",
        "            except (ConcurrentModificationError, BookingNotFoundError):\n                continue",
        "            except ZeroDivisionError:\n                continue",
        "test_a_booking_that_keeps_changing or test_a_booking_the_retention_deleted",
    ),
    M(
        "app/sweep.py",
        "            if any(n in delivered.unsent_notices for n in booking.unsent_notices):",
        "            if delivered.unsent_notices:",
        "test_a_notice_recorded_meanwhile_by_another_path_is_no_failure",
    ),
    M(
        "app/sweep.py",
        'log.warning("sweep out of time with open payments left to read")',
        "pass",
        "test_a_run_out_of_time_says_so",
    ),
    M(
        "domain/booking.py",
        "        attempt.checked_at = now\n        return True",
        "        return True",
        "test_a_look_that_found_no_outcome_moves_the_open_payment_on",
    ),
    M(
        "domain/booking.py",
        'self._flag(f"order {order_id}: unknown to the provider")',
        "pass",
        "test_an_order_the_provider_lost_is_flagged",
    ),
    M(
        "adapters/firestore.py",
        '"checked_at": attempt.checked_at,',
        '"checked_at": None,',
        "test_reads_back_what_was_stored and firestore",
        marks="firestore",
    ),
    M(
        "adapters/firestore.py",
        "_READ_TIMEOUT = 5.0",
        "_READ_TIMEOUT = None",
        "test_a_store_out_of_reach_is_told_within_seconds and silent",
        marks="firestore",
    ),
    M(
        "adapters/flitt/provider.py",
        "name=TEST_PROVIDER if merchant_id == TEST_MERCHANT_ID else PROVIDER",
        "name=PROVIDER",
        "test_the_test_merchant_is_a_provider_of_its_own",
    ),
]


def restore_interrupted_run() -> None:
    if BACKUP.exists():
        backup = json.loads(BACKUP.read_text(encoding="utf-8"))
        Path(backup["file"]).write_bytes(base64.b64decode(backup["original"]))
        BACKUP.unlink()
        print(f"restored {backup['file']}, left mutated by an interrupted run")


def run(selection: str, marks: str) -> tuple[int, str]:
    """Run the selected tests; return pytest's exit code and its summary line."""
    command = [
        "uv",
        "run",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "--no-header",
        "-m",
        marks,
        "-k",
        selection,
    ]
    # A bytecode cache of its own, empty, for every run. Python trusts a cached module whose
    # source has the same size and modification second, and two mutants of one file can have
    # both: on a fast machine the second ran the first's code (seen on CI, a mutant "survived").
    with tempfile.TemporaryDirectory(prefix="mutant-pycache-") as cache:
        env = {**os.environ, "PYTHONPYCACHEPREFIX": cache}
        done = subprocess.run(command, capture_output=True, text=True, check=False, env=env)
    lines = [line for line in done.stdout.splitlines() if line.strip()]
    return done.returncode, lines[-1] if lines else ""


def verdict(code: int, summary: str) -> str:
    if code == 1 and " failed" in summary and " error" not in summary:
        return "caught"
    if code == 0:
        return "SURVIVED"
    if code == 5:
        return "NO SUCH TEST"
    return f"BROKEN (exit {code})"


def main() -> int:
    restore_interrupted_run()
    if not os.environ.get("FIRESTORE_EMULATOR_HOST"):
        print("start the Firestore emulator and set FIRESTORE_EMULATOR_HOST (api/README.md)")
        return 1
    # Every fragment checked before anything runs: a refactoring that moved several rules
    # names all of them at once, not one per run.
    stale = [
        m for m in MUTATIONS if (SRC / m.file).read_text(encoding="utf-8").count(m.original) != 1
    ]
    for mutation in stale:
        print(f"{mutation.file}: fragment not found exactly once: {mutation.original!r}")
    if stale:
        return 1
    if run("not live", "not live")[0] != 0:
        print("the suite is not green without mutations; fix that first")
        return 1
    survived = []
    for number, mutation in enumerate(MUTATIONS, 1):
        original = mutation.apply()
        try:
            outcome = verdict(*run(mutation.caught_by, mutation.marks))
        finally:
            mutation.restore(original)
        print(f"{number:2} {outcome:<14} {mutation.file}: {mutation.caught_by}")
        if outcome != "caught":
            survived.append(mutation)
    print(f"{len(MUTATIONS) - len(survived)}/{len(MUTATIONS)} caught")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
