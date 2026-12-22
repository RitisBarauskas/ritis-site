"""The composition root and its configuration, built for real (no network is touched)."""

from __future__ import annotations

import json
import logging
import os
import sys
import uuid
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ritis_api.adapters.firestore import FirestoreBookingRepository
from ritis_api.adapters.memory import InMemoryBookingRepository
from ritis_api.adapters.telegram import TelegramNotifier
from ritis_api.cloud_logging import CloudLoggingFormatter
from ritis_api.domain.booking import BookingStatus, NoticeKind, OwnerNotice
from ritis_api.http.lava import NOTICE_PATH, RETURN_PATH
from ritis_api.main import build_app, compose
from ritis_api.settings import Settings
from tests.fakes import NOW, Clock, FakeProvider, Ids, RecordingNotifier, payment_id
from tests.http.conftest import FORM, KEY, payment_event
from tests.support import booking, emulated_firestore_project

SHARED_CATALOG = Path(__file__).resolve().parents[2] / "shared" / "catalog.json"
WEBHOOK_KEY = "w" * 40
OFFERS = {
    "start": "84f4e31d-fbff-486e-9e57-9c24653ad562",
    "launch": "f595f3dc-2fcc-403f-a1b5-08e2b9d18a70",
}


@pytest.fixture(autouse=True)
def no_ritis_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    # settings() reads the environment as the app does: a RITIS_* exported in the shell must
    # not decide a test.
    for name in [n for n in os.environ if n.startswith("RITIS_")]:
        monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def restored_logging() -> Iterator[None]:
    # build_app replaces the root logger's handlers, pytest's own capture among them.
    root, uvicorn = logging.getLogger(), logging.getLogger("uvicorn")
    saved = (root.handlers[:], root.level, uvicorn.handlers[:], uvicorn.propagate)
    yield
    root.handlers[:], root.level, uvicorn.handlers[:], uvicorn.propagate = saved


def settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "lava_api_key": "k" * 64,
        "lava_webhook_key": WEBHOOK_KEY,
        "lava_offers": OFFERS,
        "api_base_url": "https://ritis.dev",
        "site_url": "https://ritis.dev/",
        "catalog_path": SHARED_CATALOG,
        **overrides,
    }
    # _env_file=None: a developer's api/.env must not leak into tests.
    return Settings(_env_file=None, **values)


def test_the_app_is_wired_end_to_end() -> None:
    with TestClient(build_app(settings()), follow_redirects=False) as client:
        assert client.get("/api/health").json() == {"status": "ok"}

        # With the webhook key the notice is read (an invoice of no booking is acknowledged);
        # a key wired wrong would answer 401.
        notice = {"eventType": "payment.success", "contractId": str(uuid.uuid4())}
        assert (
            client.post(NOTICE_PATH, json=notice, headers={"X-Api-Key": WEBHOOK_KEY}).status_code
            == 200
        )
        assert (
            client.post(NOTICE_PATH, json=notice, headers={"X-Api-Key": "k" * 64}).status_code
            == 401
        )
        assert (
            client.post(NOTICE_PATH, json={}, headers={"X-Api-Key": WEBHOOK_KEY}).status_code == 400
        )

        returned = client.get(RETURN_PATH.format(language="ru", booking_id="a" * 32))
        assert returned.headers["location"] == f"https://ritis.dev/booking/?id={'a' * 32}"


@pytest.mark.parametrize(
    "url",
    ["", "ritis.dev", "http://ritis.dev", "javascript:alert(1)//", "https://ritis.dev/?x=1"],
)
def test_base_urls_must_be_https_without_a_query(url: str) -> None:
    with pytest.raises(ValidationError):
        settings(api_base_url=url)
    with pytest.raises(ValidationError):
        settings(site_url=url)


def test_plain_http_is_allowed_on_loopback_only() -> None:
    assert settings(api_base_url="http://127.0.0.1:8000/").api_base_url == "http://127.0.0.1:8000"
    assert settings(site_url="http://localhost:4321").site_url == "http://localhost:4321"


def test_a_misspelt_setting_is_an_error_not_ignored() -> None:
    with pytest.raises(ValidationError):
        settings(lava_base_ur="https://gate.lava.top")


def test_a_misspelt_environment_variable_stops_the_start(monkeypatch: pytest.MonkeyPatch) -> None:
    # In Cloud Run settings come from the environment, where unknown names are otherwise skipped.
    monkeypatch.setenv("RITIS_RECHEK_INTERVAL_SECONDS", "3")
    with pytest.raises(ValidationError, match="RITIS_RECHEK_INTERVAL_SECONDS"):
        settings()


def test_known_environment_variables_are_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RITIS_RECHECK_INTERVAL_SECONDS", "3")
    monkeypatch.setenv("PORT", "8080")
    assert settings().recheck_interval_seconds == 3


def test_a_missing_catalog_stops_the_start(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        build_app(settings(catalog_path=tmp_path / "missing.json"))


PRODUCTION = {
    "storage": "firestore",
    "telegram_bot_token": "123:token-of-the-bot",
    "telegram_chat_id": 42,
    "sweep_token": "s" * 40,
    "owner_token": "o" * 40,
    "log_format": "json",
}


def test_memory_storage_is_refused_on_cloud_run(monkeypatch: pytest.MonkeyPatch) -> None:
    # Cloud Run sets K_SERVICE; its instances share no memory, so bookings would go missing.
    monkeypatch.setenv("K_SERVICE", "ritis-api")
    with pytest.raises(ValidationError, match="in-memory storage on Cloud Run"):
        settings(**{**PRODUCTION, "storage": "memory"})
    assert settings(**PRODUCTION).storage == "firestore"


def test_cloud_run_needs_logs_that_carry_their_level(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K_SERVICE", "ritis-api")
    with pytest.raises(ValidationError, match="RITIS_LOG_FORMAT=json"):
        settings(**{**PRODUCTION, "log_format": "text"})


@pytest.mark.parametrize("missing", ["telegram_bot_token", "sweep_token"])
def test_cloud_run_needs_telegram_and_the_sweep(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    monkeypatch.setenv("K_SERVICE", "ritis-api")
    kept = {k: v for k, v in PRODUCTION.items() if k != missing}
    if missing == "telegram_bot_token":
        kept.pop("telegram_chat_id")
    with pytest.raises(ValidationError, match="Telegram"):
        settings(**kept)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        # What `openssl rand -hex 32 | gcloud secrets versions add ... --data-file=-` stores.
        ("sweep_token", "5e1f" * 16 + "\n"),
        ("sweep_token", "short-sweep-token"),
        ("lava_api_key", "lava-key-of-ours\r\n"),
        ("lava_webhook_key", " " + "w" * 40),
        ("lava_webhook_key", "short-webhook-key"),
        ("telegram_bot_token", "123:token-of-the-bot\n"),
        ("telegram_bot_token", "token-without-the-bot-id"),
        ("owner_token", "0a1b" * 16 + "\r\n"),
        ("owner_token", "short-owner-token"),
    ],
    ids=[
        "sweep-newline",
        "sweep-short",
        "lava-crlf",
        "webhook-space",
        "webhook-short",
        "bot-newline",
        "bot-shape",
        "owner-crlf",
        "owner-short",
    ],
)
def test_a_secret_that_is_not_one_clean_token_stops_the_start(field: str, value: str) -> None:
    # A newline would break Lava's header, the bot's URL or the sweep's header silently.
    with pytest.raises(ValidationError, match=field) as refused:
        settings(**{**PRODUCTION, field: value})

    # The error goes to the start-up log; without its stray character the value is the secret.
    assert value.strip()[:12] not in str(refused.value)


def test_telegram_needs_both_the_token_and_the_chat() -> None:
    with pytest.raises(ValidationError, match="both"):
        settings(telegram_bot_token="123:token")


def test_the_bot_token_never_reaches_the_log(capsys: pytest.CaptureFixture[str]) -> None:
    # httpx logs each request's URL at INFO, and the bot token is part of Telegram's URL. What
    # the app's own handler writes is what reaches Cloud Logging, so that is what is read.
    logging.getLogger("httpx").setLevel(logging.NOTSET)
    build_app(settings(telegram_bot_token="123:secret-bot-token", telegram_chat_id=42))
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"ok": True}))
    notifier = TelegramNotifier(
        httpx.Client(transport=transport), token="123:secret-bot-token", chat_id=42
    )
    paid = booking()
    paid.unsent_notices = [OwnerNotice(NoticeKind.PAID, NOW)]

    notifier.send(paid.unsent_notices[0], paid)
    logging.getLogger("ritis_api").info("sent")  # the handler does write what reaches it

    out = capsys.readouterr()
    assert "sent" in out.out
    assert "secret-bot-token" not in out.out + out.err


@pytest.mark.firestore
def test_the_app_is_wired_to_firestore(monkeypatch: pytest.MonkeyPatch) -> None:
    project = f"demo-ritis-{uuid.uuid4().hex[:12]}"
    # A paid booking put straight into the emulator: only an app that reads Firestore finds it.
    seeded = booking()
    seeded.status = BookingStatus.PAID
    FirestoreBookingRepository(emulated_firestore_project(project)).add(seeded)
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", project)

    with TestClient(build_app(settings(storage="firestore"))) as client:
        answer = client.get(f"/api/bookings/{seeded.id}")

    assert (answer.status_code, answer.json()["status"]) == (200, "paid")


def test_a_repeat_that_finds_the_payment_tells_the_owner() -> None:
    # Composed with fakes: the repeat path (OpenBooking) must use the same confirmation and
    # notifier as the notification path, not a second one wired apart.
    provider, notifier, clock = FakeProvider(), RecordingNotifier(), Clock()
    app = compose(
        settings(),
        provider=provider,
        repository=InMemoryBookingRepository(),
        notifier=notifier,
        clock=clock,
        new_id=Ids(),
    )
    with TestClient(app) as client:
        first = client.post("/api/bookings", json=FORM, headers=KEY).json()
        provider.approve(provider.checkout_requests[-1].order_id)
        clock.advance(provider.lifetime.total_seconds())

        again = client.post("/api/bookings", json=FORM, headers=KEY).json()

    assert again["status"] == "paid"
    assert notifier.paid == [first["id"]]


def test_a_meeting_request_goes_to_the_composed_messenger() -> None:
    notifier = RecordingNotifier()
    app = compose(
        settings(),
        provider=FakeProvider(),
        repository=InMemoryBookingRepository(),
        notifier=notifier,
        clock=Clock(),
        new_id=Ids(),
    )
    with TestClient(app) as client:
        form = {"name": "Anna", "contact": "@anna", "language": "en"}
        assert client.post("/api/meetings", json=form).status_code == 204

    assert [request.contact for request in notifier.meetings] == ["@anna"]


def test_a_booking_in_lari_tells_the_owner_through_the_same_messenger() -> None:
    # Composed with fakes: the transfer awaited goes where every other notice goes.
    notifier = RecordingNotifier()
    app = compose(
        settings(),
        provider=FakeProvider(),
        repository=InMemoryBookingRepository(),
        notifier=notifier,
        clock=Clock(),
        new_id=Ids(),
    )
    with TestClient(app) as client:
        booking = client.post(
            "/api/bookings", json={**FORM, "language": "ka", "email": None}, headers=KEY
        ).json()

    assert notifier.awaiting_transfer == [booking["id"]]


def test_logs_on_cloud_run_carry_their_severity_on_one_line() -> None:
    record = logging.LogRecord("ritis", logging.ERROR, __file__, 1, "failed: %s", ("x",), None)
    try:
        raise ValueError("inner")
    except ValueError:
        record.exc_info = sys.exc_info()

    line = CloudLoggingFormatter().format(record)

    entry = json.loads(line)
    assert "\n" not in line
    assert (entry["severity"], entry["logger"]) == ("ERROR", "ritis")
    assert entry["message"].startswith("failed: x\nTraceback")
    assert "ValueError: inner" in entry["message"]


def test_on_cloud_run_uvicorn_logs_as_json_too(capsys: pytest.CaptureFixture[str]) -> None:
    # Cloud Run gives a plain line no level we can rely on: alerts select by `severity`.
    # As uvicorn leaves it before it calls the factory.
    logging.getLogger("uvicorn").addHandler(logging.StreamHandler(sys.stderr))
    logging.getLogger("uvicorn").propagate = False
    build_app(settings(log_format="json"))

    logging.getLogger("uvicorn.error").warning("shutting down")

    out = capsys.readouterr()
    assert json.loads(out.out) == {
        "severity": "WARNING",
        "message": "shutting down",
        "logger": "uvicorn.error",
    }
    assert out.err == ""


def test_cloud_run_needs_the_owner_s_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K_SERVICE", "ritis-api")
    without = {k: v for k, v in PRODUCTION.items() if k != "owner_token"}

    # Bookings in lari wait for it: without it, no transfer that arrived could be recorded.
    with pytest.raises(ValidationError, match="RITIS_OWNER_TOKEN"):
        settings(**without)


def test_a_currency_neither_lava_nor_a_transfer_takes_stops_the_start(tmp_path: Path) -> None:
    catalog = json.loads(SHARED_CATALOG.read_text(encoding="utf-8"))
    del catalog["paid_by_transfer"]
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps(catalog), encoding="utf-8")

    # The Georgian pages sell in lari, which Lava does not take.
    with pytest.raises(ValueError, match="no way to pay in GEL"):
        build_app(settings(catalog_path=path))


def test_every_format_a_booking_is_charged_as_needs_its_lava_offer() -> None:
    # Foundation and subscription are charged as the start: start and launch are needed.
    with pytest.raises(ValueError, match="no Lava offer for launch"):
        build_app(settings(lava_offers={"start": OFFERS["start"]}))


def test_a_sale_of_another_service_is_no_error_of_ours(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    theirs = "00000000-0000-4000-8000-00000000000a"
    monkeypatch.setenv("RITIS_LAVA_OTHER_PRODUCTS", json.dumps([theirs]))
    with TestClient(build_app(settings())) as client:
        logging.getLogger().addHandler(caplog.handler)  # build_app has put its own in
        for product, errors in ((theirs, 0), (str(uuid.uuid4()), 1)):
            notice = {
                "eventType": "payment.success",
                "contractId": str(uuid.uuid4()),
                "product": {"id": product},
            }
            answer = client.post(NOTICE_PATH, json=notice, headers={"X-Api-Key": WEBHOOK_KEY})
            assert answer.status_code == 200
            assert sum(r.levelname == "ERROR" for r in caplog.records) == errors


@pytest.mark.parametrize("product", ["84F4E31D-FBFF-486E-9E57-9C24653AD562", "84f4e31d"])
def test_a_lava_product_is_a_uuid(product: str) -> None:
    with pytest.raises(ValidationError, match="lava_other_products"):
        settings(lava_other_products=[product])


@pytest.mark.parametrize("offer", ["84F4E31D-FBFF-486E-9E57-9C24653AD562", "84f4e31d", "../x"])
def test_a_lava_offer_is_a_uuid(offer: str) -> None:
    with pytest.raises(ValidationError, match="lava_offers"):
        settings(lava_offers={**OFFERS, "start": offer})


def test_lava_offers_come_from_the_environment_as_json(monkeypatch: pytest.MonkeyPatch) -> None:
    # As Cloud Run passes it: every setting in the environment, the offers as JSON.
    monkeypatch.setenv("RITIS_LAVA_OFFERS", json.dumps(OFFERS))
    monkeypatch.setenv("RITIS_LAVA_API_KEY", "k" * 64)
    monkeypatch.setenv("RITIS_LAVA_WEBHOOK_KEY", WEBHOOK_KEY)
    monkeypatch.setenv("RITIS_API_BASE_URL", "https://ritis.dev")
    monkeypatch.setenv("RITIS_SITE_URL", "https://ritis.dev/")
    monkeypatch.setenv("RITIS_CATALOG_PATH", str(SHARED_CATALOG))

    configured = Settings(_env_file=None)

    assert {f.value: o for f, o in configured.lava_offers.items()} == OFFERS


def test_a_paid_notice_its_read_does_not_show_is_flagged_after_lava_s_read_lag() -> None:
    # Wired with the lag Lava's notices are given, an hour as api/README.md publishes it:
    # flagged sooner, the owner would hear of every short lag; never, of none.
    lag = timedelta(hours=1)
    provider, notifier, clock = FakeProvider(), RecordingNotifier(), Clock()
    app = compose(
        settings(),
        provider=provider,
        repository=InMemoryBookingRepository(),
        notifier=notifier,
        clock=clock,
        new_id=Ids(),
    )
    auth = {"X-Api-Key": WEBHOOK_KEY}
    with TestClient(app) as client:
        booking_id = client.post("/api/bookings", json=FORM, headers=KEY).json()["id"]
        notice = payment_event(payment_id(provider.checkout_requests[-1].order_id))

        assert client.post(NOTICE_PATH, json=notice, headers=auth).status_code == 409
        clock.advance((lag - timedelta(seconds=1)).total_seconds())
        assert client.post(NOTICE_PATH, json=notice, headers=auth).status_code == 409
        assert notifier.review == []

        clock.advance(1)
        assert client.post(NOTICE_PATH, json=notice, headers=auth).status_code == 409
        assert notifier.review == [booking_id]
