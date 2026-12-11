"""The sweep Cloud Scheduler calls: only with its token, and it delivers what was left."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ritis_api.adapters.memory import InMemoryBookingRepository
from ritis_api.app.deliver_notices import DeliverNotices
from ritis_api.app.record_transfer import RecordTransfer
from ritis_api.app.sweep import Sweep
from ritis_api.http.internal import SWEEP_PATH, TRANSFER_PATH, internal_router
from tests.fakes import Clock, FakeProvider, RecordingNotifier, payment_id
from tests.http.conftest import AUTH, SWEEP_TOKEN, create, last_order, payment_event


@pytest.mark.parametrize(
    "authorization",
    [None, "", "Bearer", f"Bearer {SWEEP_TOKEN}x", f"bearer {SWEEP_TOKEN}", SWEEP_TOKEN],
)
def test_the_sweep_needs_its_token(client: TestClient, authorization: str | None) -> None:
    headers = {} if authorization is None else {"Authorization": authorization}

    assert client.post(SWEEP_PATH, headers=headers).status_code == 401


def test_the_sweep_delivers_a_notice_the_messenger_refused_before(
    client: TestClient,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    repository: InMemoryBookingRepository,
) -> None:
    booking = create(client)
    provider.approve(last_order(provider))
    notifier.broken = True
    client.post(
        "/api/payments/lava/notice",
        json=payment_event(payment_id(last_order(provider))),
        headers=AUTH,
    )
    assert notifier.paid == []
    notifier.broken = False

    answer = client.post(SWEEP_PATH, headers={"Authorization": f"Bearer {SWEEP_TOKEN}"})

    assert (answer.status_code, answer.json()) == (200, {"finished": True})
    assert notifier.paid == [booking["id"]]
    assert repository.with_unsent_notices(limit=10) == []


def test_a_sweep_that_could_not_deliver_fails_for_the_scheduler(
    client: TestClient,
    provider: FakeProvider,
    notifier: RecordingNotifier,
    caplog: pytest.LogCaptureFixture,
) -> None:
    create(client)
    provider.approve(last_order(provider))
    notifier.broken = True
    client.post(
        "/api/payments/lava/notice",
        json=payment_event(payment_id(last_order(provider))),
        headers=AUTH,
    )

    answer = client.post(SWEEP_PATH, headers={"Authorization": f"Bearer {SWEEP_TOKEN}"})

    # A failed run is what the owner's alert counts; the log says why, below the error alert's
    # level, so one failure the next attempt heals sends no mail.
    assert (answer.status_code, answer.json()) == (503, {"detail": "sweep_failed"})
    internal = [r.levelname for r in caplog.records if r.name == "ritis_api.http.internal"]
    assert internal == ["WARNING"]


def test_without_their_tokens_the_routes_do_not_exist(
    sweep: Sweep, repository: InMemoryBookingRepository, clock: Clock
) -> None:
    notices = DeliverNotices(repository=repository, notifier=RecordingNotifier())
    transfers = RecordTransfer(repository=repository, notices=notices, clock=clock)
    app = FastAPI()
    app.include_router(internal_router(sweep, transfers, sweep_token=None, owner_token=None))
    client = TestClient(app)
    none = {"Authorization": "Bearer None"}

    answers = (
        client.post(SWEEP_PATH, headers=none),
        client.post(TRANSFER_PATH.format(booking_id="0" * 32), headers=none, json={}),
    )

    assert [a.status_code for a in answers] == [404, 404]
