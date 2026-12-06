import {
  to = google_service_account.push
  id = "projects/${var.project_id}/serviceAccounts/sfs-bus-push@${var.project_id}.iam.gserviceaccount.com"
}

import {
  to = google_pubsub_subscription.push["snapshots"]
  id = "projects/${var.project_id}/subscriptions/support-events-account-snapshot-push"
}

import {
  to = google_service_account_iam_member.legacy_token_creator
  id = "projects/${var.project_id}/serviceAccounts/sfs-bus-push@${var.project_id}.iam.gserviceaccount.com roles/iam.serviceAccountTokenCreator serviceAccount:sfs-bus-push@${var.project_id}.iam.gserviceaccount.com"
}

import {
  to = google_cloud_run_v2_service_iam_member.push_invoker
  id = "projects/${var.project_id}/locations/${var.region}/services/${var.cloud_run_service} roles/run.invoker serviceAccount:sfs-bus-push@${var.project_id}.iam.gserviceaccount.com"
}

import {
  to = google_pubsub_topic_iam_member.dlq_publisher
  id = "projects/${var.project_id}/topics/support-events-dlq roles/pubsub.publisher serviceAccount:service-${var.project_number}@gcp-sa-pubsub.iam.gserviceaccount.com"
}
