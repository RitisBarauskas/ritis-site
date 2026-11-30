"""The composition root and its configuration, built for real (no network is touched)."""

from __future__ import annotations

import json
import logging
import os
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ritis_api.adapters.firestore import FirestoreBookingRepository
from ritis_api.adapters.flitt import PROVIDER, TEST_PROVIDER
from ritis_api.adapters.flitt.signature import FlittSigner
from ritis_api.adapters.memory import InMemoryBookingRepository
from ritis_api.adapters.telegram import TEST_PAYMENTS, TelegramNotifier
from ritis_api.cloud_logging import CloudLoggingFormatter
from ritis_api.domain.booking import BookingStatus, NoticeKind, OwnerNotice
from ritis_api.http.flitt import NOTIFICATION_PATH, RETURN_PATH
from ritis_api.main import _notifier, build_app, compose
from ritis_api.settings import Settings
from tests.fakes import NOW, Clock, FakeProvider, Ids, RecordingNotifier
from tests.http.conftest import FORM, KEY
from tests.support import booking, emulated_firestore_project

SHARED_CATALOG = Path(__file__).resolve().parents[2] / "shared" / "catalog.json"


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
        "flitt_merchant_id": 1549901,
        "flitt_secret_key": "test",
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

        # Signed with the merchant's key: the check accepts it (an order we do not know is
        # acknowledged). A wrong key or merchant in the wiring would answer 400.
        notification = {"order_id": "not-ours", "merchant_id": 1549901, "order_status": "approved"}
        notification["signature"] = FlittSigner("test").sign(notification)
        assert client.post(NOTIFICATION_PATH, json=notification).status_code == 200
        assert client.post(NOTIFICATION_PATH, json={"order_id": "x"}).status_code == 400

        returned = client.get(f"{RETURN_PATH}?booking={'a' * 32}")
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
        settings(flitt_base_ur="https://pay.flitt.com")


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
        ("flitt_secret_key", "flitt-key-of-ours\r\n"),
        ("flitt_secret_key", " flitt-key-of-ours"),
        ("telegram_bot_token", "123:token-of-the-bot\n"),
        ("telegram_bot_token", "token-without-the-bot-id"),
    ],
    ids=["sweep-newline", "sweep-short", "flitt-crlf", "flitt-space", "bot-newline", "bot-shape"],
)
def test_a_secret_that_is_not_one_clean_token_stops_the_start(field: str, value: str) -> None:
    # A newline would break the Flitt signature, the bot's URL or the sweep's header silently.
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
        clock.advance(settings().checkout_lifetime_seconds)

        again = client.post("/api/bookings", json=FORM, headers=KEY).json()

    assert again["status"] == "paid"
    assert notifier.paid == [first["id"]]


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


@pytest.mark.parametrize(("provider", "marked"), [(TEST_PROVIDER, True), (PROVIDER, False)])
def test_notices_say_when_a_booking_was_paid_through_the_test_merchant(
    provider: str, marked: bool
) -> None:
    # Whatever the site runs on when the message goes out: a notice left from before going
    # live keeps its mark.
    texts: list[str] = []

    def bot_api(request: httpx.Request) -> httpx.Response:
        texts.append(json.loads(request.content)["text"])
        return httpx.Response(200, json={"ok": True})

    configured = settings(telegram_bot_token="123:token-of-the-bot", telegram_chat_id=42)
    notifier = _notifier(configured, httpx.Client(transport=httpx.MockTransport(bot_api)))
    paid = booking()
    assert paid.current_attempt is not None
    paid.current_attempt.provider = provider

    notifier.send(OwnerNotice(NoticeKind.PAID, NOW), paid)

    assert texts[0].startswith(TEST_PAYMENTS) is marked
