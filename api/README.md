# ritis-api

Backend of ritis.dev: paid bookings of the site's formats and their payments through [Flitt](https://docs.flitt.com/api/).

## Layout

Ports and adapters, with the rules in the domain:

- `domain/` — the `Booking` aggregate and its `PaymentAttempt`s, `Money`, and `PaymentReport` (what a provider says about an order: `NotCharged` or `Charged`). Pure Python: no HTTP, no SDKs, no storage.
- `app/` — use cases: `OpenBooking` (create a booking and open a checkout, idempotently), `ConfirmPayment` (apply what the provider reports), `DeliverNotices` (hand the owner's notices to the messenger) and `Sweep` (the periodic run: payments nobody told us about, then notices left behind).
- `ports/` — what the use cases need from outside: `PaymentProvider`, `BookingRepository`, `Notifier`.
- `adapters/` — `flitt/` (signature, envelope client, provider, notification check), the Firestore and in-memory repositories, the Telegram and log notifiers.
- `http/` — FastAPI routes: bookings for the site, Flitt's notification and the customer's return, the internal sweep; error answers and the body limit.
- `main.py` — the composition root: `build_app` makes the real adapters, `compose` wires any given ones (tests pass fakes).

## How a payment is confirmed

1. `POST /api/bookings` with an `Idempotency-Key` creates the booking and opens a Flitt checkout. The price and the order text the customer sees at Flitt come from `shared/catalog.json` for the chosen format, never from the client; a package is booked at the price of the format it starts with. The booking keeps the site's language (`ru`, `ka` or `en`): the currency of its price (the one the catalog sells that language in), the checkout page, the order text and the way back to the site's booking page follow it. Flitt shows an unknown language in English without an error, so the API accepts only these three. Reusing a key for different data, or in another language, is refused. A repeat with the same key answers with the same booking. If its checkout has outlived its lifetime, the order is re-read from Flitt first, and a new checkout is opened if it expired. If Flitt cannot answer that re-read, the request fails rather than hand out an order that is most likely dead.
2. One checkout is one try (`delayed=N`): after a decline the customer comes back and pays again through a new order.
3. Flitt notifies `POST /api/payments/flitt/notification`; the customer returns through `/api/payments/flitt/return` and is redirected to the booking page, which polls `GET /api/bookings/{id}`.
4. A notification is only a signal and the return is only navigation: the order is always re-read from Flitt with a signed request and applied to the booking. Repeats change nothing; polling reaches Flitt at most once per few seconds per order and per running instance.
5. If neither the notification nor the page ever asks, the sweep does: a checkout that has outlived its lifetime is read from Flitt in the next run (see «The sweep»). So a payment is found long before the retention could delete its booking, as long as Flitt answers for its order at all; while it does not, every run fails loudly.
6. Whatever the provider reports that contradicts the booking (another amount or currency, a second payment, a refund above the charge) is flagged for a human, never guessed or dropped. Refunds are made in Flitt's merchant portal and picked up the same way.
7. Every answer of the API carries `Cache-Control: no-store`, a crash's included: Firebase Hosting in front of it is a CDN, and a booking's state must never come from a cache.

## Limits and failures

- A body over 32 KB is refused with 413 before it reaches a route. The largest form the schema admits is about 22 KB of JSON: 3,500 characters, at most 6 bytes each.
- A form that fails validation is answered with the fields and the reasons (`loc`, `type`), never with what was sent.
- How many requests run at once is capped by Cloud Run, not by the API: at most 3 instances of 20 requests each (infra/). Past that, Cloud Run itself answers 429, which the site reads as "busy, try again". What a flood costs is not capped: a traffic alert tells the owner within minutes, and infra/README.md, «If the traffic alert comes», has the levers.
  - There is no limit shared by all clients. One like that makes a trickle of junk enough to turn every customer away.
  - A limit per client needs the client's address. That waits for the first deploy, to see which forwarding header Hosting sets. The service's own `run.app` address is public too, so the leftmost `X-Forwarded-For` is the sender's to choose and cannot be the key.
- Failures have stable codes in `detail`:
  - 404 `booking_not_found`;
  - 409 `booking_conflict`, and `booking_busy` when the booking kept changing;
  - 413 `request_too_large`;
  - 422 `idempotency_key_reused`;
  - 502 `payment_provider_unavailable`;
  - 503 `storage_unavailable`;
  - 500 `internal_error`.

  The site tells apart those it has something to say about (`web/src/scripts/booking-api.ts`); for the rest it shows "something went wrong on our side".
- On Cloud Run every log line is JSON with its `severity` (`RITIS_LOG_FORMAT=json`). Each error alerts the owner by email (infra/).

## Locally

Needs [uv](https://docs.astral.sh/uv/) 0.11; it installs Python 3.13 itself.

```sh
cd api
cp .env.example .env        # Flitt's public test merchant
uv sync
uv run uvicorn ritis_api.main:build_app --factory --port 8000
```

Pay in Flitt's test checkout with card `4444 5555 6666 1111`, any expiry and CVV.

Bookings live in memory locally (`RITIS_STORAGE=memory`, the default); on Cloud Run they live in Firestore (`RITIS_STORAGE=firestore`), and the API refuses to start there with memory, which instances do not share.

Checks, the same as CI. The Firestore tests and the mutants need Google's Firestore emulator, here in Docker:

```sh
docker run -d --name ritis-firestore -p 127.0.0.1:8085:8085   gcr.io/google.com/cloudsdktool/google-cloud-cli:emulators   gcloud emulators firestore start --host-port=0.0.0.0:8085
export FIRESTORE_EMULATOR_HOST=127.0.0.1:8085

uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
uv run pytest -m firestore                 # the repository contract on the emulator
uv run python scripts/check_mutations.py   # every key rule, broken, must fail its own test
uv run pytest -m live                      # against Flitt's test merchant, over the network
```

## Owner notices

The booking records three kinds of notice: a payment, a refund of any part of it (also one the owner did not make, such as a reversal by the bank), and each new flag for a human. Each is recorded in the same write as the change. A notice leaves the booking only after the messenger took it, so it is delivered at least once and never lost. Delivery is tried right after the change. A failing messenger, or a bug in it, never fails the request that recorded the money.

What a down messenger left is delivered by the sweep (below).

The messenger is Telegram (`RITIS_TELEGRAM_BOT_TOKEN`, `RITIS_TELEGRAM_CHAT_ID`); without them, locally, the log. What a message carries is what the privacy policy lists:
- a payment or a refund: the booking number, format, name and contact;
- a flag: the number and the reason;
- never the description of the task.

A booking paid through Flitt's test merchant has every message begin «Тестовая оплата», so that a test card's payment never reads as money received. The test merchant is a provider of its own (`flitt-test`), stored on the attempt, so the mark holds after going live too, and the live key never reads a test order.

The bot token is part of Telegram's URL: httpx's request log is silenced and errors carry no URL. On Cloud Run the API refuses to start in any of these cases:
- without Firestore, Telegram or the sweep token;
- with text logs;
- with a secret holding a space or a line break.

A refused value never appears in the error.

## The sweep

Every ten minutes a Cloud Scheduler job calls `POST /api/internal/sweep` with `Authorization: Bearer <RITIS_SWEEP_TOKEN>` (`app/sweep.py`). Each run takes at most 50 bookings of each kind, in two phases:

1. **Payments.** It reads from Flitt the checkouts that have outlived their lifetime with no outcome recorded, the longest unseen first. An order Flitt still calls open, or one it could not answer for, is marked as looked at and goes to the back of the queue: it is read again a lifetime later, so no booking can hold the others back. An order Flitt does not know at all is flagged for a human. Three failures of Flitt in a row end the phase: Flitt is down, not one order odd.
2. **Notices.** It delivers the notices a down messenger left. It stops at the first one the messenger refuses, since the rest would fail the same way.

Payments have the first 10 seconds and notices the rest, up to 20 in all, so a slow Flitt never keeps notices from going out. Work left when time runs out is logged and taken by the next run. Any failure of Flitt or of the messenger is logged as an error and answered with 503, so the owner is alerted by email both ways: the error alert and the failed Scheduler run.

## Storage

A booking is one Firestore document in `bookings/{id}`, its payment attempts included; an idempotency key owns a document in `idempotency_keys/{sha256 of the key}`, created in the same transaction, since Firestore has no unique index. A save is a transaction that checks the version it read. A booking no money ever moved for carries `expire_at`: 30 days after the last try to pay, as the privacy policy states. Firestore's TTL policy on that field deletes it, usually within a day. A booking that took any money, or gave any back, has no `expire_at` and stays, flagged for a human or not. A key always carries `expire_at`, 30 days after its booking was made. A key whose booking is gone counts as free, so the two may be deleted in any order. Firestore errors leave the adapter as `StorageUnavailableError` (503). A read gives up within about 10 seconds, whether the store refuses the connection or never answers: the client's own default would retry it for five minutes, while the site's page waits 20. The start and the commit of a transaction keep the client's default of 60 seconds; they come right after reads that went through.
