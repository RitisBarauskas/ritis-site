# Infrastructure

Everything the API needs on Google Cloud, in project `ritis-dev` (`europe-west1`):

- Firestore: TTL on `expire_at`, 7 days of point-in-time recovery, a daily backup kept 7 days.
- Artifact Registry.
- The `ritis-api` Cloud Run service with its own service account: at most 3 instances of 20 requests each, every request cut at 60 s. That bounds how many requests run at once, not what a flood costs: see «If the traffic alert comes».
- Secrets in Secret Manager.
- The sweep in Cloud Scheduler, every ten minutes: payments nobody told the API about, then the owner's notices a down messenger left.
- Email alerts: any error the API logs, a failed sweep, traffic far above normal. The monthly budget also writes to the same address.
- Firestore security rules that let no client in: only the API's service account reaches the bookings.

Firebase Hosting forwards `/api/**` to the service (`firebase.json`).

State is kept on the owner's machine (`terraform.tfstate`, git-ignored). It holds one secret value: the sweep token, because Cloud Scheduler has to present it. Anyone who can view the project's Scheduler jobs can read it too. It opens one thing: a run of the sweep, which only does what the schedule does anyway. The Flitt key and the bot token are named by version only: their values never pass through Terraform or this repository.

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
   flitt_merchant_id = 1549901  # Flitt's test merchant, until «Going live»
   # The version of each secret the service runs with: all three, always (step 4 makes the 1s).
   secret_versions = { flitt_secret_key = 1, telegram_bot_token = 1, sweep_token = 1 }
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
   read -rs FLITT_KEY         # the Flitt merchant key ("test" for the test merchant)
   printf '%s' "$FLITT_KEY" | gcloud secrets versions add flitt-secret-key --data-file=-
   openssl rand -hex 32 | tr -d '\r\n' | gcloud secrets versions add sweep-token --data-file=-
   unset TELEGRAM_TOKEN FLITT_KEY
   ```

5. **The image, then everything else.** Deploy from `main` as it is on GitHub, never from a working copy: the image, the Terraform files and the site then all come from one reviewed commit. `push-image.sh` builds the image from a clean checkout of `origin/main` and prints its reference by digest:

   ```sh
   git switch main && git pull --ff-only
   test -z "$(git status --porcelain)" || { echo "commit or drop local changes first"; exit 1; }
   gcloud auth configure-docker europe-west1-docker.pkg.dev
   terraform apply -var "api_image=$(./push-image.sh)"
   ```

   A first apply that fails on the service's start can be IAM still spreading the access just granted to its secrets. Run the same apply again.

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

4. **The sweep runs, and a failed run reaches you by email.** A run that works first: Cloud Scheduler must present its token and get 200. The service is public, so the header passes through, but that is checked here, not assumed.

   ```sh
   gcloud scheduler jobs run ritis-sweep --location=europe-west1
   sleep 30
   gcloud logging read 'resource.type="cloud_run_revision" AND httpRequest.requestUrl:"/api/internal/sweep"' \
     --freshness=5m --limit=1 --format='value(httpRequest.status)'
   ```

   It must print `200`.

   The `sweep_failed` alert relies on Cloud Scheduler logging a failed attempt at `ERROR`. It did on the first deploy (01.12.2026: `ERROR`, status `NOT_FOUND`), and this check shows it still does. Point the job at an address that answers 404, run it, and wait for the email «sweep failed»:

   ```sh
   gcloud scheduler jobs update http ritis-sweep --location=europe-west1 \
     --uri="$(terraform output -raw api_url)/api/internal/missing"
   gcloud scheduler jobs run ritis-sweep --location=europe-west1
   ```

   Then `terraform apply -var "api_image=$(terraform output -raw api_image)"` puts the address back.

   If no email comes within a few minutes, the level is not `ERROR`. Check which level Cloud Scheduler logs, and correct the filter in `main.tf`:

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

7. **A booking end to end, on the test merchant.**
   - Book on the site and pay with one of Flitt's test cards.
   - The booking page shows the payment.
   - The bot's message begins «Тестовая оплата», so a test card's payment never reads as money received.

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

2. **The API closed to everyone.** Flitt repeats its notifications for a day, and the sweep reads the rest afterwards, so no payment is lost.

   ```sh
   gcloud run services remove-iam-policy-binding ritis-api --region=europe-west1 \
     --member=allUsers --role=roles/run.invoker
   ```

Both are undone by the next `terraform apply`, which puts back what `main.tf` says.

## A new version of the API

Merge to `main`, then steps 5 and 6 of «First time»: the image, the Terraform files and the site go out from the same commit.

## Rolling back

Apply with an earlier image: `terraform apply -var "api_image=…@sha256:…"`. The registry keeps the last ten pushes:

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

   gcloud prints the new version: `Created version [2]`. For the sweep token, the `openssl` line of step 4 does it.
3. Raise that one number in `secret_versions` in `terraform.tfvars`, keeping the other two as they are: for example `secret_versions = { flitt_secret_key = 1, telegram_bot_token = 2, sweep_token = 1 }`. Then run `terraform apply -var "api_image=$(terraform output -raw api_image)"`. A new revision of the service starts with the new value, and for the sweep token Cloud Scheduler gets it in the same apply.
4. Disable the old version: `gcloud secrets versions disable 1 --secret=telegram-bot-token`.

## Going live

The site takes real money once it runs on the live merchant:

1. Take the live merchant's id and key from Flitt's merchant portal.
2. Add the key as a new version of `flitt-secret-key`, as in «Rotating a secret», step 2.
3. In `terraform.tfvars`, set `flitt_merchant_id` to the live id and raise `flitt_secret_key` in `secret_versions` to the new version. Then run `terraform apply -var "api_image=$(terraform output -raw api_image)"`.
4. Book the cheapest format, pay with a real card, and refund it in the portal. Three things must happen:
   - the payment arrives as a notice without «Тестовая оплата»;
   - the refund arrives as a notice;
   - the booking page shows both.

Bookings made before the switch keep the name of the test merchant as their provider (`flitt-test`):
- their notices keep «Тестовая оплата», whenever they go out;
- the live key never reads their orders;
- a test checkout still open after the switch is left as it is, and the retention deletes it like any unpaid one.

Test bookings that were paid stay in Firestore, told apart by that name. Delete them in the Firestore console if they are not wanted.
