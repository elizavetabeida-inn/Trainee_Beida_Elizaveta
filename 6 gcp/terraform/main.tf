terraform {
  required_version = ">= 1.6.0"
  required_providers {
    google  = { source = "hashicorp/google", version = "~> 6.0" }
    archive = { source = "hashicorp/archive", version = "~> 2.4" }
  }
}

provider "google" {
  project = var.project_id
  region = var.region
}

locals {
  labels = {
    env = var.env
    owner = var.owner
    project = "weather-pipeline"
  }
  apis = [
    "cloudfunctions.googleapis.com",
    "run.googleapis.com",
    "cloudbuild.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudscheduler.googleapis.com",
    "secretmanager.googleapis.com",
    "storage.googleapis.com",
    "bigquery.googleapis.com",
    "iam.googleapis.com",
  ]
}


# Apis
resource "google_project_service" "apis" {
  for_each = toset(local.apis)
  service = each.value
  disable_on_destroy = false
}

# Secret with api
resource "google_secret_manager_secret" "api_key" {
  secret_id = "tomorrow-api-key-${var.env}"
  labels = local.labels
  replication { 
    auto {} 
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_version" "api_key_val" {
  secret = google_secret_manager_secret.api_key.id
  secret_data = var.tomorrow_api_key
}


# Buckets
resource "google_storage_bucket" "datalake" {
  name = "${var.project_id}-weather-datalake-${var.env}"
  location = var.region
  uniform_bucket_level_access = true
  force_destroy = false
  labels = local.labels
  versioning { enabled = true }
  depends_on = [google_project_service.apis]
}

resource "google_storage_bucket" "cf_source" {
  name = "${var.project_id}-cf-source-${var.env}"
  location = var.region
  uniform_bucket_level_access = true
  force_destroy = false
  labels = local.labels
  depends_on = [google_project_service.apis]
}


# BigQuery
resource "google_bigquery_dataset" "gold" {
  dataset_id = "weather_gold"
  location = var.region
  labels = local.labels
  depends_on = [google_project_service.apis]
}

resource "google_bigquery_table" "gold_table" {
  dataset_id = google_bigquery_dataset.gold.dataset_id
  table_id = "realtime_weather"
  deletion_protection = true
  labels = local.labels

  schema = jsonencode([
    { name = "source_object", type = "STRING", mode = "REQUIRED" },
    { name = "event_time", type = "TIMESTAMP", mode = "REQUIRED" },
    { name = "location_name", type = "STRING", mode = "REQUIRED" },
    { name = "location_lat", type = "FLOAT", mode = "NULLABLE" },
    { name = "location_lon", type = "FLOAT", mode = "NULLABLE" },
    { name = "location_type", type = "STRING", mode = "NULLABLE" },
    { name = "ingested_at_utc", type = "TIMESTAMP", mode = "REQUIRED" },
    { name = "weather_temperature", type = "FLOAT", mode = "NULLABLE" },
    { name = "weather_humidity", type = "FLOAT", mode = "NULLABLE" },
    { name = "weather_windSpeed", type = "FLOAT", mode = "NULLABLE" },
    { name = "weather_cloudCover", type = "FLOAT", mode = "NULLABLE" },
    { name = "weather_precipitationProbability", type = "FLOAT", mode = "NULLABLE" }
  ])
}


# Service accounts
resource "google_service_account" "cf_sa" {
  account_id = "sa-weather-cf-${var.env}"
  depends_on = [google_project_service.apis]
}

resource "google_service_account" "scheduler_sa" {
  account_id = "sa-weather-sched-${var.env}"
  depends_on = [google_project_service.apis]
}

resource "google_service_account" "airflow_sa" {
  account_id = "sa-weather-airflow-${var.env}"
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_iam_member" "cf_secret" {
  secret_id = google_secret_manager_secret.api_key.secret_id
  role = "roles/secretmanager.secretAccessor"
  member = "serviceAccount:${google_service_account.cf_sa.email}"
}

resource "google_storage_bucket_iam_member" "cf_gcs" {
  bucket = google_storage_bucket.datalake.name
  role = "roles/storage.objectCreator"
  member = "serviceAccount:${google_service_account.cf_sa.email}"
}

resource "google_storage_bucket_iam_member" "airflow_gcs" {
  bucket = google_storage_bucket.datalake.name
  role = "roles/storage.objectUser"
  member = "serviceAccount:${google_service_account.airflow_sa.email}"
}

resource "google_bigquery_table_iam_member" "airflow_bq_data" {
  dataset_id = google_bigquery_dataset.gold.dataset_id
  table_id = google_bigquery_table.gold_table.table_id
  role = "roles/bigquery.dataEditor"
  member = "serviceAccount:${google_service_account.airflow_sa.email}"
}

resource "google_project_iam_member" "airflow_bq_job" {
  project = var.project_id
  role = "roles/bigquery.jobUser"
  member = "serviceAccount:${google_service_account.airflow_sa.email}"
}


# Packing and deploy Cloud function
data "archive_file" "cf_zip" {
  type = "zip"
  source_dir = "${path.module}/../function"
  output_path = "${path.module}/function.zip"
}

resource "google_storage_bucket_object" "cf_archive" {
  name = "function-${data.archive_file.cf_zip.output_md5}.zip"
  bucket = google_storage_bucket.cf_source.name
  source = data.archive_file.cf_zip.output_path
}

resource "google_cloudfunctions2_function" "ingest" {
  name = "weather-ingest-${var.env}"
  location = var.region
  labels = local.labels

  build_config {
    runtime = "python312"
    entry_point = "ingest_weather"
    source {
      storage_source {
        bucket = google_storage_bucket.cf_source.name
        object = google_storage_bucket_object.cf_archive.name
      }
    }
  }

  service_config {
    max_instance_count = 1
    available_memory = "256M"
    timeout_seconds = 60
    ingress_settings = "ALLOW_ALL"
    service_account_email = google_service_account.cf_sa.email

    environment_variables = {
      GCS_BUCKET_NAME = google_storage_bucket.datalake.name
      WEATHER_LOCATION = var.weather_location
    }

    secret_environment_variables {
      key = "TOMORROW_API_KEY"
      project_id = var.project_id
      secret = google_secret_manager_secret.api_key.secret_id
      version = "latest"
    }
  }

  depends_on = [
    google_secret_manager_secret_version.api_key_val,
    google_secret_manager_secret_iam_member.cf_secret,
    google_project_service.apis,
  ]
}

resource "google_cloud_run_service_iam_member" "scheduler_invoker" {
  location = var.region
  project = var.project_id
  service = google_cloudfunctions2_function.ingest.name
  role = "roles/run.invoker"
  member = "serviceAccount:${google_service_account.scheduler_sa.email}"
}


# Scheduler every 10 min
resource "google_cloud_scheduler_job" "every_10m" {
  name = "trigger-weather-ingest-${var.env}"
  region = var.region
  schedule = "*/10 * * * *"
  time_zone = "UTC"
  attempt_deadline = "60s"

  http_target {
    http_method = "POST"
    uri = google_cloudfunctions2_function.ingest.url
    oidc_token {
      service_account_email = google_service_account.scheduler_sa.email
      audience = google_cloudfunctions2_function.ingest.url
    }
  }

  depends_on = [google_cloud_run_service_iam_member.scheduler_invoker]
}
