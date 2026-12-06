resource "google_monitoring_notification_channel" "email" {
  project      = var.project_id
  display_name = "sf-support delivery owner"
  type         = "email"
  enabled      = true
  labels       = { email_address = var.alert_email }
}

locals {
  metrics = {
    dlq = {
      display_name  = "sf-support: dead-letter messages waiting"
      metric        = "num_unacked_messages_by_region"
      subscriptions = "resource.labels.subscription_id=\"support-events-dlq-pull\""
      threshold     = 0
      duration      = "60s"
      reducer       = "REDUCE_SUM"
    }
    stalled = {
      display_name  = "sf-support: delivery stalled"
      metric        = "oldest_unacked_message_age_by_region"
      subscriptions = "(resource.labels.subscription_id=\"support-events-push\" OR resource.labels.subscription_id=\"support-events-account-snapshot-push\")"
      threshold     = 300
      duration      = "300s"
      reducer       = "REDUCE_MAX"
    }
  }
  investigation   = <<-EOT
    Project: ${var.project_id}. Inspect subscriptions with:
    gcloud pubsub subscriptions describe SUBSCRIPTION --project=${var.project_id}
    Read Cloud Run logs for study-forge-support /pubsub/push and correlate command IDs.
    Inspect the DLQ manually; do not bulk acknowledge, purge, seek, or replay user messages.
    Recovery runbook: infra/envs/support-delivery/README.md in sf-support.
  EOT
  deletion_filter = <<-EOT
    protoPayload.serviceName="pubsub.googleapis.com"
    protoPayload.methodName=~"(DeleteSubscription|InternalExpireInactiveSubscription)$"
    protoPayload.resourceName=~"^projects/(${var.project_id}|${var.project_number})/subscriptions/(support-events-push|support-events-account-snapshot-push|support-events-dlq-pull)$"
    (NOT protoPayload.status.code:* OR protoPayload.status.code=0)
  EOT
}

resource "google_monitoring_alert_policy" "metrics" {
  for_each              = local.metrics
  project               = var.project_id
  display_name          = each.value.display_name
  combiner              = "OR"
  enabled               = true
  notification_channels = [google_monitoring_notification_channel.email.name]
  user_labels           = { app = "sf-support", component = "delivery" }
  conditions {
    display_name = each.value.display_name
    condition_threshold {
      filter                  = "resource.type=\"pubsub_subscription\" AND metric.type=\"pubsub.googleapis.com/subscription/${each.value.metric}\" AND ${each.value.subscriptions}"
      comparison              = "COMPARISON_GT"
      threshold_value         = each.value.threshold
      duration                = each.value.duration
      evaluation_missing_data = "EVALUATION_MISSING_DATA_INACTIVE"
      aggregations {
        alignment_period     = "60s"
        per_series_aligner   = "ALIGN_MAX"
        cross_series_reducer = each.value.reducer
        group_by_fields      = ["resource.label.project_id", "resource.label.subscription_id"]
      }
      trigger {
        count = 1
      }
    }
  }
  alert_strategy {
    auto_close = "1800s"
  }
  documentation {
    mime_type = "text/markdown"
    content   = local.investigation
  }
}

resource "google_monitoring_alert_policy" "subscription_removed" {
  project               = var.project_id
  display_name          = "sf-support: subscription deleted or expired"
  combiner              = "OR"
  enabled               = true
  notification_channels = [google_monitoring_notification_channel.email.name]
  user_labels           = { app = "sf-support", component = "delivery" }
  conditions {
    display_name = "Managed delivery subscription removed"
    condition_matched_log {
      filter = local.deletion_filter
    }
  }
  alert_strategy {
    auto_close = "1800s"
    notification_rate_limit {
      period = "300s"
    }
  }
  documentation {
    mime_type = "text/markdown"
    content   = "A delivery subscription was removed. Restore it with Terraform; do not recreate it with an overlapping filter.\n\n${local.investigation}"
  }
}
