# Infrastructure

Everything the API needs on Google Cloud, in project `ritis-dev` (`europe-west1`):

- Firestore: TTL on `expire_at`, 7 days of point-in-time recovery, a daily backup kept 7 days.
- Artifact Registry.
- The `ritis-api` Cloud Run service with its own service account.
- Secrets in Secret Manager.
- The notice sweep in Cloud Scheduler.
- Email alerts on the API's errors and on failed sweeps.
- A monthly budget alert.

Firebase Hosting forwards `/api/**` to the service (`firebase.json`).

State is kept on the owner's machine (`terraform.tfstate`, git-ignored). It holds one secret value: the sweep token, because Cloud Scheduler has to present it. Anyone who can view the project's Scheduler jobs can read it too. It opens one thing: a run of the sweep, which only delivers notices already due. The Flitt key and the bot token are named by version only: their values never pass through Terraform or this repository.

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
   billing_account  = "…"   # gcloud billing accounts list
   budget_amount    = …     # a month, in the billing account's currency
   telegram_chat_id = …     # from step 1
   alert_email      = "…"   # where alerts go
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
   printf '%s' "$TELEGRAM_TOKEN" | gcloud secrets versions add telegram-bot-token --data-file=-
   read -rs FLITT_KEY         # the Flitt merchant key ("test" for the test merchant)
   printf '%s' "$FLITT_KEY" | gcloud secrets versions add flitt-secret-key --data-file=-
   openssl rand -hex 32 | tr -d '\r\n' | gcloud secrets versions add sweep-token --data-file=-
   unset TELEGRAM_TOKEN FLITT_KEY
   ```

5. **The image, then everything else.** Run this from the repository root. Cloud Run runs `linux/amd64` images:

   ```sh
   gcloud auth configure-docker europe-west1-docker.pkg.dev
   TAG=europe-west1-docker.pkg.dev/ritis-dev/api/ritis-api:$(git rev-parse --short HEAD)
   docker build --platform linux/amd64 -f api/Dockerfile -t "$TAG" . && docker push "$TAG"
   IMAGE=$(docker inspect --format='{{index .RepoDigests 0}}' "$TAG")   # …/ritis-api@sha256:…
   (cd infra && terraform apply -var "api_image=$IMAGE")
   ```

6. **The site**, so that Hosting forwards `/api/**`. From the repository root: `npx firebase-tools deploy --only hosting --project ritis-dev`. Its predeploy checks, tests and builds the site.

## After the first apply

Three checks. Each one shows something the configuration alone cannot.

1. **The API answers through the site.**

   ```sh
   curl -fsS https://ritis.dev/api/health
   ```

   The expected answer is `{"status":"ok"}`.

2. **Logs carry their level.** The error alert selects by it.

   ```sh
   gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="ritis-api"' \
     --limit=5 --format='value(severity,jsonPayload.message)'
   ```

   It must print `INFO` with a message. `DEFAULT` with nothing beside it means the JSON lines are not read, and the alert on errors sees nothing.

3. **A failed sweep reaches you by email.** The `sweep_failed` alert assumes that Cloud Scheduler logs a failed attempt at `ERROR`. This was not verified before deploying. Point the job at an address that answers 404, run it once, and wait for the email:

   ```sh
   cd infra
   gcloud scheduler jobs update http ritis-notice-sweep --location=europe-west1 \
     --uri="$(terraform output -raw api_url)/api/internal/missing"
   gcloud scheduler jobs run ritis-notice-sweep --location=europe-west1
   ```

   Then `terraform apply -var "api_image=$(terraform output -raw api_image)"` puts the address back.

   If no email comes within a few minutes, the level is not `ERROR`. Check which level Cloud Scheduler logs, and correct the filter in `main.tf`:

   ```sh
   gcloud logging read 'resource.type="cloud_scheduler_job"' --limit=3 \
     --format='value(severity,jsonPayload.status)'
   ```

## A new version of the API

Repeat step 5. Site and API go out from the same commit.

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
2. Add the new value as in step 4. gcloud prints its version: `Created version [2]`.
3. Name that version in `terraform.tfvars`, for example `secret_versions = { telegram_bot_token = 2 }`. Then run `terraform apply -var "api_image=$(terraform output -raw api_image)"`. A new revision of the service starts with the new value, and for the sweep token Cloud Scheduler gets it in the same apply.
4. Disable the old version: `gcloud secrets versions disable 1 --secret=telegram-bot-token`.
