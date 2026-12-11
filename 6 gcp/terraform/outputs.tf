output "datalake_bucket"   { value = google_storage_bucket.datalake.name }
output "function_url"      { value = google_cloudfunctions2_function.ingest.url }
output "bigquery_table"    { value = "${var.project_id}.${google_bigquery_dataset.gold.dataset_id}.${google_bigquery_table.gold_table.table_id}" }
output "airflow_sa_email"  { value = google_service_account.airflow_sa.email }
