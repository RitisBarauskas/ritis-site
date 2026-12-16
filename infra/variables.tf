variable "project_id" {
  description = "The Google Cloud project behind Firebase Hosting."
  type        = string
  default     = "ritis-dev"
}

variable "region" {
  description = "Cloud Run, Firestore and the image registry; in the EU, as the privacy policy states."
  type        = string
  default     = "europe-west1"
}

variable "billing_account" {
  description = "The billing account the project is on (Blaze): the budget alert is set on it."
  type        = string
}

variable "budget_amount" {
  description = "Monthly budget in the billing account's currency; alerts at 50, 90 and 100 percent."
  type        = number
}

variable "api_image" {
  description = "The API image to run, from this project's registry, by digest."
  type        = string

  validation {
    # A tag can be moved to another image; a digest names exactly what was built and tested.
    condition     = can(regex("^[a-z0-9.-]+-docker\\.pkg\\.dev/[^@]+@sha256:[0-9a-f]{64}$", var.api_image))
    error_message = "api_image must be an Artifact Registry image by digest: REGISTRY/api@sha256:<64 hex>."
  }
}

variable "site_url" {
  description = "Where the site is served; the API is reached on the same origin through Hosting."
  type        = string
  default     = "https://ritis.dev"
}

variable "lava_offers" {
  # No default: which of the account's products a booking is charged as is decided in
  # terraform.tfvars, from the ids Lava's API lists (infra/README.md, «First time»).
  description = "The Lava offer each format is charged as: {start = \"<uuid>\", launch = \"<uuid>\"}."
  type        = map(string)

  validation {
    condition = alltrue([
      for offer in values(var.lava_offers) :
      can(regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", offer))
    ])
    error_message = "A Lava offer is a lowercase UUID."
  }
}

variable "lava_other_products" {
  description = "What other services sell through the same Lava account, by product id: Lava sends their notices here too, and they are left alone."
  type        = set(string)
  default     = []

  validation {
    condition = alltrue([
      for product in var.lava_other_products :
      can(regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", product))
    ])
    error_message = "A Lava product is a lowercase UUID."
  }
}

variable "telegram_chat_id" {
  description = "The owner's chat with the site's bot, where notices go."
  type        = number
}

variable "alert_email" {
  description = "Where alerts on errors and failed sweeps go; kept in terraform.tfvars, not in git."
  type        = string
  sensitive   = true
}

variable "secret_versions" {
  # All of them, always: a default would quietly bring one back to version 1 when another is
  # raised, after the old one was disabled.
  description = "The version of each secret the API runs with; raised after adding a version."
  type = object({
    lava_api_key       = number
    lava_webhook_key   = number
    telegram_bot_token = number
    sweep_token        = number
    owner_token        = number
  })
}

variable "alert_requests_per_second" {
  description = "Requests a second to the API, held for 5 minutes, that alert the owner."
  type        = number
  default     = 5
}
