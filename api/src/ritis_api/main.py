from __future__ import annotations

import logging
import sys
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import FastAPI
from google.cloud import firestore

from ritis_api.adapters.firestore import FirestoreBookingRepository
from ritis_api.adapters.lava import (
    CURRENCIES,
    NOTICE_READ_LAG,
    LavaClient,
    LavaNotices,
    LavaPaymentProvider,
)
from ritis_api.adapters.log_notifier import LoggingNotifier
from ritis_api.adapters.memory import InMemoryBookingRepository
from ritis_api.adapters.telegram import TelegramNotifier
from ritis_api.app.catalog import load_catalog
from ritis_api.app.confirm_payment import ConfirmPayment
from ritis_api.app.deliver_notices import DeliverNotices
from ritis_api.app.open_booking import OpenBooking
from ritis_api.app.record_transfer import RecordTransfer
from ritis_api.app.runtime import Clock, IdFactory
from ritis_api.app.sweep import Sweep
from ritis_api.cloud_logging import CloudLoggingFormatter
from ritis_api.http.app import Lifespan, create_app
from ritis_api.http.lava import lava_checkout_settings
from ritis_api.ports.notifications import OwnerMessenger
from ritis_api.ports.payments import PaymentProvider
from ritis_api.ports.storage import BookingRepository
from ritis_api.settings import Settings


def build_app(settings: Settings | None = None) -> FastAPI:
    """The composition root: the only place that knows every concrete adapter."""
    settings = settings or Settings()  # filled from RITIS_* environment variables
    _configure_logging(settings)
    http = httpx.Client(timeout=httpx.Timeout(settings.http_timeout_seconds, connect=5.0))

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        http.close()

    return compose(
        settings,
        provider=LavaPaymentProvider(
            LavaClient(
                http,
                api_key=settings.lava_api_key.get_secret_value(),
                base_url=settings.lava_base_url,
            ),
            settings.lava_offers,
        ),
        repository=_repository(settings),
        notifier=_notifier(settings, http),
        clock=lambda: datetime.now(UTC),
        new_id=lambda: uuid.uuid4().hex,
        lifespan=lifespan,
    )


def compose(
    settings: Settings,
    *,
    provider: PaymentProvider,
    repository: BookingRepository,
    notifier: OwnerMessenger,
    clock: Clock,
    new_id: IdFactory,
    lifespan: Lifespan | None = None,
) -> FastAPI:
    """Wire the use cases to the given adapters: build_app passes the real ones, tests fakes."""
    catalog = load_catalog(settings.catalog_path)
    unsold = sorted(set(catalog.charged_formats) - set(settings.lava_offers))
    if unsold:
        # A booking of such a format would fail at its checkout, after the customer filled in
        # the form: refused at start instead.
        raise ValueError(f"no Lava offer for {', '.join(unsold)} (RITIS_LAVA_OFFERS)")
    unpaid = sorted(catalog.currencies - CURRENCIES - catalog.paid_by_transfer)
    if unpaid:
        # Neither Lava nor a transfer takes it: a booking in it could not be paid at all.
        raise ValueError(f"no way to pay in {', '.join(unpaid)} (catalog: paid_by_transfer)")
    deliver_notices = DeliverNotices(repository=repository, notifier=notifier)
    confirm_payment = ConfirmPayment(
        repository=repository,
        provider=provider,
        notices=deliver_notices,
        clock=clock,
        recheck_interval=timedelta(seconds=settings.recheck_interval_seconds),
        unconfirmed_after=NOTICE_READ_LAG,
    )
    open_booking = OpenBooking(
        repository=repository,
        provider=provider,
        confirm_payment=confirm_payment,
        catalog=catalog,
        settings=lava_checkout_settings(settings.api_base_url),
        notices=deliver_notices,
        clock=clock,
        new_id=new_id,
    )
    sweep = Sweep(
        repository=repository,
        confirm_payment=confirm_payment,
        deliver_notices=deliver_notices,
        recheck_after=timedelta(seconds=settings.payment_recheck_seconds),
        clock=clock,
    )
    return create_app(
        open_booking=open_booking,
        confirm_payment=confirm_payment,
        lava_notices=LavaNotices(
            settings.lava_webhook_key.get_secret_value(), settings.lava_other_products
        ),
        record_transfer=RecordTransfer(repository=repository, notices=deliver_notices, clock=clock),
        sweep=sweep,
        meeting_inbox=notifier,
        site_url=settings.site_url,
        sweep_token=settings.sweep_token.get_secret_value() if settings.sweep_token else None,
        owner_token=settings.owner_token.get_secret_value() if settings.owner_token else None,
        lifespan=lifespan,
    )


def _configure_logging(settings: Settings) -> None:
    handler = logging.StreamHandler(sys.stdout)
    if settings.log_format == "json":
        handler.setFormatter(CloudLoggingFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    # uvicorn set up its logger before it called this factory, as plain text: through the same
    # handler instead, so that each of its lines carries its level too. Its access log stays as
    # uvicorn left it: off in the image, where Cloud Run logs every request itself.
    uvicorn = logging.getLogger("uvicorn")
    uvicorn.handlers.clear()
    uvicorn.propagate = True
    # httpx logs every request URL at INFO, and the Telegram bot token is part of its URL.
    logging.getLogger("httpx").setLevel(logging.WARNING)


def _repository(settings: Settings) -> BookingRepository:
    if settings.storage == "firestore":
        return FirestoreBookingRepository(firestore.Client(database=settings.firestore_database))
    return InMemoryBookingRepository()


def _notifier(settings: Settings, http: httpx.Client) -> OwnerMessenger:
    if settings.telegram_bot_token is None or settings.telegram_chat_id is None:
        return LoggingNotifier()
    return TelegramNotifier(
        http,
        token=settings.telegram_bot_token.get_secret_value(),
        chat_id=settings.telegram_chat_id,
    )
