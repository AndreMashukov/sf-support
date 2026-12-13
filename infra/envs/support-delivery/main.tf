terraform {
  required_version = ">= 1.7.0"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "8.3.0"
    }
  }
  backend "gcs" {
    bucket = "study-forge-202604-sf-support-tfstate"
    prefix = "support-delivery"
  }
}

variable "project_id" {
  type    = string
  default = "study-forge-202604"
}

variable "project_number" {
  type    = string
  default = "853327102927"
}

variable "region" {
  type    = string
  default = "asia-east1"
}

variable "cloud_run_service" {
  type    = string
  default = "study-forge-support"
}

variable "push_endpoint" {
  type        = string
  description = "Preserve the existing snapshot endpoint and its implicit OIDC audience."
  default     = "https://study-forge-support-853327102927.asia-east1.run.app/pubsub/push"
  validation {
    condition     = startswith(var.push_endpoint, "https://") && endswith(var.push_endpoint, "/pubsub/push")
    error_message = "Use the HTTPS Cloud Run /pubsub/push endpoint."
  }
}

variable "alert_email" {
  type = string
  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.alert_email))
    error_message = "Supply an email address for delivery alerts."
  }
}

variable "command_delivery_enabled" {
  type        = bool
  default     = false
  description = "False creates a holding pull subscription; enable only after IAM and alerts are ready."
}

provider "google" {
  project = var.project_id
  region  = var.region
}

locals {
  events_topic = "projects/${var.project_id}/topics/support-events"
  dlq_topic    = "projects/${var.project_id}/topics/support-events-dlq"
  pubsub_agent = "serviceAccount:service-${var.project_number}@gcp-sa-pubsub.iam.gserviceaccount.com"
  push_routes = {
    commands  = { name = "support-events-push", event_type = "command.submitted" }
    snapshots = { name = "support-events-account-snapshot-push", event_type = "account.snapshot.updated" }
  }
  subscription_names = concat([for route in values(local.push_routes) : route.name], [google_pubsub_subscription.dlq.name])
}

resource "google_service_account" "push" {
  project      = var.project_id
  account_id   = "sfs-bus-push"
  display_name = "sf-support Pub/Sub push"
  lifecycle {
    prevent_destroy = true
  }
}

# Preserve the existing binding during transfer from the legacy cdc module.
resource "google_service_account_iam_member" "legacy_token_creator" {
  service_account_id = google_service_account.push.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = google_service_account.push.member
}

resource "google_service_account_iam_member" "push_token_creator" {
  service_account_id = google_service_account.push.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = local.pubsub_agent
}

resource "google_cloud_run_v2_service_iam_member" "push_invoker" {
  project  = var.project_id
  location = var.region
  name     = var.cloud_run_service
  role     = "roles/run.invoker"
  member   = google_service_account.push.member
}

resource "google_pubsub_topic_iam_member" "dlq_publisher" {
  project = var.project_id
  topic   = local.dlq_topic
  role    = "roles/pubsub.publisher"
  member  = local.pubsub_agent
}

resource "google_pubsub_subscription" "dlq" {
  project                    = var.project_id
  name                       = "support-events-dlq-pull"
  topic                      = local.dlq_topic
  ack_deadline_seconds       = 60
  message_retention_duration = "604800s"
  retain_acked_messages      = true
  expiration_policy {
    ttl = ""
  }
  lifecycle {
    prevent_destroy = true
  }
}

resource "google_pubsub_subscription" "push" {
  for_each                   = local.push_routes
  project                    = var.project_id
  name                       = each.value.name
  topic                      = local.events_topic
  filter                     = "attributes.event_type=\"${each.value.event_type}\""
  ack_deadline_seconds       = 60
  message_retention_duration = "604800s"
  expiration_policy {
    ttl = ""
  }
  retry_policy {
    minimum_backoff = "10s"
    maximum_backoff = "600s"
  }
  dead_letter_policy {
    dead_letter_topic     = local.dlq_topic
    max_delivery_attempts = 5
  }
  dynamic "push_config" {
    for_each = each.key == "snapshots" || var.command_delivery_enabled ? [true] : []
    content {
      push_endpoint = var.push_endpoint
      attributes    = { "x-goog-version" = "v1" }
      oidc_token {
        service_account_email = google_service_account.push.email
      }
    }
  }
  depends_on = [
    google_pubsub_subscription.dlq,
    google_pubsub_topic_iam_member.dlq_publisher,
    google_service_account_iam_member.push_token_creator,
    google_cloud_run_v2_service_iam_member.push_invoker,
    google_monitoring_alert_policy.metrics,
    google_monitoring_alert_policy.subscription_removed,
  ]
  lifecycle {
    prevent_destroy = true
  }
}

resource "google_pubsub_subscription_iam_member" "dead_letter_consumer" {
  for_each     = local.push_routes
  project      = var.project_id
  subscription = google_pubsub_subscription.push[each.key].name
  role         = "roles/pubsub.subscriber"
  member       = local.pubsub_agent
}

resource "google_pubsub_subscription_iam_member" "release_audience_reader" {
  project      = var.project_id
  subscription = google_pubsub_subscription.push["snapshots"].name
  role         = "roles/pubsub.viewer"
  member       = "serviceAccount:sfs-help-publisher@${var.project_id}.iam.gserviceaccount.com"
}

output "subscriptions" {
  value = { for key, subscription in google_pubsub_subscription.push : key => subscription.id }
}

output "dlq_subscription" {
  value = google_pubsub_subscription.dlq.id
}

output "command_delivery_enabled" {
  value = var.command_delivery_enabled
}

output "notification_channel" {
  value = google_monitoring_notification_channel.email.name
}
