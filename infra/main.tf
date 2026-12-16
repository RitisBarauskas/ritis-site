locals {
  services = [
    "artifactregistry.googleapis.com",
    "billingbudgets.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "cloudscheduler.googleapis.com",
    "firebaserules.googleapis.com",
    "firestore.googleapis.com",
    "iam.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
  ]
  # Values are added by the owner with gcloud (infra/README.md), never through Terraform.
  secrets = {
    lava_api_key       = "lava-api-key"
    lava_webhook_key   = "lava-webhook-key"
    telegram_bot_token = "telegram-bot-token"
    sweep_token        = "sweep-token"
    # The owner's alone, to record a bank transfer that arrived (api/README.md).
    owner_token = "owner-token"
  }
}

resource "google_project_service" "this" {
  for_each           = toset(local.services)
  service            = each.value
  disable_on_destroy = false
}

# --- images ---------------------------------------------------------------------------------

resource "google_artifact_registry_repository" "api" {
  repository_id = "api"
  location      = var.region
  format        = "DOCKER"

  cleanup_policies {
    id     = "keep-recent"
    action = "KEEP"
    most_recent_versions {
      keep_count = 10
    }
  }
  cleanup_policies {
    id     = "drop-old"
    action = "DELETE"
    condition {
      older_than = "2592000s" # 30 days; the ten most recent stay regardless
    }
  }

  depends_on = [google_project_service.this]
}

# --- bookings -------------------------------------------------------------------------------

# Its location cannot change later: the EU, as the privacy policy states.
resource "google_firestore_database" "default" {
  name                    = "(default)"
  location_id             = var.region
  type                    = "FIRESTORE_NATIVE"
  delete_protection_state = "DELETE_PROTECTION_ENABLED"
  deletion_policy         = "ABANDON"
  # Any moment of the last 7 days can be read back: a bad deploy that rewrote bookings is
  # undone from it. The privacy policy names this week (and the backups below) as how long
  # deleted forms may still exist.
  point_in_time_recovery_enablement = "POINT_IN_TIME_RECOVERY_ENABLED"

  depends_on = [google_project_service.this]
}

# A daily copy, kept 7 days: survives what point-in-time recovery does not, the database
# itself going wrong.
resource "google_firestore_backup_schedule" "daily" {
  database  = google_firestore_database.default.name
  retention = "604800s"

  daily_recurrence {}
}

# Unpaid bookings and their idempotency keys carry expire_at (api/README.md, «Storage»);
# Firestore deletes them after it. Paid bookings have none and stay.
resource "google_firestore_field" "expire_at" {
  for_each   = toset(["bookings", "idempotency_keys"])
  database   = google_firestore_database.default.name
  collection = each.value
  field      = "expire_at"

  ttl_config {}
  # Never queried: no index, so no index writes to pay for.
  index_config {}
}

# Only the API reaches the bookings, through its service account, which security rules do not
# apply to. Nothing else may, whatever a new database would allow by default: these rules say so
# rather than leave it to the default.
#
# Byte for byte the rules first applied (01.12.2026, from a Windows checkout): every line ends in
# CRLF, rebuilt so from whatever line endings the checkout gives. Other bytes replace the release,
# which the provider does by deleting it and creating it again, and what Firestore enforces while
# no release exists is not documented.
locals {
  firestore_rules = <<-RULES
    rules_version = '2';
    service cloud.firestore {
      match /databases/{database}/documents {
        match /{document=**} {
          allow read, write: if false;
        }
      }
    }
  RULES
}

resource "google_firebaserules_ruleset" "firestore" {
  source {
    files {
      name    = "firestore.rules"
      content = replace(replace(local.firestore_rules, "\r", ""), "\n", "\r\n")
    }
  }

  depends_on = [google_firestore_database.default, google_project_service.this]
}

resource "google_firebaserules_release" "firestore" {
  name         = "cloud.firestore"
  ruleset_name = "projects/${var.project_id}/rulesets/${google_firebaserules_ruleset.firestore.name}"
}

# --- secrets --------------------------------------------------------------------------------

resource "google_secret_manager_secret" "this" {
  for_each  = local.secrets
  secret_id = each.value

  replication {
    user_managed {
      replicas {
        location = var.region
      }
    }
  }

  depends_on = [google_project_service.this]
}

# Cloud Scheduler has to present the token, so its value is read into the state; the other
# secrets are only named, by version, and their values never leave Secret Manager.
data "google_secret_manager_secret_version" "sweep_token" {
  secret  = google_secret_manager_secret.this["sweep_token"].id
  version = tostring(var.secret_versions.sweep_token)
}

# --- the API --------------------------------------------------------------------------------

resource "google_service_account" "api" {
  account_id   = "ritis-api"
  display_name = "ritis.dev API on Cloud Run"
}

resource "google_project_iam_member" "api_firestore" {
  project = var.project_id
  role    = "roles/datastore.user"
  member  = google_service_account.api.member
}

resource "google_secret_manager_secret_iam_member" "api" {
  for_each  = google_secret_manager_secret.this
  secret_id = each.value.id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.api.member
}

resource "google_cloud_run_v2_service" "api" {
  name                = "ritis-api"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = true

  template {
    service_account = google_service_account.api.email
    # A small site: a handful of instances is plenty and caps what a flood can cost.
    scaling {
      max_instance_count = 3
    }
    # Requests one instance serves at once; with the instances above, what a flood can hold
    # open. Past that, Cloud Run itself answers 429, which the site reads as "busy, try again".
    max_instance_request_concurrency = 20
    # A request that hangs is cut here, not after the default five minutes. The sweep's own
    # budget (app/sweep.py) leaves room for one slow provider or messenger call past it.
    timeout = "60s"

    containers {
      image = var.api_image

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
        cpu_idle = true
      }

      env {
        name  = "RITIS_STORAGE"
        value = "firestore"
      }
      env {
        name  = "RITIS_API_BASE_URL"
        value = var.site_url
      }
      env {
        name  = "RITIS_SITE_URL"
        value = var.site_url
      }
      env {
        name  = "RITIS_LAVA_OFFERS"
        value = jsonencode(var.lava_offers)
      }
      # An image from before this setting refuses to start with it: only where it is needed.
      dynamic "env" {
        for_each = length(var.lava_other_products) > 0 ? [jsonencode(var.lava_other_products)] : []
        content {
          name  = "RITIS_LAVA_OTHER_PRODUCTS"
          value = env.value
        }
      }
      env {
        name  = "RITIS_TELEGRAM_CHAT_ID"
        value = tostring(var.telegram_chat_id)
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "RITIS_LOG_FORMAT"
        value = "json"
      }

      dynamic "env" {
        for_each = local.secrets
        content {
          name = "RITIS_${upper(env.key)}"
          value_source {
            # A version by number: a new one reaches the API only with a new revision, which
            # changing this number makes (infra/README.md, «Rotating a secret»).
            secret_key_ref {
              secret  = google_secret_manager_secret.this[env.key].secret_id
              version = tostring(var.secret_versions[env.key])
            }
          }
        }
      }

      startup_probe {
        http_get {
          path = "/api/health"
        }
      }
    }
  }

  depends_on = [
    google_firestore_database.default,
    google_project_iam_member.api_firestore,
    google_secret_manager_secret_iam_member.api,
  ]
}

# The site calls the API through Firebase Hosting, which reaches Cloud Run as any caller would.
resource "google_cloud_run_v2_service_iam_member" "public" {
  name     = google_cloud_run_v2_service.api.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# --- the sweep ------------------------------------------------------------------------------

# Reads payments nobody told the API about, then delivers the owner notices a down messenger
# left (api/README.md, «The sweep»). It calls Cloud Run directly: the sweep has no reason to
# pass through the site's CDN and its rewrite rules.
resource "google_cloud_scheduler_job" "sweep" {
  name             = "ritis-sweep"
  region           = var.region
  schedule         = "*/10 * * * *"
  time_zone        = "Etc/UTC"
  attempt_deadline = "90s" # past the service's own 60 s, so a slow run is cut there first

  http_target {
    http_method = "POST"
    uri         = "${google_cloud_run_v2_service.api.uri}/api/internal/sweep"
    headers = {
      Authorization = "Bearer ${data.google_secret_manager_secret_version.sweep_token.secret_data}"
    }
  }

  retry_config {
    retry_count = 1
  }

  depends_on = [google_project_service.this]
}

# --- alerts ---------------------------------------------------------------------------------

resource "google_monitoring_notification_channel" "owner" {
  display_name = "ritis-dev owner"
  type         = "email"
  labels = {
    email_address = var.alert_email
  }

  depends_on = [google_project_service.this]
}

# Every error the API logs: a crash, the store or the payment provider failing, a bug in the
# notifier. The API writes JSON lines with `severity` (RITIS_LOG_FORMAT above), so the
# level is what Cloud Logging filters on. Cloud Run's own request log writes every 5xx at ERROR
# too, the sweep's 503 among them (seen 10.12.2026): that one is left to sweep_failed below,
# which counts the sweep's failed attempts, so one failure sends no mail.
resource "google_monitoring_alert_policy" "api_errors" {
  display_name = "ritis-api logged an error"
  combiner     = "OR"
  severity     = "ERROR"

  conditions {
    display_name = "ERROR in ritis-api logs"
    condition_matched_log {
      filter = join(" AND ", [
        "resource.type=\"cloud_run_revision\"",
        "resource.labels.service_name=\"${google_cloud_run_v2_service.api.name}\"",
        "severity>=ERROR",
        "NOT httpRequest.requestUrl=\"${google_cloud_scheduler_job.sweep.http_target[0].uri}\"",
      ])
    }
  }

  alert_strategy {
    notification_rate_limit {
      period = "300s"
    }
    auto_close = "1800s"
  }

  notification_channels = [google_monitoring_notification_channel.owner.id]
}

# A Lava notice refused for a wrong webhook key: most likely Lava's own after a rotation half
# done, and refunds and chargebacks come only as notices, which Lava stops sending after about
# five hours. A policy of its own, apart from api_errors: anyone can send a wrong key, and must
# not drown the errors that one watches. The words are the API's (api/.../http/lava.py,
# WRONG_KEY); a test there checks they are the same here.
resource "google_monitoring_alert_policy" "lava_wrong_key" {
  display_name = "Lava notice with a wrong webhook key"
  combiner     = "OR"
  severity     = "WARNING"

  conditions {
    display_name = "wrong key on a Lava notice"
    condition_matched_log {
      filter = join(" AND ", [
        "resource.type=\"cloud_run_revision\"",
        "resource.labels.service_name=\"${google_cloud_run_v2_service.api.name}\"",
        "jsonPayload.message=\"rejected a Lava notice: wrong webhook key\"",
      ])
    }
  }

  alert_strategy {
    notification_rate_limit {
      # Under the five hours Lava resends a notice for: a stranger's wrong key an hour
      # before must not keep the email about Lava's own back until Lava gave up.
      period = "3600s"
    }
    auto_close = "1800s"
  }

  notification_channels = [google_monitoring_notification_channel.owner.id]
}

# Failed attempts of the sweep, from Cloud Scheduler's own log: one that never reached the API
# leaves nothing in the API's logs. Each is written at ERROR, one entry an attempt: seen on
# 01.12.2026 with the job pointed at an address that answers 404 (NOT_FOUND), and on 10.12.2026
# when Lava failed (UNAVAILABLE, the API's 503).
resource "google_logging_metric" "sweep_failures" {
  name = "${google_cloud_scheduler_job.sweep.name}-failures"
  filter = join(" AND ", [
    "resource.type=\"cloud_scheduler_job\"",
    "resource.labels.job_id=\"${google_cloud_scheduler_job.sweep.name}\"",
    "severity>=ERROR",
  ])

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
  }
}

# A sweep that keeps failing: more than four failed attempts in six hours. A failed attempt is
# asked again, and an invoice Lava failed on is read again only an hour later (api/README.md,
# «The sweep»), so the second attempt usually passes. On 10.12.2026 Lava failed four reads
# between 16:50 and 19:40, on two invoices, and answered the reads after: no mail for that.
# Lava down fails each open invoice once every 60 to 70 minutes: with one open, the fifth failure
# comes within about four and a half hours, with more sooner. The API down fails every attempt,
# mailed within about half an hour. The incident closes, with a second email, once the last six
# hours hold four failures or fewer.
resource "google_monitoring_alert_policy" "sweep_failed" {
  display_name = "sweep keeps failing"
  combiner     = "OR"
  severity     = "ERROR"

  conditions {
    display_name = "over 4 failed attempts of ${google_cloud_scheduler_job.sweep.name} in 6 hours"
    condition_threshold {
      filter = join(" AND ", [
        "resource.type=\"cloud_scheduler_job\"",
        "metric.type=\"logging.googleapis.com/user/${google_logging_metric.sweep_failures.name}\"",
      ])
      aggregations {
        alignment_period     = "21600s"
        per_series_aligner   = "ALIGN_SUM"
        cross_series_reducer = "REDUCE_SUM"
      }
      comparison      = "COMPARISON_GT"
      threshold_value = 4
      # A minute, not none: with no duration, missing data is not looked at, and a log-based
      # metric has no data while nothing fails.
      duration                = "60s"
      evaluation_missing_data = "EVALUATION_MISSING_DATA_INACTIVE"
    }
  }

  alert_strategy {
    auto_close           = "7200s"
    notification_prompts = ["OPENED", "CLOSED"]
  }

  notification_channels = [google_monitoring_notification_channel.owner.id]
}

# Far more requests than the site's visitors make: a flood, which costs money while it lasts.
# This tells the owner within minutes; the budget below only within hours.
resource "google_monitoring_alert_policy" "traffic" {
  display_name = "ritis-api traffic far above normal"
  combiner     = "OR"
  severity     = "WARNING"

  conditions {
    display_name = "over ${var.alert_requests_per_second} requests a second for 5 minutes"
    condition_threshold {
      filter = join(" AND ", [
        "resource.type=\"cloud_run_revision\"",
        "resource.labels.service_name=\"${google_cloud_run_v2_service.api.name}\"",
        "metric.type=\"run.googleapis.com/request_count\"",
      ])
      comparison      = "COMPARISON_GT"
      threshold_value = var.alert_requests_per_second
      duration        = "300s"

      aggregations {
        alignment_period     = "60s"
        per_series_aligner   = "ALIGN_RATE"
        cross_series_reducer = "REDUCE_SUM"
      }
    }
  }

  notification_channels = [google_monitoring_notification_channel.owner.id]
}

# --- spending -------------------------------------------------------------------------------

data "google_project" "this" {}

resource "google_billing_budget" "monthly" {
  billing_account = var.billing_account
  display_name    = "ritis-dev monthly"

  budget_filter {
    projects = ["projects/${data.google_project.this.number}"]
  }

  amount {
    specified_amount {
      units = tostring(var.budget_amount)
    }
  }

  dynamic "threshold_rules" {
    for_each = [0.5, 0.9, 1.0]
    content {
      threshold_percent = threshold_rules.value
    }
  }

  # By default only the billing account's admins hear of it; the owner's address too.
  all_updates_rule {
    monitoring_notification_channels = [google_monitoring_notification_channel.owner.id]
  }

  depends_on = [google_project_service.this]
}
