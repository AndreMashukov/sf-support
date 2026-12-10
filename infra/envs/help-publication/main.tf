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
    prefix = "help-publication"
  }
}

variable "bootstrap_image" {
  type        = string
  description = "Pinned image from the existing SFS service, used before the first publisher release."
  validation {
    condition     = can(regex("^asia-east1-docker\\.pkg\\.dev/study-forge-202604/.+@sha256:[a-f0-9]{64}$", var.bootstrap_image))
    error_message = "Use an immutable Artifact Registry image from the production SFS project."
  }
}

variable "service_runtime_account" {
  type        = string
  default     = "853327102927-compute@developer.gserviceaccount.com"
  description = "The serving SFS service's existing Cloud Run runtime identity."
}

provider "google" {
  project = local.project
  region  = local.region
}

locals {
  project = "study-forge-202604"
  region  = "asia-east1"
  secrets = {
    DATABASE_URL       = "sfs-database-url"
    OPENROUTER_API_KEY = "sfs-openrouter-api-key"
  }
}

resource "google_service_account" "runtime" {
  account_id   = "sfs-help-runtime"
  display_name = "SFS Help publication job"
}

resource "google_project_iam_member" "cloud_sql" {
  project = local.project
  role    = "roles/cloudsql.client"
  member  = google_service_account.runtime.member
}

resource "google_secret_manager_secret_iam_member" "runtime_secrets" {
  for_each  = local.secrets
  secret_id = each.value
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.runtime.member
}

resource "google_artifact_registry_repository" "publisher" {
  location      = local.region
  repository_id = "sfs-help"
  format        = "DOCKER"
  description   = "SFS Help publication images"
}

resource "google_cloud_run_v2_job" "publisher" {
  name                = "sfs-publish-help"
  location            = local.region
  deletion_protection = true

  template {
    task_count  = 1
    parallelism = 1
    template {
      service_account = google_service_account.runtime.email
      timeout         = "600s"
      max_retries     = 0

      containers {
        image   = var.bootstrap_image
        command = ["python", "-m", "app.publish_help"]

        dynamic "env" {
          for_each = local.secrets
          content {
            name = env.key
            value_source {
              secret_key_ref {
                secret  = env.value
                version = "latest"
              }
            }
          }
        }

        env {
          name  = "OPENROUTER_EMBEDDING_MODEL"
          value = "intfloat/multilingual-e5-large"
        }

        volume_mounts {
          name       = "cloudsql"
          mount_path = "/cloudsql"
        }
      }

      volumes {
        name = "cloudsql"
        cloud_sql_instance {
          instances = ["${local.project}:${local.region}:study-forge-support"]
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [client, client_version, template[0].template[0].containers[0].image]
  }

  depends_on = [google_project_iam_member.cloud_sql, google_secret_manager_secret_iam_member.runtime_secrets]
}

resource "google_service_account" "github" {
  account_id   = "sfs-help-publisher"
  display_name = "GitHub SFS Help releases"
}

resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "sfs-help-github"
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github"
  attribute_mapping = {
    "google.subject"          = "assertion.sub"
    "attribute.repository_id" = "assertion.repository_id"
  }
  attribute_condition = <<-EOT
    assertion.repository_owner_id == '35621055' &&
    assertion.repository_id == '1373795861' &&
    assertion.ref == 'refs/heads/main' &&
    assertion.workflow_ref == 'AndreMashukov/sf-support/.github/workflows/publish-help.yml@refs/heads/main'
  EOT
  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account_iam_member" "github_identity" {
  service_account_id = google_service_account.github.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository_id/1373795861"

  depends_on = [google_iam_workload_identity_pool_provider.github]
}

resource "google_artifact_registry_repository_iam_member" "github_push" {
  location   = local.region
  repository = google_artifact_registry_repository.publisher.repository_id
  role       = "roles/artifactregistry.writer"
  member     = google_service_account.github.member
}

resource "google_cloud_run_v2_job_iam_member" "github_job" {
  location = local.region
  name     = google_cloud_run_v2_job.publisher.name
  role     = "roles/run.developer"
  member   = google_service_account.github.member
}

resource "google_service_account_iam_member" "github_act_as" {
  service_account_id = google_service_account.runtime.name
  role               = "roles/iam.serviceAccountUser"
  member             = google_service_account.github.member
}

resource "google_cloud_run_v2_service_iam_member" "github_service" {
  location = local.region
  name     = "study-forge-support"
  role     = "roles/run.developer"
  member   = google_service_account.github.member
}

resource "google_service_account_iam_member" "github_service_act_as" {
  service_account_id = "projects/${local.project}/serviceAccounts/${var.service_runtime_account}"
  role               = "roles/iam.serviceAccountUser"
  member             = google_service_account.github.member
}

output "github_workload_identity_provider" {
  value = google_iam_workload_identity_pool_provider.github.name
}

output "github_publisher_service_account" {
  value = google_service_account.github.email
}
