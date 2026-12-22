"""Prove that the tests can fail: break each key rule and expect its own test to catch it.

Run from api/: uv run python scripts/check_mutations.py [--shard I/N]

With `--shard I/N` only every N-th mutation from the I-th (counting from 0) runs, so that N
machines share the work; together they run every mutation once. The whole suite, which must be
green without mutations, is run by the first of them, for all.

A mutant counts as caught only when its named test runs and fails: pytest reports failures and
no errors. A mutant that does not import, or breaks a fixture, is reported as broken, not as
caught. Each fragment must occur exactly once in its file, so a refactoring that moves a rule
makes this script fail loudly until the mutation is updated. The original of the file being
mutated is kept in .mutation-backup until it is restored, so a run killed half-way is repaired
by the next one.
"""

from __future__ import annotations

import argparse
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
        "if told_paid or attempt.status in {attempt_status, AttemptStatus.APPROVED}:",
        "if told_paid or attempt.status in {attempt_status}:",
        "test_a_failure_after_approval_is_stale",
    ),
    M(
        "domain/booking.py",
        "self.status is BookingStatus.AWAITING_PAYMENT and awaits_only_this",
        "awaits_only_this",
        "test_a_failure_while_flagged_keeps_the_flag",
    ),
    M(
        "domain/booking.py",
        "attempt is self.current_attempt and not self.told_paid_unconfirmed",
        "not self.told_paid_unconfirmed",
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
    # Storage: a stale copy never overwrites a newer one.
    M(
        "adapters/memory.py",
        "if stored.version != booking.version:",
        "if False:",
        "test_a_stale_copy_cannot_overwrite_a_newer_one",
    ),
    # Confirming payments.
    M(
        "app/confirm_payment.py",
        "if booking is None or attempt is None or not self._holds(attempt):",
        "if booking is None or attempt is None:",
        "test_unknown_orders_and_orders_of_another_provider",
    ),
    M(
        "app/confirm_payment.py",
        "if self._holds(attempt) and self._rechecks.admit(attempt.order_id):",
        "if self._holds(attempt):",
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
        "if booking.open_checkout_url is not None or booking.told_paid_unconfirmed:",
        "if booking.told_paid_unconfirmed:",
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
        "language=command.language,",
        "language=Language.RU,",
        "test_the_checkout_speaks_the_language_the_customer_booked_in",
    ),
    # Settings: an unknown name stops the start.
    M(
        "settings.py",
        "if unknown:",
        "if False:",
        "test_a_misspelt_environment_variable_stops_the_start",
    ),
    # Each format is booked at its own price and reads as itself at the provider.
    M(
        "app/open_booking.py",
        "offer = self._catalog.offer(command.booking_format)",
        "offer = next(iter(self._catalog.offers.values()))",
        "test_charges_the_price_of_the_format_booked",
    ),
    M(
        "app/open_booking.py",
        "return offer.price(command.language, command.currency)",
        "return offer.price(Language.RU, command.currency)",
        "test_a_booking_is_charged_in_the_currency_of_its_language",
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
        "tuple(Money(minor[c], c) for c in parsed.also_sold_in.get(language, ())),",
        "(),",
        "test_a_language_also_sells_in_the_currencies_it_names",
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
    # A request for a meeting: whole to the owner, or a failure the visitor sees.
    M(
        "http/errors.py",
        'return answer("owner_not_reached", 502)',
        'return answer("ok", 204)',
        "test_a_request_the_messenger_refused_is_a_failure",
    ),
    M(
        "http/meetings.py",
        "inbox.meeting_requested(body.to_request())",
        "body.to_request()",
        "test_a_request_reaches_the_owner_whole_and_asks_for_no_payment",
    ),
    M(
        "http/schemas.py",
        "convenient_time=self.convenient_time,",
        'convenient_time="",',
        "test_a_request_reaches_the_owner_whole_and_asks_for_no_payment",
    ),
    M(
        "adapters/telegram.py",
        'lines += ["", request.about]',
        "pass",
        "test_a_meeting_request_carries_the_whole_form",
    ),
    M(
        "main.py",
        "meeting_inbox=notifier,",
        "meeting_inbox=LoggingNotifier(),",
        "test_a_meeting_request_goes_to_the_composed_messenger",
    ),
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
        '"payment_ids": [\n            a.provider_payment_id for a in booking.attempts if a.provider_payment_id is not None\n        ],',
        '"payment_ids": [],',
        "test_finds_by_idempotency_key_and_by_the_provider_s_payment_id and firestore",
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
        "a.charged is not None or a.refunded is not None or a.announced_paid_at is not None",
        "False",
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
        "            and attempt.outlived(self._clock())\n",
        "            and False\n",
        "test_a_repeat_after_the_checkout_lifetime_asks_the_provider_first",
    ),
    M(
        "domain/payment.py",
        "return self.expires_at is not None and self.expires_at <= now",
        "return self.expires_at is not None",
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
        'if not hmac.compare_digest((authorization or "").encode(), f"Bearer {token}".encode()):',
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
        "if token is None:",
        "if False:",
        "test_without_their_tokens_the_routes_do_not_exist",
    ),
    M(
        "http/internal.py",
        "if sweep.run():",
        "if True:",
        "test_a_sweep_that_could_not_deliver_fails_for_the_scheduler",
    ),
    M(
        "http/internal.py",
        'log.warning("the sweep left work undone: the payment provider or the messenger failed")',
        "pass",
        "test_a_sweep_that_could_not_deliver_fails_for_the_scheduler",
    ),
    # Below the error alert's level: one failed run must not mail (infra/, sweep_failed).
    M(
        "http/internal.py",
        "log.warning(",
        "log.error(",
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
        "        notices=deliver_notices,\n        clock=clock,\n        recheck_interval",
        "        notices=DeliverNotices(repository=repository, notifier=LoggingNotifier()),\n        clock=clock,\n        recheck_interval",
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
    # any size, secrets never echoed.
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
        "            return booking\n        return self._settle(booking, attempt.order_id)\n",
        "            return booking\n        if not self._rechecks.admit(attempt.order_id):\n            return booking\n        return self._settle(booking, attempt.order_id)\n",
        "test_a_poll_just_before_does_not_let_a_repeat_hand_out_an_outlived_checkout",
    ),
    M(
        "domain/booking.py",
        "        return None if attempt is None else _last_seen(attempt)",
        "        return None",
        "test_an_open_payment_counts_from_its_try_until_it_is_settled",
    ),
    M(
        "app/sweep.py",
        "            started - self._recheck_after, self.BATCH",
        "            started + self._recheck_after, self.BATCH",
        "test_an_open_payment_seen_lately_is_left_to_its_notice",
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
    # A sweep no single booking can jam, its queue moving on; retention by money; an order
    # settled only with the provider that holds it.
    M(
        "app/confirm_payment.py",
        "        except OrderNotFoundError:\n            return self._record(",
        "        except KeyError:\n            return self._record(",
        "test_an_order_the_provider_lost_goes_to_a_human",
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
        "app/confirm_payment.py",
        "        if not self._holds(attempt):\n            return self._record(booking, looked_at)\n",
        "        if not self._holds(attempt):\n            return self._record(booking, lambda b: b.looked_at_payment(order_id, self._clock()))\n",
        "test_an_order_of_another_provider_told_paid_is_flagged_without_being_read",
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
        "            self._flag(reason)\n",
        "            pass\n",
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
    # Lava (PR: payments through Lava).
    M(
        "adapters/lava/client.py",
        "if response.status_code == httpx.codes.NOT_FOUND:",
        "if False:",
        "test_an_invoice_lava_does_not_know_is_not_found",
    ),
    M(
        "adapters/lava/client.py",
        "names = sorted(str(name)[:40] for name in details)[:5]",
        "names = sorted(str(v) for v in details.values())[:5]",
        "test_lava_s_refusal_is_named_without_what_it_repeats_of_the_request",
    ),
    M(
        "adapters/lava/provider.py",
        "        if offer is None:\n",
        "        if False:\n",
        "test_a_format_without_a_lava_offer_is_not_sent",
    ),
    M(
        "adapters/lava/provider.py",
        "if request.amount.currency not in CURRENCIES:",
        "if False:",
        "test_lari_are_not_sent_to_lava",
    ),
    M(
        "adapters/lava/provider.py",
        'not payment_url.startswith("https://")',
        "False",
        "test_an_answer_that_opens_no_checkout_is_a_provider_error",
    ),
    M(
        "adapters/lava/provider.py",
        'if reply.get("id") != payment_id:',
        "if False:",
        "test_a_report_we_cannot_trust_is_a_provider_error",
    ),
    M(
        "adapters/lava/provider.py",
        "minor != minor.to_integral_value() or ",
        "",
        "test_a_report_we_cannot_trust_is_a_provider_error",
    ),
    M(
        "adapters/lava/provider.py",
        'if status == "FAILED":',
        'if status == "DECLINED":',
        "test_a_declined_order_is_not_charged",
    ),
    M(
        "adapters/lava/provider.py",
        '_PENDING = frozenset({"NEW", "IN_PROGRESS"})',
        '_PENDING = frozenset({"NEW"})',
        "test_an_invoice_in_payment_is_still_pending",
    ),
    M(
        "adapters/lava/provider.py",
        '"amount": float(major(request.amount)),',
        '"amount": float(request.amount.amount_minor),',
        "test_an_invoice_is_opened_on_the_format_s_offer_for_the_booked_amount",
    ),
    M(
        "adapters/lava/provider.py",
        '"email": request.customer_email,',
        '"email": None,',
        "test_an_invoice_is_opened_on_the_format_s_offer_for_the_booked_amount",
    ),
    M(
        "adapters/lava/provider.py",
        '_CHECKOUT_LANGUAGES = {"ru": "RU", "en": "EN"}',
        '_CHECKOUT_LANGUAGES = {"en": "EN"}',
        "test_the_checkout_speaks_the_customer_s_language_or_english",
    ),
    M(
        "adapters/lava/notices.py",
        'return hmac.compare_digest((given_key or "").encode(), self._key)',
        "return True",
        "test_only_the_webhook_key_is_authentic",
    ),
    M(
        "adapters/lava/notices.py",
        'whole = data.get("refund_type") == "full"',
        'whole = data.get("refund_type") != "partial"',
        "test_reads_what_the_notice_is_about",
    ),
    M(
        "adapters/lava/notices.py",
        'if event == "chargeback.initiated":',
        "if False:",
        "test_reads_what_the_notice_is_about",
    ),
    M(
        "adapters/lava/notices.py",
        "if _product(payload) in self._other_products:",
        "if False:",
        "test_what_others_of_the_account_sell_is_left_alone",
    ),
    M(
        "adapters/lava/notices.py",
        '(data, "product_id")',
        '(data, "id")',
        "test_what_others_of_the_account_sell_is_left_alone",
    ),
    M(
        "main.py",
        "get_secret_value(), settings.lava_other_products\n",
        "get_secret_value()\n",
        "test_a_sale_of_another_service_is_no_error_of_ours",
    ),
    M(
        "adapters/lava/notices.py",
        "if event not in _PAYMENT_EVENTS:",
        "if False:",
        "test_events_no_booking_holds_are_left_alone",
    ),
    M(
        "http/lava.py",
        "        if not notices.authentic(api_key):\n",
        "        if False:\n",
        "test_a_notice_without_the_webhook_key_changes_nothing",
    ),
    M(
        "http/lava.py",
        'return PlainTextResponse("not yet", status_code=409)',
        'return PlainTextResponse("OK")',
        "test_a_refund_of_an_invoice_not_paid_yet_is_asked_again",
    ),
    M(
        "http/lava.py",
        "elif read.event is LavaEvent.REFUNDED:",
        "elif False:",
        "test_a_full_refund_refunds_the_booking_and_tells_the_owner",
    ),
    M(
        "app/confirm_payment.py",
        "if attempt.outlived(self._clock()) and report.outcome is Outcome.PENDING:",
        "if report.outcome is Outcome.PENDING:",
        "test_a_checkout_still_taking_payments_is_read_again_only_as_long_later",
    ),
    M(
        "app/confirm_payment.py",
        "if attempt.outlived(self._clock()) and report.outcome is Outcome.PENDING:",
        "if False:",
        "test_a_checkout_that_lapsed_unpaid_is_closed",
    ),
    M(
        "app/confirm_payment.py",
        "        if charged is None:\n            raise NotChargedYetError",
        "        if False:\n            raise NotChargedYetError",
        "test_a_refund_of_an_unpaid_order_waits_for_the_payment",
    ),
    M(
        "app/confirm_payment.py",
        "whole = Charged(amount=charged, refunded=charged)",
        "whole = Charged(amount=charged, refunded=Money.zero(charged.currency))",
        "test_a_full_refund_made_in_the_provider_cabinet_refunds_the_booking",
    ),
    M(
        "app/confirm_payment.py",
        "        if attempt.charged is None:\n            booking = self._settle(booking, attempt.order_id)",
        "        if False:\n            booking = self._settle(booking, attempt.order_id)",
        "test_a_refund_of_a_payment_not_recorded_yet_reads_the_payment_first",
    ),
    M(
        "domain/booking.py",
        'return self.review_reason is not None and reason in self.review_reason.split("; ")',
        "return False",
        "test_what_only_a_human_can_settle_is_flagged_once",
    ),
    M(
        "domain/booking.py",
        "if attempt.provider_payment_id == payment_id:",
        "if attempt.provider_payment_id != payment_id:",
        "test_a_paid_notice_settles_the_booking_from_what_the_provider_says",
    ),
    M(
        "adapters/memory.py",
        "lambda b: any(a.provider_payment_id == payment_id for a in b.attempts)",
        "lambda b: True",
        "test_finds_by_idempotency_key_and_by_the_provider_s_payment_id and memory",
    ),
    M(
        "app/catalog.py",
        "if len(set(extra)) != len(extra) or self.currency.get(language) in extra:",
        "if False:",
        "test_rejects_a_broken_catalog and also_sold_in",
    ),
    M(
        "app/catalog.py",
        "        for money in prices.all:\n",
        "        for money in (prices.own,):\n",
        "test_a_language_also_sells_in_the_currencies_it_names",
    ),
    M(
        "app/open_booking.py",
        "booking_format=self._catalog.charged_as[booking.format],",
        "booking_format=booking.format,",
        "test_charges_the_format_a_package_starts_with",
    ),
    M(
        "app/open_booking.py",
        "booking.price.currency is not price.currency",
        "False",
        "test_a_repeat_in_another_currency_is_another_request",
    ),
    M(
        "main.py",
        "    if unsold:\n",
        "    if False:\n",
        "test_every_format_a_booking_is_charged_as_needs_its_lava_offer",
    ),
    M(
        "settings.py",
        "if not all(_UUID.fullmatch(offer) for offer in value.values()):",
        "if False:",
        "test_a_lava_offer_is_a_uuid",
    ),
    M(
        "settings.py",
        "lava_webhook_key: SecretStr = Field(min_length=32)",
        "lava_webhook_key: SecretStr",
        "test_a_secret_that_is_not_one_clean_token_stops_the_start",
    ),
    M(
        "http/errors.py",
        'return answer("currency_not_sold", 422)',
        'return answer("currency_not_sold", 500)',
        "test_a_currency_the_language_does_not_sell_in_is_refused_with_422",
    ),
    # Lava's link lifetime, refunds told apart, transfers to the owner's account (review of
    # the Lava PR).
    M(
        "adapters/lava/provider.py",
        "    Currency.EUR: timedelta(minutes=15),",
        "    Currency.EUR: timedelta(minutes=60),",
        "test_a_checkout_lives_as_long_as_lava_s_payment_link",
    ),
    M(
        "adapters/lava/provider.py",
        "lifetime=LINK_LIFETIME[request.amount.currency],",
        "lifetime=LINK_LIFETIME[Currency.RUB],",
        "test_a_checkout_lives_as_long_as_lava_s_payment_link",
    ),
    M(
        "domain/booking.py",
        "attempt.expires_at = attempt.created_at + lifetime",
        "attempt.expires_at = attempt.created_at + lifetime * 4",
        "test_a_checkout_lives_as_long_as_its_provider_takes_payments_through_it",
    ),
    M(
        "domain/payment.py",
        "return self.expires_at is not None and self.expires_at <= now",
        "return self.expires_at is not None and self.expires_at < now",
        "test_a_checkout_lives_as_long_as_its_provider_takes_payments_through_it",
    ),
    M(
        "adapters/firestore.py",
        '        "expires_at": attempt.expires_at,\n',
        "",
        "test_reads_back_what_was_stored",
        marks="firestore",
    ),
    M(
        "app/confirm_payment.py",
        "return b.looked_at_payment(order_id, now) or flagged",
        "return flagged",
        "test_a_checkout_still_taking_payments_is_read_again_only_as_long_later",
    ),
    M(
        "adapters/lava/notices.py",
        '            raise ValueError("no webhook key")',
        "            pass",
        "test_an_empty_webhook_key_is_refused",
    ),
    M(
        "adapters/lava/notices.py",
        '    if not isinstance(raw, str):\n        raise InvalidNoticeError("no event type")',
        '    if raw is None:\n        raise InvalidNoticeError("no event type")',
        "test_a_notice_it_cannot_read_is_refused",
    ),
    M(
        "adapters/lava/notices.py",
        "case_id = data.get(_CASE_IDS[event])",
        'case_id = data.get("refund_id")',
        "test_reads_what_the_notice_is_about",
    ),
    M(
        "adapters/lava/notices.py",
        "not _CASE_ID.fullmatch(case_id)",
        "not case_id",
        "test_a_notice_it_cannot_read_is_refused",
    ),
    M(
        "adapters/lava/notices.py",
        '_CASE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")',
        '_CASE_ID = re.compile(r".{1,64}")',
        "test_a_notice_it_cannot_read_is_refused",
    ),
    M(
        "http/lava.py",
        "confirm_payment.refer(read.payment_id, _CASES[read.event], read.case_id)",
        "confirm_payment.refer(read.payment_id, _CASES[read.event])",
        "test_a_second_partial_refund_is_a_case_of_its_own",
    ),
    M(
        "domain/booking.py",
        'return f"order {order_id}: {case.value}" + (f" ({case_id})" if case_id else "")',
        'return f"order {order_id}: {case.value}"',
        "test_a_second_partial_refund_is_a_case_of_its_own",
    ),
    M(
        "app/confirm_payment.py",
        "        if attempt.charged is None:\n            booking = self._settle(booking, order_id)",
        "        if False:\n            booking = self._settle(booking, order_id)",
        "test_a_partial_refund_ahead_of_its_payment_notice_finds_the_payment_first",
    ),
    M(
        "http/lava.py",
        "level = logging.ERROR if read.event is LavaEvent.PAID else logging.WARNING",
        "level = logging.WARNING",
        "test_an_invoice_of_no_booking_is_acknowledged",
    ),
    M(
        "http/lava.py",
        "valid = re.fullmatch(BOOKING_ID_PATTERN, booking_id)",
        "valid = True",
        "test_a_return_without_a_booking_of_ours_lands_on_an_error",
    ),
    M(
        "app/open_booking.py",
        "if not by_transfer and command.customer.email is None:",
        "if False:",
        "test_a_card_payment_without_an_email_is_refused_before_anything_is_stored",
    ),
    M(
        "app/open_booking.py",
        "by_transfer = price.currency in self._catalog.paid_by_transfer",
        "by_transfer = False",
        "TestPaidByTransfer",
    ),
    M(
        "domain/booking.py",
        "        self.unsent_notices.append(OwnerNotice(NoticeKind.AWAITING_TRANSFER, now))\n",
        "",
        "test_the_owner_is_told_to_watch_for_it_and_no_checkout_opens",
    ),
    M(
        "app/open_booking.py",
        "            return self._notices.deliver(booking)\n        return self._open_checkout",
        "            return booking\n        return self._open_checkout",
        "test_the_owner_is_told_to_watch_for_it_and_no_checkout_opens",
    ),
    M(
        "app/open_booking.py",
        "        if booking.current_attempt is not None and booking.current_attempt.by_transfer:\n            # Paid by transfer: there is no checkout to open, now or later.\n            return booking\n",
        "",
        "test_a_repeat_returns_the_same_booking_and_tells_no_one_again",
    ),
    # Round 2: a paid notice is never closed by the clock; what alerts; the way back from Lava.
    M(
        "http/lava.py",
        "                confirm_payment.paid(read.payment_id)",
        "                confirm_payment.confirm(read.payment_id)",
        "test_a_notice_is_only_a_signal_the_provider_is_asked",
    ),
    M(
        "http/lava.py",
        'methods=["GET", "POST"]',
        'methods=["GET"]',
        "test_the_customer_comes_back_to_the_booking_page",
    ),
    M(
        "http/lava.py",
        'return CheckoutSettings(return_url_template=f"{api_base_url}{RETURN_PATH}")',
        'return CheckoutSettings(return_url_template=f"{api_base_url}/back/{{language}}/{{booking_id}}")',
        "test_the_address_lava_is_given_brings_the_customer_back",
    ),
    # Round 2: transfers recorded as the price only; no email kept for them; one way to pay.
    M(
        "app/record_transfer.py",
        "if received != booking.price.amount_minor:",
        "if False:",
        "test_an_arrival_other_than_the_price_is_refused_and_changes_nothing",
    ),
    M(
        "http/errors.py",
        'return answer("not_the_price", 422)',
        'return answer("booking_conflict", 409)',
        "test_an_arrival_other_than_the_price_is_refused",
    ),
    M(
        "http/schemas.py",
        "if self.returned_minor > self.received_minor:",
        "if False:",
        "test_an_amount_that_is_no_amount_is_refused",
    ),
    M(
        "app/open_booking.py",
        "if by_transfer and command.customer.email is not None:",
        "if False:",
        "test_an_email_is_not_taken_and_nothing_is_stored",
    ),
    M(
        "http/errors.py",
        'return answer("email_not_taken", 422)',
        'return answer("booking_conflict", 409)',
        "test_a_booking_in_lari_with_an_email_is_refused",
    ),
    M(
        "app/catalog.py",
        "            if len(ways) > 1:",
        "            if False:",
        "test_a_language_sells_by_card_or_by_transfer_not_both",
    ),
    M(
        "domain/booking.py",
        "if self.status is BookingStatus.AWAITING_PAYMENT and attempt and attempt.is_open:",
        "if self.status is BookingStatus.AWAITING_PAYMENT and attempt and (attempt.is_open or attempt.by_transfer):",
        "test_a_booking_paid_by_transfer_is_never_read_from_a_provider",
    ),
    M(
        "app/record_transfer.py",
        "if attempt is None or not attempt.by_transfer:",
        "if attempt is None:",
        "test_a_booking_paid_by_card_is_not_the_owner_s_to_mark",
    ),
    M(
        "app/record_transfer.py",
        "Money(returned, currency)",
        "Money(0, currency)",
        "test_sent_back_in_full_refunds_the_booking",
    ),
    M(
        "app/record_transfer.py",
        "            return self._notices.deliver(booking)",
        "            return booking",
        "test_the_price_arrived_pays_the_booking_and_tells_the_owner_once",
    ),
    M(
        "app/record_transfer.py",
        "            except ConcurrentModificationError:\n                continue",
        "            except ConcurrentModificationError:\n                raise",
        "test_a_concurrent_change_of_the_booking_does_not_lose_the_record",
    ),
    M(
        "http/internal.py",
        "@router.post(TRANSFER_PATH, dependencies=[Depends(owner)])",
        "@router.post(TRANSFER_PATH)",
        "test_nobody_else_can_mark_a_booking_paid",
    ),
    M(
        "http/internal.py",
        "        _authorize(owner_token, authorization)",
        "        _authorize(sweep_token, authorization)",
        "test_nobody_else_can_mark_a_booking_paid",
    ),
    M(
        "http/schemas.py",
        "received_minor: int = Field(ge=1, le=100_000_000)",
        "received_minor: int = Field(ge=0, le=100_000_000)",
        "test_an_amount_that_is_no_amount_is_refused",
    ),
    M(
        "http/schemas.py",
        'payment="transfer" if by_transfer else "card",',
        'payment="card",',
        "test_a_booking_in_lari_shows_the_transfer_and_no_checkout",
    ),
    M(
        "settings.py",
        "        if self.owner_token is None:",
        "        if False:",
        "test_cloud_run_needs_the_owner_s_token",
    ),
    # The catalog names the currencies paid by transfer; one no language sells in is refused.
    M(
        "app/catalog.py",
        "        parsed.paid_by_transfer,\n",
        "        frozenset(),\n",
        "test_names_the_currencies_paid_by_transfer",
    ),
    M(
        "app/catalog.py",
        '        if unsold:\n            raise ValueError(f"no language sells in',
        '        if False:\n            raise ValueError(f"no language sells in',
        "test_a_currency_paid_by_transfer_is_one_a_language_sells_in",
    ),
    M(
        "main.py",
        "    if unpaid:\n",
        "    if False:\n",
        "test_a_currency_neither_lava_nor_a_transfer_takes_stops_the_start",
    ),
    M(
        "main.py",
        "        notices=deliver_notices,\n        clock=clock,\n        new_id",
        "        notices=DeliverNotices(repository=repository, notifier=LoggingNotifier()),\n        clock=clock,\n        new_id",
        "test_a_booking_in_lari_tells_the_owner_through_the_same_messenger",
    ),
    M(
        "app/catalog.py",
        "        if currency is None:\n            return prices.own",
        "        if currency is None:\n            return prices.all[-1]",
        "test_a_language_also_sells_in_the_currencies_it_names",
    ),
    M(
        "app/catalog.py",
        "        if len(set(currencies)) != len(currencies):",
        "        if False:",
        "test_a_currency_is_priced_once_per_language",
    ),
    M(
        "adapters/telegram.py",
        'return f"Оплачена бронь {booking.id}: {booking.price}\\n{booking.format}\\n{who}"',
        'return f"Оплачена бронь {booking.id}\\n{booking.format}\\n{who}"',
        "test_sends_the_booking_to_the_owner_chat_as_plain_text",
    ),
    # Round 3: an order told paid ends charged or with a human; the notice's key before its
    # body, a wrong key under its own alert; a transfer's window; the owner's chat.
    M(
        "app/confirm_payment.py",
        "        if isinstance(report, Charged):\n            return self._record(booking, lambda b: b.apply_report(order_id, report, self._clock()))",
        "        if False:\n            return self._record(booking, lambda b: b.apply_report(order_id, report, self._clock()))",
        "test_a_paid_notice_ahead_of_the_provider_s_read_is_asked_again_not_expired",
    ),
    M(
        "domain/booking.py",
        "if attempt.announced_paid_at is not None or attempt.status is AttemptStatus.APPROVED:",
        "if attempt.announced_paid_at is not None:",
        "test_a_payment_the_provider_told_of_is_remembered_once",
    ),
    M(
        "adapters/firestore.py",
        '"announced_paid_at": attempt.announced_paid_at,',
        '"announced_paid_at": None,',
        "test_reads_back_what_was_stored and firestore",
        marks="firestore",
    ),
    M(
        "http/lava.py",
        "                log.warning(WRONG_KEY)",
        "                log.error(WRONG_KEY)",
        "test_a_wrong_key_has_an_alert_of_its_own_not_the_errors_one",
    ),
    M(
        "http/lava.py",
        "        if not notices.authentic(api_key):\n",
        "        _json_object(await request.body())\n        if not notices.authentic(api_key):\n",
        "test_the_key_is_checked_before_the_body_is_parsed",
    ),
    M(
        "http/lava.py",
        'log.error("could not read a Lava notice: %s", exc)',
        'log.warning("could not read a Lava notice: %s", exc)',
        "test_a_notice_we_cannot_read_is_refused",
    ),
    M(
        "http/lava.py",
        "    if not isinstance(payload, dict):\n",
        "    if False:\n",
        "test_the_key_is_checked_before_the_body_is_parsed",
    ),
    M(
        "domain/booking.py",
        "TRANSFER_WINDOW = timedelta(days=14)",
        "TRANSFER_WINDOW = timedelta(days=30)",
        "test_a_transfer_is_given_two_weeks_and_its_booking_kept_well_past_them",
    ),
    M(
        "domain/booking.py",
        "        attempt.expires_at = now + TRANSFER_WINDOW\n",
        "",
        "test_a_transfer_is_given_two_weeks_and_its_booking_kept_well_past_them",
    ),
    M(
        "domain/booking.py",
        "if not waiting or attempt.by_transfer:",
        "if not waiting:",
        "test_a_transfer_never_takes_a_checkout",
    ),
    M(
        "http/schemas.py",
        "transfer_by=attempt.expires_at if attempt is not None and by_transfer else None,",
        "transfer_by=None,",
        "test_a_booking_in_lari_shows_the_transfer_and_no_checkout",
    ),
    M(
        "adapters/telegram.py",
        'return f"Бронь {booking.id} ждёт перевода: {booking.price}\\n{booking.format}"',
        'return f"Бронь {booking.id} ждёт перевода: {booking.price}\\n{booking.format}\\n{who}"',
        "test_an_awaited_transfer_carries_nothing_a_stranger_typed",
    ),
    # Round 4: an order told paid stays awaited, kept and read until its charge or a human,
    # whatever became of its booking; a notice not recorded is not acknowledged.
    M(
        "domain/booking.py",
        "        told_paid = attempt.announced_paid_at is not None\n",
        "        told_paid = False\n",
        "test_neither_a_failed_read_nor_the_clock_closes_it",
    ),
    M(
        "domain/booking.py",
        "a.refunded is not None or a.announced_paid_at is not None",
        "a.refunded is not None",
        "test_flagged_it_is_still_awaited_and_kept",
    ),
    M(
        "domain/booking.py",
        "if a is open_attempt or a.told_paid_unconfirmed]",
        "if a is open_attempt]",
        "test_a_payment_told_of_and_flagged_is_read_on_until_its_charge_shows",
    ),
    M(
        "domain/payment.py",
        "return self.announced_paid_at is not None and self.charged is None",
        "return self.announced_paid_at is not None",
        "test_its_charge_settles_the_flag_it_alone_raised",
    ),
    M(
        "domain/booking.py",
        "if self.review_reason == unconfirmed and not paid_elsewhere:",
        "if self.review_reason == unconfirmed:",
        "test_its_charge_after_another_payment_is_a_second_one_not_a_settled_doubt",
    ),
    M(
        "domain/booking.py",
        "if self.review_reason == unconfirmed and not paid_elsewhere:",
        "if False:",
        "test_its_charge_settles_the_flag_it_alone_raised",
    ),
    M(
        "domain/booking.py",
        "told = attempt.announced_paid_at is not None and not paid_elsewhere",
        "told = False",
        "test_its_charge_keeps_a_flag_raised_for_anything_else",
    ),
    M(
        "domain/booking.py",
        "        if not self._flagged_with(reason):\n",
        "        if True:\n",
        "test_a_lost_order_is_flagged_once_and_moved_back_in_the_queue",
    ),
    M(
        "domain/booking.py",
        "        attempt.checked_at = now\n        reason = ",
        "        reason = ",
        "test_a_lost_order_is_flagged_once_and_moved_back_in_the_queue",
    ),
    M(
        "app/confirm_payment.py",
        "            self._repository.save(booking)\n            return booking\n",
        "            return booking\n",
        "test_a_booking_edited_by_hand_leaves_the_sweep_s_queue_at_its_next_read",
        marks="firestore",
    ),
    M(
        "adapters/firestore.py",
        'announced_paid_at=_utc_or_none(data.get("announced_paid_at")),',
        'announced_paid_at=_utc_or_none(data["announced_paid_at"]),',
        "test_a_booking_stored_before_told_payments_were_kept_still_reads",
        marks="firestore",
    ),
    M(
        "adapters/lava/notices.py",
        "NOTICE_READ_LAG = timedelta(hours=1)",
        "NOTICE_READ_LAG = timedelta(0)",
        "test_a_paid_notice_its_read_does_not_show_is_flagged_after_lava_s_read_lag",
    ),
    M(
        "main.py",
        "unconfirmed_after=NOTICE_READ_LAG,",
        "unconfirmed_after=NOTICE_READ_LAG * 0,",
        "test_a_paid_notice_its_read_does_not_show_is_flagged_after_lava_s_read_lag",
    ),
    M(
        "http/lava.py",
        'log.warning("rejected a Lava notice without a webhook key")',
        'log.error("rejected a Lava notice without a webhook key")',
        "test_a_wrong_key_has_an_alert_of_its_own_not_the_errors_one",
    ),
    M(
        "http/lava.py",
        "        return await run_in_threadpool(settle, read)\n",
        '        try:\n            return await run_in_threadpool(settle, read)\n        except Exception:\n            return PlainTextResponse("OK")\n',
        "test_a_notice_that_cannot_be_recorded_is_not_acknowledged",
    ),
    M(
        "http/lava.py",
        "except (ValueError, RecursionError):",
        "except ValueError:",
        "test_a_notice_nested_too_deep_to_read_is_refused_not_a_crash",
    ),
    # Round 5: the unconfirmed flag decided on the booking as it stands, in the aggregate.
    M(
        "domain/booking.py",
        "if announced is None or not attempt.told_paid_unconfirmed or now - announced < after:",
        "if announced is None or now - announced < after:",
        "test_a_charge_recorded_while_the_order_was_being_flagged_is_not_flagged_after_it",
    ),
    M(
        "domain/booking.py",
        "if announced is None or not attempt.told_paid_unconfirmed or now - announced < after:",
        "if announced is None or not attempt.told_paid_unconfirmed or now - announced <= after:",
        "test_unconfirmed_is_flagged_once_after_the_lag_and_the_order_looked_at_each_time",
    ),
    M(
        "domain/booking.py",
        "        attempt.checked_at = now\n        self.report_case(order_id, ProviderCase.PAYMENT_UNCONFIRMED, now)",
        "        self.report_case(order_id, ProviderCase.PAYMENT_UNCONFIRMED, now)",
        "test_unconfirmed_is_flagged_once_after_the_lag_and_the_order_looked_at_each_time",
    ),
    M(
        "domain/booking.py",
        "return sorted(awaited, key=_last_seen)",
        "return sorted(awaited, key=_last_seen, reverse=True)",
        "test_of_two_awaited_orders_the_one_unseen_longest_is_read_first",
    ),
    M(
        "app/confirm_payment.py",
        "            announced = b.payment_announced(order_id, now)\n",
        "            announced = False\n",
        "test_an_order_told_paid_is_closed_by_its_charge_or_a_human_never_by_the_clock",
    ),
    M(
        "app/confirm_payment.py",
        "return b.payment_unconfirmed(order_id, now, self._unconfirmed_after) or announced",
        "return announced",
        "test_a_paid_notice_the_read_calls_failed_is_flagged_not_recorded_declined",
    ),
    M(
        "app/confirm_payment.py",
        "            flagged = b.payment_unconfirmed(order_id, now, self._unconfirmed_after)\n",
        "            flagged = False\n",
        "test_an_order_told_paid_is_closed_by_its_charge_or_a_human_never_by_the_clock",
    ),
    M(
        "app/confirm_payment.py",
        "            applied = b.apply_report(order_id, report, self._clock())\n            return looked_at(b) or applied\n",
        "            looked = looked_at(b)\n            return b.apply_report(order_id, report, self._clock()) or looked\n",
        "test_a_charge_read_past_the_lag_is_the_payment_not_a_flag",
    ),
    M(
        "app/confirm_payment.py",
        "        if isinstance(report, Charged):\n            return self._record(",
        "        if False:\n            return self._record(",
        "test_a_charge_read_past_the_lag_is_the_payment_not_a_flag",
    ),
    # An order told paid asks for no second payment, whichever came first, the telling or its end.
    M(
        "domain/booking.py",
        "return attempt.checkout_url if attempt and not self.told_paid_unconfirmed else None",
        "return attempt.checkout_url if attempt else None",
        "test_its_checkout_is_not_handed_out_while_its_charge_is_awaited",
    ),
    M(
        "domain/booking.py",
        "return any(a.told_paid_unconfirmed for a in self.attempts)",
        "return any(a.told_paid_unconfirmed for a in self.attempts[-1:])",
        "test_told_of_an_older_order_once_the_newer_one_lapsed",
    ),
    M(
        "domain/booking.py",
        "            and not self.told_paid_unconfirmed\n",
        "",
        "test_told_of_an_older_order_once_the_newer_one_lapsed",
    ),
    M(
        "domain/booking.py",
        "        if attempt.status in _UNPAID_ATTEMPT:\n            attempt.status = AttemptStatus.PENDING\n",
        "",
        "test_told_after_it_was_closed_it_is_awaited_again_as_if_told_before",
    ),
    M(
        "domain/booking.py",
        "        if self.status in _UNPAID:\n            self.status = BookingStatus.AWAITING_PAYMENT\n",
        "",
        "test_told_after_it_was_closed_it_is_awaited_again_as_if_told_before",
    ),
    M(
        "domain/booking.py",
        "        if self.status in _UNPAID:\n",
        "        if True:\n",
        "test_told_of_an_order_a_paid_or_flagged_booking_stays_as_it_is",
    ),
    M(
        "domain/booking.py",
        "_UNPAID = frozenset({BookingStatus.DECLINED, BookingStatus.EXPIRED})",
        "_UNPAID = frozenset({BookingStatus.EXPIRED})",
        "test_told_after_it_was_closed_it_is_awaited_again_as_if_told_before",
    ),
    M(
        "domain/booking.py",
        "_UNPAID_ATTEMPT = frozenset({AttemptStatus.DECLINED, AttemptStatus.EXPIRED})",
        "_UNPAID_ATTEMPT = frozenset({AttemptStatus.EXPIRED})",
        "test_told_after_it_was_closed_it_is_awaited_again_as_if_told_before",
    ),
    M(
        "domain/booking.py",
        "attempt is self.current_attempt and not self.told_paid_unconfirmed",
        "attempt is self.current_attempt",
        "test_told_of_an_older_order_no_newer_one_is_to_be_paid",
    ),
    M(
        "app/open_booking.py",
        "if booking.open_checkout_url is not None or booking.told_paid_unconfirmed:",
        "if booking.open_checkout_url is not None:",
        "test_an_older_order_told_paid_takes_the_newer_checkout_away",
    ),
    M(
        "app/open_booking.py",
        "            and not booking.told_paid_unconfirmed\n        ):\n",
        "        ):\n",
        "test_an_order_told_paid_after_it_expired_is_not_paid_again",
    ),
    M(
        "app/confirm_payment.py",
        "            self._record(booking, told)\n            raise\n",
        "            raise\n",
        "test_an_order_told_paid_is_remembered_when_it_cannot_be_read",
    ),
    M(
        "app/confirm_payment.py",
        "            self._record(booking, told)\n            raise\n",
        "            self._record(booking, lambda b: b.payment_announced(order_id, self._clock()))\n            raise\n",
        "test_an_order_told_paid_that_cannot_be_read_is_flagged_once_after_the_lag[notice]",
    ),
    M(
        "app/confirm_payment.py",
        "            self._record(booking, looked_at)\n            raise",
        "            self._record(booking, lambda b: b.looked_at_payment(order_id, self._clock()))\n            raise",
        "test_an_order_told_paid_that_cannot_be_read_is_flagged_once_after_the_lag[sweep]",
    ),
    M(
        "app/confirm_payment.py",
        "for attempt in booking.awaited_attempts:",
        "for attempt in filter(None, [booking.open_attempt]):",
        "test_the_page_reads_an_older_order_told_paid_until_its_charge_shows",
    ),
    M(
        "app/confirm_payment.py",
        "for attempt in booking.awaited_attempts:",
        "for attempt in booking.awaited_attempts[:1]:",
        "test_the_page_reads_every_awaited_order",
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


def shard(value: str) -> tuple[int, int]:
    index, _, count = value.partition("/")
    try:
        place, total = int(index), int(count)
    except ValueError as error:
        raise argparse.ArgumentTypeError("a shard is I/N, I from 0 to N - 1") from error
    if not 0 <= place < total:
        raise argparse.ArgumentTypeError("a shard is I/N, I from 0 to N - 1")
    return place, total


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--shard", type=shard, default=(0, 1), metavar="I/N")
    place, total = parser.parse_args().shard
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
    if place == 0 and run("not live", "not live")[0] != 0:
        print("the suite is not green without mutations; fix that first")
        return 1
    mine = list(enumerate(MUTATIONS, 1))[place::total]
    survived = []
    for number, mutation in mine:
        original = mutation.apply()
        try:
            outcome = verdict(*run(mutation.caught_by, mutation.marks))
        finally:
            mutation.restore(original)
        print(f"{number:2} {outcome:<14} {mutation.file}: {mutation.caught_by}")
        if outcome != "caught":
            survived.append(mutation)
    print(f"{len(mine) - len(survived)}/{len(mine)} caught")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
