# Infrastructure

Everything the API needs on Google Cloud, in project `ritis-dev` (`europe-west1`):

- Firestore: TTL on `expire_at`, 7 days of point-in-time recovery, a daily backup kept 7 days.
- Artifact Registry.
- The `ritis-api` Cloud Run service with its own service account: at most 3 instances of 20 requests each, every request cut at 60 s. That bounds how many requests run at once, not what a flood costs: see «If the traffic alert comes».
- Secrets in Secret Manager.
- The sweep in Cloud Scheduler, every ten minutes: payments nobody told the API about, then the owner's notices a down messenger left.
- Email alerts: any error the API logs, a Lava notice with a wrong webhook key, a sweep that keeps failing (more than four failed attempts in six hours), traffic far above normal. The monthly budget also writes to the same address.
- Firestore security rules that let no client in: only the API's service account reaches the bookings.

Firebase Hosting forwards `/api/**` to the service (`firebase.json`).

State is kept on the owner's machine (`terraform.tfstate`, git-ignored). It holds one secret value: the sweep token, because Cloud Scheduler has to present it. Anyone who can view the project's Scheduler jobs can read it too. It opens one thing: a run of the sweep, which only does what the schedule does anyway. Lava's two keys, the bot token and the owner's token are named by version only: their values never pass through Terraform or this repository.

## First time

Needs:
- [gcloud](https://cloud.google.com/sdk/docs/install), Terraform 1.15 and Docker;
- the project on the Blaze plan;
- a bash shell: Git Bash on Windows. PowerShell 5.1 adds a line break to whatever it pipes into a program, so a secret would carry one, and the API refuses to start with it.

```sh
gcloud auth login
gcloud auth application-default login
gcloud config set project ritis-dev
cd infra
terraform init
```

1. **The chat for notices.** In Telegram, open the bot made with @BotFather and press Start. Then find the chat's id. `read -s` takes the token without showing it. curl reads the address from its input, so the token never appears in a command line or the shell history:

   ```sh
   read -rs TELEGRAM_TOKEN    # paste the token from @BotFather, then Enter
   printf 'url = "https://api.telegram.org/bot%s/getUpdates"\n' "$TELEGRAM_TOKEN" \
     | curl -fsS -K - | grep -o '"chat":{"id":-\?[0-9]*'
   ```

   The number after `"id":` is the chat id. If nothing is printed, press Start again and repeat.

2. **`infra/terraform.tfvars`** (git-ignored):

   ```hcl
   billing_account   = "…"      # gcloud billing accounts list
   budget_amount     = …        # a month, in the billing account's currency
   telegram_chat_id  = …        # from step 1
   alert_email       = "…"      # where alerts go
   # The account's products a booking is charged as: their offer ids, from Lava's API
   # (GET https://gate.lava.top/api/v2/products?feedVisibility=ALL with the API key).
   lava_offers = {
     start  = "84f4e31d-fbff-486e-9e57-9c24653ad562"  # «Технический старт»
     launch = "f595f3dc-2fcc-403f-a1b5-08e2b9d18a70"  # «Подготовка к запуску»
   }
   # What other services sell through the same account: their notices come here too, and are
   # left alone. Product ids, from the same list.
   lava_other_products = ["8eee448f-ea07-479f-9e86-c1b5601a9d96"]  # Veritas
   # The version of each secret the service runs with: all of them, always (step 4 makes the 1s).
   secret_versions = { lava_api_key = 1, lava_webhook_key = 1, telegram_bot_token = 1, sweep_token = 1, owner_token = 1 }
   ```

3. **The registry and the secrets, still empty**, so that an image and values can be put there. Terraform asks for every variable even for a targeted apply. The service is not made yet, so any digest does here:

   ```sh
   terraform apply \
     -target=google_artifact_registry_repository.api \
     -target=google_secret_manager_secret.this \
     -var api_image=europe-west1-docker.pkg.dev/ritis-dev/api/ritis-api@sha256:0000000000000000000000000000000000000000000000000000000000000000
   ```

4. **The secret values**, with no line break at the end. `printf` is part of the shell, so the values never appear in a command line. OpenSSL on Windows ends its output with `\r\n`, so both are cut:

   ```sh
   : "${TELEGRAM_TOKEN:?read it as in step 1}"
   printf '%s' "$TELEGRAM_TOKEN" | gcloud secrets versions add telegram-bot-token --data-file=-
   read -rs LAVA_KEY          # the API key from Lava's cabinet
   printf '%s' "$LAVA_KEY" | gcloud secrets versions add lava-api-key --data-file=-
   openssl rand -hex 32 | tr -d '\r\n' | gcloud secrets versions add lava-webhook-key --data-file=-
   openssl rand -hex 32 | tr -d '\r\n' | gcloud secrets versions add sweep-token --data-file=-
   openssl rand -hex 32 | tr -d '\r\n' | gcloud secrets versions add owner-token --data-file=-
   unset TELEGRAM_TOKEN LAVA_KEY
   ```

   The owner's token records a bank transfer that arrived for a booking in lari (api/README.md, «Paid by bank transfer»); the command there reads it from Secret Manager each time.

   The webhook key goes into Lava's cabinet too (check 7 of «After the first apply»); read it back there and then only:

   ```sh
   gcloud secrets versions access latest --secret=lava-webhook-key
   ```

5. **The image, then everything else.** Deploy from `main` as it is on GitHub, never from a working copy: the image, the Terraform files and the site then all come from one reviewed commit. `push-image.sh` builds the image from a clean checkout of `origin/main` and prints its reference by digest:

   ```sh
   git switch main && git pull --ff-only
   test -z "$(git status --porcelain)" || { echo "commit or drop local changes first"; exit 1; }
   gcloud auth configure-docker europe-west1-docker.pkg.dev
   terraform apply -var "api_image=$(./push-image.sh)"
   ```

   A first apply that fails on the service's start can be IAM still spreading the access just granted to its secrets. Run the same apply again.

   After every apply that is meant to stay, here and below, check that all of it took:

   ```sh
   terraform plan -detailed-exitcode -var "api_image=$(terraform output -raw api_image)" > /dev/null; echo "plan: $?"
   gcloud monitoring policies list --format='table(displayName,enabled,validity.message)'
   ```

   The plan must print `plan: 0`; `2` means part of the apply did not take: apply again, and check again. Every alert must read `True`, with no message. On 11.12.2026 Cloud Monitoring answered an update of the sweep alert as done and kept the alert as it was, turned off, with the message «Recompilation of log match condition failed during update». Only the second plan showed it (`enabled: false -> true`); the same apply, run again, took.

6. **The site**, so that Hosting forwards `/api/**`. From the repository root, still on that clean `main`: `npx firebase-tools deploy --only hosting --project ritis-dev`. Its predeploy checks, tests and builds the site.

## After the first apply

Seven checks, run from `infra/`. Each one shows something the configuration alone cannot.

1. **The API answers through the site, and the CDN keeps nothing.**

   ```sh
   curl -fsS https://ritis.dev/api/health
   curl -sS -o /dev/null -D - https://ritis.dev/api/health | grep -i '^cache-control'
   ```

   The expected answers are `{"status":"ok"}` and `cache-control: no-store`, the API's own. Anything else means a header rule of `firebase.json` reaches `/api`. The pages' `no-cache` rule leaves `/api` out by its regex, and `web/tests/e2e/hosting.spec.ts` checks that; on the first deploy it did not, and `/api` answered `no-cache`.

2. **Logs carry their level.** The error alert selects by it.

   ```sh
   gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="ritis-api" AND log_id("run.googleapis.com/stdout")' \
     --limit=5 --format='value(severity,jsonPayload.message)'
   ```

   It must print `INFO` with a message. `DEFAULT` with nothing beside it means the JSON lines are not read, and the alert on errors sees nothing.

3. **An error reaches you by email.** Write one into the service's log; it says what it is:

   ```sh
   printf 'header = "Authorization: Bearer %s"\n' "$(gcloud auth print-access-token)" \
     | curl -fsS -K - -X POST https://logging.googleapis.com/v2/entries:write \
       -H 'Content-Type: application/json' -d '{"entries": [{
         "logName": "projects/ritis-dev/logs/alert-check", "severity": "ERROR",
         "textPayload": "alert check: an error written by hand, nothing is wrong",
         "resource": {"type": "cloud_run_revision", "labels": {"project_id": "ritis-dev",
           "location": "europe-west1", "service_name": "ritis-api",
           "configuration_name": "ritis-api", "revision_name": "alert-check"}}}]}'
   ```

   The email «ritis-api logged an error» comes within a few minutes.

   Then a Lava notice with a wrong key. Its alert picks the API's own words from the JSON line (`jsonPayload.message`), so this shows Cloud Logging reads them there:

   ```sh
   curl -sS -o /dev/null -w '%{http_code}\n' -X POST https://ritis.dev/api/payments/lava/notice \
     -H 'X-Api-Key: alert-check' -d '{}'
   ```

   It prints `401`, and the email «Lava notice with a wrong webhook key» comes within a few minutes. A second one within the hour sends no mail: that is the alert's limit, under the five hours Lava resends a notice for.

4. **The sweep runs, and a failed run reaches you by email.** A run that works first: Cloud Scheduler must present its token and get 200. The service is public, so the header passes through, but that is checked here, not assumed.

   ```sh
   gcloud scheduler jobs run ritis-sweep --location=europe-west1
   sleep 30
   gcloud logging read 'resource.type="cloud_run_revision" AND httpRequest.requestUrl:"/api/internal/sweep"' \
     --freshness=5m --limit=1 --format='value(httpRequest.status)'
   ```

   It must print `200`.

   The `sweep_failed` alert counts the attempts Cloud Scheduler logs at `ERROR` (the `ritis-sweep-failures` log-based metric) and mails when there are more than four in six hours. Cloud Scheduler did log them so on 01.12.2026 (`NOT_FOUND`) and 10.12.2026 (`UNAVAILABLE`), one entry an attempt; this check shows it still does. Point the job at an address that answers 404, run it five times a minute apart, and wait for the email «sweep keeps failing». Each run is asked once more, so that makes ten failed attempts, two more for a scheduled run between; on 11.12.2026 the email came 7 minutes after the first:

   ```sh
   gcloud scheduler jobs update http ritis-sweep --location=europe-west1 \
     --uri="$(terraform output -raw api_url)/api/internal/missing"
   for run in 1 2 3 4 5; do gcloud scheduler jobs run ritis-sweep --location=europe-west1; sleep 60; done
   ```

   Then `terraform apply -var "api_image=$(terraform output -raw api_image)"` puts the address back. The incident closes, with a second email, once the last six hours hold four failed attempts or fewer: up to six hours later.

   A log-based metric can take up to 10 minutes to show an entry. If no email comes within 15 minutes, the level is not `ERROR`. Check which level Cloud Scheduler logs, and correct the filter in `main.tf`:

   ```sh
   gcloud logging read 'resource.type="cloud_scheduler_job"' --limit=3 \
     --format='value(severity,jsonPayload.status)'
   ```

5. **Traffic far above normal reaches you by email.** For eight minutes, make the bar low, send a request a second, and wait for the email «ritis-api traffic far above normal». One curl sends them all at a steady rate and prints how many got each status. A loop that starts curl for every request falls well short of one a second on Windows: on the first deploy only 5 to 19 a minute reached the API, the bar was never held for five minutes, and no email came.

   ```sh
   terraform apply -var "api_image=$(terraform output -raw api_image)" -var alert_requests_per_second=0.2
   curl -s --rate 1/s -w '%{stderr}%{http_code}\n' "https://ritis.dev/api/health?n=[1-480]" 2>&1 >/dev/null | sort | uniq -c
   terraform apply -var "api_image=$(terraform output -raw api_image)"
   ```

6. **No client gets into Firestore.** Without credentials, the bookings must be refused:

   ```sh
   curl -s -o /dev/null -w '%{http_code}\n' \
     'https://firestore.googleapis.com/v1/projects/ritis-dev/databases/(default)/documents/bookings'
   ```

   It must print `403`.

7. **Lava's notices, then a booking end to end.** Lava has no test account: this is real money, refunded.
   - In Lava's cabinet, set the notice address to `https://ritis.dev/api/payments/lava/notice`, authorised by API key, with the webhook key of step 4.
   - Book the start on the site and pay with a card issued in Russia, in roubles; then once more in euros with a card from elsewhere.
   - The booking page shows each payment, and the bot tells of each.
   - Refund both in full in Lava's cabinet: the bot tells of each refund, and the booking page shows them.
   - Open a euro invoice and leave it 16 minutes: Lava's page must take no payment by then (api/README.md, step 3, rests on it). If it does, `LINK_LIFETIME` in `api/src/ritis_api/adapters/lava/provider.py` is too short: an invoice taken as expired could still be paid, and only its notice would record it.
   - Withdraw the balance to the Visa card once: the first payout is what proves the account.
   - Book on the Georgian pages: the bot tells of a transfer awaited, and the booking page names the moment it must arrive by. Record it as arrived with the owner's command (api/README.md), and the booking page shows it paid. A test booking needs no real transfer: record it, then record it sent back (`"returned_minor"` equal to the price), and it shows refunded.

## If the traffic alert comes

A flood costs money while it lasts: every request is billed, and each reads Firestore. Three instances can serve something like a thousand requests a second. At that rate the bill is in the tens of dollars a day, an estimate, not a measurement. Look at what is coming in first:

```sh
gcloud logging read 'resource.type="cloud_run_revision" AND log_id("run.googleapis.com/requests")' \
  --freshness=10m --limit=20 --format='value(httpRequest.requestMethod,httpRequest.requestUrl,httpRequest.remoteIp)'
```

Then, if it is a flood, the levers, gentlest first:

1. **One instance instead of three:** a third of the cost, and the site still answers.

   ```sh
   gcloud run services update ritis-api --region=europe-west1 --max-instances=1
   ```

2. **The API closed to everyone.** Lava sends a refused notice again, up to 20 attempts in all over about five hours, and the sweep reads the open payments afterwards: a payment made while its link lived is not lost (api/README.md, step 7). Refunds and chargebacks come only as notices: if the API stays closed longer than that, look them up in Lava's cabinet for that time.

   ```sh
   gcloud run services remove-iam-policy-binding ritis-api --region=europe-west1 \
     --member=allUsers --role=roles/run.invoker
   ```

Both are undone by the next `terraform apply`, which puts back what `main.tf` says.

## If the wrong-key alert comes

A notice came to Lava's address with a wrong webhook key. It may be Lava's own, after a rotation half done (below), or anyone's: the address and the header are in this public repository. The email says nothing of which, and at most one comes an hour. Lava's are the ones that matter: refunds and chargebacks come only as notices, and Lava gives up on one after about five hours.

1. Where the refused notices came from, and when:

   ```sh
   gcloud logging read 'resource.type="cloud_run_revision" AND log_id("run.googleapis.com/requests") AND httpRequest.requestUrl:"/api/payments/lava/notice" AND httpRequest.status=401' \
     --freshness=6h --limit=20 --format='value(timestamp,httpRequest.remoteIp,httpRequest.userAgent)'
   ```

2. Whether the key in Lava's cabinet is the one the serving revision reads. That is not always the latest version, nor the one `terraform.tfvars` names when an apply is still to run or failed, nor the one the service's own description shows when a new revision failed to start. The serving revision names it, as `key` under `RITIS_LAVA_WEBHOOK_KEY`. Compare fingerprints, so neither value is shown; the last command takes the cabinet's key without echoing it:

   ```sh
   SERVING=$(gcloud run services describe ritis-api --region=europe-west1 --format='value(status.latestReadyRevisionName)')
   gcloud run revisions describe "$SERVING" --region=europe-west1 --format=yaml | grep -A4 'name: RITIS_LAVA_WEBHOOK_KEY'
   gcloud secrets versions access <that key> --secret=lava-webhook-key | sha256sum
   read -rs VALUE && printf '%s' "$VALUE" | sha256sum; unset VALUE
   ```

3. If they differ, the cabinet gets the service's key, as in step 3 of «Rotating a secret». Then look up in Lava's cabinet the refunds and chargebacks since the first refused notice, and handle each as its notice would have been (api/README.md, step 6).

## A new version of the API

Merge to `main`, then steps 5 and 6 of «First time»: the image, the Terraform files and the site go out from the same commit.

## From Flitt to Lava, once

The service deployed before Lava runs the Flitt version, and its `terraform.tfvars` names Flitt. Lava's two secrets and the owner's token have no version yet, so the steps above fail. Once, in this order:

1. In `terraform.tfvars`, remove `flitt_merchant_id`, add `lava_offers` (step 2 of «First time»), and set `secret_versions` to `{ lava_api_key = 1, lava_webhook_key = 1, telegram_bot_token = <as now>, sweep_token = <as now>, owner_token = 1 }`.
2. The new secrets, still empty. Only these three: a target of the whole `google_secret_manager_secret.this` would also delete `flitt-secret-key`, which the running revision still needs to start an instance.

   ```sh
   terraform apply \
     -target='google_secret_manager_secret.this["lava_api_key"]' \
     -target='google_secret_manager_secret.this["lava_webhook_key"]' \
     -target='google_secret_manager_secret.this["owner_token"]' \
     -var "api_image=$(terraform output -raw api_image)"
   ```
3. Their values: the Lava lines and the owner's token line of step 4.
4. Steps 5 and 6: the new image, everything else, the site. The apply deletes the secret `flitt-secret-key` before it updates the service: from then on the Flitt revision cannot start a new instance.
5. Check 7 of «After the first apply»: Lava's notice address and key, and the real payments. Then the second half of check 3, the notice with a wrong key: the only proof that its alert matches the API's line.

There is no way back past step 4. An earlier image cannot start: it requires the Flitt settings and the secret this one no longer has. If the apply fails after deleting the secret, the Flitt revision serves only from the instances already running, and not for long: fix the cause and apply again at once.

## Rolling back

Apply with an earlier image: `terraform apply -var "api_image=…@sha256:…"`. Not past the move to Lava (above). An image from before `lava_other_products` refuses to start with it: add `-var 'lava_other_products=[]'`. The registry keeps the last ten pushes:

```sh
gcloud artifacts docker images list europe-west1-docker.pkg.dev/ritis-dev/api/ritis-api \
  --include-tags --sort-by=~UPDATE_TIME --limit=10
```

A rollback restores the code, not the data. If a version wrote bad bookings, Firestore still holds the data as it was:
- any moment of the last 7 days, through point-in-time recovery;
- a daily backup, kept just as long.

A backup is restored into a new database, and the service then has to be pointed at it. See the Firestore documentation before doing either.

## Rotating a secret

1. For the bot token, revoke the old one at @BotFather first: that issues the new one. Notices that fail until step 3 wait in the store, and the sweep sends them.
2. Add the new value, with no line break:

   ```sh
   read -rs VALUE && : "${VALUE:?nothing was typed}"
   printf '%s' "$VALUE" | gcloud secrets versions add telegram-bot-token --data-file=-
   unset VALUE
   ```

   gcloud prints the new version: `Created version [2]`. For the webhook key, the sweep token and the owner's token, the `openssl` line of step 4 does it.
3. Raise that one number in `secret_versions` in `terraform.tfvars`, keeping the others as they are: for example `secret_versions = { lava_api_key = 1, lava_webhook_key = 1, telegram_bot_token = 2, sweep_token = 1, owner_token = 1 }`. A new webhook key goes into Lava's cabinet at the same time: until the apply below, Lava's notices are refused, each logged as a warning, the alert «Lava notice with a wrong webhook key» mails at most once an hour, and the sweep reads the payments instead. Then run `terraform apply -var "api_image=$(terraform output -raw api_image)"`. A new revision of the service starts with the new value, and for the sweep token Cloud Scheduler gets it in the same apply. For the webhook key, the rotation is done when Lava's next notice after the apply leaves no new «rejected a Lava notice: wrong webhook key» line in the log. Refunds and chargebacks come only as notices, and Lava stops sending one after about five hours: if the key was wrong for longer, look them up in Lava's cabinet for that time.
4. Disable the old version: `gcloud secrets versions disable 1 --secret=telegram-bot-token`.

## Bookings from Flitt's test merchant

The site ran on Flitt's test merchant until Flitt declined to serve it (07.12.2026). Bookings made then keep `flitt-test` as their provider:
- the API settles an order only with the provider that holds it, so Lava never reads theirs;
- one left unpaid is deleted by the retention like any other; until then its page still offers Flitt's link, which takes no payment;
- a paid one stays in Firestore, told apart by that name: delete it in the Firestore console if it is not wanted.

Their notices went out with the old version, marked as test payments. One a down messenger still held at the move would go out unmarked, as a real payment's.
