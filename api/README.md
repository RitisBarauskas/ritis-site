# ritis-api

Backend of ritis.dev: requests for a meeting, paid bookings of the site's formats and their payments through [Lava](https://gate.lava.top/docs/documentation.yaml) (lava.top).

## Layout

Ports and adapters, with the rules in the domain:

- `domain/` — `MeetingRequest`, the `Booking` aggregate and its `PaymentAttempt`s, `Money`, and `PaymentReport` (what a provider says about an order: `NotCharged` or `Charged`). Pure Python: no HTTP, no SDKs, no storage.
- `app/` — use cases: `OpenBooking` (create a booking and open a checkout, or await a bank transfer, idempotently), `ConfirmPayment` (apply what the provider reports), `RecordTransfer` (the owner's record of a transfer that arrived), `DeliverNotices` (hand the owner's notices to the messenger) and `Sweep` (the periodic run: payments nobody told us about, then notices left behind).
- `ports/` — what the use cases need from outside: `PaymentProvider`, `BookingRepository`, `Notifier` (a booking's notices), `MeetingInbox` (requests for a meeting).
- `adapters/` — `lava/` (client, provider, notices), the Firestore and in-memory repositories, the Telegram and log notifiers.
- `http/` — FastAPI routes: requests for a meeting and bookings for the site, Lava's notices and the customer's return, the internal sweep and the owner's record of a transfer; error answers and the body limit.
- `main.py` — the composition root: `build_app` makes the real adapters, `compose` wires any given ones (tests pass fakes).

## How a payment is confirmed

1. `POST /api/bookings` with an `Idempotency-Key` creates the booking and opens a Lava invoice. The price comes from `shared/catalog.json` for the chosen format, never from the client; a package is booked, and named at Lava, as the format it starts with. The booking keeps the site's language (`ru`, `ka` or `en`): the currency of its price (the one the catalog sells that language in, or one it `also_sold_in`, picked at payment: roubles on the Russian pages), Lava's checkout language (Russian or English) and the way back to the site's booking page follow it. Lava needs the customer's email for the receipt: a booking paid by card without one is refused (`email_required`) before anything is stored, and so is one paid by bank transfer with one (`email_not_taken`): nobody needs it there. Reusing a key for different data, another language or another currency is refused. A repeat with the same key answers with the same booking. If its checkout has outlived its lifetime, the invoice is re-read from Lava first, and a new one is opened if it was taken as expired; not for a booking told paid (step 3), which is given nothing to pay. If Lava cannot answer that re-read, the request fails rather than hand out a dead link or ask for a second payment.
2. Each format a booking is charged as is a product of the Lava account, priced by the request (`RITIS_LAVA_OFFERS`: start and launch). Lava's checkout names the product; the API refuses to start if a format has none.
3. Lava's payment link takes payments for 15 minutes in euros and dollars and for 24 hours in roubles (Lava's FAQ). Its invoice never shows the end: an unpaid one reads `IN_PROGRESS` from its first minute to long after (read on 09.12.2026), and Lava has no way to cancel one. So each checkout keeps when it ends (`adapters/lava/provider.py`, `LINK_LIFETIME`), and one still unpaid by then is taken as expired by the booking; the customer pays again through a new invoice. A payment already under way as the link ends and reported later is recorded; a second payment for one booking is flagged for a human. Lava's notice that an invoice was paid is never answered by the clock: while reading the invoice does not show the payment (unpaid or failed alike), the notice gets 409 and Lava sends it again, and the order is remembered as told paid; so it is when the invoice could not be read at all (502). Such an order is closed only by the charge or by a human: neither the clock, a failed read nor the retention closes it. One the booking had already closed as expired or declined is awaited again. Until its charge shows, the API gives the customer nothing to pay: no new invoice, and no link to this or any other one of the booking. If an hour after Lava's first notice (`NOTICE_READ_LAG`) the invoice still does not show the payment, or still cannot be read, the next notice or sweep flags the booking for the owner. The notice is still not acknowledged, so Lava keeps sending it; after Lava stops, the sweep reads the invoice every hour, whatever became of the booking, until the charge shows. A charge that shows then is recorded, and a flag it alone raised goes. What to do with the flag: «If a booking was told paid and never charged».
4. Lava sends its notices to `POST /api/payments/lava/notice` with the webhook key set in its cabinet (`X-Api-Key`; Lava signs nothing). The key is checked before the body is parsed. A notice without the key is refused; one with another key is logged under an alert of its own (`lava_wrong_key` in infra/, at most one mail an hour; infra/README.md says what to do when it comes): it is most likely Lava's own after a rotation half done, and anyone can send a wrong key, so it does not go through the errors alert. A notice with the right key that cannot be read is Lava's own and is logged as an error. Lava sends every address the notices of all that its account sells: those of other services' products, listed in `RITIS_LAVA_OTHER_PRODUCTS`, are acknowledged and left alone. The customer returns through `/api/payments/lava/return/{language}/{booking}` (GET or POST), the booking in the path so that nothing Lava appends can run into it, and is redirected to the booking page, which polls `GET /api/bookings/{id}`.
5. A payment notice is only a signal and the return is only navigation: the invoice is always re-read from Lava and applied to the booking. Repeats change nothing; polling reaches Lava at most once per few seconds per order and per running instance.
6. Lava's invoice does not show refunds, so they come from the notices themselves. A full refund (made in Lava's cabinet) refunds the booking. A partial one and a chargeback are flagged for a human, each under its own id in Lava, so a second one is a second flag: Lava keeps no running total to read. Either one arriving before the payment's own notice reads the invoice first, so the payment is recorded as one, not as a second. Refunds and chargebacks come no other way: Lava sends a refused notice again, up to 20 attempts in all over about five hours (its documentation), and then nothing brings it. After the API was closed, or the webhook key wrong, for longer than that, look them up in Lava's cabinet for that time.
7. If neither a notice nor the page ever asks, the sweep does: an open checkout nobody told us about for an hour is read from Lava in the next run (see «The sweep»). So a payment made while the link lives is found long before the retention could delete its booking, as long as Lava answers for its invoice at all; while it does not, the run that reads it fails, and the owner is mailed once that keeps happening. An invoice already taken as expired is not read again, unless Lava told it was paid: a payment completed after that comes only with its notice (step 3). A payment notice for an invoice of no booking is logged as an error, which alerts the owner: money arrived for nothing the API keeps.
8. Whatever the provider reports that contradicts the booking (another amount or currency, a second payment) is flagged for a human, never guessed or dropped. Amounts are read exactly in minor units: an amount Lava reports with a fraction of a cent is refused, not rounded.
9. Every answer of the API carries `Cache-Control: no-store`, a crash's included: Firebase Hosting in front of it is a CDN, and a booking's state must never come from a cache.

## Paid by bank transfer

The Georgian pages sell in lari, and lari go (`paid_by_transfer` in `shared/catalog.json`, which the site reads too) by bank transfer to the owner's account at TBC, not through Lava. A booking in lari opens no checkout and needs no email; its page shows the account and the booking's number to put in the transfer's reference, and the owner is told to watch for it. Nothing can read a bank account for the API, so the owner records what arrived:

```sh
VERSION=1   # owner_token in secret_versions (infra/terraform.tfvars): the one the service runs with
printf 'header = "Authorization: Bearer %s"\n' "$(gcloud secrets versions access "$VERSION" --secret=owner-token)" |
  curl -K - -X POST https://ritis.dev/api/internal/bookings/<booking>/transfer \
    -H "Content-Type: application/json" -d '{"received_minor": 60000}'
```

curl reads the header from its input, so the token appears in no command line. Amounts are totals in tetri (1 lari is 100). What arrived must be the price: anything else is refused (422 `not_the_price`), since the owner is the only source here and a booking flagged on a typo could not be put right. A part of the price is recorded once the rest arrived; a surplus is sent back first. A transfer sent back is recorded as `returned_minor` beside what arrived: all of it refunds the booking, a part keeps it paid and tells the owner. Recording the same totals again changes nothing. The route answers 401 without the owner's token (`RITIS_OWNER_TOKEN`, its own: the sweep's opens only the sweep), 409 for a booking paid by card, 404 for one that is gone. A transfer is given 14 days from the moment of booking (`TRANSFER_WINDOW` in `domain/booking.py`): the offer (6.2) and the Georgian dialog and FAQ say so, and the booking page names the moment and, past it, shows the time is up instead of the account. Money arriving later is sent back, not recorded. A booking in lari nobody paid is deleted with the others, 30 days after it was made: the 16 days between are the owner's to record a transfer that arrived in time. A total sent back only grows, as a provider's does: one typed too large cannot be lowered through this route, only in the Firestore console (the attempt's `refunded`, and the booking's `status`).

## Limits and failures

- A body over 32 KB is refused with 413 before it reaches a route. The largest form the schema admits is about 23 KB of JSON: 3,754 characters, the email's 254 among them, at most 6 bytes each as JSON escapes them; the site sends raw UTF-8, at most 4. A client that escapes a character beyond the Basic Multilingual Plane, an emoji for one, as two escapes spends 12 bytes on it: a form full of them can pass 32 KB and get 413, which nothing the site sends can.
- A form that fails validation is answered with the fields and the reasons (`loc`, `type`), never with what was sent.
- How many requests run at once is capped by Cloud Run, not by the API: at most 3 instances of 20 requests each (infra/). Past that, Cloud Run itself answers 429, which the site reads as "busy, try again". What a flood costs is not capped: a traffic alert tells the owner within minutes, and infra/README.md, «If the traffic alert comes», has the levers.
  - There is no limit shared by all clients. One like that makes a trickle of junk enough to turn every customer away.
  - A limit per client needs the client's address. That waits for the first deploy, to see which forwarding header Hosting sets. The service's own `run.app` address is public too, so the leftmost `X-Forwarded-For` is the sender's to choose and cannot be the key.
- Failures have stable codes in `detail`:
  - 404 `booking_not_found`;
  - 409 `booking_conflict`, and `booking_busy` when the booking kept changing;
  - 413 `request_too_large`;
  - 422 `idempotency_key_reused`, `currency_not_sold` for a currency the language does not take, `email_required` for a card payment without an email, `email_not_taken` for a bank transfer with one, and `not_the_price` for the owner's record of a transfer other than the price;
  - 502 `payment_provider_unavailable`;
  - 502 `owner_not_reached` (a request for a meeting, above);
  - 503 `storage_unavailable`;
  - 500 `internal_error`.

  The site tells apart those it has something to say about (`web/src/scripts/api.ts`); for the rest it shows "something went wrong on our side".
- On Cloud Run every log line is JSON with its `severity` (`RITIS_LOG_FORMAT=json`). Each error alerts the owner by email (infra/).

## Locally

Needs [uv](https://docs.astral.sh/uv/) 0.11; it installs Python 3.13 itself.

```sh
cd api
cp .env.example .env        # then the account's Lava API key in RITIS_LAVA_API_KEY
uv sync
uv run uvicorn ritis_api.main:build_app --factory --port 8000
```

Lava has no test account: an invoice opened locally is a real one. Leave it unpaid, or pay and refund it in Lava's cabinet.

Bookings live in memory locally (`RITIS_STORAGE=memory`, the default); on Cloud Run they live in Firestore (`RITIS_STORAGE=firestore`), and the API refuses to start there with memory, which instances do not share.

Checks, the same as CI. The Firestore tests and the mutants need Google's Firestore emulator, here in Docker:

```sh
docker run -d --name ritis-firestore -p 127.0.0.1:8085:8085   gcr.io/google.com/cloudsdktool/google-cloud-cli:emulators   gcloud emulators firestore start --host-port=0.0.0.0:8085
export FIRESTORE_EMULATOR_HOST=127.0.0.1:8085

uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
uv run pytest -m firestore                 # the repository contract on the emulator
uv run python scripts/check_mutations.py   # every key rule, broken, must fail its own test
uv run pytest -m live                      # against Lava with RITIS_LAVA_API_KEY: opens one unpaid invoice
```

## If a booking was told paid and never charged

The flag «told paid, but reading the order does not show it» means Lava's notice said the invoice was paid, and an hour later reading the invoice still did not show it, or still failed. The booking is kept, and the sweep reads the invoice every hour; a charge that shows is recorded, and you get the payment's notice.

1. Find the invoice in Lava's cabinet. The Firestore console shows its id in `bookings/{id}`: `provider_payment_id` of the attempt the flag names.
2. Paid there: nothing to do, the next read records it within the hour. Still not recorded a day later: look in the API's log for «could not read the payment of booking» with this booking's id. If it is there, the invoice cannot be read, and the line says why: a fault of ours if we refuse Lava's answer. If not, Lava's invoice and its notice disagree, a question for Lava's support.
3. Not paid there: tell the customer. Then wait until Lava has stopped telling: more than six hours after its first notice, the time `announced_paid_at` holds. Each telling before that is refused (409, or 502 while the invoice cannot be read) and would set the field again, with no new notice: the booking is flagged already. Then, in the Firestore console, set that attempt's `announced_paid_at` to null and add 1 to the booking's `version`, so that a read already under way cannot write over the edit. The sweep's next read of the booking stores it again: it leaves the sweep's queue and, if no money moved, gets back its deletion date, 30 days after the last try to pay. The booking stays flagged and takes no payment: to pay after all, the customer books again.

## Requests for a meeting

`POST /api/meetings` takes the site's form (name, contact, convenient time, what the project is about, the format if chosen, the language) and hands it to the owner's messenger within the request. Nothing stores it, the log gets only the format, and 204 means the messenger took it. If it did not, the answer is 502 `owner_not_reached`: the site tells the visitor so and shows the owner's email, and the logged error mails the owner. There is no idempotency key: a request sent again after a lost answer is a second message. Anyone can send the form, and its text reaches the owner's chat as plain text, links without previews; the honeypot stops only simple bots.

## Owner notices

The booking records four kinds of notice: a payment, a refund of any part of it (also one the owner did not make, such as a reversal by the bank), each new flag for a human, and a booking awaiting a bank transfer. Each is recorded in the same write as the change. A notice leaves the booking only after the messenger took it, so it is delivered at least once and never lost. Delivery is tried right after the change. A failing messenger, or a bug in it, never fails the request that recorded the money.

What a down messenger left is delivered by the sweep (below).

The messenger is Telegram (`RITIS_TELEGRAM_BOT_TOKEN`, `RITIS_TELEGRAM_CHAT_ID`); without them, locally, the log. What a message carries is what the privacy policy lists:
- a payment or a refund: the booking number, format, name and contact; a payment also the amount;
- a transfer awaited: the booking number, format and amount only. Anyone can book one, so it carries nothing a stranger typed;
- a flag: the number and the reason;
- a request for a meeting: the whole form, the description of the project included.

A booking's notice never carries more than its line above.

The bot token is part of Telegram's URL: httpx's request log is silenced and errors carry no URL. On Cloud Run the API refuses to start in any of these cases:
- without Firestore, Telegram, the sweep token or the owner's token;
- with text logs;
- with a secret holding a space or a line break.

A refused value never appears in the error.

## The sweep

Every ten minutes a Cloud Scheduler job calls `POST /api/internal/sweep` with `Authorization: Bearer <RITIS_SWEEP_TOKEN>` (`app/sweep.py`). Each run takes at most 50 bookings of each kind, in two phases:

1. **Payments.** It reads from Lava the open checkouts nobody told us about for an hour (`RITIS_PAYMENT_RECHECK_SECONDS`), the longest unseen first. One unpaid past its link's end is closed as expired (step 3 above). One still within it (an invoice in roubles, for a day), or one Lava could not answer for, is marked as looked at and goes to the back of the queue: it is read again an hour later, so no booking can hold the others back. A booking awaiting a bank transfer has nothing to read and is not taken. An invoice Lava told was paid while reading it did not show the charge is read the same way, whatever became of its booking, until the charge shows or the owner clears it (step 3). An invoice Lava does not know at all is flagged for a human, once. Three failures of Lava in a row end the phase: Lava is down, not one invoice odd.
2. **Notices.** It delivers the notices a down messenger left. It stops at the first one the messenger refuses, since the rest would fail the same way.

Payments have the first 10 seconds and notices the rest, up to 20 in all, so a slow Lava never keeps notices from going out. Work left when time runs out is logged and taken by the next run. A run that Lava or the messenger failed is logged as a warning and answered with 503: Cloud Scheduler asks once more and logs every failed attempt, and the owner is mailed when more than four come in six hours (infra/). An invoice Lava failed on is read again an hour later, like one it answered for, so the second attempt usually passes and one failure sends no mail. Lava down fails each open invoice about once an hour: with one open, it is told within about four and a half hours, with more sooner; with none, nothing waits on Lava. A messenger that refuses a notice or does not answer is logged as a warning too (`app/deliver_notices.py`): its notices wait, and every run fails until it takes them, so the owner is mailed within about half an hour. Only a bug in the notifier is logged as an error, and mailed at once.

## Storage

A booking is one Firestore document in `bookings/{id}`, its payment attempts included; an idempotency key owns a document in `idempotency_keys/{sha256 of the key}`, created in the same transaction, since Firestore has no unique index. A notice finds its booking by Lava's invoice id, kept in `payment_ids`, an array Firestore indexes for `array_contains`. A save is a transaction that checks the version it read. A booking no money ever moved for carries `expire_at`: 30 days after the last try to pay, as the privacy policy states. Firestore's TTL policy on that field deletes it, usually within a day. A booking that took any money, or gave any back, has no `expire_at` and stays, flagged for a human or not; so does one whose invoice Lava told was paid, until the charge shows or the owner clears it. A key always carries `expire_at`, 30 days after its booking was made. A key whose booking is gone counts as free, so the two may be deleted in any order. Firestore errors leave the adapter as `StorageUnavailableError` (503). A read gives up within about 10 seconds, whether the store refuses the connection or never answers: the client's own default would retry it for five minutes, while the site's page waits 20. The start and the commit of a transaction keep the client's default of 60 seconds; they come right after reads that went through.
