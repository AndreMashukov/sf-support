mock_provider "google" {}

override_resource {
  target = google_service_account.push
  values = {
    name   = "projects/study-forge-202604/serviceAccounts/sfs-bus-push@study-forge-202604.iam.gserviceaccount.com"
    email  = "sfs-bus-push@study-forge-202604.iam.gserviceaccount.com"
    member = "serviceAccount:sfs-bus-push@study-forge-202604.iam.gserviceaccount.com"
  }
}

override_resource {
  target = google_pubsub_subscription.push["snapshots"]
}

override_resource {
  target = google_service_account_iam_member.legacy_token_creator
}

override_resource {
  target = google_cloud_run_v2_service_iam_member.push_invoker
}

override_resource {
  target = google_pubsub_topic_iam_member.dlq_publisher
}

variables {
  alert_email              = "owner@example.com"
  command_delivery_enabled = false
}

run "hold_commands_until_ready" {
  command = plan

  assert {
    condition     = length(google_pubsub_subscription.push["commands"].push_config) == 0 && length(google_pubsub_subscription.push["snapshots"].push_config) == 1
    error_message = "Bootstrap must hold commands without interrupting snapshots."
  }
  assert {
    condition     = google_pubsub_subscription.push["commands"].filter == "attributes.event_type=\"command.submitted\"" && google_pubsub_subscription.push["snapshots"].filter == "attributes.event_type=\"account.snapshot.updated\""
    error_message = "Commands and snapshots must have disjoint, exact routing filters."
  }
  assert {
    condition     = alltrue([for sub in google_pubsub_subscription.push : sub.expiration_policy[0].ttl == ""]) && google_pubsub_subscription.dlq.expiration_policy[0].ttl == ""
    error_message = "All delivery subscriptions must survive inactivity."
  }
  assert {
    condition     = length(google_pubsub_subscription_iam_member.dead_letter_consumer) == 2 && alltrue([for grant in google_pubsub_subscription_iam_member.dead_letter_consumer : grant.member == local.pubsub_agent && grant.role == "roles/pubsub.subscriber"]) && google_pubsub_topic_iam_member.dlq_publisher.member == local.pubsub_agent
    error_message = "Dead-letter forwarding needs subscriber grants on both sources and a publisher grant on the DLQ."
  }
  assert {
    condition     = alltrue([for policy in google_monitoring_alert_policy.metrics : policy.conditions[0].condition_threshold[0].evaluation_missing_data == "EVALUATION_MISSING_DATA_INACTIVE"]) && local.metrics.dlq.threshold == 0 && local.metrics.stalled.threshold == 300
    error_message = "Alerts must detect queued failures without treating inactivity as failure."
  }
}

run "enable_commands" {
  command = plan
  variables {
    command_delivery_enabled = true
  }
  assert {
    condition     = google_pubsub_subscription.push["commands"].push_config[0].push_endpoint == var.push_endpoint && google_pubsub_subscription.push["snapshots"].push_config[0].push_endpoint == var.push_endpoint
    error_message = "Both routes must use the verified Cloud Run endpoint."
  }
  assert {
    condition     = google_pubsub_subscription_iam_member.release_audience_reader.subscription == google_pubsub_subscription.push["snapshots"].name && google_pubsub_subscription_iam_member.release_audience_reader.role == "roles/pubsub.viewer"
    error_message = "The release identity needs read-only access to the snapshot push configuration."
  }
}
